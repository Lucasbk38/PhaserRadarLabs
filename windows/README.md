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

## Tout lancer depuis ce PC : `radar.ps1`

Câblage : port `Ethernet` du PC ↔ `eth0` du Pi (`phaser.local`, sinon `169.254.15.234` avec `$env:PI="analog@169.254.15.234"`), port `Ethernet 3` ↔ ZR30 (`192.168.144.25`, PC en `192.168.144.100`). La Pluto reste sur l'USB du Pi. La clé SSH du PC doit être dans `~/.ssh/authorized_keys` du Pi (aucun mot de passe : la commande échoue vite sinon).

Une seule commande, selon les drapeaux (`--x` ou `-x`) :

```powershell
cd C:\Users\LRC\aeris\PhaserRadarLabs ; git pull
.\windows\radar.ps1                       # = --serveur : copie le code, lance le radar sur le Pi, ouvre la page
.\windows\radar.ps1 --serveur --cam       # + détection YOLO, pont radar -> caméra, flux vidéo dans la page web
.\windows\radar.ps1 --cam                 # détection seule, ouvre http://127.0.0.1:8090/
.\windows\radar.ps1 --serveur --cam --sans-fenetre --serveur-args "--steer spi"
.\windows\radar.ps1 --pont --pont-args "--dry-run"
```

Drapeaux : `--serveur`, `--cam`, `--pont`, `--page`, `--copie`, `--sans-fenetre` (pas de fenêtre OpenCV), `--forward` (alias `--relais`), `--forward-port N`, `--pi user@hote`, `--serveur-args`, `--cam-args`, `--pont-args` (options passées au composant). Alias : `--server`, `--camera`, `--bridge`. Avec `--serveur --cam`, le pont et la page sont ajoutés : la page normale du Pi (http://phaser.local:8080/) montre la caméra à côté du radar dès que la caméra tourne (le serveur relaie `/video.mjpg` depuis le port 8090 du PC qui affiche la page). La caméra utilise le paquet ZR30 (`$env:ZR30`, défaut `%USERPROFILE%\aeris\zr30_windows`) et `web_scan\zr30_video.py`.

Le script reste au premier plan ; **Ctrl-C arrête tout** (uniquement ce qu'il a lancé, y compris le serveur sur le Pi). Si un composant s'arrête, le script le dit et arrête le reste. Le serveur tourne par le câble : une coupure Wi-Fi ne l'arrête plus.

### Relais pour les autres PC : `--forward`

```powershell
.\windows\radar.ps1 --serveur --cam --forward                 # + relais sur le port 8080 du PC
.\windows\radar.ps1 --serveur --cam --forward --forward-port 9000
.\windows\radar.ps1 --forward                                 # tunnel seul (le serveur du Pi tourne déjà)
```

But : les autres PC du même réseau que ce PC (Wi-Fi) ouvrent `http://<IP du PC>:8080/` (ou `http://<nom du PC>.local:8080/`) et obtiennent l'interface du Pi. Le script affiche les adresses utilisables (IPv4 du PC, sauf 127.* et 169.254.*).
- **Tunnel** : `ssh -N -L 0.0.0.0:<port>:127.0.0.1:8080 <PI>` (même `$PI` que le reste, fenêtre cachée, `ExitOnForwardFailure`, `ServerAliveInterval=15`). Avec `--serveur`, il démarre une fois le serveur du Pi prêt ; sinon tout de suite. Il est arrêté avec le reste (Ctrl-C) ; s'il meurt, le script le relance (au plus toutes les 5 s) en le signalant, au lieu de tout arrêter.
- **Pare-feu** : le script cherche une règle entrante TCP « Aeris - page radar (forward) » pour le port ; sinon il essaie de la créer. Sans droits administrateur, il affiche la commande à lancer dans un PowerShell administrateur et continue :
  `New-NetFirewallRule -DisplayName 'Aeris - page radar (forward)' -Direction Inbound -Protocol TCP -LocalPort 8080 -Action Allow -Profile Any`
- **Vidéo** : le serveur du Pi relaie `/video.mjpg` depuis `http://<IP du client>:8090` (`server.py --video auto|URL|off`). À travers le tunnel, le Pi voit le client en `127.0.0.1`, donc `auto` ne trouve plus la caméra. Avec `--cam` et `--serveur`, le script ajoute donc `--video http://<IP du PC côté câble>:8090` aux arguments de `server.py` (IP trouvée par `Find-NetRoute` vers le Pi), sauf si `--serveur-args` contient déjà `--video`. Si l'IP est introuvable, il garde `auto` et le dit. Avec `--forward` seul (serveur lancé ailleurs), à toi de lancer `server.py --video http://<IP du PC côté câble>:8090`.

### Caméra : élévation par YOLO (option, `zr30_elevation.py`)

Par défaut (**mode radar**) la caméra suit le radar en azimut, en hauteur et en zoom, YOLO ne recentre jamais : rien n'a changé. Option **mode yolo** : l'azimut reste celui du radar, mais la hauteur (tangage) et le zoom viennent de YOLO (contraire à la règle du CLAUDE.md du paquet « YOLO ne recentre jamais », d'où l'option explicite, désactivée par défaut).
- **yolo** : départ à 0° au zoom de recherche `max(1, zoom_recherche_pour(r))` ; si rien, montée par paliers (0,6 x champ vertical) jusqu'à `elev_max` (60°, bornée par le montage : **+25° en montage normal**, +90° inversé), puis aller-retour 0 <-> max en continu. Drone vu sur 2 images : centré en hauteur, zoom par pas tant que la boîte garde 5 % de marge à chaque bord (azimut radar imprécis) et <= 70 % de la hauteur ; dézoom si une marge passe sous 5 %. Perdu (1,5 s) : zoom de recherche, recherche haut/bas autour (±12°), puis sur toute la plage. Saut d'azimut radar > `saut_az` (20°) : reprise à 0° ; petit changement : on continue.
- **fixe** : élévation imposée, zoom = comportement radar sur r.
- Au lancement (`--cam-args`) : `--elevation-mode radar|yolo|fixe`, `--elevation-fixe DEG` (seul, implique fixe), `--elev-max 60`, `--saut-az 20`, `--elev-palier`, `--elev-marge`, `--elev-hauteur`, `--elev-pas-zoom`, `--elev-perdu`, `--elev-autour`. Exemple : `.\windows\radar.ps1 --serveur --cam --cam-args "--elevation-mode yolo --elev-max 45"`.
- À chaud (port 8090 du PC) : `POST /commande` avec un JSON `{"mode": "yolo"}`, `{"mode": "fixe", "elevation": 20}`, `{"saut_az": 30, "elev_max": 45}`... répond l'état. `GET /etat` contient `"elevation": {"mode", "etat" (radar|recherche|suivi|perdu|fixe), "tangage", "zoom", "azimut", "reglages"}`.
- Vérifier sur la caméra (montage inversé : le sens de l'image est à confirmer) : voir `rapports/camera-elevation-impl.md`.

Anciens appels toujours acceptés, au premier plan : `serveur | copie | pont | page [options]` (ex. `serveur --steer spi`, `pont --dry-run`).
Depuis le Mac, voir la page à travers le PC : `ssh -N -L 8080:169.254.15.234:8080 aeris-pc` puis http://localhost:8080.