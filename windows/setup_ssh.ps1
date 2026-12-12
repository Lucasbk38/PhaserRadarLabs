# setup_ssh.ps1 - Windows 11 processing PC: OpenSSH server + key login from the Mac (Claude Code).
# Run as administrator (the script asks for elevation by itself if needed):
#   powershell -ExecutionPolicy Bypass -File setup_ssh.ps1
# Safe to run several times. Needs Internet once (OpenSSH Server comes from Windows Update).
# The key below is the Mac's PUBLIC key: not a secret.

$ErrorActionPreference = 'Stop'
$MacKey = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIJtpcdmDntDNPN9K3sLS2f1WUVdImG1R0RNqYGyzubbl mac-lucas'

# --- relaunch as administrator if needed
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) {
    Write-Host 'Not administrator: relaunching elevated...'
    Start-Process powershell -Verb RunAs -ArgumentList "-NoExit -ExecutionPolicy Bypass -File `"$PSCommandPath`""
    exit
}
# the user who launched the script (for the per-user authorized_keys)
$UserProfile = $env:USERPROFILE

function Step($msg) { Write-Host ''; Write-Host "== $msg" -ForegroundColor Cyan }

# --- 1. OpenSSH Server
Step 'OpenSSH Server'
$cap = Get-WindowsCapability -Online -Name 'OpenSSH.Server*' | Select-Object -First 1
if ($cap.State -ne 'Installed') {
    Write-Host "installing $($cap.Name) (1-2 min)..."
    Add-WindowsCapability -Online -Name $cap.Name | Out-Null
} else { Write-Host 'already installed' }
Set-Service sshd -StartupType Automatic
Start-Service sshd
Write-Host "sshd: $((Get-Service sshd).Status)"

# --- 2. Firewall: port 22 on every profile (direct Ethernet links are 'Public' networks)
Step 'Firewall'
if (Get-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -ErrorAction SilentlyContinue) {
    Set-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -Enabled True -Profile Any
} else {
    New-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -DisplayName 'OpenSSH Server (sshd)' -Enabled True -Direction Inbound -Protocol TCP -Action Allow -LocalPort 22 -Profile Any | Out-Null
}
# ping (ICMPv4) allowed too: handy to test the links
if (-not (Get-NetFirewallRule -Name 'Aeris-ICMPv4-In' -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -Name 'Aeris-ICMPv4-In' -DisplayName 'Aeris: ping (ICMPv4)' -Enabled True -Direction Inbound -Protocol ICMPv4 -IcmpType 8 -Action Allow -Profile Any | Out-Null
}
Write-Host 'port 22 and ping open on all profiles'

# --- 3. Default shell: PowerShell
Step 'Default ssh shell'
New-Item -Path 'HKLM:\SOFTWARE\OpenSSH' -Force | Out-Null
New-ItemProperty -Path 'HKLM:\SOFTWARE\OpenSSH' -Name DefaultShell -Value "$env:WINDIR\System32\WindowsPowerShell\v1.0\powershell.exe" -PropertyType String -Force | Out-Null
Write-Host 'PowerShell'

# --- 4. Mac key: administrators file (used for admin accounts) AND per-user file
Step 'Mac public key'
function Add-Key($path) {
    $dir = Split-Path $path
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Force $dir | Out-Null }
    if (-not (Test-Path $path) -or -not (Select-String -Path $path -SimpleMatch $MacKey.Split(' ')[1] -Quiet)) {
        Add-Content -Path $path -Value $MacKey -Encoding ascii
        Write-Host "added to $path"
    } else { Write-Host "already in $path" }
}
$adminKeys = "$env:ProgramData\ssh\administrators_authorized_keys"
Add-Key $adminKeys
# sshd refuses this file unless only Administrators and SYSTEM can access it (SIDs: language independent)
icacls $adminKeys /inheritance:r /grant '*S-1-5-32-544:F' /grant '*S-1-5-18:F' | Out-Null
Add-Key "$UserProfile\.ssh\authorized_keys"
Restart-Service sshd

# --- 5. What Claude needs
Step 'Send this to Claude'
$info = @()
$info += "user     : $(whoami)"
$info += "hostname : $(hostname)  (ssh <user>@$(hostname).local)"
$info += 'IPv4     :'
$info += (Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -ne '127.0.0.1' } |
          ForEach-Object { "  {0,-30} {1}/{2}" -f $_.InterfaceAlias, $_.IPAddress, $_.PrefixLength })
$info += 'adapters :'
$info += (Get-NetAdapter | ForEach-Object { "  {0,-30} {1,-12} {2} {3}" -f $_.Name, $_.Status, $_.LinkSpeed, $_.InterfaceDescription })
$info | ForEach-Object { Write-Host $_ }
$out = Join-Path ([Environment]::GetFolderPath('Desktop')) 'aeris_ssh_info.txt'
$info | Set-Content -Path $out -Encoding utf8
Write-Host ''
Write-Host "Also saved to $out" -ForegroundColor Green
