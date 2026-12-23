# Infrastructure de production (TD 7)

> État : **proposition à valider par l'équipe**, rédigée le 8/12/2026 ; abonnement ouvert et
> région vérifiée le 19/12/2026. Les prix sont des estimations publiques (sources en bas) : ils seront
> remplacés par le **coût réel** lu dans la gestion des coûts de l'abonnement.

## Ce dont la gazette a besoin

| Besoin | Charge réelle observée (poste de Tristan, novembre-décembre) |
|---|---|
| Collecte + nettoyage | toutes les 30 min, quelques secondes de calcul, 8 flux RSS |
| Enchaînement de 7 h | une fois par jour : regroupement (PyTorch CPU, ≈ 2 à 3 Go de RAM, 1 à 3 min), édition, contrôles, publication ; fini avant 7 h 30 |
| Base PostgreSQL | < 1 Go (≈ 400 articles/jour, rétention 90 jours), toujours disponible |
| Édition publique | quelques pages HTML statiques par jour, URL stable |
| Fichiers | articles bruts JSON (bronze), rapports, encodeurs (`/data`) : quelques Go |
| Image Docker | ≈ 3,5 Go, déjà construite et publiée sur GHCR par la CI à chaque push |

Contraintes : **100 $ de crédit** qui doivent tenir jusqu'au jury (démo depuis la prod),
**aucune machine personnelle** dans la chaîne (constat du 6 au 8/12 : PC éteint = pas
d'édition, CI #50 bloquée 24 h), tout décrit **en code** dans `infra/`.

## Options comparées, besoin par besoin

### 1. Faire tourner les traitements

| Option | Coût mensuel estimé | Effort d'exploitation | Ce qu'on sait faire |
|---|---|---|---|
| **A. Une VM Linux B2s** (2 vCPU, 4 Go) avec le `docker-compose.yml` actuel | ≈ 34 $ (0,047 $/h en France Central) + IP publique ≈ 4 $ | élevé : mises à jour de l'OS, disque, sauvegardes, VM allumée 24 h/24 | **très bien** : c'est exactement le poste de Tristan |
| **B. Azure Container Apps Jobs** (consommation, planifiés par cron) | **≈ 0 $** : la charge estimée (≈ 105 000 vCPU-s et 210 000 Gio-s par mois) reste sous la franchise mensuelle gratuite (180 000 vCPU-s, 360 000 Gio-s) | faible : rien d'allumé entre deux exécutions, pas d'OS à gérer | moyen : on garde l'image Docker, mais il faut décrire les jobs |
| C. Azure Container Instances, conteneur toujours allumé | ≈ 35 à 45 $ (1 vCPU, 4 Go en continu) | moyen | moyen |

Estimation B : collecte 1 440 exécutions × ≈ 120 s × 0,5 vCPU / 1 Gio ; enchaînement de 7 h
30 × ≈ 300 s × 2 vCPU / 4 Gio. Au-delà de la franchise : ≈ 0,000024 $/vCPU-s et 0,000003 $/Gio-s.

**Choix : B.** Avec A, la VM consomme ≈ 38 $/mois : le crédit serait épuisé vers la
mi-février, avant le jury. B ne paie que les minutes de calcul réellement utilisées.

**Ce que B change dans le code** (fait le 19/12 : `src/gazette/jobs.py`, `BlobSite` dans
`src/gazette/edition.py`, repli SMB dans `src/gazette/bronze.py`, `infra/azure/`) :
- Prefect `serve` (processus permanent) est remplacé par **deux jobs planifiés** : `collecte`
  toutes les 30 min et `edition-du-matin` à 7 h. Les flows Prefect tournent sans serveur
  (mode éphémère) ; l'historique est déjà en base (`runs`, `controles_qualite`, `editions`).
  Héberger le serveur Prefect coûterait un conteneur allumé en permanence (≈ 30 $/mois).
- Le cron des jobs est exprimé en **UTC** : 7 h à Paris = 6 h UTC en hiver, 5 h UTC en été.
  Le job d'édition est déclenché à 5 h et 6 h UTC et ne travaille qu'à 7 h heure de Paris.
- `/data` devient un **partage Azure Files** monté dans les jobs (SMB : pas de lien physique,
  la couche bronze se replie sur une création exclusive de fichier).
- L'édition est publiée dans le stockage du site (voir 3) au lieu d'un dossier local.
- L'encodeur est lu dans l'image (`/opt/hf`), sans copie vers `/data` : le cache Hugging Face
  utilise des liens symboliques, que le partage SMB refuse. Conséquence pour le retour arrière
  (`docs/mlops.md`) : revenir à une version dont l'encodeur diffère se fait en redéployant
  l'image qui l'embarque (les images restent sur GHCR, une par commit).

### 2. La base PostgreSQL

| Option | Coût mensuel estimé | Effort | Ce qu'on sait faire |
|---|---|---|---|
| **A. Azure Database for PostgreSQL, serveur flexible B1ms** (1 vCore, 2 Gio, 32 Go) | **0 $ pendant 12 mois** si l'offre « 750 h de B1ms gratuites » s'applique à l'abonnement (à vérifier dans le portail) ; sinon ≈ 12 à 15 $ | faible : sauvegardes automatiques, correctifs gérés | bien : même PostgreSQL, seule l'URL change |
| B. PostgreSQL dans un conteneur sur la VM (option 1A) | inclus dans la VM | élevé : sauvegardes à notre charge, données perdues si le disque l'est | très bien |
| C. Conteneur PostgreSQL dans Container Apps | ≈ 0 à 5 $ | élevé : stockage persistant fragile pour une base, déconseillé | moyen |

**Choix : A.** Une base managée avec sauvegardes, et probablement gratuite pendant la durée
du projet. Accès réseau restreint (règles de pare-feu sur les services Azure, mot de passe
dans un secret, jamais dans Git).

### 3. L'édition publique

| Option | Coût mensuel estimé | Effort | Ce qu'on sait faire |
|---|---|---|---|
| **A. Site statique d'un compte de stockage** (conteneur `$web`) | quelques centimes (Mo stockés + lectures) ; même compte que le partage `/data` | très faible : on dépose les fichiers, l'URL est fixe | bien : copie de fichiers |
| B. Azure Static Web Apps, plan Free | 0 $ (100 Go de bande passante, 250 Mo par app) | faible, mais pensé pour un déploiement depuis Git, pas pour un dépôt quotidien par un job | moyen ; des refus de région sont signalés sur les abonnements étudiants |

**Choix : A.** `index.html` = URL stable, `editions/AAAA-MM-JJ.html` = archive, comme en local.

### 4. Décrire l'infrastructure en code

| Option | Pour | Contre |
|---|---|---|
| **Bicep** | natif Azure, aucun fichier d'état à héberger, budget et alerte décrits dans le même fichier | propre à Azure |
| Terraform | multi-cloud, très répandu | fichier d'état à stocker et protéger (un compte de stockage de plus) |

**Choix : Bicep** (`infra/azure/`), déployé par `infra/azure/deploy.sh` (aucune ressource « cliquée »).

### Alternative écartée pour l'enchaînement : GitHub Actions planifié

Gratuit sur un dépôt public, mais les déclenchements planifiés de GitHub peuvent prendre du
retard aux heures pleines (risque pour 7 h 30), et la base devrait accepter les connexions de
toutes les machines de GitHub. Écarté.

## Coût mensuel estimé de l'architecture retenue

| Ressource | Estimation |
|---|---|
| Container Apps Jobs (environnement de consommation) | 0 $ (sous la franchise) |
| PostgreSQL flexible B1ms + 32 Go | 0 $ (12 mois gratuits) ou ≈ 12 à 15 $ |
| Compte de stockage (Azure Files ≈ 5 Go + site `$web`) | < 1 $ |
| Journaux (Log Analytics, faible volume) | ≈ 0 à 1 $ |
| Registre d'images | 0 $ (GHCR, déjà utilisé par la CI) |
| **Total** | **≈ 1 à 2 $/mois**, ou ≈ 15 à 18 $/mois sans la gratuité PostgreSQL |

Avec 100 $, le crédit tient jusqu'au jury dans les deux cas (environ 5 mois au pire).

## Budget et alerte de coût (en code)

Budget mensuel de **20 $** sur l'abonnement (`Microsoft.Consumption/budgets` dans le Bicep),
avec des notifications par e-mail à l'équipe à **50 %, 80 % et 100 %** du réel, et à **100 %
du prévisionnel**. 20 $ laissent de la marge si la gratuité PostgreSQL ne s'applique pas,
tout en signalant vite une ressource oubliée (une VM laissée allumée, par exemple).

## Région : Spain Central (`spaincentral`)

L'abonnement Azure for Students (ouvert le 19/12/2026, 100 $ jusqu'au 19/12/2027) n'autorise
que cinq régions (stratégie « Allowed resource deployment regions », lue avec
`az policy assignment list`). Vérification des deux services indispensables, le 19/12/2026 :

| Région autorisée | Container Apps | PostgreSQL flexible | Décision |
|---|---|---|---|
| `germanywestcentral` (Francfort) | oui | **bloqué** (« Provisioning is restricted in this region », `OfferRestricted`) | écartée |
| `spaincentral` (Madrid) | oui | oui, B1ms proposé | **retenue** |
| `austriaeast` (Vienne) | oui | oui | repli si Spain Central pose problème |
| `denmarkeast` | **absent** | oui | écartée |
| `northcentralus` (États-Unis) | oui | oui | écartée : hors UE, latence |

France Central n'est pas autorisée. Spain Central garde les données dans l'UE, avec une
latence faible depuis la France. Toutes les ressources sont dans cette région (pas de trafic
facturé entre régions).

Commandes de vérification (Cloud Shell) :

```sh
az policy assignment list --query "[].{nom:displayName, regions:parameters.listOfAllowedLocations.value}"
az postgres flexible-server list-skus -l spaincentral -o json | grep -c Standard_B1ms
az provider show -n Microsoft.App --query "resourceTypes[?resourceType=='managedEnvironments'].locations[]"
```

## Inventaire des ressources (relevé le 20/12/2026)

Groupe de ressources `gazette-prod`, région **Spain Central**, abonnement Azure for Students
(crédit : 100 $, soit 91 €, valable jusqu'au 19/12/2027). Liste :
`az resource list -g gazette-prod -o table`. En plus : le budget `gazette-budget-mensuel`,
au niveau de l'abonnement.

| Ressource | Type | Taille | Réseau | Coût estimé / mois | Ce que la gazette en utilise |
|---|---|---|---|---|---|
| `gazette-db-vvly5wbdxgfzg` | PostgreSQL flexible | B1ms (1 vCore, 2 Gio), 32 Go, sauvegardes 7 j | public, pare-feu : services Azure seulement, TLS obligatoire | 0 € (offre 12 mois) sinon ≈ 12 à 15 $ | toutes les tables (≈ 760 articles après une journée) |
| `gazettevvly5wbdxgfzg` | compte de stockage | Standard LRS | site `$web` public en lecture ; partage `data` privé | < 1 $ | site de l'édition (quelques pages HTML), partage `/data` (bronze, rapports) |
| `gazette-logs` | Log Analytics | paiement à l'usage, plafond 0,1 Go/jour, 30 j | — | ≈ 0 à 1 $ | journaux des jobs |
| `gazette-env` | environnement Container Apps | profil Consumption (`WorkloadProfiles`) | sortant seulement | 0 $ | héberge les jobs |
| `gazette-collecte` | job planifié | 0,5 vCPU, 1 Gio, `*/30 * * * *` | sortant vers les flux RSS | 0 $ (franchise) | collecte + nettoyage, ≈ 1 min par passage |
| `gazette-edition` | job planifié | 2 vCPU, 4 Gio, `0 5,6 * * *` (UTC) | — | 0 $ (franchise) | enchaînement de 7 h |
| `gazette-edition-essai` | job manuel | 2 vCPU, 4 Gio | — | 0 $ | relance, test en conditions réelles |
| `gazette-mlops` | job manuel | 2 vCPU, 4 Gio | — | 0 $ | amorçage, statut, retour arrière du modèle ; évaluation des PR et promotion par la CI |
| `gazette-ci` | identité managée | — | — | 0 $ | connexion OIDC de GitHub Actions (contributeur sur `gazette-prod`) |
| `gazette-budget-mensuel` | budget (abonnement) | 20 $/mois, alertes 50/80/100 % et prévision | — | 0 $ | alerte de coût par e-mail |

**Coût consommé** (gestion des coûts, page Education de l'abonnement) :

| Date du relevé | Consommé depuis l'ouverture | Crédit restant | Remarque |
|---|---|---|---|
| 20/12/2026 | 0,01 € | 91 € sur 91 € | 1 jour et demi de production ; le détail par ressource n'est pas encore disponible (délai de 24 à 48 h) |

Le responsable d'exploitation de la semaine complète ce tableau et le note au journal de bord.

## Sources des prix (consultées le 8/12/2026)

- Franchise mensuelle Container Apps : learn.microsoft.com/azure/container-apps/billing
- Tarif Container Apps à la seconde : techcommunity.microsoft.com (blog « Understanding Idle Usage in Azure Container Apps », mai 2025)
- Services gratuits Azure for Students (B1ms PostgreSQL 750 h, 12 mois) : azure.microsoft.com/free/students et azure.microsoft.com/pricing/free-services
- VM B2s en France Central : sparecores.com/server/azure/Standard_B2s
- PostgreSQL flexible B1ms : bytebase.com/dbcost/azure-flexible/instance/B1ms
- Static Web Apps, quotas du plan Free : learn.microsoft.com/azure/static-web-apps/quotas
- Site statique d'un compte de stockage : learn.microsoft.com/azure/storage/blobs/storage-blob-static-website
- Restriction de régions Azure for Students : learn.microsoft.com/answers (plusieurs fils, 2025-2026)

## Limites de ressources (TD 8)

Chaque limite est posée en code et justifiée par une mesure. Les jobs mesurent eux-mêmes
leur pic de mémoire et leur temps CPU (`job_fin` : `memoire_max_mo`, `cpu_s`), visibles dans
le tableau de bord (section 2, « Exécutions par job »).

| Ressource | Limite | Où | Mesure qui la justifie |
|---|---|---|---|
| `gazette-collecte` | 0,5 vCPU, 1 Gio, 15 min max | `main.bicep` | mesuré le 23/12 : 13 s, 1,4 s de CPU, **59 Mo** de pic. Surdimensionnée (×17) : 0,25 vCPU / 0,5 Gio (le plus petit format) suffirait ; on garde la marge tant que le coût reste dans la franchise gratuite (≈ 0 €), réduction notée pour la suite |
| `gazette-edition` (et essai) | 2 vCPU, 4 Gio, 30 min max | `main.bicep` | regroupement 46,8 s (21/12) ; le même calcul fait par `gazette-mlops` (réévaluation de la veille, 23/12) : **1 505 Mo** de pic, 41,5 s de CPU pour 36,7 s, donc les 2 vCPU sont utilisés. 2 Gio serait trop juste (une journée chargée en articles dépasserait), 4 Gio laisse ×2,7 de marge |
| `gazette-sauvegarde`, `gazette-restauration` | 0,5 vCPU, 1 Gio, 30 min max | `main.bicep` | mesuré le 23/12 : sauvegarde 4,8 s, **57 Mo** ; restauration 1,4 s, **59 Mo** (lecture et écriture en flux, un fichier à la fois : la mémoire ne grandit pas avec la base) |
| `gazette-mlops` | 2 vCPU, 4 Gio, 30 min max | `main.bicep` | réévaluation : **1 505 Mo** et 36,7 s (23/12) ; commandes d'administration (`status`, `roles`) : 54 Mo, < 1 s |
| Nouvelles tentatives | 0 (1 pour la sauvegarde) | `replicaRetryLimit` | une édition relancée en double publierait deux fois ; la sauvegarde, elle, est rejouable |
| Connexions à la base | 3 par job, 5 en lecture, 2 pour la sauvegarde | `src/gazette/roles.py` | B1ms ≈ 50 connexions ; un job en boucle ne peut pas les épuiser |
| Durée d'une requête | 60 s collecte, 300 s édition, 900 s sauvegarde, 30 s lecture | `roles.py` (`statement_timeout`) | requête la plus longue mesurée < 5 s hors regroupement |
| Transaction inactive | 60 à 900 s | `roles.py` | une session oubliée ne bloque pas les migrations |
| Journaux | 0,1 Go/jour, 30 jours | `main.bicep` | ≈ 0,002 Go/jour mesurés (22/12) : 50 fois de marge, et le crédit est protégé |
| Coût | budget 20 $/mois, alertes 50/80/100 % | `budget.bicep` | ≈ 1 à 2 $/mois estimés |

## Un rôle de base par usage (TD 8)

Avant : tous les jobs se connectaient avec l'administrateur. Maintenant
(`migrations/007_roles.sql`, `src/gazette/roles.py`, testé dans `tests/test_roles.py`) :

| Rôle | Utilisé par | Peut écrire | Ne peut pas |
|---|---|---|---|
| `gazette` (administrateur) | `gazette-mlops` (migrations, registre du modèle, pose des rôles), `gazette-restauration` (crée le schéma dans la base vide) | tout | — |
| `gazette_collecte` | `gazette-collecte` | `sources`, `articles_propres`, `rejets`, `controles_qualite` | publier une édition, supprimer, créer une table |
| `gazette_edition` | `gazette-edition`, `gazette-edition-essai` | nettoyage + `runs`, `themes`, `embeddings`, `articles_themes`, `editions` | modifier les sources, le registre du modèle |
| `gazette_sauvegarde` | `gazette-sauvegarde` | rien (lecture seule) | — |
| `gazette_lecture` | consultation humaine, requêtes d'exploitation | rien (lecture seule) | — |

Les mots de passe des rôles ne sont dans aucun fichier : ils sont dérivés du mot de passe
administrateur au déploiement et stockés en secrets des jobs. Seul l'administrateur peut
migrer : un job applicatif qui trouverait une migration en attente s'arrête avec un message
clair (le déploiement continu migre d'abord, avec `gazette-mlops`).

## Outils de supervision : Azure ou les nôtres (TD 8)

Ordres de grandeur relevés le 22/12/2026 (pages de tarifs Azure, région Europe ; à vérifier
dans le calculateur avant tout changement d'échelle). Volume de la gazette : ≈ 0,002 Go de
journaux par jour, 2 alertes, 2 personnes.

| Besoin | Retenu | Coût pour nous | Écarté | Pourquoi écarté |
|---|---|---|---|---|
| Journaux | **Log Analytics** (reçoit la sortie des jobs sans agent) | 0 € : 5 Go/mois inclus, on en produit ≈ 0,06 ; au-delà ≈ 2,8 $/Go | Loki + Grafana sur une VM B1s | ≈ 8 €/mois de VM allumée en permanence, à mettre à jour et sauvegarder nous-mêmes |
| Métriques métier | **Événements JSON poussés dans les journaux** (`push_metrics`) | 0 € (dans les 5 Go) | Prometheus + endpoint `/metrics` ; Azure Monitor métriques personnalisées | un job de 2 min n'est jamais là quand Prometheus passe (il faudrait un Pushgateway allumé) ; métriques personnalisées payantes et plus complexes à émettre |
| Tableau de bord | **Azure Workbook en code** | 0 € (Workbooks gratuits, requêtes Analytics gratuites) | Azure Managed Grafana ; Grafana Cloud (offre gratuite) | Managed Grafana Standard : instance facturée à l'heure + utilisateurs actifs, soit plusieurs dizaines d'euros par mois ; Grafana Cloud : un compte et un jeton de plus à protéger, données hors Azure |
| Alertes | **Alertes de requête Azure Monitor** + groupe d'actions e-mail | ≈ 0,5 à 1,5 $ par règle et par mois, soit ≈ 1 à 3 $/mois ; e-mails gratuits | Alertmanager auto-hébergé ; le webhook Discord du TD 4 (`ALERT_WEBHOOK_URL`) | Alertmanager : encore un service à faire tourner ; le webhook ne voit que ce que le code signale, pas un job qui ne démarre plus (c'est justement la panne simulée) |
| Sauvegarde | **Notre job** + sauvegardes Azure de la base (incluses) | ≈ 0 € (quelques Mo sur le partage) | Azure Backup (coffre) | facturé par instance protégée + stockage, pour une base de quelques Mo |
| Sécurité / conformité | **Resource Graph** dans le tableau de bord | 0 € | Microsoft Defender for Cloud (plans payants) | plans payants par ressource ; le niveau gratuit (recommandations) reste consultable |

**Total de la supervision : ≈ 1 à 3 $/mois**, essentiellement les deux règles d'alerte.
L'équivalent auto-hébergé (une VM pour Loki, Grafana, Prometheus, Alertmanager) coûterait
plus cher, et demanderait d'être lui-même supervisé.

## Ce qui a été « cliqué » (hors code)

Tout le reste est dans `infra/azure/` et se rejoue avec `deploy.sh`.

| Geste | Où | Pourquoi pas en code | Rejouable ? |
|---|---|---|---|
| Activation d'Azure for Students (vérification GitHub Education) | portail Education | identité de l'étudiant, une seule fois | non, une fois par compte |
| Ouverture de Cloud Shell (Bash) | portail Azure | outil de l'opérateur, pas une ressource de la gazette | oui |
| Protection de `main`, environnement `azure-production`, approbation des PR | GitHub → Settings | réglages du dépôt, hors Azure | oui (à la main) |
| Paquet GHCR passé en public | GitHub → Packages | réglage du paquet | oui (à la main) |
| Extensions `log-analytics` et `resource-graph` de la CLI | Cloud Shell | outil local de l'opérateur | automatique (`bin/check-dashboard`) |
| Panne simulée : planification de la collecte changée puis remise | Cloud Shell (`az containerapp job update`) | geste d'exploitation volontaire, noté au journal | `deploy.sh` réaligne tout sur le code |
| Fermeture des alertes après traitement | portail → Moniteur → Alertes | décision humaine (runbook) | — |
| Consultation du tableau de bord | portail → `gazette-prod` → classeur | lecture seule ; **ne jamais cliquer sur « Modifier »** | — |
