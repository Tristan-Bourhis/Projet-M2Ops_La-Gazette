#!/bin/sh
# Déploie (ou met à jour) la production Azure de La Gazette. À lancer depuis la racine du
# dépôt, dans Azure Cloud Shell (az déjà connecté). Rejouable : chaque appel aligne Azure
# sur le code.
#
#   IMAGE=ghcr.io/tristan-bourhis/projet-m2ops_la-gazette:<tag> \
#   DB_PASSWORD='...' BUDGET_EMAILS='a@efrei.net,b@efrei.net' sh infra/azure/deploy.sh
#
# Facultatif : ALERT_EMAILS (JSON, défaut : BUDGET_EMAILS), ALERT_WEBHOOK_URL, REGISTRY_USER + REGISTRY_PASSWORD (paquet GHCR privé),
# RG (défaut gazette-prod), LOCATION (défaut spaincentral).
set -eu

RG=${RG:-gazette-prod}
LOCATION=${LOCATION:-spaincentral}
: "${IMAGE:?IMAGE manquant : image GHCR avec son tag, publiée par la CI}"
: "${DB_PASSWORD:?DB_PASSWORD manquant (au moins 12 caractères, jamais dans Git)}"
: "${BUDGET_EMAILS:?BUDGET_EMAILS manquant : adresses de l équipe, séparées par des virgules}"

echo "1/8 Fournisseurs Azure"
for ns in Microsoft.App Microsoft.DBforPostgreSQL Microsoft.OperationalInsights \
    Microsoft.Storage Microsoft.Consumption; do
  az provider register --namespace "$ns" --wait -o none
done

echo "2/8 Budget mensuel et alertes de coût (abonnement)"
emails=$(python3 -c 'import json, sys; print(json.dumps([e.strip() for e in sys.argv[1].split(",") if e.strip()]))' "$BUDGET_EMAILS")
az deployment sub create --name gazette-budget --location "$LOCATION" \
  --template-file infra/azure/budget.bicep --parameters contactEmails="$emails" -o none

echo "3/8 Groupe de ressources $RG ($LOCATION)"
az group create --name "$RG" --location "$LOCATION" -o none

echo "4/8 Ressources (base, stockage, journaux, jobs) : plusieurs minutes la première fois"
az deployment group create --name gazette-prod --resource-group "$RG" \
  --template-file infra/azure/main.bicep \
  --parameters image="$IMAGE" dbPassword="$DB_PASSWORD" \
    alertWebhookUrl="${ALERT_WEBHOOK_URL:-}" \
    registryUser="${REGISTRY_USER:-}" registryPassword="${REGISTRY_PASSWORD:-}" \
  --query properties.outputs -o json > /tmp/gazette-outputs.json

output() { python3 -c 'import json, sys; print(json.load(open("/tmp/gazette-outputs.json"))[sys.argv[1]]["value"])' "$1"; }

echo "Rôles de base par usage (migration 007, mots de passe et limites) : job gazette-mlops"
sh bin/azure-mlops "roles"

echo "5/8 Site statique (conteneur \$web) : réglage hors Bicep, côté service blob"
az storage blob service-properties update --account-name "$(output storageAccount)" \
  --auth-mode key --static-website --index-document index.html \
  --404-document index.html -o none

echo "6/8 Tableau de bord (Azure Workbook, infra/azure/dashboard.bicep)"
az deployment group create --name gazette-dashboard --resource-group "$RG" \
  --template-file infra/azure/dashboard.bicep -o none

echo "7/8 Alertes par e-mail (infra/azure/alerts.bicep ; que faire : docs/runbook.md)"
az deployment group create --name gazette-alerts --resource-group "$RG" \
  --template-file infra/azure/alerts.bicep \
  --parameters alertEmails="${ALERT_EMAILS:-$emails}" -o none

echo
echo "Édition du jour (URL stable) : $(output siteUrl)"
echo "Jobs : $(output collecteJob) (toutes les 30 min), $(output editionJob) (7 h, Paris),"
echo "      $(output editionEssaiJob) (à la main : az containerapp job start -n $(output editionEssaiJob) -g $RG)"
echo "      $(output mlopsJob) (administration du modèle : voir infra/azure/README.md)"
echo
echo "Identifiants de la CI, à reporter dans infra/azure/ci-identity.env (pas des secrets) :"
echo "AZURE_CLIENT_ID=$(output ciClientId)"
echo "AZURE_TENANT_ID=$(output tenantId)"
echo "AZURE_SUBSCRIPTION_ID=$(output subscriptionId)"
