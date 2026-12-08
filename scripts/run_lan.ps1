# Start Kirana Insight on your local network (phone + PC on the same Wi-Fi).
# Usage:  powershell -ExecutionPolicy Bypass -File scripts/run_lan.ps1 [port]
param(
    [int]$Port = 8000
)

$ErrorActionPreference = "Stop"
$ip = (Get-NetIPAddress -AddressFamily IPv4 |
    Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" } |
    Select-Object -First 1).IPAddress

Write-Host ""
Write-Host "Kirana Insight" -ForegroundColor Cyan
Write-Host "  Desktop : http://localhost:$Port"
Write-Host "  Phone   : http://${ip}:$Port" -ForegroundColor Green
Write-Host ""
Write-Host "  Scan page: http://${ip}:$Port/scan"
Write-Host "  Camera on the phone needs HTTPS - see README 'Phone access & camera'." -ForegroundColor Yellow
Write-Host "  If the phone cannot connect, allow Python through Windows Firewall." -ForegroundColor Yellow
Write-Host ""

python -m uvicorn app:app --host 0.0.0.0 --port $Port
