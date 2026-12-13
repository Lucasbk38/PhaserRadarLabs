# PC Windows 11 de traitement

`setup_ssh.ps1` prépare le PC pour que Claude Code (sur le Mac) puisse s'y connecter en SSH :
- installe et démarre le serveur OpenSSH de Windows (démarrage automatique) ;
- ouvre le port 22 et le ping sur tous les profils réseau (les liens Ethernet directs sont classés « Public ») ;
- met PowerShell comme shell SSH ;
- ajoute la clé **publique** du Mac (fichier administrateurs + fichier de l'utilisateur) ;
- affiche et enregistre sur le Bureau (`aeris_ssh_info.txt`) l'utilisateur, le nom du PC, les IP et les cartes réseau.

Lancement (le script demande lui-même les droits administrateur) :

```powershell
irm https://raw.githubusercontent.com/Lucasbk38/PhaserRadarLabs/main/windows/setup_ssh.ps1 -OutFile setup_ssh.ps1
powershell -ExecutionPolicy Bypass -File .\setup_ssh.ps1
```

Il faut Internet une fois (OpenSSH Server vient de Windows Update). On peut le relancer sans risque.
Ensuite, depuis le Mac, sur le même réseau : `ssh <utilisateur>@<nom-du-pc>.local`.

## Environnement Python : `setup_env.ps1`

Installe Miniforge (mamba, dans `%USERPROFILE%\miniforge3`, sans admin) puis crée l'env conda `phaser` depuis `requirements.txt` (format conda, conda-forge : python 3.11, numpy, scipy, matplotlib, pyqtgraph, PyQt5, libiio/pylibiio 0.26, pyadi-iio 0.0.21, mêmes versions que le Mac). Relançable : met l'env à jour s'il existe. Journal : `%USERPROFILE%\aeris_setup_env.log`. Environ 455 Mo à télécharger.

```powershell
cd <dossier du dépôt>
git pull
powershell -ExecutionPolicy Bypass -File windows\setup_env.ps1
```

Ensuite, dans un nouveau PowerShell : `mamba activate phaser`.

Accès de secours depuis le Mac si le PC perd le Wi-Fi : par le câble Ethernet Pi ↔ PC, en rebond sur le Pi : `ssh -J analog@phaser.local lrc@169.254.80.169`.

## Radar + pont ZR30 depuis ce PC : `radar.ps1`

Câblage : port `Ethernet` du PC ↔ `eth0` du Pi (`phaser.local`, sinon `169.254.15.234` avec `$env:PI="analog@169.254.15.234"`), port `Ethernet 3` ↔ ZR30 (`192.168.144.25`, PC en `192.168.144.100`). La Pluto reste sur l'USB du Pi.

```powershell
cd C:\Users\LRC\aeris\PhaserRadarLabs ; git pull
.\windows\radar.ps1 serveur        # fenêtre 1 : copie le code sur le Pi et lance le radar (Ctrl-C l'arrête)
.\windows\radar.ps1 page           # ouvre http://phaser.local:8080
.\windows\radar.ps1 pont           # fenêtre 2 : pont radar -> caméra, UDP vers 127.0.0.1:5005
..\zr30_windows\lancer_detection.bat --degres   # fenêtre 3 : pilotage caméra (paquet ZR30, écoute UDP 5005)
.\windows\radar.ps1 pont --pc FOND015.local   # si la caméra est pilotée par un autre PC
```

Les options après l'action passent à `server.py` ou `zr30_bridge.py` (ex. `serveur --steer spi`, `pont --dry-run`). Le serveur tourne par le câble : une coupure Wi-Fi ne l'arrête plus.
Depuis le Mac, voir la page à travers le PC : `ssh -N -L 8080:169.254.15.234:8080 aeris-pc` puis http://localhost:8080.
