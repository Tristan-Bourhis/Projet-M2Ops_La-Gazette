// La Gazette : production Azure (TD 7). Choix et coûts : docs/infra.md.
// Déploiement : sh infra/azure/deploy.sh (README.md à côté). Aucune ressource cliquée.
targetScope = 'resourceGroup'

@description('Spain Central : seule région européenne autorisée avec Container Apps et PostgreSQL (docs/infra.md).')
param location string = 'spaincentral'

@description('Préfixe des noms de ressources.')
param prefix string = 'gazette'

@description('Image publiée par la CI sur GHCR, avec son tag horodaté (jamais latest).')
param image string

@description('Compte administrateur PostgreSQL.')
param dbAdmin string = 'gazette'

@secure()
@description('Mot de passe PostgreSQL : jamais dans Git, passé au déploiement.')
param dbPassword string

@description('Version de PostgreSQL du serveur flexible.')
param pgVersion string = '16'

@secure()
@description('Webhook Discord des alertes qualité (facultatif).')
param alertWebhookUrl string = ''

@description('Utilisateur GHCR, seulement si le paquet est privé.')
param registryUser string = ''

@secure()
@description('Jeton GHCR (read:packages), seulement si le paquet est privé.')
param registryPassword string = ''

@description('Dépôt autorisé à déployer (OIDC, sans secret) : sujet présenté par GitHub, avec les identifiants immuables du propriétaire et du dépôt (lu dans le job azure/login).')
param githubSubject string = 'repo:Tristan-Bourhis@76966382/Projet-M2Ops_La-Gazette@1426681833'

@description('Fin de validité du jeton SAS d\'écriture du site (renouveler en redéployant).')
param sasExpiry string = '2027-12-31T00:00:00Z'

var suffix = uniqueString(resourceGroup().id)
var storageName = take('${prefix}${suffix}', 24)

// --- Journaux des jobs : plafond quotidien pour protéger le crédit -------------------
resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: '${prefix}-logs'
  location: location
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: 30
    workspaceCapping: { dailyQuotaGb: json('0.1') }
  }
}

// --- Stockage : partage /data (bronze, rapports, encodeurs) et site statique $web -----
resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: storageName
  location: location
  sku: { name: 'Standard_LRS' }
  kind: 'StorageV2'
  properties: {
    accessTier: 'Hot'
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
    allowBlobPublicAccess: false
  }
}

resource fileService 'Microsoft.Storage/storageAccounts/fileServices@2023-05-01' = {
  parent: storage
  name: 'default'
}

resource dataShare 'Microsoft.Storage/storageAccounts/fileServices/shares@2023-05-01' = {
  parent: fileService
  name: 'data'
  properties: { shareQuota: 10 }
}

// Jeton d'écriture limité au conteneur du site ($web) : création et écriture, rien d'autre.
var siteSas = storage.listServiceSas('2023-05-01', {
  canonicalizedResource: '/blob/${storage.name}/$web'
  signedResource: 'c'
  signedPermission: 'cw'
  signedProtocol: 'https'
  signedExpiry: sasExpiry
}).serviceSasToken

// --- Base PostgreSQL managée : B1ms, sauvegardes 7 jours -----------------------------
resource db 'Microsoft.DBforPostgreSQL/flexibleServers@2024-08-01' = {
  name: '${prefix}-db-${suffix}'
  location: location
  sku: { name: 'Standard_B1ms', tier: 'Burstable' }
  properties: {
    version: pgVersion
    administratorLogin: dbAdmin
    administratorLoginPassword: dbPassword
    storage: { storageSizeGB: 32, autoGrow: 'Disabled' }
    backup: { backupRetentionDays: 7, geoRedundantBackup: 'Disabled' }
    highAvailability: { mode: 'Disabled' }
    network: { publicNetworkAccess: 'Enabled' }
  }
}

// 0.0.0.0 : seuls les services Azure (nos jobs) passent le pare-feu ; mot de passe + TLS.
resource dbAllowAzure 'Microsoft.DBforPostgreSQL/flexibleServers/firewallRules@2024-08-01' = {
  parent: db
  name: 'AllowAllAzureServicesAndResourcesWithinAzureIps'
  properties: { startIpAddress: '0.0.0.0', endIpAddress: '0.0.0.0' }
}

resource database 'Microsoft.DBforPostgreSQL/flexibleServers/databases@2024-08-01' = {
  parent: db
  name: 'gazette'
  properties: { charset: 'UTF8', collation: 'en_US.utf8' }
}

var databaseUrl = 'postgresql://${dbAdmin}:${uriComponent(dbPassword)}@${db.properties.fullyQualifiedDomainName}:5432/${database.name}?sslmode=require'

// --- Environnement Container Apps (consommation : payé à la seconde d'exécution) ------
// Mode explicite : depuis la disponibilité générale d'« express » (octobre 2026), Azure crée
// un environnement express quand le mode n'est pas précisé, et express refuse les jobs et
// les partages Azure Files (ExpressEnvironmentResourceNotSupported, 19/12/2026). Seule une
// version d'API récente (2026-07-01) expose environmentMode. Le profil Consumption reste
// facturé à la seconde, avec la même franchise mensuelle.
resource env 'Microsoft.App/managedEnvironments@2026-07-01' = {
  name: '${prefix}-env'
  location: location
  properties: {
    environmentMode: 'WorkloadProfiles'
    workloadProfiles: [
      { name: 'Consumption', workloadProfileType: 'Consumption' }
    ]
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logs.properties.customerId
        sharedKey: logs.listKeys().primarySharedKey
      }
    }
  }
}

resource envStorage 'Microsoft.App/managedEnvironments/storages@2024-03-01' = {
  parent: env
  name: 'data'
  properties: {
    azureFile: {
      accountName: storage.name
      accountKey: storage.listKeys().keys[0].value
      shareName: dataShare.name
      accessMode: 'ReadWrite'
    }
  }
}

// Un rôle de base par usage (TD 8, migrations/007_roles.sql) : mots de passe dérivés du mot
// de passe administrateur (jamais dans Git), posés par `sh bin/azure-mlops roles`.
var dbHost = db.properties.fullyQualifiedDomainName
var rolePasswords = {
  collecte: 'Gz1-${guid(dbPassword, 'collecte', suffix)}'
  edition: 'Gz1-${guid(dbPassword, 'edition', suffix)}'
  sauvegarde: 'Gz1-${guid(dbPassword, 'sauvegarde', suffix)}'
  lecture: 'Gz1-${guid(dbPassword, 'lecture', suffix)}'
}
var roleUrl = {
  collecte: 'postgresql://gazette_collecte:${rolePasswords.collecte}@${dbHost}:5432/${database.name}?sslmode=require'
  edition: 'postgresql://gazette_edition:${rolePasswords.edition}@${dbHost}:5432/${database.name}?sslmode=require'
  sauvegarde: 'postgresql://gazette_sauvegarde:${rolePasswords.sauvegarde}@${dbHost}:5432/${database.name}?sslmode=require'
}

var secrets = concat(
  [
    { name: 'database-url', value: databaseUrl }
    { name: 'database-url-collecte', value: roleUrl.collecte }
    { name: 'database-url-edition', value: roleUrl.edition }
    { name: 'database-url-sauvegarde', value: roleUrl.sauvegarde }
    { name: 'role-password-collecte', value: rolePasswords.collecte }
    { name: 'role-password-edition', value: rolePasswords.edition }
    { name: 'role-password-sauvegarde', value: rolePasswords.sauvegarde }
    { name: 'role-password-lecture', value: rolePasswords.lecture }
    { name: 'site-blob-sas', value: siteSas }
  ],
  empty(alertWebhookUrl) ? [] : [{ name: 'alert-webhook-url', value: alertWebhookUrl }],
  empty(registryPassword) ? [] : [{ name: 'registry-password', value: registryPassword }]
)

var registries = empty(registryUser)
  ? []
  : [{ server: 'ghcr.io', username: registryUser, passwordSecretRef: 'registry-password' }]

var jobEnv = concat(
  [
    { name: 'DATABASE_URL', secretRef: 'database-url' }
    { name: 'SITE_BLOB_URL', value: '${storage.properties.primaryEndpoints.blob}$web' }
    { name: 'SITE_BLOB_SAS', secretRef: 'site-blob-sas' }
    { name: 'SITE_PUBLIC_URL', value: storage.properties.primaryEndpoints.web }
    { name: 'GAZETTE_IMAGE', value: image }
  ],
  empty(alertWebhookUrl) ? [] : [{ name: 'ALERT_WEBHOOK_URL', secretRef: 'alert-webhook-url' }]
)

// Environnement d'un job avec son rôle de base (le premier DATABASE_URL est remplacé).
var envCollecte = concat([{ name: 'DATABASE_URL', secretRef: 'database-url-collecte' }], skip(jobEnv, 1))
var envEdition = concat([{ name: 'DATABASE_URL', secretRef: 'database-url-edition' }], skip(jobEnv, 1))
var envSauvegarde = concat([{ name: 'DATABASE_URL', secretRef: 'database-url-sauvegarde' }], skip(jobEnv, 1))
// gazette-mlops garde l'administrateur : migrations, registre du modèle, pose des rôles.
// gazette-restauration aussi : il crée le schéma dans la base vide gazette_restauration.
var envMlops = concat(jobEnv, [
  { name: 'MLOPS_ARGS', value: 'status' }
  { name: 'ROLE_PASSWORD_COLLECTE', secretRef: 'role-password-collecte' }
  { name: 'ROLE_PASSWORD_EDITION', secretRef: 'role-password-edition' }
  { name: 'ROLE_PASSWORD_SAUVEGARDE', secretRef: 'role-password-sauvegarde' }
  { name: 'ROLE_PASSWORD_LECTURE', secretRef: 'role-password-lecture' }
])

// Le conteneur tourne en UID 10001 (Dockerfile) : le partage lui appartient.
var dataVolume = {
  name: 'data'
  storageType: 'AzureFile'
  storageName: envStorage.name
  mountOptions: 'uid=10001,gid=10001,dir_mode=0750,file_mode=0640'
}

// Collecte + nettoyage toutes les 30 min ; un passage dure quelques secondes.
resource collecteJob 'Microsoft.App/jobs@2024-03-01' = {
  name: '${prefix}-collecte'
  location: location
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Schedule'
      replicaTimeout: 900
      replicaRetryLimit: 0
      scheduleTriggerConfig: {
        cronExpression: '*/30 * * * *'
        parallelism: 1
        replicaCompletionCount: 1
      }
      secrets: secrets
      registries: registries
    }
    template: {
      containers: [
        {
          name: 'collecte'
          image: image
          command: ['python', '-m', 'gazette.jobs']
          args: ['collecte']
          env: envCollecte
          resources: { cpu: json('0.5'), memory: '1Gi' }
          volumeMounts: [{ volumeName: 'data', mountPath: '/data' }]
        }
      ]
      volumes: [dataVolume]
    }
  }
}

// Édition : cron en UTC à 5 h et 6 h ; le job ne travaille qu'à 7 h heure de Paris
// (src/gazette/jobs.py), ce qui absorbe le changement d'heure sans geste humain.
// L'encodeur est lu dans l'image (HF_HOME=/opt/hf, Dockerfile) : bin/start-model n'est pas
// utilisé ici, car le cache Hugging Face contient des liens symboliques qu'un partage Azure
// Files (SMB) ne sait pas créer (plantage avant Python, 19/12/2026).
resource editionJob 'Microsoft.App/jobs@2024-03-01' = {
  name: '${prefix}-edition'
  location: location
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Schedule'
      replicaTimeout: 1800
      replicaRetryLimit: 0
      scheduleTriggerConfig: {
        cronExpression: '0 5,6 * * *'
        parallelism: 1
        replicaCompletionCount: 1
      }
      secrets: secrets
      registries: registries
    }
    template: {
      containers: [
        {
          name: 'edition'
          image: image
          command: ['python', '-m', 'gazette.jobs']
          args: ['edition']
          env: envEdition
          resources: { cpu: json('2.0'), memory: '4Gi' }
          volumeMounts: [{ volumeName: 'data', mountPath: '/data' }]
        }
      ]
      volumes: [dataVolume]
    }
  }
}

// Édition d'essai : déclenchée seulement à la main (relance après panne, test en conditions
// réelles) ; même image et mêmes secrets, contrôle de 7 h 30 non applicable.
resource editionEssaiJob 'Microsoft.App/jobs@2024-03-01' = {
  name: '${prefix}-edition-essai'
  location: location
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Manual'
      replicaTimeout: 1800
      replicaRetryLimit: 0
      manualTriggerConfig: {
        parallelism: 1
        replicaCompletionCount: 1
      }
      secrets: secrets
      registries: registries
    }
    template: {
      containers: [
        {
          name: 'edition'
          image: image
          command: ['python', '-m', 'gazette.jobs']
          args: ['edition', '--essai']
          env: envEdition
          resources: { cpu: json('2.0'), memory: '4Gi' }
          volumeMounts: [{ volumeName: 'data', mountPath: '/data' }]
        }
      ]
      volumes: [dataVolume]
    }
  }
}

// Administration du modèle (docs/mlops.md) : amorçage, statut, retour arrière, sur la base de
// production, sans poste local. La commande est dans MLOPS_ARGS, changée avant chaque lancement :
//   az containerapp job update -n gazette-mlops -g gazette-prod --set-env-vars MLOPS_ARGS="status"
//   az containerapp job start  -n gazette-mlops -g gazette-prod
resource mlopsJob 'Microsoft.App/jobs@2024-03-01' = {
  name: '${prefix}-mlops'
  location: location
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Manual'
      replicaTimeout: 1800
      replicaRetryLimit: 0
      manualTriggerConfig: {
        parallelism: 1
        replicaCompletionCount: 1
      }
      secrets: secrets
      registries: registries
    }
    template: {
      containers: [
        {
          name: 'mlops'
          image: image
          command: ['sh', '-c', 'python -m gazette.mlops $MLOPS_ARGS']
          env: envMlops
          resources: { cpu: json('2.0'), memory: '4Gi' }
          volumeMounts: [{ volumeName: 'data', mountPath: '/data' }]
        }
      ]
      volumes: [dataVolume]
    }
  }
}

// --- Sauvegarde quotidienne et restauration vérifiée (TD 8, src/gazette/backup.py) ------
// 3 h 30 à Paris en hiver (2 h 30 UTC) : loin de la collecte de la demi-heure et de 7 h.
// Données de chaque table + pages des éditions publiées → /data/sauvegardes/AAAA-MM-JJ/,
// 14 jours gardés. Indépendant des sauvegardes Azure de la base (7 jours, à un instant donné).
// 0,5 vCPU / 1 Gio : lecture séquentielle et gzip ; ≈ 1 000 articles par jour.
resource sauvegardeJob 'Microsoft.App/jobs@2024-03-01' = {
  name: '${prefix}-sauvegarde'
  location: location
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Schedule'
      replicaTimeout: 1800
      replicaRetryLimit: 1
      scheduleTriggerConfig: {
        cronExpression: '30 2 * * *'
        parallelism: 1
        replicaCompletionCount: 1
      }
      secrets: secrets
      registries: registries
    }
    template: {
      containers: [
        {
          name: 'sauvegarde'
          image: image
          command: ['python', '-m', 'gazette.backup']
          args: ['sauvegarder']
          env: envSauvegarde
          resources: { cpu: json('0.5'), memory: '1Gi' }
          volumeMounts: [{ volumeName: 'data', mountPath: '/data' }]
        }
      ]
      volumes: [dataVolume]
    }
  }
}

// Restauration de la dernière sauvegarde dans la base vide gazette_restauration du même
// serveur, puis comparaison table par table : lancée par bin/test-restauration (chronométré).
resource restaurationJob 'Microsoft.App/jobs@2024-03-01' = {
  name: '${prefix}-restauration'
  location: location
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Manual'
      replicaTimeout: 1800
      replicaRetryLimit: 0
      manualTriggerConfig: {
        parallelism: 1
        replicaCompletionCount: 1
      }
      secrets: secrets
      registries: registries
    }
    template: {
      containers: [
        {
          name: 'restauration'
          image: image
          command: ['sh', '-c', 'python -m gazette.backup restaurer --source "$RESTORE_SOURCE" --cible-db gazette_restauration']
          env: concat(jobEnv, [{ name: 'RESTORE_SOURCE', value: 'latest' }])
          resources: { cpu: json('0.5'), memory: '1Gi' }
          volumeMounts: [{ volumeName: 'data', mountPath: '/data' }]
        }
      ]
      volumes: [dataVolume]
    }
  }
}

// --- Identité de la CI GitHub (déploiement continu, TD 7) -----------------------------
// GitHub Actions présente un jeton OIDC signé ; Azure ne l'accepte que pour ce dépôt et ces
// deux usages : job « Promotion et déploiement » (environnement azure-production) et
// évaluation des pull requests internes. Aucun mot de passe n'est stocké dans GitHub.
resource ciIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${prefix}-ci'
  location: location
}

resource ciTrustDeploy 'Microsoft.ManagedIdentity/userAssignedIdentities/federatedIdentityCredentials@2023-01-31' = {
  parent: ciIdentity
  name: 'github-deploiement'
  properties: {
    issuer: 'https://token.actions.githubusercontent.com'
    subject: '${githubSubject}:environment:azure-production'
    audiences: ['api://AzureADTokenExchange']
  }
}

// Créées l'une après l'autre : Azure refuse deux écritures simultanées sur une identité.
resource ciTrustPullRequest 'Microsoft.ManagedIdentity/userAssignedIdentities/federatedIdentityCredentials@2023-01-31' = {
  parent: ciIdentity
  name: 'github-pull-request'
  dependsOn: [ciTrustDeploy]
  properties: {
    issuer: 'https://token.actions.githubusercontent.com'
    subject: '${githubSubject}:pull_request'
    audiences: ['api://AzureADTokenExchange']
  }
}

// Contributeur limité au groupe gazette-prod : la CI met à jour les jobs, rien d'autre.
resource ciRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(resourceGroup().id, ciIdentity.id, 'contributor')
  properties: {
    roleDefinitionId: subscriptionResourceId(
      'Microsoft.Authorization/roleDefinitions',
      'b24988ac-6180-42a0-ab88-20f7382dd24c'
    )
    principalId: ciIdentity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

output ciClientId string = ciIdentity.properties.clientId
output tenantId string = tenant().tenantId
output subscriptionId string = subscription().subscriptionId

output storageAccount string = storage.name
output siteUrl string = storage.properties.primaryEndpoints.web
output databaseHost string = db.properties.fullyQualifiedDomainName
output collecteJob string = collecteJob.name
output editionJob string = editionJob.name
output editionEssaiJob string = editionEssaiJob.name
output mlopsJob string = mlopsJob.name
output sauvegardeJob string = sauvegardeJob.name
output restaurationJob string = restaurationJob.name
