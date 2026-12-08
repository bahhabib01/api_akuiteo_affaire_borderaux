# scripts/Restart-Api.ps1 — appelé par les jobs Rundeck SMI/Akuiteo/Restart-<Societe>.
# Succès (code 0) : service Running ET /healthz répond pour la bonne société. Échec : code 1.
param(
    [Parameter(Mandatory=$true)]
    [ValidateSet('fondasol','enviroc','senegal')]
    [string]$Societe
)
$ErrorActionPreference = 'Stop'
$s     = $Societe.ToLowerInvariant()
$ports = @{fondasol=8001; enviroc=8002; senegal=8003}
$name  = "API_Akuiteo_SMI_$s"
$uri   = "http://127.0.0.1:$($ports[$s])/healthz"

try {
    $svc = Get-Service -Name $name
    Write-Output "Restart $name"
    if ($svc.Status -ne 'Stopped') {
        if ($svc.Status -ne 'StopPending') { Stop-Service -Name $name -ErrorAction Stop }
        $svc.WaitForStatus('Stopped', [TimeSpan]::FromSeconds(45))
    }
    Start-Service -Name $name -ErrorAction Stop
    $svc.WaitForStatus('Running', [TimeSpan]::FromSeconds(45))

    $deadline = (Get-Date).AddSeconds(60)
    do {
        try {
            $health = Invoke-RestMethod -Uri $uri -TimeoutSec 5
            if ($health.status -eq 'OK' -and $health.societe -eq $s) {
                Write-Output "OK: $name - health check passed"
                exit 0
            }
        } catch { Write-Output 'Waiting for API readiness' }
        Start-Sleep -Seconds 3
    } while ((Get-Date) -lt $deadline)
    throw "Health check failed: $name"
} catch {
    Write-Error $_.Exception.Message -ErrorAction Continue
    exit 1
}
