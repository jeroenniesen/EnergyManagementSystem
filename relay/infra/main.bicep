// EMS relay — Azure infrastructure (#500). See docs/adr/2026-12-08-ems-relay.md.
//
// One small VM (stateless) + Table Storage (relay state) + Key Vault (APNs signing key).
// Deployed as a deployment stack into an existing resource group: see relay/infra/README.md.
// Nothing personal lives in this file: e-mail, SSH key and operator id are passed at deploy time.

targetScope = 'resourceGroup'

@description('Azure region.')
param location string = resourceGroup().location

@description('Name prefix for all resources.')
param prefix string = 'jn-weu-emsrelay-01'

@description('Storage account name (3-24 lowercase letters/digits, globally unique).')
param storageAccountName string = 'jnweuemsrelay01st'

@description('VM size. Default ARM B2pts_v2; an x64 size such as Standard_B2ats_v2 also works.')
param vmSize string = 'Standard_B2pts_v2'

@description('CPU architecture of vmSize: selects the Ubuntu image. ARM sizes do not support Trusted Launch.')
@allowed([
  'arm64'
  'x64'
])
param cpuArch string = 'arm64'

@description('Admin user on the VM (SSH key only; port 22 is closed by default).')
param adminUsername string = 'emsadmin'

@description('SSH public key for the admin user (emergency access only).')
@minLength(20)
param sshPublicKey string

@description('Entra object id of the operator who imports the APNs key (Key Vault Crypto Officer).')
@minLength(36)
param operatorObjectId string

@description('E-mail address for the budget and availability alerts.')
@minLength(5)
param alertEmail string

@description('Monthly budget in EUR for this resource group.')
param budgetAmount int = 20

@description('Budget start: first day of a month, yyyy-MM-01.')
param budgetStartDate string = '2026-12-01'

@description('Encrypt temp disk and caches at the host. Needs the EncryptionAtHost feature registered on the subscription.')
param encryptionAtHost bool = false

@description('Extra IPv4 addresses allowed through the Key Vault firewall (e.g. during the key import). Normally empty.')
param keyVaultOperatorIps array = []

@description('GitHub repository whose release workflow installs a new relay image on the VM (owner/name).')
param githubRepository string = 'jeroenniesen/EnergyManagementSystem'

@description('GitHub environment the release workflow deploys from; only jobs in it can sign in.')
param githubEnvironment string = 'relay-production'

var tags = {
  project: 'ems-relay'
  managedBy: 'bicep-stack'
}

// Note: customData (cloud-init) is immutable. To change it, or to replace the VM, delete the VM and
// its four role assignments first, then redeploy (the VM is stateless). See README.

// Built-in role definition ids.
var roleKeyVaultCryptoUser = '12338af0-0e69-4776-bea7-57ae8d297424'
var roleKeyVaultCryptoOfficer = '14b46e9e-c2b7-41b4-b07b-48a6ebf60603'
var roleStorageTableDataContributor = '0a9a7e1f-b9d0-4cc4-a60d-0319b160aaa3'
var roleStorageBlobDataContributor = 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
var roleVirtualMachineContributor = '9980e02c-c2be-4d73-94e8-173b1dc7cf3c'

var relayTables = [
  'minis'
  'invites'
  'pushhandles'
  'accounts'
  'audit'
  'nonces'
]

// ---------------------------------------------------------------- network

resource nsg 'Microsoft.Network/networkSecurityGroups@2024-05-01' = {
  name: '${prefix}-nsg'
  location: location
  tags: tags
  properties: {
    securityRules: [
      {
        name: 'allow-https-sni-443'
        properties: {
          priority: 100
          direction: 'Inbound'
          access: 'Allow'
          protocol: 'Tcp'
          sourceAddressPrefix: 'Internet'
          sourcePortRange: '*'
          destinationAddressPrefix: '*'
          destinationPortRange: '443'
          description: 'nginx SNI router: relay API/portal and Mini passthrough'
        }
      }
      // No rule for 22: SSH stays closed. Use `az vm run-command`, or add a temporary rule for one IP.
    ]
  }
}

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: '${prefix}-vnet'
  location: location
  tags: tags
  properties: {
    addressSpace: {
      addressPrefixes: [
        '10.60.0.0/24'
      ]
    }
    subnets: [
      {
        name: 'snet-relay'
        properties: {
          addressPrefix: '10.60.0.0/27'
          networkSecurityGroup: {
            id: nsg.id
          }
          serviceEndpoints: [
            {
              service: 'Microsoft.Storage'
            }
            {
              service: 'Microsoft.KeyVault'
            }
          ]
        }
      }
    ]
  }
}

// Built from vnet.id (known at compile time) so preflight validation can resolve it on redeploys.
var subnetId = '${vnet.id}/subnets/snet-relay'

resource pip 'Microsoft.Network/publicIPAddresses@2024-05-01' = {
  name: '${prefix}-pip'
  location: location
  tags: tags
  sku: {
    name: 'Standard'
    tier: 'Regional'
  }
  properties: {
    publicIPAllocationMethod: 'Static'
    publicIPAddressVersion: 'IPv4'
  }
}

resource nic 'Microsoft.Network/networkInterfaces@2024-05-01' = {
  name: '${prefix}-nic'
  location: location
  tags: tags
  properties: {
    ipConfigurations: [
      {
        name: 'ipconfig1'
        properties: {
          privateIPAllocationMethod: 'Dynamic'
          subnet: {
            id: subnetId
          }
          publicIPAddress: {
            id: pip.id
          }
        }
      }
    ]
  }
}

// ---------------------------------------------------------------- compute

resource vm 'Microsoft.Compute/virtualMachines@2024-07-01' = {
  name: '${prefix}-vm'
  location: location
  tags: tags
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    hardwareProfile: {
      vmSize: vmSize
    }
    // Trusted Launch (Secure Boot + vTPM) where the size supports it (x64). The VM holds no data or
    // keys and is replaced rather than repaired, so ARM without it is an accepted trade-off.
    // encryptionAtHost is only sent when true: Azure rejects even `false` while the
    // EncryptionAtHost feature is not registered on the subscription.
    securityProfile: (cpuArch == 'x64' || encryptionAtHost)
      ? {
          securityType: cpuArch == 'x64' ? 'TrustedLaunch' : null
          uefiSettings: cpuArch == 'x64'
            ? {
                secureBootEnabled: true
                vTpmEnabled: true
              }
            : null
          encryptionAtHost: encryptionAtHost ? true : null
        }
      : null
    storageProfile: {
      imageReference: {
        publisher: 'Canonical'
        offer: 'ubuntu-24_04-lts'
        sku: cpuArch == 'arm64' ? 'server-arm64' : 'server'
        version: 'latest'
      }
      osDisk: {
        name: '${prefix}-osdisk'
        createOption: 'FromImage'
        diskSizeGB: 32
        deleteOption: 'Delete'
        managedDisk: {
          storageAccountType: 'StandardSSD_LRS'
        }
      }
    }
    osProfile: {
      computerName: 'emsrelay'
      adminUsername: adminUsername
      customData: loadFileAsBase64('cloud-init.yaml')
      linuxConfiguration: {
        disablePasswordAuthentication: true
        ssh: {
          publicKeys: [
            {
              path: '/home/${adminUsername}/.ssh/authorized_keys'
              keyData: sshPublicKey
            }
          ]
        }
        patchSettings: {
          patchMode: 'AutomaticByPlatform'
          assessmentMode: 'AutomaticByPlatform'
          automaticByPlatformSettings: {
            rebootSetting: 'IfRequired'
          }
        }
      }
    }
    networkProfile: {
      networkInterfaces: [
        {
          id: nic.id
          properties: {
            deleteOption: 'Delete'
          }
        }
      ]
    }
    diagnosticsProfile: {
      bootDiagnostics: {
        enabled: true // managed storage, no separate account
      }
    }
  }
}

// ---------------------------------------------------------------- relay state

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: storageAccountName
  location: location
  tags: tags
  kind: 'StorageV2'
  sku: {
    name: 'Standard_ZRS'
  }
  properties: {
    accessTier: 'Hot'
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false
    defaultToOAuthAuthentication: true
    publicNetworkAccess: 'Enabled'
    networkAcls: {
      defaultAction: 'Deny'
      bypass: 'None'
      virtualNetworkRules: [
        {
          id: subnetId
          action: 'Allow'
        }
      ]
    }
  }
}

resource tableService 'Microsoft.Storage/storageAccounts/tableServices@2023-05-01' = {
  parent: storage
  name: 'default'
}

resource tables 'Microsoft.Storage/storageAccounts/tableServices/tables@2023-05-01' = [
  for t in relayTables: {
    parent: tableService
    name: t
  }
]

resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  parent: storage
  name: 'default'
  properties: {
    deleteRetentionPolicy: {
      enabled: true
      days: 14
    }
    containerDeleteRetentionPolicy: {
      enabled: true
      days: 14
    }
  }
}

resource exportsContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: 'exports'
  properties: {
    publicAccess: 'None'
  }
}

// Daily exports older than 30 days are deleted (soft delete still keeps them 14 more days).
resource lifecycle 'Microsoft.Storage/storageAccounts/managementPolicies@2023-05-01' = {
  parent: storage
  name: 'default'
  properties: {
    policy: {
      rules: [
        {
          name: 'expire-exports'
          enabled: true
          type: 'Lifecycle'
          definition: {
            filters: {
              blobTypes: [
                'blockBlob'
              ]
              prefixMatch: [
                'exports/'
              ]
            }
            actions: {
              baseBlob: {
                delete: {
                  daysAfterModificationGreaterThan: 30
                }
              }
            }
          }
        }
      ]
    }
  }
}

// ---------------------------------------------------------------- APNs signing key

resource kv 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: '${prefix}-kv'
  location: location
  tags: tags
  properties: {
    tenantId: subscription().tenantId
    sku: {
      family: 'A'
      name: 'standard'
    }
    enableRbacAuthorization: true
    enableSoftDelete: true
    softDeleteRetentionInDays: 7 // fixed at creation; the key can be re-imported from the .p8
    enablePurgeProtection: true
    publicNetworkAccess: 'Enabled'
    networkAcls: {
      defaultAction: 'Deny'
      bypass: 'None'
      virtualNetworkRules: [
        {
          id: subnetId
          ignoreMissingVnetServiceEndpoint: false
        }
      ]
      ipRules: [for ip in keyVaultOperatorIps: { value: ip }]
    }
  }
}

// ---------------------------------------------------------------- access (no secrets on the VM)

// The vault holds only the APNs key, so vault scope equals key scope; this also lets the
// key be re-imported (rotation) without a redeploy.
resource vmKvCryptoUser 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(kv.id, vm.id, roleKeyVaultCryptoUser)
  scope: kv
  properties: {
    principalId: vm.identity.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleKeyVaultCryptoUser)
  }
}

resource operatorKvCryptoOfficer 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(kv.id, operatorObjectId, roleKeyVaultCryptoOfficer)
  scope: kv
  properties: {
    principalId: operatorObjectId
    principalType: 'User'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleKeyVaultCryptoOfficer)
  }
}

resource vmTableContributor 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storage.id, vm.id, roleStorageTableDataContributor)
  scope: storage
  properties: {
    principalId: vm.identity.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleStorageTableDataContributor)
  }
}

resource vmExportsContributor 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(exportsContainer.id, vm.id, roleStorageBlobDataContributor)
  scope: exportsContainer
  properties: {
    principalId: vm.identity.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleStorageBlobDataContributor)
  }
}

// ---------------------------------------------------------------- release deploys from GitHub

// The release workflow (.github/workflows/release.yml) signs in with GitHub OIDC as this identity:
// no secret is stored in GitHub. It may only run `az vm run-command` on the relay VM, which starts
// the host's own updater (signature check + health check + rollback). Only jobs in the
// `relay-production` environment of this repository match the federated credential.
resource githubDeployer 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${prefix}-github-deploy'
  location: location
  tags: tags
}

resource githubDeployerFederation 'Microsoft.ManagedIdentity/userAssignedIdentities/federatedIdentityCredentials@2023-01-31' = {
  parent: githubDeployer
  name: 'github-${githubEnvironment}'
  properties: {
    issuer: 'https://token.actions.githubusercontent.com'
    subject: 'repo:${githubRepository}:environment:${githubEnvironment}'
    audiences: [
      'api://AzureADTokenExchange'
    ]
  }
}

// Scoped to the VM only. Run-command needs runCommand/action on the VM; there is no narrower
// built-in role, and the VM is stateless (replaced, not repaired).
resource githubDeployerVm 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(vm.id, githubDeployer.id, roleVirtualMachineContributor)
  scope: vm
  properties: {
    principalId: githubDeployer.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleVirtualMachineContributor)
  }
}

// ---------------------------------------------------------------- cost and availability alerts

resource actionGroup 'Microsoft.Insights/actionGroups@2023-01-01' = {
  name: '${prefix}-ag'
  location: 'global'
  tags: tags
  properties: {
    groupShortName: 'emsrelay'
    enabled: true
    emailReceivers: [
      {
        name: 'operator'
        emailAddress: alertEmail
        useCommonAlertSchema: true
      }
    ]
  }
}

resource vmAvailabilityAlert 'Microsoft.Insights/metricAlerts@2018-03-01' = {
  name: '${prefix}-vm-availability'
  location: 'global'
  tags: tags
  properties: {
    description: 'EMS relay VM unavailable'
    severity: 1
    enabled: true
    scopes: [
      vm.id
    ]
    evaluationFrequency: 'PT5M'
    windowSize: 'PT15M' // a planned reboot (~2 min) keeps the average above 0.5
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [
        {
          name: 'availability'
          criterionType: 'StaticThresholdCriterion'
          metricNamespace: 'Microsoft.Compute/virtualMachines'
          metricName: 'VmAvailabilityMetric'
          operator: 'LessThan'
          threshold: json('0.5')
          timeAggregation: 'Average'
        }
      ]
    }
    actions: [
      {
        actionGroupId: actionGroup.id
      }
    ]
  }
}

resource budget 'Microsoft.Consumption/budgets@2023-11-01' = {
  name: '${prefix}-budget'
  properties: {
    category: 'Cost'
    amount: budgetAmount
    timeGrain: 'Monthly'
    timePeriod: {
      startDate: budgetStartDate
    }
    notifications: {
      actual80: {
        enabled: true
        operator: 'GreaterThan'
        threshold: 80
        thresholdType: 'Actual'
        contactEmails: [
          alertEmail
        ]
      }
      forecast100: {
        enabled: true
        operator: 'GreaterThan'
        threshold: 100
        thresholdType: 'Forecasted'
        contactEmails: [
          alertEmail
        ]
      }
    }
  }
}

// ---------------------------------------------------------------- outputs

output publicIp string = pip.properties.ipAddress
output vmPrincipalId string = vm.identity.principalId
output storageAccount string = storage.name
output tableEndpoint string = storage.properties.primaryEndpoints.table
output keyVaultUri string = kv.properties.vaultUri
// Set these as repository variables (Settings → Secrets and variables → Actions → Variables):
// AZURE_CLIENT_ID, AZURE_TENANT_ID, AZURE_SUBSCRIPTION_ID. `deploy.sh github-vars` prints them.
output githubDeployClientId string = githubDeployer.properties.clientId
output tenantId string = tenant().tenantId
output subscriptionId string = subscription().subscriptionId
