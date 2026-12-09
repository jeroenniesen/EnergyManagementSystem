using 'main.bicep'

// Non-personal defaults. The three personal values below are read from the environment (set by
// deploy.sh), so they never live in the repo; an unset variable fails the build.
param prefix = 'jn-weu-emsrelay-01'
param storageAccountName = 'jnweuemsrelay01st'
param vmSize = 'Standard_B2pts_v2'
param cpuArch = 'arm64'
param budgetAmount = 20
param budgetStartDate = '2026-12-01'
param encryptionAtHost = false
param sshPublicKey = readEnvironmentVariable('EMS_RELAY_SSH_PUBKEY_DATA')
param operatorObjectId = readEnvironmentVariable('EMS_RELAY_OPERATOR_ID')
param alertEmail = readEnvironmentVariable('EMS_RELAY_ALERT_EMAIL')
