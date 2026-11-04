param(
    [string]$SshHost,
    [string]$RemoteDir,
    [ValidateSet('sqlite', 'postgres')][string]$DatabaseMode = 'sqlite',
    [string]$ProjectName = 'aigc-agent',
    [ValidateSet('compose', 'existing-nginx')][string]$DeploymentMode = 'compose',
    [string]$IdentityFile
)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$configPath = Join-Path $PSScriptRoot 'production.local.ps1'
$explicitParameters = @{}
foreach ($entry in $PSBoundParameters.GetEnumerator()) { $explicitParameters[$entry.Key] = $entry.Value }
if (Test-Path -LiteralPath $configPath) { . $configPath }
foreach ($entry in $explicitParameters.GetEnumerator()) { Set-Variable -Name $entry.Key -Value $entry.Value }
if (!$SshHost -or $SshHost -in @('production-server', 'root@YOUR_SERVER_IP')) {
    Write-Host 'First-time setup: enter your REAL server IP or SSH alias (example: root@123.45.67.89).'
    $SshHost = (Read-Host 'SSH server (user@IP)').Trim()
}
if (!$RemoteDir) { $RemoteDir = (Read-Host 'Existing server project directory (example: /opt/aigc-agent)').Trim() }
if (!$SshHost -or !$RemoteDir -or $SshHost -eq 'production-server') { throw 'A real SSH server address and project directory are required. No connection was attempted.' }
if ($SshHost -notmatch '^[a-zA-Z0-9_.@-]+$' -or $SshHost.StartsWith('-')) { throw 'Use an SSH host alias, hostname or user@hostname.' }
if ($RemoteDir -notmatch '^/[a-zA-Z0-9_./-]+$' -or $RemoteDir -match '(^|/)\.\.(/|$)' -or $RemoteDir -eq '/') { throw 'RemoteDir must be an absolute Linux project path without spaces or parent segments.' }
if ($ProjectName -notmatch '^[a-z0-9][a-z0-9_-]*$') { throw 'ProjectName must match the existing Docker Compose project name.' }
foreach ($tool in 'ssh', 'scp', 'tar') { Get-Command $tool -ErrorAction Stop | Out-Null }
$sshOptions = @()
if ($IdentityFile) {
    if (!(Test-Path -LiteralPath $IdentityFile)) { throw "SSH key missing: $IdentityFile" }
    $sshOptions = @('-i', $IdentityFile, '-o', 'IdentitiesOnly=yes', '-o', 'BatchMode=yes')
}
$releaseId = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ') + '-' + [guid]::NewGuid().ToString('N').Substring(0, 8)
$archive = Join-Path ([IO.Path]::GetTempPath()) "aigc-release-$releaseId.tar.gz"
$remoteArchive = "$RemoteDir/.releases/$releaseId.tar.gz"
try {
    Write-Host "Checking SSH connection: $SshHost"
    & ssh @sshOptions $SshHost 'true'
    if ($LASTEXITCODE -ne 0) { throw 'SSH connection failed. Check the real server IP, SSH username, network and login key/password. The production .env has NOT been checked yet.' }
    & ssh @sshOptions $SshHost "test -d '$RemoteDir' && test -f '$RemoteDir/.env'"
    if ($LASTEXITCODE -ne 0) { throw "SSH connected, but '$RemoteDir' or '$RemoteDir/.env' is missing. Check the existing deployment directory." }
    Write-Host 'Packaging current workspace code (including uncommitted changes)...'
    if ($DeploymentMode -eq 'existing-nginx') {
        Push-Location (Join-Path $projectRoot 'frontend')
        try {
            & npm.cmd run build
            if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
        } finally { Pop-Location }
    }
    $distExcludes = @()
    if ($DeploymentMode -ne 'existing-nginx') { $distExcludes = @('--exclude=dist') }
    & tar -czf $archive @distExcludes --exclude=node_modules --exclude=__pycache__ --exclude=media --exclude=data --exclude=backups --exclude='*.log' --exclude='*.pyc' --exclude='production.local.ps1' -C $projectRoot backend frontend scripts docker-compose.yml docker-compose.postgres.yml .dockerignore
    if ($LASTEXITCODE -ne 0) { throw 'Packaging failed.' }
    & ssh @sshOptions $SshHost "mkdir -p '$RemoteDir/.releases'"
    if ($LASTEXITCODE -ne 0) { throw 'Cannot create the upload directory. Check directory permissions.' }
    & scp @sshOptions $archive "${SshHost}:$remoteArchive"
    if ($LASTEXITCODE -ne 0) { throw 'Upload failed.' }
    # Preserve production configuration and media. Only package files are extracted.
    $remoteCommand = "set -eu; cd '$RemoteDir'; tar -xzf '$remoteArchive'; COMPOSE_PROJECT_NAME='$ProjectName' bash scripts/deploy-prod.sh '$DatabaseMode'"
    if ($DeploymentMode -eq 'existing-nginx') {
        $remoteCommand = "set -eu; cd '$RemoteDir'; tar -xzf '$remoteArchive'; bash scripts/deploy-existing-prod.sh"
    }
    & ssh @sshOptions $SshHost $remoteCommand
    if ($LASTEXITCODE -ne 0) { throw 'Production deployment failed; inspect the output and server backups.' }
    Write-Host 'Production deployment completed.' -ForegroundColor Green
} finally {
    if (Test-Path -LiteralPath $archive) { Remove-Item -LiteralPath $archive }
}
