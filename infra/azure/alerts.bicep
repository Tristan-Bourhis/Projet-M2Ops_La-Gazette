// La Gazette : alertes réelles, envoyées par e-mail (TD 8). Que faire : docs/runbook.md.
// Requêtes : infra/azure/alerts/*.kql (vérifiées par python3 bin/check-dashboard).
// Déploiement seul :
//   az deployment group create -g gazette-prod -f infra/azure/alerts.bicep \
//     -p alertEmails='["riad.boutria@efrei.net"]'
// (aussi fait par deploy.sh, avec BUDGET_EMAILS).
// Chaque nouvelle adresse doit être VÉRIFIÉE (mail Azure, code valable 30 min), sinon aucune
// alerte ne lui est envoyée : docs/runbook.md, « Changer les destinataires ».
targetScope = 'resourceGroup'

param location string = resourceGroup().location
param prefix string = 'gazette'

@description('Destinataires des alertes : le responsable de la semaine et son binôme.')
param alertEmails array

resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' existing = {
  name: '${prefix}-logs'
}

// Groupe d'actions : qui est prévenu, et comment (e-mail ; gratuit jusqu'à 1 000 par mois).
resource equipe 'Microsoft.Insights/actionGroups@2023-01-01' = {
  name: '${prefix}-equipe'
  location: 'global'
  properties: {
    groupShortName: 'gazette'
    enabled: true
    emailReceivers: [
      for (email, i) in alertEmails: {
        name: 'email-${i}'
        emailAddress: email
        useCommonAlertSchema: true
      }
    ]
  }
}

var alertes = [
  {
    name: '${prefix}-edition-non-publiee'
    displayName: 'Gazette : édition non publiée à 7 h 30'
    description: 'Aucune édition publiée aujourd\'hui entre 7 h 30 et 12 h (Paris). Runbook : docs/runbook.md, alerte 1.'
    severity: 1
    query: loadTextContent('alerts/edition-non-publiee.kql')
    frequency: 'PT30M'
    window: 'P1D'
    mute: 'PT6H'
  }
  {
    name: '${prefix}-collecte-silencieuse'
    displayName: 'Gazette : collecte silencieuse depuis 2 h'
    description: 'Aucune source n\'a répondu depuis 2 h. Runbook : docs/runbook.md, alerte 2.'
    severity: 2
    query: loadTextContent('alerts/collecte-silencieuse.kql')
    frequency: 'PT30M'
    window: 'P2D'
    mute: 'PT3H'
  }
]

resource regles 'Microsoft.Insights/scheduledQueryRules@2023-12-01' = [
  for a in alertes: {
    name: a.name
    location: location
    properties: {
      displayName: a.displayName
      description: a.description
      severity: a.severity
      enabled: true
      scopes: [logs.id]
      evaluationFrequency: a.frequency
      windowSize: a.window
      criteria: {
        allOf: [
          {
            query: a.query
            timeAggregation: 'Count'
            operator: 'GreaterThan'
            threshold: 0
            failingPeriods: { numberOfEvaluationPeriods: 1, minFailingPeriodsToAlert: 1 }
          }
        ]
      }
      // Pas de résolution automatique : une alerte se ferme à la main, après le runbook.
      autoMitigate: false
      muteActionsDuration: a.mute
      actions: { actionGroups: [equipe.id] }
    }
  }
]

output actionGroup string = equipe.name
output alertRules array = [for (a, i) in alertes: regles[i].name]
