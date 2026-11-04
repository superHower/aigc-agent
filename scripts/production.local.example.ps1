# Copy to production.local.ps1 and fill in the real server details.
# SSH keys and custom ports belong in ~/.ssh/config; SshHost can be its alias.
$SshHost = 'production-server'
$RemoteDir = '/opt/aigc-agent'
$DatabaseMode = 'sqlite' # Use the database already deployed; do not switch during release.
$ProjectName = 'aigc-agent' # Must match the existing Compose project (and its volumes).
# Optional dedicated SSH private key, stored outside this repository:
# $IdentityFile = Join-Path $env:USERPROFILE '.ssh\aigc_production_ed25519'
