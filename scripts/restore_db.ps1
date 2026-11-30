param(
    [Parameter(Mandatory = $true)][string]$BackupFile,
    [Parameter(Mandatory = $true)][string]$TargetDb,
    [string]$DbService = "db",
    [string]$DbUser = "hms"
)

$ErrorActionPreference = "Stop"
if (-not (Test-Path $BackupFile)) { throw "Backup file not found: $BackupFile" }

$exists = (docker compose exec -T $DbService psql -U $DbUser -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='$TargetDb'").Trim()
if ($exists -ne "1") {
    docker compose exec -T $DbService psql -U $DbUser -d postgres -c "CREATE DATABASE `"$TargetDb`";"
    if ($LASTEXITCODE -ne 0) { throw "CREATE DATABASE failed" }
}
docker compose exec -T $DbService psql -U $DbUser -d $TargetDb -c "CREATE EXTENSION IF NOT EXISTS btree_gist;"
if ($LASTEXITCODE -ne 0) { throw "CREATE EXTENSION btree_gist failed" }

$ContainerId = (docker compose ps -q $DbService).Trim()
if (-not $ContainerId) { throw "Container for service '$DbService' is not running" }

$ContainerTmp = "/tmp/hms_restore.dump"
docker cp $BackupFile "${ContainerId}:${ContainerTmp}"
if ($LASTEXITCODE -ne 0) { throw "docker cp to container failed" }

Write-Host "Restoring $BackupFile into $TargetDb..."
docker compose exec -T $DbService pg_restore -U $DbUser -d $TargetDb --clean --if-exists --no-owner $ContainerTmp
$restoreExit = $LASTEXITCODE
docker compose exec -T $DbService rm -f $ContainerTmp | Out-Null
if ($restoreExit -ne 0) { throw "pg_restore failed with exit code $restoreExit" }

Write-Host "Restore complete into $TargetDb."
