using 'main.bicep'

// Non-personal defaults. sshPublicKey, operatorObjectId and alertEmail are passed by deploy.sh.
param prefix = 'jn-weu-emsrelay'
param storageAccountName = 'jnweuemsrelay01st'
param vmSize = 'Standard_B2ats_v2'
param budgetAmount = 20
param budgetStartDate = '2026-12-01'
param encryptionAtHost = false
// Required, filled in by deploy.sh (inline overrides); empty values fail validation.
param sshPublicKey = ''
param operatorObjectId = ''
param alertEmail = ''
