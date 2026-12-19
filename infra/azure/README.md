# Production Azure (TD 7)

Choix des services, région et coûts : `docs/infra.md`. Tout est décrit ici, en code :

| Fichier | Contenu |
|---|---|
| `main.bicep` | groupe `gazette-prod` : PostgreSQL flexible B1ms, compte de stockage (partage `/data` + site `$web`), Log Analytics plafonné, environnement Container Apps, jobs `gazette-collecte` et `gazette-edition` |
| `budget.bicep` | budget mensuel de 20 $ sur l'abonnement, alertes à 50/80/100 % (réel) et 100 % (prévisionnel) |
| `deploy.sh` | enchaîne les deux déploiements et active le site statique ; rejouable |

## Déployer ou mettre à jour

Depuis Azure Cloud Shell (Bash), connecté à l'abonnement Azure for Students :

```sh
git clone -b feat/td7-edition https://github.com/Tristan-Bourhis/Projet-M2Ops_La-Gazette.git
cd Projet-M2Ops_La-Gazette
az bicep build --file infra/azure/main.bicep --stdout > /dev/null   # vérifie la syntaxe
IMAGE=ghcr.io/tristan-bourhis/projet-m2ops_la-gazette:<tag> \
DB_PASSWORD='<mot de passe fort>' \
BUDGET_EMAILS='riad.boutria@efrei.net,<adresse de Tristan>' \
sh infra/azure/deploy.sh
```

`<tag>` : dernière image publiée par la CI (onglet Actions, job « Build et publication
GHCR », résumé « Image publiée »). Le paquet GHCR doit être **public** ; sinon fournir
`REGISTRY_USER` et `REGISTRY_PASSWORD` (jeton `read:packages`). Le mot de passe de la base
n'est écrit nulle part dans le dépôt : le garder dans un gestionnaire de mots de passe.

## Lancer un job à la main

```sh
az containerapp job start -n gazette-edition -g gazette-prod \
  --args "edition --essai"            # essai immédiat : E06 (7 h 30) non applicable
az containerapp job start -n gazette-collecte -g gazette-prod
az containerapp job execution list -n gazette-edition -g gazette-prod -o table
```

## Premier démarrage

La base Azure part vide : la collecte la remplit toutes les 30 min. Le regroupement refuse
de choisir une configuration tant que le registre n'a pas de version en production
(`docs/mlops.md`) : après une journée de collecte, initialiser le registre (évaluation
d'amorçage puis promotion) ; d'ici là, l'édition est refusée par `E07_themes_du_jour`,
avec une trace dans la table `editions`, ce qui est le comportement attendu.

## Incident du 19/12/2026 : environnement « express »

Premier déploiement en échec : `ExpressEnvironmentResourceNotSupported` (« 'Storage' resources
are not supported on express environments »). Sans `workloadProfiles`, Azure crée désormais un
environnement Container Apps « express », qui ne monte pas encore Azure Files. Correction :
profil `Consumption` explicite (`main.bicep`). L'environnement express déjà créé ne peut pas
changer de type : le supprimer (`az containerapp env delete -n gazette-env -g gazette-prod --yes`)
puis relancer `deploy.sh`.

## Supprimer

`az group delete -n gazette-prod` supprime tout sauf le budget (abonnement) :
`az consumption budget delete --budget-name gazette-budget-mensuel`.
