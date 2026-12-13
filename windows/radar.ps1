# Aeris : tout lancer depuis le PC Windows de traitement (Pi par le cable Ethernet, ZR30 sur l'autre port).
#   .\windows\radar.ps1 serveur [options server.py]   copie le code sur le Pi puis lance le radar (Ctrl-C l'arrete)
#   .\windows\radar.ps1 copie                          copie seulement
#   .\windows\radar.ps1 pont [options zr30_bridge.py]  pont radar -> camera (autre fenetre PowerShell)
#   .\windows\radar.ps1 page                           ouvre la page du radar
# Variables : $env:PI (defaut analog@phaser.local : depuis ce PC, passe par le cable Ethernet ;
#   secours analog@169.254.15.234, l'eth0 du Pi en adresse automatique).
param([ValidateSet('serveur','copie','pont','page')][string]$action = 'serveur',
      [Parameter(ValueFromRemainingArguments = $true)][string[]]$rest = @())
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$PI = if ($env:PI) { $env:PI } else { 'analog@phaser.local' }
$piIp = $PI.Split('@')[-1]
$url = "http://$($piIp):8080"
Set-Location $repo

function Copy-ToPi {
  ssh $PI 'mkdir -p aeris_scan'
  scp -q -r fmcw_core.py tdd_reset.py utils.py gain_cal_val.pkl phase_cal_val.pkl web_scan "$($PI):aeris_scan/"
  if ($LASTEXITCODE -ne 0) { throw "copie vers $PI en echec" }
  Write-Host "copie vers $($PI):~/aeris_scan"
}

switch ($action) {
  'copie'   { Copy-ToPi }
  'serveur' {
    Copy-ToPi
    # Un serveur oublie garde la Pluto ("Device or resource busy") : on l'arrete d'abord.
    ssh $PI "pkill -INT -f '[w]eb_scan/server.py' && sleep 3; pkill -KILL -f '[w]eb_scan/server.py'; true"
    Write-Host "page : $url  (Ctrl-C ici arrete le radar)"
    ssh -t $PI "cd aeris_scan && python3 -u web_scan/server.py $($rest -join ' ')"
  }
  'pont'    {
    # Bibliotheque standard seulement : le python de l'env suffit, sans activation.
    $py = Join-Path $env:USERPROFILE 'miniforge3\envs\phaser\python.exe'
    $args2 = @('web_scan\zr30_bridge.py', '--radar', $url)
    if (-not ($rest -contains '--pc')) { $args2 += @('--pc', '127.0.0.1') }  # camera pilotee depuis ce PC
    & $py @args2 @rest
  }
  'page'    { Start-Process $url }
}
