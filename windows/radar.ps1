# Aeris : tout lancer depuis le PC Windows de traitement (Pi par le cable Ethernet).
#   .\windows\radar.ps1 [--serveur] [--page] [--copie] [--pi user@hote] [--forward] [--forward-port N]
#                       [--serveur-args "..."]
#   Sans option : --serveur (copie + radar sur le Pi + page web).
#   --local --scene NOM [--port N] : tout sur ce PC, sans radar : simulation radar/scenarios/NOM.json,
#                     meme serveur et meme page, sur http://localhost:8080 (env mamba phaser).
#   --config NOM : configuration nommee chargee au demarrage (terrain et local ; sinon celle marquee par defaut).
#   --local --rejeu DOSSIER [--sequence X] : rejoue un enregistrement (--record) en temps reel, en boucle,
#                     ex. --rejeu terrain-2026-12-18 --sequence g (drone 30 m). Sequences : repères de marks.jsonl.
#   --forward (alias --relais) [--forward-port N, defaut 8080] : relais pour les autres PC du reseau du PC (Wi-Fi) :
#                     http://<IP du PC>:N/ affiche la page du Pi. Tunnel ssh -L 0.0.0.0:N:127.0.0.1:8080, relance s'il
#                     meurt. Avec --serveur, il demarre une fois le serveur pret. --forward seul : tunnel uniquement.
#                     Pare-feu : regle entrante 'Aeris - page radar (forward)' creee si possible, sinon la commande
#                     a lancer dans un PowerShell administrateur est affichee.
#   Alias anglais : --server. Ctrl-C arrete uniquement ce qui a ete lance ici.
#   Anciens appels : serveur | copie | page [options du composant], au premier plan comme avant.
# Variables : $env:PI (defaut analog@phaser.local : depuis ce PC, passe par le cable Ethernet ;
#   secours analog@169.254.15.234, l'eth0 du Pi en adresse automatique).
# SSH sans mot de passe : la cle du PC doit etre dans ~/.ssh/authorized_keys du Pi (BatchMode : echec rapide sinon).
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$a = @($args | ForEach-Object { [string]$_ })

# --- Arguments : anciens appels positionnels ou drapeaux (--x ou -x) ---
$legacy = $null; $rest = @()
if ($a.Count -gt 0 -and $a[0] -in 'serveur', 'copie', 'page') {
  $legacy = $a[0]; $rest = @($a | Select-Object -Skip 1)
}
$alias = @{ server = 'serveur'; 'server-args' = 'serveur-args'; relais = 'forward'; 'relais-port' = 'forward-port' }
$f = @{}; $v = @{}
if (-not $legacy) {
  for ($i = 0; $i -lt $a.Count; $i++) {
    $k = $a[$i].TrimStart('-').ToLower()
    if ($alias.ContainsKey($k)) { $k = $alias[$k] }
    if ($k -in 'serveur', 'page', 'copie', 'forward', 'local') { $f[$k] = $true }
    elseif ($k -in 'pi', 'serveur-args', 'forward-port', 'scene', 'port', 'rejeu', 'replay', 'sequence', 'config') {
      if ($i + 1 -ge $a.Count) { throw "valeur manquante apres $($a[$i])" }
      $i++; $v[$k] = $a[$i]
    }
    elseif ($k -in 'aide', 'help', 'h', '?') { Get-Content $PSCommandPath -TotalCount 18 | Write-Host; return }
    else { throw "option inconnue : $($a[$i])  (voir --aide)" }
  }
  if (-not ($f.serveur -or $f.page -or $f.copie -or $f.forward -or $f.local)) { $f.serveur = $true }
}

# --- Mode local (--local) : le meme radar/server.py sur ce PC, source simulee, page sur localhost ---
if ($f.local) {
  if ($v.replay -and -not $v.rejeu) { $v.rejeu = $v.replay }
  if (-not ($v.scene -or $v.rejeu)) { throw '--local demande une source sans radar : --scene NOM (radar/scenarios/) ou --rejeu DOSSIER (donnees/)' }
  $port = if ($v.port) { [int]$v.port } else { 8080 }
  $envDir = Join-Path $env:USERPROFILE 'miniforge3\envs\phaser'
  $py = Join-Path $envDir 'python.exe'
  if (-not (Test-Path $py)) { throw "python de l'env phaser introuvable : $py (voir windows/setup_env.ps1)" }
  $env:PATH = "$envDir;$envDir\Library\bin;$env:PATH"   # libiio.dll, comme 'mamba activate phaser'
  $env:PYTHONIOENCODING = 'utf-8'
  $srvArgs = @('-u', 'radar/server.py', '--port', "$port")
  $q = { param($s) '"' + $s + '"' }   # Start-Process (PowerShell 5.1) ne met pas de guillemets : noms avec espaces
  if ($v.rejeu) { $srvArgs += @('--rejeu', (& $q $v.rejeu)); if ($v.sequence) { $srvArgs += @('--sequence', $v.sequence) } }
  else { $srvArgs += @('--scene', (& $q $v.scene)) }
  if ($v.config) { $srvArgs += @('--config', (& $q $v.config)) }
  if ($v['serveur-args']) { $srvArgs += @($v['serveur-args'] -split '\s+' | Where-Object { $_ }) }
  $p = Start-Process $py -ArgumentList $srvArgs -NoNewWindow -PassThru
  $null = $p.Handle
  $u = "http://localhost:$port"
  try {
    $ok = $false
    for ($i = 0; $i -lt 30 -and -not $ok; $i++) {
      if ($p.HasExited) { throw "le serveur local s'est arrete au demarrage (code $($p.ExitCode))" }
      try { $null = Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 "http://127.0.0.1:$port/"; $ok = $true } catch { Start-Sleep 1 }   # IPv4 : le serveur n'ecoute pas sur ::1
    }
    if (-not $ok) { throw "le serveur local ne repond pas sur $u apres 30 s" }
    Write-Host "page : $u  (Ctrl-C pour arreter)"
    Start-Process $u
    while (-not $p.HasExited) { Start-Sleep 1 }
    exit $p.ExitCode
  } finally {
    if (-not $p.HasExited) { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue; Write-Host 'arret' }
  }
}
$fwdPort = 8080
if ($v['forward-port']) {
  $fp = [string]$v['forward-port']
  if ($fp -notmatch '^\d{1,5}$' -or [int]$fp -lt 1 -or [int]$fp -gt 65535) { throw "--forward-port : port invalide ($fp)" }
  $fwdPort = [int]$fp
}

$PI = if ($v.pi) { $v.pi } elseif ($env:PI) { $env:PI } else { 'analog@phaser.local' }
if (-not ($v.pi -or $env:PI)) {
  # certains PC ne resolvent pas phaser.local : l'eth0 du Pi garde son adresse automatique 169.254.15.234
  $ok = $false
  try { $ok = @([System.Net.Dns]::GetHostAddresses('phaser.local') | Where-Object { $_.AddressFamily -eq 'InterNetwork' }).Count -gt 0 } catch { }
  if (-not $ok) { $PI = 'analog@169.254.15.234'; Write-Host "phaser.local introuvable : $PI" }
}
$piIp = $PI.Split('@')[-1]
# IPv4 pour le script : phaser.local donne d'abord une IPv6 lien-local ou le serveur
# (0.0.0.0) n'ecoute pas, et Invoke-WebRequest y attend jusqu'au delai a chaque essai. Le navigateur, lui, se rabat seul.
$piHttp = $piIp
try {
  $v4 = @([System.Net.Dns]::GetHostAddresses($piIp) | Where-Object { $_.AddressFamily -eq 'InterNetwork' } |
          Sort-Object { -not $_.IPAddressToString.StartsWith('169.254.') })   # le cable d'abord
  if ($v4.Count -gt 0) { $piHttp = $v4[0].IPAddressToString }
} catch { }
$url = "http://$($piHttp):8080"
$pageBase = "http://$($piIp):8080"   # adresse de la page dans le navigateur (phaser.local)
$sshO = @('-o', 'BatchMode=yes')   # pas de mot de passe : echec immediat si la cle manque

function Copy-ToPi {
  ssh @sshO $PI 'mkdir -p aeris_scan'
  if ($LASTEXITCODE -ne 0) { throw "ssh vers $PI en echec (cle absente ? Pi branche ?)" }
  scp @sshO -q -r radar "$($PI):aeris_scan/"
  if ($LASTEXITCODE -ne 0) { throw "copie vers $PI en echec" }
  Write-Host "copie vers $($PI):~/aeris_scan"
  Push-Configs
}
# --- Configurations nommees : le configs.json du PC est la reference (envoye au lancement, repris a l'arret) ---
$cfgLocal = Join-Path $repo 'configs.json'
$utf8 = New-Object System.Text.UTF8Encoding($false)   # sans BOM : le serveur lit du JSON UTF-8 pur
function Read-Json($p) { [IO.File]::ReadAllText($p, $utf8) | ConvertFrom-Json }
function Push-Configs {
  if (-not (Test-Path $cfgLocal)) { Write-Host 'configs : pas de configs.json sur le PC, celui du Pi est garde'; return }
  $tmp = Join-Path $env:TEMP 'aeris_configs_pi.json'
  Remove-Item $tmp -ErrorAction SilentlyContinue
  scp @sshO -q "$($PI):aeris_scan/configs.json" $tmp 2>$null
  if (Test-Path $tmp) {
    # rien ne se perd : sauvegarde sur le Pi, et les configs qui n'existent que sur le Pi passent sur le PC
    ssh @sshO $PI "cp aeris_scan/configs.json aeris_scan/configs.pi-$(Get-Date -Format yyyyMMdd-HHmmss).json"
    $pc = Read-Json $cfgLocal; $pi = Read-Json $tmp; $ajout = @()
    foreach ($c in $pi.configs.PSObject.Properties) {
      if (-not $pc.configs.PSObject.Properties[$c.Name]) { $pc.configs | Add-Member -NotePropertyName $c.Name -NotePropertyValue $c.Value; $ajout += $c.Name }
    }
    if ($ajout.Count -gt 0) {
      Copy-Item $cfgLocal "$cfgLocal.bak" -Force
      [IO.File]::WriteAllText($cfgLocal, ($pc | ConvertTo-Json -Depth 6), $utf8)
      Write-Host "configs : reprises du Pi (absentes du PC) : $($ajout -join ', ')"
    }
  }
  scp @sshO -q $cfgLocal "$($PI):aeris_scan/configs.json"
  if ($LASTEXITCODE -ne 0) { throw "envoi de configs.json vers $PI en echec" }
  Write-Host 'configs : configs.json du PC envoye au Pi'
}
function Pull-Configs {
  $tmp = Join-Path $env:TEMP 'aeris_configs_pi.json'
  Remove-Item $tmp -ErrorAction SilentlyContinue
  scp @sshO -q "$($PI):aeris_scan/configs.json" $tmp 2>$null
  if (-not (Test-Path $tmp)) { Write-Host 'configs : configs.json du Pi non recupere (Pi injoignable ?)'; return }
  try { $null = Read-Json $tmp } catch { Write-Host 'configs : configs.json du Pi illisible, PC inchange'; return }
  if ((Test-Path $cfgLocal) -and ([IO.File]::ReadAllText($cfgLocal, $utf8) -eq [IO.File]::ReadAllText($tmp, $utf8))) { return }
  if (Test-Path $cfgLocal) { Copy-Item $cfgLocal "$cfgLocal.bak" -Force }
  Copy-Item $tmp $cfgLocal -Force
  Write-Host 'configs : configs.json du Pi repris sur le PC (configs enregistrees sur le terrain ; ancien : configs.json.bak)'
}
# Un serveur oublie garde la Pluto ("Device or resource busy") : on l'arrete (INT puis KILL).
function Stop-PiServer {
  ssh @sshO $PI "pkill -INT -f '([r]adar|[w]eb_scan)/server.py' && sleep 3; pkill -KILL -f '([r]adar|[w]eb_scan)/server.py'; true"
}
# --- Relais (--forward) : tunnel ssh + pare-feu + adresses ---
$fwName = 'Aeris - page radar (forward)'
function Start-Tunnel {
  $p = Start-Process ssh -ArgumentList "-N -o BatchMode=yes -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -L 0.0.0.0:$($fwdPort):127.0.0.1:8080 $PI" -WindowStyle Hidden -PassThru
  $null = $p.Handle
  $p
}
function Test-ForwardFirewall {
  try {
    foreach ($r in @(Get-NetFirewallRule -DisplayName $fwName -ErrorAction SilentlyContinue)) {
      if ($r.Enabled -ne 'True' -or $r.Direction -ne 'Inbound' -or $r.Action -ne 'Allow') { continue }
      foreach ($pf in @($r | Get-NetFirewallPortFilter)) {
        if ($pf.Protocol -eq 'TCP' -and ($pf.LocalPort -contains "$fwdPort" -or $pf.LocalPort -contains 'Any')) { return $true }
      }
    }
  } catch { }
  return $false
}
function Initialize-ForwardFirewall {
  if (Test-ForwardFirewall) { Write-Host "pare-feu : regle '$fwName' deja presente (TCP $fwdPort)"; return }
  try {
    $null = New-NetFirewallRule -DisplayName $fwName -Direction Inbound -Protocol TCP -LocalPort $fwdPort -Action Allow -Profile Any -ErrorAction Stop
    Write-Host "pare-feu : regle '$fwName' creee (TCP $fwdPort)"
  } catch {
    Write-Host "pare-feu : pas de regle entrante pour TCP $fwdPort (droits administrateur manquants ?). A lancer dans un PowerShell administrateur :"
    Write-Host "  New-NetFirewallRule -DisplayName '$fwName' -Direction Inbound -Protocol TCP -LocalPort $fwdPort -Action Allow -Profile Any"
  }
}
function Show-ForwardUrls {
  Write-Host 'relais : les autres PC du meme reseau ouvrent'
  try {
    foreach ($ad in @(Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' })) {
      Write-Host "  http://$($ad.IPAddress):$($fwdPort)/"
    }
  } catch { }
  Write-Host "  http://$($env:COMPUTERNAME.ToLower()).local:$($fwdPort)/"
}
# --- Ancien mode : un seul composant, au premier plan ---
if ($legacy) {
  switch ($legacy) {
    'copie'   { Copy-ToPi }
    'serveur' {
      Copy-ToPi
      Stop-PiServer
      Write-Host "page : $pageBase  (Ctrl-C ici arrete le radar)"
      ssh -t @sshO $PI "cd aeris_scan && python3 -u radar/server.py $($rest -join ' ')"
      Pull-Configs
    }
    'page'    { Start-Process $pageBase }
  }
  return
}

# --- Mode drapeaux ---
if ($f.serveur) { $f.page = $true }
$pageUrl = $pageBase

$liste = @(); if ($f.serveur) { $liste += "serveur (Pi $PI)" }; if ($f.page) { $liste += "page $pageUrl" }
if ($f.copie -and -not $f.serveur) { $liste += 'copie' }
if ($f.forward) { $liste += "relais (port $fwdPort -> Pi)" }
Write-Host ("lance : " + ($liste -join ', '))
if ($f.serveur -or $f.forward) { Write-Host 'Ctrl-C pour tout arreter' }

$procs = @(); $code = 0
try {
  if ($f.copie -or $f.serveur) { Copy-ToPi }
  if ($f.serveur) {
    Stop-PiServer
    $srv = "$($v['serveur-args'])"
    if ($v.config) { $srv = "--config '$($v.config)' $srv" }   # configuration nommee, comme en local
    $cmd = "cd aeris_scan && python3 -u radar/server.py $srv"
    $p = Start-Process ssh -ArgumentList "-n -o BatchMode=yes $PI ""$cmd""" -NoNewWindow -PassThru
    $null = $p.Handle; $procs += @{ nom = 'serveur'; p = $p }
    Write-Host "attente de $url ..."
    $ok = $false
    for ($i = 0; $i -lt 40 -and -not $ok; $i++) {
      if ($p.HasExited) { throw 'le serveur du Pi s''est arrete au demarrage' }
      try { $null = Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 "$url/"; $ok = $true } catch { Start-Sleep 1 }
    }
    if (-not $ok) { throw "le serveur ne repond pas sur $url apres 40 s" }
  }
  if ($f.forward) {
    Initialize-ForwardFirewall
    $p = Start-Tunnel
    $procs += @{ nom = 'tunnel'; p = $p; essai = (Get-Date) }
    Show-ForwardUrls
  }
  if ($f.page) { Start-Process $pageUrl }
  $fini = $false
  while ($procs.Count -gt 0 -and -not $fini) {
    foreach ($x in $procs) {
      if ($x.nom -eq 'tunnel') {   # le tunnel est relance (au plus toutes les 5 s) au lieu de tout arreter
        if ($x.p.HasExited -and ((Get-Date) - $x.essai).TotalSeconds -ge 5) {
          Write-Host "le tunnel s'est arrete (code $($x.p.ExitCode)) : relance"
          $x.essai = Get-Date
          try { $x.p = Start-Tunnel } catch { Write-Host "relance du tunnel en echec : $($_.Exception.Message)" }
        }
        continue
      }
      if ($x.p.HasExited) { Write-Host "$($x.nom) s'est arrete (code $($x.p.ExitCode)) : tout est arrete"; $code = 1; $fini = $true; break }
    }
    if (-not $fini) { Start-Sleep 1 }
  }
} catch {
  Write-Host "erreur : $($_.Exception.Message)"; $code = 1
} finally {
  if ($f.serveur) { Stop-PiServer; try { Pull-Configs } catch { Write-Host "configs : $($_.Exception.Message)" } }   # le ssh -n local ne transmet pas Ctrl-C : on tue le serveur cote Pi
  foreach ($x in $procs) { Stop-Process -Id $x.p.Id -Force -ErrorAction SilentlyContinue }
  if ($f.serveur -or $f.forward) { Write-Host 'arret' }
}
exit $code
