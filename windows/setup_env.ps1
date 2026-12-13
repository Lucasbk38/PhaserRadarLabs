# Aeris : installe Miniforge (mamba) et l'env conda "phaser" depuis requirements.txt.
# Usage (PowerShell, pas besoin d'admin) :
#   powershell -ExecutionPolicy Bypass -File windows\setup_env.ps1
# Relancable : met a jour l'env s'il existe deja. Journal : %USERPROFILE%\aeris_setup_env.log
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$repo = Split-Path -Parent $PSScriptRoot
$m = Join-Path $env:USERPROFILE 'miniforge3'
$mamba = Join-Path $m 'condabin\mamba.bat'
$log = Join-Path $env:USERPROFILE 'aeris_setup_env.log'
Start-Transcript -Path $log -Append | Out-Null

if (-not (Test-Path $mamba)) {
  Write-Host '[1/3] Telechargement de Miniforge...'
  $exe = Join-Path $env:TEMP 'Miniforge3-Windows-x86_64.exe'
  Invoke-WebRequest 'https://github.com/conda-forge/miniforge/releases/latest/download/Miniforge3-Windows-x86_64.exe' -OutFile $exe -UseBasicParsing
  Write-Host '      Installation silencieuse dans' $m
  Start-Process $exe -ArgumentList '/InstallationType=JustMe','/RegisterPython=0','/AddToPath=0','/S',"/D=$m" -Wait
} else { Write-Host '[1/3] Miniforge deja installe :' $m }

$req = Join-Path $repo 'requirements.txt'
$py = Join-Path $m 'envs\phaser\python.exe'
# Wi-Fi instable : on reessaie, les paquets deja telecharges restent en cache.
$env:CONDA_REMOTE_MAX_RETRIES = '10'
$env:CONDA_REMOTE_BACKOFF_FACTOR = '2'
for ($try = 1; $try -le 8; $try++) {
  if (Test-Path $py) {
    Write-Host "[2/3] Mise a jour de l env phaser (essai $try)"
    & $mamba install -y -n phaser -c conda-forge --file $req
  } else {
    Write-Host "[2/3] Creation de l env phaser (essai $try)"
    & $mamba create -y -n phaser -c conda-forge --file $req
  }
  if ($LASTEXITCODE -eq 0) { break }
  Write-Host "mamba a echoue (code $LASTEXITCODE), nouvel essai dans 30 s"
  Start-Sleep 30
}
if ($LASTEXITCODE -ne 0) { throw "mamba a echoue apres 8 essais" }

Write-Host '[3/3] Verification des imports'
# Via "mamba run" : libiio.dll est dans envs\phaser\Library\bin, mis dans le PATH seulement par l'activation.
& $mamba run -n phaser python -c "import sys,numpy,scipy,matplotlib,pyqtgraph,PyQt5,adi,iio; print('OK python', sys.version.split()[0], 'numpy', numpy.__version__, 'scipy', scipy.__version__, 'pyadi-iio', adi.__version__, 'libiio', iio.version[2])"
if ($LASTEXITCODE -ne 0) { throw 'imports en echec' }
# "mamba activate" passe par le profil PowerShell, qui ne se charge pas avec la politique Windows par defaut (Restricted).
if ((Get-ExecutionPolicy -Scope CurrentUser) -in 'Undefined','Restricted') { Set-ExecutionPolicy RemoteSigned -Scope CurrentUser -Force -ErrorAction SilentlyContinue }
& $mamba shell init --shell powershell | Out-Null
Write-Host 'Termine. Ouvrir un nouveau PowerShell puis : mamba activate phaser'
Stop-Transcript | Out-Null
