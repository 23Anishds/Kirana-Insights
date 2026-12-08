# Create a locally-trusted HTTPS certificate for phone camera access.
# Requires mkcert: https://github.com/FiloSottile/mkcert
#   winget install FiloSottile.mkcert
#
# After running this, trust the generated root CA on your phone:
#   mkcert -CAROOT   -> copy rootCA.pem to the phone and install it as a CA certificate.
param(
    [int]$Port = 8443
)

$ErrorActionPreference = "Stop"

if (-not (Get-Command mkcert -ErrorAction SilentlyContinue)) {
    Write-Host "mkcert is not installed." -ForegroundColor Red
    Write-Host "Install it with:  winget install FiloSottile.mkcert"
    exit 1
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

New-Item -ItemType Directory -Force -Path "certs" | Out-Null

Write-Host "Installing local CA (Windows)..." -ForegroundColor Cyan
mkcert -install

Write-Host "Creating certificate for $ip, localhost, 127.0.0.1..." -ForegroundColor Cyan
mkcert -key-file "certs/key.pem" -cert-file "certs/cert.pem" $ip localhost 127.0.0.1

Write-Host ""
Write-Host "Certificate written to certs/." -ForegroundColor Green
Write-Host "Start the HTTPS server with:" -ForegroundColor Cyan
Write-Host "  python -m uvicorn app:app --host 0.0.0.0 --port $Port --ssl-keyfile certs/key.pem --ssl-certfile certs/cert.pem"
Write-Host ""
Write-Host "Phone URL: https://${ip}:$Port/scan"
Write-Host "Trust mkcert's root CA on the phone: run 'mkcert -CAROOT' and install rootCA.pem." -ForegroundColor Yellow
