# scripts/Check-Akuiteo.ps1 — sonde métier facultative pour Rundeck : vérifie le jeton Akuiteo
# via /health/akuiteo (authentifié). Le mot de passe Basic est lu depuis Rundeck Key Storage
# (variable d’environnement RD_OPTION_API_PASSWORD), jamais en ligne de commande.
param(
    [Parameter(Mandatory=$true)][ValidateSet('fondasol','enviroc','senegal')][string]$Societe
)
$ErrorActionPreference = 'Stop'
$ports = @{fondasol=8001; enviroc=8002; senegal=8003}
$s = $Societe.ToLowerInvariant()
$uri = "http://127.0.0.1:$($ports[$s])/api/API_Akuiteo_SMI/$s/health/akuiteo"
$pwd = $env:RD_OPTION_API_PASSWORD
if (-not $pwd) { Write-Error 'RD_OPTION_API_PASSWORD manquant' -ErrorAction Continue; exit 1 }
$pair = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes("api_${s}:$pwd"))
try {
    $r = Invoke-RestMethod -Uri $uri -Headers @{Authorization = "Basic $pair"} -TimeoutSec 30
    Write-Output "OK: Akuiteo joignable pour $s (utilisateur $($r.akuiteo_user), sociétés $($r.akuiteo_companies -join ','))"
    exit 0
} catch {
    Write-Error "Akuiteo KO pour ${s}: $($_.Exception.Message)" -ErrorAction Continue
    exit 1
}
