# Production Azure (TD 7)

Choix des services, région et coûts : `docs/infra.md`. Tout est décrit ici, en code :

| Fichier | Contenu |
|---|---|
| `main.bicep` | groupe `gazette-prod` : PostgreSQL flexible B1ms, compte de stockage (partage `/data` + site `$web`), Log Analytics plafonné, environnement Container Apps, jobs `gazette-collecte`, `gazette-edition` (planifiés) et `gazette-edition-essai` (manuel) |
| `budget.bicep` | budget mensuel de 20 $ sur l'abonnement, alertes à 50/80/100 % (réel) et 100 % (prévisionnel) |
| `deploy.sh` | enchaîne les deux déploiements et active le site statique ; rejouable |
| `ci-identity.env` | identifiants publics de l'identité OIDC de la CI (`docs/ci-cd.md`) |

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
az containerapp job start -n gazette-edition-essai -g gazette-prod   # essai : E06 non applicable
az containerapp job start -n gazette-collecte -g gazette-prod
az containerapp job execution list -n gazette-edition -g gazette-prod -o table
```

## Administrer le modèle (amorçage, statut, retour arrière)

Le job manuel `gazette-mlops` exécute `python -m gazette.mlops $MLOPS_ARGS` sur la base de
production (`docs/mlops.md`) :

```sh
az containerapp job update -n gazette-mlops -g gazette-prod \
  --set-env-vars MLOPS_ARGS="evaluate --window latest --promote --actor riad:amorcage-azure"
az containerapp job start -n gazette-mlops -g gazette-prod
# puis : MLOPS_ARGS="status", MLOPS_ARGS="rollback --actor <prénom>"
```

Relancer `deploy.sh` remet `MLOPS_ARGS` à `status` (la valeur par défaut, sans effet).

## Premier démarrage

La base Azure part vide : la collecte la remplit toutes les 30 min. Le regroupement refuse
de choisir une configuration tant que le registre n'a pas de version en production
(`docs/mlops.md`) : après une journée de collecte, initialiser le registre (évaluation
d'amorçage puis promotion) ; d'ici là, l'édition est refusée par `E07_themes_du_jour`,
avec une trace dans la table `editions`, ce qui est le comportement attendu.

## Incident du 19/12/2026 : environnement « express »

Premiers déploiements en échec : `ExpressEnvironmentResourceNotSupported` (« 'Storage' resources
are not supported on express environments »). Depuis octobre 2026, Azure crée un environnement
Container Apps « express » quand le mode n'est pas demandé ; express refuse les jobs et Azure
Files. Ajouter des profils de charge ne suffit pas : le mode se lit et se fixe avec
`properties.environmentMode`, exposé à partir de l'API `2026-07-01` (`main.bicep` :
`environmentMode: 'WorkloadProfiles'`). Un environnement déjà créé en express ne change pas de
mode : le supprimer puis relancer `deploy.sh`.

```sh
az containerapp env delete -n gazette-env -g gazette-prod --yes
az rest --method get --query properties.environmentMode --url \
  "https://management.azure.com/subscriptions/$(az account show --query id -o tsv)/resourceGroups/gazette-prod/providers/Microsoft.App/managedEnvironments/gazette-env?api-version=2026-07-01"
```

## Supprimer

`az group delete -n gazette-prod` supprime tout sauf le budget (abonnement) :
`az consumption budget delete --budget-name gazette-budget-mensuel`.
