// Budget mensuel et alertes de coût sur l'abonnement (TD 7) : 20 $ par mois.
// Le crédit (100 $) doit tenir jusqu'au jury : une ressource oubliée se voit en quelques jours.
targetScope = 'subscription'

@description('Montant mensuel en dollars.')
param amount int = 20

@description('Adresses prévenues (équipe).')
param contactEmails array

@description('Premier jour du mois courant (fixé au premier déploiement).')
param startDate string = '${utcNow('yyyy-MM')}-01'

resource budget 'Microsoft.Consumption/budgets@2023-11-01' = {
  name: 'gazette-budget-mensuel'
  properties: {
    category: 'Cost'
    amount: amount
    timeGrain: 'Monthly'
    timePeriod: { startDate: startDate }
    notifications: {
      reel50: {
        enabled: true
        operator: 'GreaterThanOrEqualTo'
        threshold: 50
        thresholdType: 'Actual'
        contactEmails: contactEmails
      }
      reel80: {
        enabled: true
        operator: 'GreaterThanOrEqualTo'
        threshold: 80
        thresholdType: 'Actual'
        contactEmails: contactEmails
      }
      reel100: {
        enabled: true
        operator: 'GreaterThanOrEqualTo'
        threshold: 100
        thresholdType: 'Actual'
        contactEmails: contactEmails
      }
      prevu100: {
        enabled: true
        operator: 'GreaterThanOrEqualTo'
        threshold: 100
        thresholdType: 'Forecasted'
        contactEmails: contactEmails
      }
    }
  }
}

output budget string = budget.name
