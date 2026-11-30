param(
    [string]$BackupDir = ".\backups",
    [string]$DbService = "db",
    [string]$DbUser = "hms",
    [string]$DbName = "hms"
)

$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null
$Timestamp = (Get-Date).ToUniversalTime().ToString("yyyyMMddTHHmmssZ")
$DumpPath = Join-Path $BackupDir "${DbName}_${Timestamp}.dump"
$ContainerTmp = "/tmp/hms_backup_${Timestamp}.dump"

Write-Host "Creating PostgreSQL custom dump: $DumpPath"
docker compose exec -T $DbService pg_dump -U $DbUser -d $DbName --format=custom --no-owner -f $ContainerTmp
if ($LASTEXITCODE -ne 0) { throw "pg_dump failed" }

$ContainerId = (docker compose ps -q $DbService).Trim()
if (-not $ContainerId) { throw "Container for service '$DbService' is not running" }

docker cp "${ContainerId}:${ContainerTmp}" $DumpPath
$cpExit = $LASTEXITCODE
docker compose exec -T $DbService rm -f $ContainerTmp | Out-Null
if ($cpExit -ne 0) { throw "docker cp failed" }

Write-Host "Backup complete: $DumpPath"
