# scripts/Install-Services.ps1 — à exécuter une seule fois en PowerShell administrateur.
# Crée les 3 services Windows (NSSM) sans les démarrer : attribuer d’abord les comptes de service dédiés.
# Le dossier d’installation est déduit de l’emplacement du script (dossier parent de scripts\),
# par ex. E:\API_PUBLIC\0001_API_AKUITEO_to_SMI.
param(
    [string]$Nssm = 'C:\Tools\nssm\nssm.exe'
)
$ErrorActionPreference = 'Stop'
$root  = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$nssm  = $Nssm
if (!(Test-Path $nssm)) { throw "NSSM introuvable : $nssm (préciser -Nssm <chemin>)" }
if (!(Test-Path "$root\main.py")) { throw "main.py introuvable dans $root" }
if (!(Test-Path "$root\.venv\Scripts\python.exe")) { throw "Environnement Python absent : créer $root\.venv" }
Write-Output "Dossier d’installation : $root"
$py    = "$root\.venv\Scripts\python.exe"
$ports = @{fondasol=8001; enviroc=8002; senegal=8003}

function Nssm([string[]]$Arguments) {
    & $nssm @Arguments
    if ($LASTEXITCODE -ne 0) { throw "NSSM command failed: $($Arguments -join ' ')" }
}

foreach ($s in @('fondasol','enviroc','senegal')) {
    $name = "API_Akuiteo_SMI_$s"
    $log  = "$root\logs\$s"
    $cfg  = "$root\config\$s.env"
    if (Get-Service $name -ErrorAction SilentlyContinue) { throw "Service already exists: $name" }
    if (!(Test-Path $cfg)) { throw "Missing config: $cfg" }
    New-Item -ItemType Directory -Force $log | Out-Null

    Nssm @('install', $name, $py)
    Nssm @('set', $name, 'AppDirectory', $root)
    Nssm @('set', $name, 'AppParameters', "-m uvicorn main:app --host 127.0.0.1 --port $($ports[$s]) --proxy-headers --forwarded-allow-ips 127.0.0.1")
    Nssm @('set', $name, 'AppEnvironmentExtra', "API_CONFIG_FILE=$cfg")
    Nssm @('set', $name, 'AppStdout', "$log\stdout.log")
    Nssm @('set', $name, 'AppStderr', "$log\stderr.log")
    Nssm @('set', $name, 'AppRotateFiles', '1')
    Nssm @('set', $name, 'AppRotateOnline', '1')
    Nssm @('set', $name, 'AppRotateBytes', '10485760')
    Nssm @('set', $name, 'AppExit', 'Default', 'Restart')
    Nssm @('set', $name, 'AppRestartDelay', '5000')
    Nssm @('set', $name, 'Start', 'SERVICE_DEMAND_START')
    Write-Output "Créé : $name (port $($ports[$s]))"
}
