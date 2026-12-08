param(
    [string]$DeviceIp = "192.168.1.100",
    [string]$Username = "system",
    [string]$Password = "n3tm0n1t0r",
    [string]$KeyPath = ""
)

Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host "  NetMonitor One-Click Deployer -> $Username@$DeviceIp" -ForegroundColor Cyan
Write-Host "==========================================================" -ForegroundColor Cyan

# 1. Check if device is reachable
Write-Host "[1/4] Testing network connectivity to $DeviceIp..." -ForegroundColor Yellow
$ping = Test-NetConnection -ComputerName $DeviceIp -Port 22 -WarningAction SilentlyContinue
if (-not $ping.TcpTestSucceeded) {
    Write-Host "[-] Error: Unable to reach port 22 on $DeviceIp. Please check network and power." -ForegroundColor Red
    exit 1
}
Write-Host "[+] Port 22 (SSH) is open and reachable." -ForegroundColor Green

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path

# Configure password provider if password provided
$askpassScript = Join-Path $ScriptDir "askpass.bat"
if ($Password -ne "") {
    Set-Content -Path $askpassScript -Value "@echo off`necho $Password" -Force
    $env:SSH_ASKPASS = $askpassScript
    $env:SSH_ASKPASS_REQUIRE = "force"
}

# Build SSH arguments
$sshArgs = @("-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null")
$scpArgs = @("-r", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null")
if ($KeyPath -ne "") {
    $sshArgs += @("-i", $KeyPath)
    $scpArgs += @("-i", $KeyPath)
}

# 2. Copy files to /tmp/monitor_io_setup
Write-Host "[2/4] Uploading files to ${DeviceIp}:/tmp/monitor_io_setup..." -ForegroundColor Yellow
& scp @scpArgs "$ScriptDir" "${Username}@${DeviceIp}:/tmp/monitor_io_setup"
if ($LASTEXITCODE -ne 0) {
    Write-Host "[-] SCP file transfer failed." -ForegroundColor Red
    exit 1
}
Write-Host "[+] Files successfully uploaded." -ForegroundColor Green

# 3. Execute installation on remote device
Write-Host "[3/4] Running remote installation script with sudo..." -ForegroundColor Yellow
$remoteCmd = "if [ -d /tmp/monitor_io_setup/monitor_io_device ]; then cd /tmp/monitor_io_setup/monitor_io_device; else cd /tmp/monitor_io_setup; fi; chmod +x install.sh; echo '$Password' | sudo -S ./install.sh"
& ssh @sshArgs "${Username}@${DeviceIp}" $remoteCmd

if ($LASTEXITCODE -ne 0) {
    Write-Host "[-] Remote installation encountered an error." -ForegroundColor Red
    exit 1
}

# 4. Success verification
Write-Host "[4/4] Verifying web dashboard availability..." -ForegroundColor Yellow
if (Test-Path $askpassScript) {
    Remove-Item $askpassScript -Force -ErrorAction SilentlyContinue
}
Start-Sleep -Seconds 3
Write-Host "==========================================================" -ForegroundColor Green
Write-Host " [SUCCESS] NetMonitor Custom Controller is deployed!" -ForegroundColor Green
Write-Host " Open your browser at:" -ForegroundColor White
Write-Host "   👉 http://${DeviceIp}:5000" -ForegroundColor Cyan
Write-Host "==========================================================" -ForegroundColor Green
