# Aeris : tout lancer depuis le PC Windows de traitement (Pi par le cable Ethernet, ZR30 sur l'autre port).
#   .\windows\radar.ps1 [--serveur] [--cam] [--pont] [--page] [--copie] [--sans-fenetre] [--pi user@hote]
#                       [--forward] [--forward-port N]
#                       [--serveur-args "..."] [--cam-args "..."] [--pont-args "..."]
#   Sans option : --serveur (copie + radar sur le Pi + page web).
#   --serveur --cam : en plus detection YOLO, pont radar -> camera ; la page du Pi montre la camera a cote du radar
#                     (pas de fenetre OpenCV locale, sauf avec --fenetre).
#   --cam seul : detection + ouvre http://127.0.0.1:8090/ (flux annote).
#   --forward (alias --relais) [--forward-port N, defaut 8080] : relais pour les autres PC du reseau du PC (Wi-Fi) :
#                     http://<IP du PC>:N/ affiche la page du Pi. Tunnel ssh -L 0.0.0.0:N:127.0.0.1:8080, relance s'il
#                     meurt. Avec --serveur, il demarre une fois le serveur pret. --forward seul : tunnel uniquement.
#                     Pare-feu : regle entrante 'Aeris - page radar (forward)' creee si possible, sinon la commande
#                     a lancer dans un PowerShell administrateur est affichee. Avec --serveur --cam, server.py recoit
#                     --video http://<IP du PC cote cable>:8090 (a travers le tunnel, le Pi voit le client en 127.0.0.1).
#   Alias anglais : --server, --camera, --bridge. Ctrl-C arrete uniquement ce qui a ete lance ici.
#   Anciens appels : serveur | copie | pont | page [options du composant], au premier plan comme avant.
# Variables : $env:PI (defaut analog@phaser.local : depuis ce PC, passe par le cable Ethernet ;
#   secours analog@169.254.15.234, l'eth0 du Pi en adresse automatique), $env:ZR30 (paquet ZR30).
# SSH sans mot de passe : la cle du PC doit etre dans ~/.ssh/authorized_keys du Pi (BatchMode : echec rapide sinon).
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$a = @($args | ForEach-Object { [string]$_ })

# --- Arguments : anciens appels positionnels ou drapeaux (--x ou -x) ---
$legacy = $null; $rest = @()
if ($a.Count -gt 0 -and $a[0] -in 'serveur', 'copie', 'pont', 'page') {
  $legacy = $a[0]; $rest = @($a | Select-Object -Skip 1)
}
$alias = @{ server = 'serveur'; camera = 'cam'; bridge = 'pont'; 'no-window' = 'sans-fenetre'; window = 'fenetre'
            'server-args' = 'serveur-args'; 'camera-args' = 'cam-args'; 'bridge-args' = 'pont-args'
            relais = 'forward'; 'relais-port' = 'forward-port' }
$f = @{}; $v = @{}
if (-not $legacy) {
  for ($i = 0; $i -lt $a.Count; $i++) {
    $k = $a[$i].TrimStart('-').ToLower()
    if ($alias.ContainsKey($k)) { $k = $alias[$k] }
    if ($k -in 'serveur', 'cam', 'pont', 'page', 'copie', 'sans-fenetre', 'fenetre', 'forward') { $f[$k] = $true }
    elseif ($k -in 'pi', 'serveur-args', 'cam-args', 'pont-args', 'forward-port') {
      if ($i + 1 -ge $a.Count) { throw "valeur manquante apres $($a[$i])" }
      $i++; $v[$k] = $a[$i]
    }
    elseif ($k -in 'aide', 'help', 'h', '?') { Get-Content $PSCommandPath -TotalCount 16 | Write-Host; return }
    else { throw "option inconnue : $($a[$i])  (voir --aide)" }
  }
  if (-not ($f.serveur -or $f.cam -or $f.pont -or $f.page -or $f.copie -or $f.forward)) { $f.serveur = $true }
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
# IPv4 pour le script et le pont : phaser.local donne d'abord une IPv6 lien-local ou le serveur
# (0.0.0.0) n'ecoute pas, et Invoke-WebRequest y attend jusqu'au delai a chaque essai. Le navigateur, lui, se rabat seul.
$piHttp = $piIp
try {
  $v4 = @([System.Net.Dns]::GetHostAddresses($piIp) | Where-Object { $_.AddressFamily -eq 'InterNetwork' } |
          Sort-Object { -not $_.IPAddressToString.StartsWith('169.254.') })   # le cable d'abord
  if ($v4.Count -gt 0) { $piHttp = $v4[0].IPAddressToString }
} catch { }
$url = "http://$($piHttp):8080"
$pageBase = "http://$($piIp):8080"   # adresse de la page dans le navigateur (phaser.local)
$camUrl = 'http://127.0.0.1:8090'
$sshO = @('-o', 'BatchMode=yes')   # pas de mot de passe : echec immediat si la cle manque

function Copy-ToPi {
  ssh @sshO $PI 'mkdir -p aeris_scan'
  if ($LASTEXITCODE -ne 0) { throw "ssh vers $PI en echec (cle absente ? Pi branche ?)" }
  scp @sshO -q -r fmcw_core.py tdd_reset.py utils.py gain_cal_val.pkl phase_cal_val.pkl web_scan "$($PI):aeris_scan/"
  if ($LASTEXITCODE -ne 0) { throw "copie vers $PI en echec" }
  Write-Host "copie vers $($PI):~/aeris_scan"
}
# Un serveur oublie garde la Pluto ("Device or resource busy") : on l'arrete (INT puis KILL).
function Stop-PiServer {
  ssh @sshO $PI "pkill -INT -f '[w]eb_scan/server.py' && sleep 3; pkill -KILL -f '[w]eb_scan/server.py'; true"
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
    $null = New-NetFirewallRule -DisplayName $fwName -Direction Inbound -Protocol TCP -LocalPort $fwdPort -Action Allow -Profile Any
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
function Get-Python($chemin, $quoi) {
  if (-not (Test-Path $chemin)) { throw "python introuvable ($quoi) : $chemin" }
  $chemin
}
$bridgePy = Join-Path $env:USERPROFILE 'miniforge3\envs\phaser\python.exe'   # bibliotheque standard seulement

# --- Ancien mode : un seul composant, au premier plan ---
if ($legacy) {
  switch ($legacy) {
    'copie'   { Copy-ToPi }
    'serveur' {
      Copy-ToPi
      Stop-PiServer
      Write-Host "page : $pageBase  (Ctrl-C ici arrete le radar)"
      ssh -t @sshO $PI "cd aeris_scan && python3 -u web_scan/server.py $($rest -join ' ')"
    }
    'pont'    {
      $args2 = @('web_scan\zr30_bridge.py', '--radar', $url)
      if (-not ($rest -contains '--pc')) { $args2 += @('--pc', '127.0.0.1') }  # camera pilotee depuis ce PC
      & (Get-Python $bridgePy 'env mamba phaser') @args2 @rest
    }
    'page'    { Start-Process $pageBase }
  }
  return
}

# --- Mode drapeaux ---
if ($f.serveur -and $f.cam) { $f.pont = $true; $f.page = $true; if (-not $f.fenetre) { $f['sans-fenetre'] = $true } }
if ($f.serveur -or $f.cam) { $f.page = $true }
$pageUrl = if ($f.cam -and -not ($f.serveur -or $f.pont)) { "$camUrl/" } else { $pageBase }   # la page du Pi affiche la camera toute seule
if ($f.cam) {
  $zr = if ($env:ZR30) { $env:ZR30 } else { Join-Path $env:USERPROFILE 'aeris\zr30_windows' }
  $camPy = Get-Python (Join-Path $zr '.venv\Scripts\python.exe') 'venv du paquet ZR30'
}
if ($f.pont) { $bridgePy = Get-Python $bridgePy 'env mamba phaser' }

$liste = @(); if ($f.serveur) { $liste += "serveur (Pi $PI)" }; if ($f.cam) { $liste += 'camera + YOLO' }
if ($f.pont) { $liste += 'pont radar->camera' }; if ($f.page) { $liste += "page $pageUrl" }
if ($f.copie -and -not $f.serveur) { $liste += 'copie' }
if ($f.forward) { $liste += "relais (port $fwdPort -> Pi)" }
Write-Host ("lance : " + ($liste -join ', '))
if ($f.serveur -or $f.cam -or $f.pont -or $f.forward) { Write-Host 'Ctrl-C pour tout arreter' }

$procs = @(); $code = 0
try {
  if ($f.copie -or $f.serveur) { Copy-ToPi }
  if ($f.serveur) {
    Stop-PiServer
    $srv = "$($v['serveur-args'])"
    if ($f.cam -and $srv -notmatch '--video') {
      # a travers le tunnel le Pi voit le client en 127.0.0.1 : on lui donne l'adresse du PC cote cable
      $pcIp = ''
      try {
        $rt = Find-NetRoute -RemoteIPAddress $piHttp | Where-Object { $_.IPAddress } | Select-Object -First 1
        if ($rt) { $pcIp = [string]$rt.IPAddress }
      } catch { $pcIp = '' }
      if ($pcIp) { $srv = "$srv --video http://$($pcIp):8090".Trim(); Write-Host "video : le Pi ira chercher la camera sur http://$($pcIp):8090" }
      else { Write-Host 'attention : IP du PC cote cable introuvable, --video reste en auto (la camera ne passera pas par le relais)' }
    }
    $cmd = "cd aeris_scan && python3 -u web_scan/server.py $srv"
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
  if ($f.cam) {
    $env:PYTHONIOENCODING = 'utf-8'
    $sf = if ($f['sans-fenetre']) { ' --sans-fenetre' } else { '' }
    $al = """$repo\web_scan\zr30_video.py"" --zr30 ""$zr"" --port-video 8090 --hote 0.0.0.0$sf --degres $($v['cam-args'])"
    $p = Start-Process $camPy -ArgumentList $al -WorkingDirectory "$zr\app" -NoNewWindow -PassThru
    $null = $p.Handle; $procs += @{ nom = 'camera'; p = $p }
  }
  if ($f.pont) {
    $al = "web_scan\zr30_bridge.py --radar $url"
    if ($v['pont-args'] -notmatch '--pc') { $al += ' --pc 127.0.0.1' }
    $p = Start-Process $bridgePy -ArgumentList "$al $($v['pont-args'])" -WorkingDirectory $repo -NoNewWindow -PassThru
    $null = $p.Handle; $procs += @{ nom = 'pont'; p = $p }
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
  if ($f.serveur) { Stop-PiServer }   # le ssh -n local ne transmet pas Ctrl-C : on tue le serveur cote Pi
  foreach ($x in $procs) { Stop-Process -Id $x.p.Id -Force -ErrorAction SilentlyContinue }
  if ($f.cam -or $f.pont -or $f.serveur -or $f.forward) { Write-Host 'arret' }
}
exit $code
