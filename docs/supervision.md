# Supervision (TD 8)

Ce que la gazette dit d'elle-même, où on le lit, et qui est prévenu quand ça va mal.

## Journaux : une ligne JSON par événement, avec l'id de run

Les jobs Azure (`gazette.jobs`, `gazette.mlops`) écrivent **uniquement des objets JSON**
(`src/gazette/observability.py`). Container Apps les envoie dans Log Analytics
(`gazette-logs`, table `ContainerAppConsoleLogs_CL`, colonne `Log_s`).

| Champ | Contenu |
|---|---|
| `ts` | horodatage UTC à la milliseconde |
| `niveau` | `INFO`, `WARNING`, `ERROR` |
| `job` | `collecte`, `edition`, `edition-essai`, `mlops` |
| `execution` | **id de run** : nom de l'exécution Azure (`CONTAINER_APP_JOB_EXECUTION_NAME`), `local-xxxxxxxx` hors Azure |
| `image` | image en service (`GAZETTE_IMAGE`) |
| `evenement` | nom de l'événement (catalogue ci-dessous) ; `message` pour un texte libre |
| `exception` | pile d'appels, quand un job plante |

L'id de run est aussi enregistré dans la table `editions` (`metriques->>'execution'`) : d'une
édition refusée, on retrouve directement tous ses journaux.

## Métriques métier : poussées par étape

Pas de serveur `/metrics` : les jobs ne vivent que quelques minutes, un serveur à interroger
serait éteint la plupart du temps. Chaque étape **pousse** une ligne `evenement = metriques`,
champ `etape`, valeurs à plat. Le tableau de bord et les alertes les lisent dans Log Analytics.

| `etape` | Quand | Valeurs |
|---|---|---|
| `collecte` | toutes les 30 min | `sources`, `ok`, `echecs`, `indisponibles`, `mises_en_sommeil`, `recus`, `ecrits`, `sources_en_sommeil`, `noms_en_sommeil`, `duree_s` |
| `nettoyage` | après chaque collecte, et à 7 h | `entres`, `gardes`, `rejetes`, `par_regle`, `controles_ko`, `articles_*_jour`, `taux_rejet_jour`, `controles_en_echec`, `duree_s` |
| `modele` | à 7 h, et à chaque évaluation de la CI | `run_id`, `nb_articles`, `themes`, `taille_mediane`, `part_bruit`, `silhouette`, `verdict`, `raisons`, `version`, `duree_s` |
| `edition` | à 7 h (et essais) | `statut`, `essai`, `date_edition`, `run_id`, `version_modele`, `controles_ko`, `themes`, `titres`, `articles`, `sources`, `articles_en_bruit`, `heure_publication`, `duree_nettoyage_s`, `duree_regroupement_s`, `duree_generation_s`, `duree_controles_s`, `duree_publication_s`, `duree_totale_s` |

Autres événements utiles :

| `evenement` | Sens |
|---|---|
| `job_debut` / `job_fin` | début et fin de chaque exécution ; `job_fin` porte `statut` (`ok`/`echec`), `code`, `duree_s`, `erreur` |
| `source` | une ligne par source et par collecte : `statut`, `http`, `recus`, `ecrits`, `duree_ms`, `echecs_consecutifs` |
| `source_mise_en_sommeil` | une source vient de passer en sommeil (3 échecs) |
| `controle_qualite` | résultat de chaque contrôle qualité Q1 à Q7 |

Exemple de requête (Log Analytics → Journaux) :

```kusto
ContainerAppConsoleLogs_CL
| where TimeGenerated > ago(1d)
| extend d = parse_json(Log_s)
| where tostring(d.evenement) == "metriques" and tostring(d.etape) == "edition"
| project TimeGenerated, execution = tostring(d.execution), statut = tostring(d.statut),
          themes = toint(d.themes), articles = toint(d.articles),
          heure = tostring(d.heure_publication), duree_s = todouble(d.duree_totale_s)
```

## Tableau de bord (en code)

Azure Workbook **« La Gazette - tableau de bord »** dans `gazette-prod` (portail Azure →
groupe de ressources `gazette-prod` → le classeur). Rien n'est cliqué : les requêtes sont dans
`infra/azure/dashboard/build.py`, qui génère `infra/azure/dashboard.workbook.json` (commité),
déployé par `infra/azure/dashboard.bicep` (et par `deploy.sh`). Un test vérifie que le JSON
commité est bien celui généré, et que chaque champ lu existe dans les journaux.

| Section | Ce qu'on y lit | Source |
|---|---|---|
| 1. La gazette aujourd'hui | une ligne : édition (statut, heure, thèmes, articles, sources, contrôles refusés, version du modèle), articles collectés depuis minuit, sources qui répondent, jobs en échec sur 24 h | journaux |
| 2. Par étape | durée de chaque étape de l'enchaînement de 7 h sur 30 jours ; réussite et durée par job | journaux |
| 3. Par source | réponses, échecs, articles écrits, durée par source (24 h) ; courbe par source (7 j) | journaux |
| 4. Machine et coût | vCPU·s et Gio·s consommés, part de la franchise gratuite, coût estimé des jobs et des journaux du mois ; CPU, mémoire et disque de la base | journaux, table `Usage`, métriques Azure |
| 5. Modèle sur 30 jours | silhouette et part de bruit ; runs évalués, verdict, version | journaux |
| 6. SLO, sécurité, conformité | les 3 SLO ci-dessous ; erreurs, exceptions, sources en sommeil, alertes non envoyées, lignes non JSON ; réglages TLS/HTTPS/accès public ; qui a des droits | journaux, Resource Graph |

Modifier le tableau de bord :

```bash
python infra/azure/dashboard/build.py      # régénère le JSON
python3 bin/check-dashboard                # Cloud Shell : exécute chaque requête sur Azure
az deployment group create -g gazette-prod -f infra/azure/dashboard.bicep
```

## SLO

Mesurés sur 30 jours glissants dans la section 6 du tableau de bord.

| SLO | Objectif | Pourquoi ce seuil |
|---|---|---|
| Édition publiée avant 7 h 30, chaque jour | 95 % des jours | c'est la promesse de la gazette ; 95 % sur 30 jours tolère 1 jour raté par mois (une source en panne, un modèle recalé) |
| Collectes avec au moins 6 sources qui répondent | 95 % des passages | 6 sources = seuil du contrôle E05 ; en dessous, l'édition risque d'être refusée |
| Enchaînement de 7 h en moins de 10 min | 99 % des jours | durée mesurée ≈ 2 min ; 10 min laisse 20 min de marge avant 7 h 30 |

## Sauvegarde et restauration

Deux mécanismes indépendants :

| | Quoi | Quand | Rétention | Restaurer |
|---|---|---|---|---|
| **Sauvegarde de la gazette** (`src/gazette/backup.py`, job `gazette-sauvegarde`) | données de chaque table (instantané cohérent, `COPY` compressé) + pages HTML des éditions publiées + `manifeste.json` (lignes, empreintes SHA-256, migrations) | chaque nuit, 3 h 30 à Paris | 14 jours, partage `/data/sauvegardes/AAAA-MM-JJ/` | `sh bin/test-restauration [date]` |
| **Sauvegardes Azure de la base** (PostgreSQL flexible) | toute la base, restauration à la seconde près | continu | 7 jours | `az postgres flexible-server restore` vers un **nouveau** serveur |

Pourquoi pas seulement les sauvegardes Azure : elles ne contiennent pas les éditions, elles
restaurent un serveur entier (≈ 15 min, un second serveur facturé), et elles disparaissent
avec le serveur. La nôtre est portable (lisible hors Azure) et vérifiable table par table.
Limite connue : elle est dans le même compte de stockage que le site ; une copie hors du
compte (autre région) coûterait quelques centimes par mois et reste à faire si le projet
continue après la soutenance.

**Garde-fous** (testés dans `tests/test_backup.py`, sur un vrai PostgreSQL) : une table du
schéma absente de la liste bloque la sauvegarde ; une sauvegarde n'apparaît qu'une fois
complète ; la restauration refuse une base cible non vide (donc jamais la production) et un
fichier dont l'empreinte a changé ; les séquences sont recalées ; chaque table est comparée
au manifeste.

**Tester la restauration** (Cloud Shell) :

```sh
sh bin/test-restauration          # base vide gazette_restauration → restauration → comparaison
```

Restaurations réelles (une ligne par test, détail dans `docs/journal.md`) :

| Date | Sauvegarde restaurée | Lignes | Éditions | Durée du job | Test complet | Écarts |
|---|---|---|---|---|---|---|
| 23/12/2026 19:16 UTC | `2026-12-23` (faite à 19:11, 5,0 Mo, 4,8 s) | 7 427 dans 12 tables | 4 pages | 46 s (dont 1,3 s de rechargement) | 92 s | aucun |

Détail du 23/12 (`gazette-restauration-ji0np08`) : sources 8, articles_propres 2 595, rejets
133, controles_qualite 616, embeddings 2 004, runs 12, themes 103, articles_themes 1 948,
versions_modele 1, promotions_modele 1, relectures_modele 0, editions 6 ; empreintes des 4
pages d'édition vérifiées. L'essentiel de la durée est le démarrage du conteneur : le
rechargement lui-même prend 1,3 s pour ≈ 2 600 articles. **Délai de remise en service si la
base était perdue** : ≈ 2 min de restauration (mesuré), plus ≈ 10 min pour recréer un serveur
avec `deploy.sh`, soit ≈ 15 min, et jusqu'à 24 h de données perdues (sauvegarde nocturne).
Les sauvegardes Azure de la base (à la seconde, 7 jours) réduisent cette perte si le serveur
existe encore.

## Panne simulée (22-23/12/2026) : collecte arrêtée

**Scénario** : la planification de la collecte est cassée (cron remplacé par
`0 0 1 1 *`, « une fois par an »), comme après une mauvaise modification de l'infra. On
mesure le délai de détection, de notification et de réparation, runbook en main.

| Étape | Heure (UTC) | Écart depuis le début |
|---|---|---|
| Début de la panne (dernière collecte réussie : 12:30) | 22/12 12:46 | — |
| **Alerte 2 déclenchée** par Azure Monitor (`gazette-collecte-silencieuse`) | 22/12 14:59:20 | **+ 2 h 13** (attendu : 2 h à 2 h 45) |
| Mail reçu | — | **jamais** : adresse non vérifiée (voir cause) |
| Panne constatée par l'équipe (à la reprise, sans alerte) | 23/12 11:40 | + 22 h 54 |
| Réparation (runbook, alerte 2 : cron remis à `*/30 * * * *`) | 23/12 11:44:13 | + 22 h 58 |
| **Retour à la normale** : collecte relancée à la main, réussie | 23/12 11:44:15 | **+ 22 h 58** |
| Adresse vérifiée, notification testée : alerte de test déclenchée → mail reçu | 23/12 11:54:55 → 12:02 | 7 min de bout en bout |

**Effets** : 23 h sans articles. L'édition du 23/12 est quand même parue à 7 h 01 : les
articles de la veille avaient moins de 24 h (E01). Une panne de plus de 24 h aurait fait
refuser l'édition, et l'alerte 1 se serait déclenchée à son tour.

**Cause de la durée** : la détection a marché (42 déclenchements, un par évaluation), mais
**aucun mail n'est parti**. Azure exige désormais que chaque adresse d'un groupe d'actions
soit **vérifiée par un code** (mail « Action required: Verify your email », code valable
30 min), reçu le 22/12 à 13 h 25 et pas traité. Sans vérification, Azure n'envoie rien, sans
erreur visible. Le test de notification du portail est refusé sur Azure for Students (« Free
subscription not supported ») : on ne pouvait pas le voir avant.

**Corrections** :
1. adresse retirée puis remise dans `gazette-equipe` (nouveau code), vérifiée le 23/12 ;
2. chaîne testée de bout en bout par une alerte de test (`print test=1`, toutes les 5 min),
   supprimée après réception ;
3. procédure : à chaque nouveau destinataire, vérifier l'adresse **dans les 30 min**, puis
   refaire ce test (`docs/runbook.md`, « Changer les destinataires ») ;
4. à faire : un second destinataire (Tristan), pour ne pas dépendre d'une seule boîte.

**Ce qu'on retient** : une alerte qui n'a jamais sonné n'est pas une alerte. Avec la
notification vérifiée, la même panne aurait duré ≈ 2 h 30 (détection 2 h 13, puis
réparation en 2 min avec le runbook).
