// The public demo on Azure: one small PostgreSQL server and one container that sleeps when unused.
//
//   PostgreSQL Flexible Server B1ms, 32 GB   free for 12 months on Azure for Students (750 h a month)
//   Container App, 0 to 1 replica            inside the monthly free grant at demo traffic
//
// No ingest worker: visitors cannot upload, and the filings are loaded once by the deploy workflow.
// Deployed in two steps (deployApp=false, then true) because the filings are restored in between.

@description('Prefix of every resource name')
@minLength(3)
@maxLength(16)
param name string = 'fra-demo'
param location string = resourceGroup().location
@description('false: database only')
param deployApp bool = true
@description('For example ghcr.io/owner/fin-research-assistant:<commit>')
param image string = ''
param registryUsername string = ''
@secure()
param registryPassword string = ''
@secure()
param databasePassword string
@secure()
param anthropicApiKey string = ''
@description('Key of the owner: uploads, stored answers, no limits')
@secure()
param ownerKey string
@description('What visitors may spend on the model per UTC day, in USD')
param publicBudgetUsd string = '0.50'
param publicRatePerMinute int = 6

var server = '${name}-pg-${uniqueString(resourceGroup().id, location)}'
var admin = 'fra'

resource pg 'Microsoft.DBforPostgreSQL/flexibleServers@2024-08-01' = {
  name: server
  location: location
  sku: { name: 'Standard_B1ms', tier: 'Burstable' }
  properties: {
    version: '16'
    administratorLogin: admin
    administratorLoginPassword: databasePassword
    storage: { storageSizeGB: 32, autoGrow: 'Disabled' }
    backup: { backupRetentionDays: 7, geoRedundantBackup: 'Disabled' }
    highAvailability: { mode: 'Disabled' }
    network: { publicNetworkAccess: 'Enabled' }
  }

  resource database 'databases' = { name: 'fra' }

  resource extensions 'configurations' = {
    name: 'azure.extensions'
    properties: { value: 'VECTOR', source: 'user-override' }
    dependsOn: [database]
  }

  // 0.0.0.0 is Azure's notation for "connections from inside Azure"; the password and TLS still apply
  resource fromAzure 'firewallRules' = {
    name: 'azure-services'
    properties: { startIpAddress: '0.0.0.0', endIpAddress: '0.0.0.0' }
    dependsOn: [extensions]
  }
}

resource environment 'Microsoft.App/managedEnvironments@2024-03-01' = if (deployApp) {
  name: '${name}-env'
  location: location
  properties: {}
}

resource app 'Microsoft.App/containerApps@2024-03-01' = if (deployApp) {
  name: name
  location: location
  properties: {
    managedEnvironmentId: environment.id
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: { external: true, targetPort: 8000, transport: 'auto', allowInsecure: false }
      registries: empty(registryPassword) ? [] : [
        { server: split(image, '/')[0], username: registryUsername, passwordSecretRef: 'registry-password' }
      ]
      secrets: concat([
        { name: 'database-url', value: 'postgresql://${admin}:${databasePassword}@${pg.properties.fullyQualifiedDomainName}:5432/fra?sslmode=require' }
        { name: 'api-keys', value: 'owner:${ownerKey}' }
      ], empty(anthropicApiKey) ? [] : [
        { name: 'anthropic-api-key', value: anthropicApiKey }
      ], empty(registryPassword) ? [] : [
        { name: 'registry-password', value: registryPassword }
      ])
    }
    template: {
      // one replica at most: the visitors' rate limit is counted inside the process
      scale: { minReplicas: 0, maxReplicas: 1 }
      containers: [
        {
          name: 'api'
          image: image
          // both: with `command` alone the image's default CMD is appended to it as arguments
          command: ['python']
          args: ['-m', 'app.api']
          resources: { cpu: json('0.5'), memory: '1Gi' }
          env: concat([
            { name: 'FRA_DATABASE_URL', secretRef: 'database-url' }
            { name: 'FRA_API_KEYS', secretRef: 'api-keys' }
            { name: 'FRA_DB_POOL', value: '8' }
            { name: 'FRA_PUBLIC_DEMO', value: '1' }
            { name: 'FRA_PUBLIC_RATE', value: string(publicRatePerMinute) }
            { name: 'FRA_PUBLIC_BUDGET_USD', value: publicBudgetUsd }
            { name: 'FRA_PROXY_HOPS', value: '1' }
            { name: 'FRA_EMBEDDER', value: 'fastembed' }
            { name: 'FRA_LLM', value: empty(anthropicApiKey) ? 'stub' : 'anthropic' }
          ], empty(anthropicApiKey) ? [] : [
            { name: 'ANTHROPIC_API_KEY', secretRef: 'anthropic-api-key' }
          ])
        }
      ]
    }
  }
}

output server string = server
output host string = pg.properties.fullyQualifiedDomainName
output url string = deployApp ? 'https://${app!.properties.configuration.ingress.fqdn}' : ''
