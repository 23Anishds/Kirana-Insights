# Start Kirana Insight on your local network (phone + PC on the same Wi-Fi).
#
#   powershell -ExecutionPolicy Bypass -File scripts/run_lan.ps1
#       -> http://<pc-ip>:8000  (manual barcode entry works, camera is blocked)
#
#   powershell -ExecutionPolicy Bypass -File scripts/run_lan.ps1 -Https
#       -> https://<pc-ip>:8443 (self-signed; accept the warning once, camera works)
#
# For a warning-free certificate use scripts/make_certs.ps1 (mkcert).
param(
    [int]$Port = 0,
    [switch]$Https
)

$ErrorActionPreference = "Stop"

if ($Port -eq 0) {
    $Port = if ($Https) { 8443 } else { 8000 }
}

$route = Get-NetRoute -DestinationPrefix "0.0.0.0/0" -ErrorAction SilentlyContinue |
    Sort-Object RouteMetric | Select-Object -First 1
$ip = (Get-NetIPAddress -AddressFamily IPv4 -InterfaceIndex $route.InterfaceIndex -ErrorAction SilentlyContinue |
    Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" } |
    Select-Object -First 1).IPAddress
if (-not $ip) {
    $ip = (Get-NetIPAddress -AddressFamily IPv4 |
        Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" } |
        Select-Object -First 1).IPAddress
}

$scheme = if ($Https) { "https" } else { "http" }

Write-Host ""
Write-Host "Kirana Insight" -ForegroundColor Cyan
Write-Host "  Desktop : ${scheme}://localhost:$Port"
Write-Host "  Phone   : ${scheme}://${ip}:$Port" -ForegroundColor Green
Write-Host ""
Write-Host "  Scan page: ${scheme}://${ip}:$Port/scan"

if ($Https) {
    Write-Host ""
    Write-Host "  Using a self-signed certificate." -ForegroundColor Yellow
    Write-Host "  On the phone tap Advanced -> Proceed, then allow the camera." -ForegroundColor Yellow
    Write-Host "  If the PC's IP changes, rerun this command to regenerate the cert." -ForegroundColor Yellow
    python scripts/make_self_signed_cert.py --ip $ip | Out-Null
    Write-Host ""
    python -m uvicorn app:app --host 0.0.0.0 --port $Port `
        --ssl-keyfile certs/key.pem --ssl-certfile certs/cert.pem
} else {
    Write-Host ""
    Write-Host "  Camera on the phone needs HTTPS: rerun with -Https for the scan page." -ForegroundColor Yellow
    Write-Host "  If the phone cannot connect, allow Python through Windows Firewall." -ForegroundColor Yellow
    Write-Host ""
    python -m uvicorn app:app --host 0.0.0.0 --port $Port
}
