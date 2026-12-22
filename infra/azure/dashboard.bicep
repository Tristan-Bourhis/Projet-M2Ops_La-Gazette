// La Gazette : tableau de bord (Azure Workbook), en code (TD 8).
// Requêtes : infra/azure/dashboard/build.py → dashboard.workbook.json (commité).
// Déploiement seul : az deployment group create -g gazette-prod -f infra/azure/dashboard.bicep
// (aussi fait par deploy.sh). Vérification des requêtes : python3 bin/check-dashboard
targetScope = 'resourceGroup'

param location string = resourceGroup().location
param prefix string = 'gazette'

var suffix = uniqueString(resourceGroup().id)

resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' existing = {
  name: '${prefix}-logs'
}

resource db 'Microsoft.DBforPostgreSQL/flexibleServers@2024-08-01' existing = {
  name: '${prefix}-db-${suffix}'
}

resource dashboard 'Microsoft.Insights/workbooks@2023-06-01' = {
  name: guid(resourceGroup().id, 'gazette-tableau-de-bord')
  location: location
  kind: 'shared'
  properties: {
    displayName: 'La Gazette - tableau de bord'
    category: 'workbook'
    sourceId: logs.id
    serializedData: replace(
      replace(loadTextContent('dashboard.workbook.json'), '__WORKSPACE_ID__', logs.id),
      '__DB_ID__',
      db.id
    )
  }
}

output dashboardId string = dashboard.id
output portalUrl string = 'https://portal.azure.com/#@${tenant().tenantId}/resource${dashboard.id}/workbook'
