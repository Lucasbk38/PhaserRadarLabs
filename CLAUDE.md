# CLAUDE.md : Phaser CN0566 + PlutoSDR (labs radar)

Mémoire des agents Claude qui travaillent sur ce dépôt (le README est la version pour les humains). Lire d'abord les sections 1 et 2.

- Journal de **toutes** les demandes de Lucas : [rapports/00-journal-des-demandes.md](rapports/00-journal-des-demandes.md).
- Autres comptes rendus dans `rapports/` : `01-web-scan-problemes.md` (problèmes de `web_scan` et solutions), `02-essai-exterieur-autocal.md`, `03-verif-angle-centre.md`, `04-diag-page.md`, `05-claude-md.md` (réorganisation de ce fichier). `rapports/figures.py` régénère les figures.
- Objectifs de la suite : `goals.md` (pipeline fond glissant + suivi Kalman, monopulse plus tard).

## 1. Règles de travail

- **Premier réflexe devant un bug : `python health_check.py`** (environ 11 s, OK/WARN/FAIL avec un indice ; `--no-rf` saute le seul test qui émet). Ne pas enchaîner des commandes bash au hasard avant.
- **Un seul processus à la fois sur le matériel.** Deux scripts qui écrivent sur la Pluto ou sur le PLL faussent les mesures l'un de l'autre. Vérifier avec `ps aux | grep -i python` avant de lancer un test. **Ne jamais arrêter un processus lancé par Lucas** (un lab, ou `deploy.sh`).
- **Ne rien laisser tourner** : lancer, tester, arrêter. Un serveur oublié sur le Pi bloque la Pluto (`Device or resource busy`) ; `deploy.sh` l'arrête avant de relancer. Lucas lance `deploy.sh` lui-même.
- Lancer les labs **depuis ce dossier** : `load_gain_cal()` et `load_phase_cal()` lisent les `.pkl` dans le dossier courant. Sans eux, les labs tournent sans calibration, sans afficher d'erreur.
- Environnement : `mamba activate phaser` (python 3.11, pyadi-iio 0.0.21, pylibiio 0.26). Utiliser **mamba**, pas conda. `py` est un alias de `python3`.
- **Avant toute modification matérielle** : diagnostiquer, expliquer, puis corriger seulement si on est sûr. Lucas veut comprendre ce qui se passe.
- Le LO du Phaser vaut `my_phaser.frequency × 4`. Dans les labs ChirpSync, il vaut `output_freq + signal_freq + center_freq`. **Ne jamais dépasser 12.55 GHz** sur cette carte.
- TDD : le canal 1 contrôle le RX, le canal 2 le TX ; les deux doivent être à polarité 1 hors TDD (`reset_tdd()`).
- **RAM des ADAR1000 active = labs en SPI ignorés sans erreur** (voir section 8.3).
- Vérifier sans matériel (seulement si Lucas le demande, voir section 2) : `python web_scan/server.py --sim --port 8091 --run-for 30` (s'arrête seul), puis `python3 web_scan/zr30_bridge.py --radar http://127.0.0.1:8091 --dry-run --run-for 15`. La cible simulée à 20° doit sortir à `"theta": 90, "phi": 20` (axe azimut par défaut).
- Les erreurs pyright `Import "adi" could not be resolved` viennent de l'interpréteur choisi dans l'IDE. Ce ne sont pas des bugs.

## 2. Décisions et préférences de Lucas

| Sujet | Décision |
|---|---|
| Langue | Répondre **en français**. |
| Tests en simulation | **Aucun** (`--sim`, dry-run) sauf demande explicite. Rapide plutôt qu'exhaustif. |
| Appli Qt `FMCW_Radar_Scan.py` | **Abandonnée : ne plus y toucher.** Tout se fait dans `web_scan`. |
| Grille d'angle | Pas de grille en sin θ : **pas constant en degrés**. |
| Convention d'angle | Repère trigonométrique vu de dessus : **angle > 0 = gauche**, 0 = droit devant (`fmcw_core.Radar.phase_diff`, sim, UI web, pont ZR30). |
| Config « drone » | **Ne pas la modifier.** On peut en créer d'autres (ex. « drone rapide »). |
| Monopulse | Plus tard (décidé le 2026-12-12), voir `goals.md`. |
| Matériel | Un seul processus à la fois. Ne jamais arrêter un processus lancé par Lucas. Ne rien laisser tourner : lancer, tester, arrêter. Lucas lance `deploy.sh` lui-même. |
| Corrections matérielles | Expliquer avant de corriger. |
| Environnement | mamba, pas conda. |
| Git | **Toujours** (demande du 2026-12-18) : après chaque modification, commits partiels, par étape, puis push sur `origin/main`. Depuis FOND015 (3.3 bis), le push est **refusé** (403 : le compte de ce PC n'a pas les droits sur le dépôt) : commits locaux seulement, à pousser quand un accès ou un fork existera. Le dépôt est **PUBLIC** : jamais de mot de passe, d'email ni de chemin personnel (le journal des demandes les masque). |
| Économie de tokens | Le modèle principal orchestre ; déléguer à des sous-agents `haiku` (`sonnet` si la tâche demande de la fiabilité), courts, en parallèle, qui écrivent leur rapport dans `rapports/`. |
| VM | **Aucune** (Docker, Lima, UTM, Cowork, etc.) sans demande très explicite. |
| Machine de travail | **FOND015** depuis le 2026-12-18 (3.3 bis) : Lucas n'est plus disponible, tout tourne depuis ce PC. Avant : PC Windows de traitement (3.3), et plus de Mac depuis le 2026-12-13. |

## 3. Banc et réseau

### 3.1 Matériel

| Élément | Adresse / rôle |
|---|---|
| PlutoSDR (Rev C, firmware v0.39, mode 2r2t) | Pour `web_scan` : branchée sur l'**USB du Pi** (interface `eth1` du Pi, CDC-NCM ; Pi `192.168.2.10` ↔ Pluto `192.168.2.1`). Pour les labs : branchée sur le **Mac**, `ip:192.168.2.1`. |
| Raspberry Pi 4 du Phaser (Kuiper) | `ip:phaser.local`, pilote la carte par SPI. Pas de redirection `:50901`. python 3.9, numpy 1.23, pyadi-iio 0.0.21, libiio 0.24. |
| Accès au Pi | `ssh analog@phaser.local` (clé déjà installée). `sudo` demande un mot de passe (pas de `sudo -n`) : les commandes `sudo` sont à faire par Lucas. |
| Réseau du Pi | `dhcpcd` + `wpa_supplicant` (**pas NetworkManager, pas `nmcli`**). |
| Adresses dans le code | Centralisées dans `utils.py` (`rpi_ip`, `sdr_ip`). |
| Caméra ZR30 (SIYI) | Ethernet, IP fixe `192.168.144.25` (voir 3.4). |
| PC caméra | `FOND015` (Windows), reçoit les messages du pont en UDP 5005. |

### 3.2 Réseau au 2026-12-13 (adresses DHCP, à revérifier)

| Machine | Wi-Fi « OnePlus 13R B200 » (partage de connexion, ouvert) | Wi-Fi du hackathon (avant) |
|---|---|---|
| Pi (`wlan0`) | 10.109.28.80 | 192.168.21.253 |
| Mac | 10.109.28.131 | 192.168.21.82 |
| PC caméra FOND015 (Windows) | 10.109.28.46 | 192.168.21.120 |
| PC Windows de traitement DESKTOP-R8JVEBS | 10.109.28.196 | 192.168.21.5 (2026-12-13) |

- `phaser.local` ne marche que si le Mac et le Pi sont sur le **même Wi-Fi**.
- Le Wi-Fi est irrégulier (ping 40–150 ms ; 21 ms mesuré plus tôt, parfois bien pire).
- **Économie d'énergie Wi-Fi du Pi activée** (`iw dev wlan0 get power_save` = on, constaté le 2026-12-12) : à couper avec `sudo iw dev wlan0 set power_save off` (Lucas).
- **Ethernet** : l'`eth0` du Pi (RJ45 intégré) n'a pas de DHCP, donc adresse automatique `169.254.15.234`. Relié au Mac par l'adaptateur Belkin USB-C 6-en-1 (puce ASIX AX88179A, interface `en5`, Mac `169.254.204.218`), **ça marche** : ping 0,3 ms.
  - `ssh analog@169.254.15.234`
  - page http://169.254.15.234:8080
  - `PI=analog@169.254.15.234 ./web_scan/deploy.sh`
  - `python3 web_scan/zr30_bridge.py --radar http://169.254.15.234:8080`
- **Hub Dell DA310** branché derrière un hub USB 2.0 Frescologic : le Mac ne voit pas sa carte réseau (aucune interface) même si la LED verte du port est allumée côté Pi. **Le brancher directement en USB-C sur le Mac.**

### 3.3 PC Windows 11 de traitement

- Petit PC Windows 11 avec deux ports Ethernet, destiné au traitement. Accès SSH préparé par `windows/setup_ssh.ps1` (OpenSSH Server, port 22 et ping ouverts sur tous les profils, shell PowerShell, clé publique du Mac). Voir `windows/README.md`.
- **Accès** : `ssh lrc@DESKTOP-R8JVEBS.local` (raccourci `ssh aeris-pc` dans le `~/.ssh/config` du Mac), administrateur, shell PowerShell. Wi-Fi OnePlus : `10.109.28.196` (DHCP). Pour un script PowerShell long : `powershell -NoProfile -EncodedCommand <base64 UTF-16LE>`, avec `$ProgressPreference='SilentlyContinue'` (sinon la sortie est polluée de CLIXML).
- **Ports Ethernet (2026-12-13)** :

  | Interface Windows | Carte | Relié à | IP du PC | IP en face |
  |---|---|---|---|---|
  | `Ethernet` | Realtek PCIe, 1 Gbit/s | **Pi** (`eth0`) | 169.254.80.169 (auto) | Pi 169.254.15.234 |
  | `Ethernet 3` | ASIX AX88179 USB, 100 Mbit/s | **ZR30** | **192.168.144.100/24** (fixe, ajoutée le 2026-12-13) + 169.254.37.163 | ZR30 192.168.144.25 (ping, TCP 8554 et 37260 OK) |

  Annuler l'IP fixe : `Remove-NetIPAddress -InterfaceAlias 'Ethernet 3' -IPAddress 192.168.144.100` (admin).
- Aussi : ZeroTier One installé (réseau virtuel), Bluetooth PAN. Pas de WSL. Les scripts `.ps1` sont bloqués par défaut (`powershell -ExecutionPolicy Bypass -File ...`) ; `setup_env.ps1` met `RemoteSigned` pour l'utilisateur.
- **Python (2026-12-13)** : Miniforge dans `C:\Users\LRC\miniforge3`, env `phaser` créé depuis `requirements.txt` par `windows/setup_env.ps1` (python 3.11.18, numpy 2.4.6, scipy 1.17.1, pyadi-iio 0.0.21, libiio 0.26, PyQt5, pyqtgraph). Dépôt cloné dans `C:\Users\LRC\aeris\PhaserRadarLabs`. Dans un nouveau PowerShell : `mamba activate phaser` (profil PowerShell initialisé, politique `RemoteSigned` pour l'utilisateur).
  - **Sans activation, `import adi` plante** (`TypeError: argument of type 'NoneType'`) : `libiio.dll` est dans `envs\phaser\Library\bin`, mis dans le PATH seulement par l'activation. Depuis ssh : `powershell -Command "mamba activate phaser; python ..."` ou `mamba run -n phaser python ...`.
  - Vérifié : depuis le PC, `iio.Context("ip:169.254.15.234")` voit le Phaser du Pi par le câble Ethernet (ad7291, adar1000_0/1, adf4159…). Un premier essai a échoué une fois (`OSError(0)` au bout de 5 s) pendant un changement de réseau, puis tout a marché.
- **Wi-Fi instable** : le partage de connexion du téléphone coupe souvent (le PC puis le Pi ont disparu pendant l'installation). Le réseau du hackathon est plus stable. Accès de secours au PC par le câble Ethernet, en rebond sur le Pi : `ssh -J analog@<ip du Pi> lrc@169.254.80.169`. Pour une commande longue, la lancer **détachée** (`Invoke-CimMethod Win32_Process Create`) : une coupure ssh tue les processus de la session.
- **Paquet ZR30** (`zr30_windows.zip`, hors de ce dépôt), installé le 2026-12-13 à côté du dépôt, dans `..\zr30_windows`. Il a son propre `CLAUDE.md` complet et son Python 3.12 autonome (`.venv`). `verifier_windows.bat` : tout OK (YOLO 37 ms par image, caméra jointe, firmware 0.1.8, montage non relu : « None »).
  - Piège : le runtime Visual C++ du PC était en 14.29, onnxruntime 1.32 plantait à l'import (code `-1073741819`). L'installateur ne le met pas à jour s'il en existe un. Réglé par `vendor\vc_redist.x64.exe` (14.44, administrateur).
  - Avec deux cartes filaires branchées, `configurer_reseau_windows.ps1` refuse de choisir : `-Carte "Ethernet 3"`.
- **Tout lancer depuis ce PC : `.\windows\radar.ps1 --serveur --cam`** (voir `windows/README.md`) : copie le code sur le Pi (scp), lance `server.py` par ssh à travers le câble (plus de SIGHUP dû au Wi-Fi), lance `web_scan/zr30_video.py` (Python du paquet ZR30 : `detection.py` + publication MJPEG des images YOLO sur le port 8090 du PC, ouvert à tous (`--hote 0.0.0.0`, pare-feu déjà ouvert pour ce Python), sans modifier le paquet), le pont `zr30_bridge.py --pc 127.0.0.1` (UDP 5005), et ouvre http://phaser.local:8080/. **Pas de paramètre dans l'URL** (demande de Lucas) : `server.py` relaie `/video.mjpg` et `/video/etat` depuis `http://<IP du client>:8090` (`--video auto|URL|off`) et la page montre la caméra à côté de la vue de dessus seulement si elle répond. Ctrl-C arrête tout ce que le script a lancé, plus le serveur du Pi. Drapeaux : `--serveur`, `--cam`, `--pont`, `--page`, `--copie`, `--fenetre`/`--sans-fenetre`, `--pi`, `--serveur-args`, `--cam-args`, `--pont-args` ; les anciens appels `serveur|copie|pont|page` marchent encore. Depuis ce PC, `phaser.local` résout d'abord l'IPv6 lien-local de la carte « Ethernet » puis 169.254.15.234 : on passe par le câble, pas par le Wi-Fi. **Mais** le serveur n'écoute qu'en IPv4 : PowerShell 5.1 attendait 2 s par essai sur l'IPv6 et `radar.ps1` abandonnait au bout de 2 min sans lancer la caméra. Il résout donc `phaser.local` en IPv4 (169.254.x d'abord) pour ses requêtes (2026-12-13).
- **ssh PC → Pi sans mot de passe** (2026-12-13) : clé `~/.ssh/id_ed25519` du PC dans `authorized_keys` du Pi, `~/.ssh/config` du PC : `ssh phaser`, `ssh phaser.local` ou `ssh 169.254.15.234` (utilisateur analog). `radar.ps1` utilise `BatchMode=yes` : il échoue tout de suite si la clé manque.
- Recommandé : Python natif Windows plutôt que WSL2 (WSL2 est derrière un NAT et ne voit pas directement les deux ports Ethernet).

### 3.3 bis PC FOND015 (machine de travail depuis le 2026-12-18)

- PC portable Windows 11, **un seul port Ethernet** (« Ethernet », Intel I219-V) : pour le Pi **et** la ZR30 en même temps, il faut un **switch** (ou un adaptateur USB-Ethernet). Adresses fixes déjà sur « Ethernet » : `169.254.80.10/16` (Pi) et `192.168.144.100/24` (ZR30).
- **`phaser.local` ne se résout pas ici** : `~/.ssh/config` envoie `phaser` / `phaser.local` vers `169.254.15.234` (clé déjà sur le Pi), et `radar.ps1` passe tout seul sur `analog@169.254.15.234` si `phaser.local` ne répond pas.
- Python : Miniforge dans `%USERPROFILE%\miniforge3`, env `phaser` (`mamba activate phaser` dans PowerShell). **Sans activation, `import adi` plante** (`libiio.dll` hors du PATH) : dans Git Bash, ajouter `envs/phaser` et `envs/phaser/Library/bin` au PATH.
- Dépôt : `%USERPROFILE%\Documents\Aeris-10\PhaserRadarLabs`. Paquet ZR30 : `%USERPROFILE%\aeris\zr30_windows` (chemin par défaut de `radar.ps1`), installé et vérifié le 2026-12-18 (`verifier_windows.bat` : YOLO 0,88 en 258 ms ; runtime Visual C++ 14.51, rien à mettre à jour).
- `server.py --sim` tourne sous Windows (SIGHUP absent, corrigé).

### 3.4 Caméra ZR30 (SIYI)

- Ethernet, IP fixe `192.168.144.25` (MAC `7c:85:1e:15:da:e8`). Ping 0,3–0,6 ms.
- Ports TCP ouverts : 23 (telnet), 8554 (RTSP, probablement `rtsp://192.168.144.25:8554/main.264`, non testé), 37260 (SDK SIYI).
- Pour la joindre, le Mac a besoin d'une adresse `192.168.144.x` : `sudo ifconfig en5 alias 192.168.144.100 255.255.255.0` (perdue au débranchement), ou IPv4 manuel dans Réglages Système.
- Le pont `zr30_bridge.py` envoie au PC qui pilote la caméra (UDP 5005), pas à la caméra directement : désormais le PC de traitement lui-même (`127.0.0.1`, 3.3) ; avant, le PC FOND015.

### 3.5 Chaîne du signal

- **8 patchs** espacés de d = 14 mm (≈ 0.49 λ à 10.4 GHz).
- **2 × ADAR1000** appliquent le gain (pas de 0.5 dB) et la phase (7 bits, pas de 2.8°) **en RF, par élément**. Chacun additionne 4 éléments.
- **ADF4159 + VCO** = LO du Phaser (`frequency` = LO/4). Il génère aussi les rampes FMCW.
- Les mixers ramènent le signal en FI (environ 2 GHz).
- La **Pluto** numérise Rx1 et Rx2 (chacune est la somme de 4 éléments).
- En TX, la sortie de la Pluto (environ 2.1 GHz) est remontée vers 10 GHz par le Phaser, puis émise sur TX_OUT_2 (`gpio_tx_sw = 0`).

## 4. Erreurs courantes (toutes rencontrées et résolues)

| Symptôme | Cause | Solution |
|---|---|---|
| La fenêtre d'un lab Qt s'ouvre puis tourne indéfiniment, ou `OSError: [Errno 110]` sur `rx()` | Les labs ChirpSync et Range_Doppler laissent le TDD de la Pluto armé. **Le canal 1 du TDD bloque le DMA RX.** Les labs simples utilisent `set_timeout(0)` (attente infinie) | `reset_tdd()` (déjà appelé par CW, FMCW et CFAR Waterfall), `python tdd_reset.py`, ou débrancher puis rebrancher la Pluto |
| Le lab tourne mais le spectre est vide, pas de pic à 100 kHz | **Le canal 2 du TDD bloque le DMA TX** : la Pluto émet des zéros. Signature : en bouclage numérique (`sdr.loopback = 1`), le signal relu vaut exactement 0 | `reset_tdd()`. La séquence de sortie d'ADI (ch1 = 1, ch2 = 0) **ne suffit pas** : il faut les deux polarités à 1 |
| Signal absent ou bruité, la calibration ne trouve qu'un pic de bruit | **Le LO décroche au-dessus d'environ 12.55 GHz** sur cette carte : Vtune sature vers 13.8 V à partir de 12.65 GHz | LO = signal + FI ≤ 12.55 GHz. FMCW et CFAR Waterfall montent à 12.645 GHz (`output_freq` 12.145e9 + 500 MHz) et les deux ChirpSync à 12.6 GHz : `health_check` les signale en WARN |
| `BrokenPipeError` au démarrage | Le Pi n'a pas encore libéré la connexion du script précédent | Relancer après 2–3 s |
| Segfault (code 139) à la sortie | Bug de libiio à la fermeture, sans gravité | Aucune. `os._exit(code)` l'évite dans nos scripts |
| Plantage `Fatal Python error: PyEval_RestoreThread` (scripts Tk/matplotlib sur Mac) | Mélange de Tk et du backend matplotlib macosx | `MPLBACKEND=TkAgg python ...` |
| `scipy.signal.kaiser` introuvable | Supprimé de SciPy récent | `scipy.signal.windows.kaiser` |
| `rx()` bloque après un test de bouclage | `sdr.loopback = 1` laissé actif | Toujours remettre `loopback = 0` dans un `finally` |
| `Device or resource busy` sur la Pluto | Un serveur `web_scan` oublié tourne sur le Pi | `deploy.sh` l'arrête avant de relancer |
| Le serveur `web_scan` s'arrête quand le ssh de `deploy.sh` est coupé | SIGHUP (le Wi-Fi coupe le ssh) | Voir section 10 (tmux ou câble Ethernet) |

Pièges de diagnostic :
- Un petit pic résiduel au bin DC (512 sur 1024) n'est pas un signal. Pour vérifier, **décaler le LO** : un vrai signal se déplace, le résidu DC reste.
- Un bouclage Pluto TX → Phaser → RX prouve que la chaîne RX fonctionne, **pas que le LO est verrouillé** (le même LO sert dans les deux sens).
- Ne pas accuser trop vite l'HB100 : Lucas l'a vérifié, il marche (pic net vers 10.43 GHz, qui disparaît quand on le coupe).

## 5. Vérifier la carte sans source RF

- Moniteur **AD7291** (côté Pi) : les valeurs brutes sont mesurées derrière des ponts diviseurs (facteurs dans `adi/cn0566.py`). Valeurs nominales de notre carte : 1.8, 3.0, 3.3 et 4.5 V, alimentation des amplis environ 13.8 V, entrée 5.1 V, environ 1.3 A, environ 40 °C.
- **Verrouillage du PLL** : `voltage7 × 7.98` = Vtune. Verrouillé, Vtune suit la fréquence (10 GHz → 1 V, 12 GHz → 9.2 V, 12.5 GHz → 13.2 V). Décroché, il reste collé au rail (13.8 V).
- `gpio_muxout` ne sert à rien (il lit 0 même avec MUXOUT sur DVDD).
- La **chaîne RX est vivante** si le bruit monte de plus de 6 dB quand on passe le gain des éléments de 0 à 127, la Pluto étant à 70 dB (mesuré : +12 dB). Au gain 30 des labs, le bruit est vers −103 dBFS, sous l'axe −60…0 dB des GUI : une courbe invisible est normale tant que rien n'est émis.
- Bout en bout, LO 12 GHz sans rampe, TX2 à 0 dB : battement à 100 kHz vers −10 / −15 dBFS. Avec la rampe FMCW : vers −25 dBFS sur 100–110 kHz.

## 6. Ce que Lucas a compris (à réutiliser pour expliquer)

**L'IQ en TX** ne sert qu'à créer une **raie pure décalée de f0** par rapport au LO de la Pluto, pour éviter la fuite du LO, l'offset DC et le bruit en 1/f.
- s(t) = A·e^{j2πf0t}, donc f = (1/2π)·dφ/dt.
- L'amplitude ne règle que le niveau.
- Il faut I et Q pour obtenir une seule raie.
- Aucune information n'est transmise. Le beamforming se fait dans les ADAR1000, ni dans la Pluto ni dans l'ADF4159.

Cheminement par lequel il l'a compris, à suivre pour réexpliquer :
1. Remettre en cause l'idée qu'on « module » quelque chose.
2. Dériver la phase pour obtenir la fréquence.
3. Distinguer l'IQ en TX (une raie) de l'IQ en RX (des mesures).

**L'IQ en RX** est l'enveloppe complexe de chaque voie de la Pluto. `data[0] + data[1]` donne Σ (la somme), `data[0] − data[1]` donne Δ (la différence).

**De la phase à l'angle** :
- Entre deux éléments voisins, Δφ = 2π·d·sinθ/λ.
- La phase absolue par rapport au LO est arbitraire, et elle tourne avec l'HB100 qui n'est pas synchronisé.
- La calibration enlève les décalages propres à chaque élément. Elle doit se faire **dans l'axe mécanique** : 2° d'erreur de pointage introduisent environ 6° de phase par élément.

**Précision angulaire** :
- Largeur du faisceau θ3dB ≈ 13° dans l'axe (15° à 30°, 26° à 60°). Résolution de Rayleigh ≈ 15°.
- Balayage de faisceau : ±1–2°.
- Monopulse (`arg(x1·x2*)`, base de 56 mm, sans ambiguïté sur ±15°) : ±0.3–1°.
- 1 LSB de phase entre les deux sous-réseaux décale le pointage d'environ 0.23°.
- **Architecture recommandée** : balayage d'acquisition (pas ≈ θ3dB/2), puis suivi en monopulse bien calibré, et nouvelle acquisition si Σ chute.

**Polarisation** : linéaire. En polarisation croisée, on perd 15 à 25 dB : tourner l'HB100 autour de son axe.

**Champ lointain** : 2L²/λ ≈ 0.9 m.

**Axe des bins FFT** dans la calibration : N = 1024 à 30 Msps, soit 29.3 kHz par bin. Le bin 512 correspond au DC, donc à SignalFreq. Le LO haut inverse le spectre.

## 7. Calibration (faite, considérée comme bonne)

- Faite le 2026-12-12 avec un HB100 à 10.4289 GHz, dans l'axe, via `pyadi-iio/examples/phaser/phaser_examples.py cal` (hors de ce dépôt).
- Patchs nécessaires là-bas :
  - `config.py` : `Rx_freq = 2.0e9` (sinon le LO vaut 12.63 GHz et décroche) ;
  - `use_tx = False` ;
  - `signal.windows.kaiser` ;
  - `phase_cal_sweep` cherche le pic sur ±10 bins au lieu de tout le spectre.
- Résultats :
  - gains `[0.84, 0.82, 0.85, 0.92, 0.81, 0.80, 0.80, 1.0]` ;
  - phases `[0, -14, -65, -73, 104, 98, 73, 121]°` ;
  - écart entre les voies 2.56 dB ;
  - le saut d'environ 177° entre les éléments 4 et 5 correspond au passage d'un ADAR1000 et d'une voie Pluto à l'autre : il est normal.
- Une simulation avec ces erreurs prévoyait, **sans calibration**, un faisceau dépointé d'environ 15°, −3.6 dB et des lobes secondaires vers −0.4 dB. **Avec**, le faisceau pointe à 0° et les lobes sont à −12.8 dB.
- Pour la valider :
  - diagramme de faisceau avec et sans les `.pkl` ;
  - angles connus (x = R·tanθ) ;
  - lobes secondaires vers −25 à −30 dB avec une pondération de Hamming ;
  - zéro du monopulse à 0° ;
  - répétabilité sur 3 calibrations (±3°).
- La carte range-Doppler (un seul faisceau, sans axe d'angle) ne montre la calibration qu'indirectement : niveau de la cible dans l'axe et fouillis. Ce n'est pas un bon test de précision.

## 8. Fichiers du dépôt

### 8.1 Labs et outils

| Fichier | Rôle |
|---|---|
| `utils.py` | Adresses. |
| `tdd_reset.py` | `reset_tdd(uri)`. |
| `health_check.py` | Diagnostic complet. |
| `gain_cal_val.pkl`, `phase_cal_val.pkl` | Calibration de **notre** carte. |
| `CW_`, `FMCW_`, `CFAR_RADAR_Waterfall.py` | Labs sans TDD. |
| `*_ChirpSync.py`, `Range_Doppler_Plot.py` | Labs avec TDD. |
| `Range_Doppler_Processing.py` | Hors ligne. |
| `target_detection_dbfs.py` | `cfar()` renvoie toujours `(threshold, targets, noise_variance)`. |
| `FMCW_Radar_CFAR.py` | Version propre du FMCW sans TDD (LO 12.0–12.5 GHz, sous la limite de verrouillage), avec CA/SO-CFAR vectorisé en puissance linéaire et distance des cibles (centroïde du paquet de raies). Les fonctions de traitement (`ca_cfar`, `find_targets`) s'importent sans matériel. |
| `fmcw_core.py` | Réglages, `setup_hardware(sdr_uri, phaser_uri)`, `Radar`, `spectrum_magnitude`, `ca_cfar`, `find_targets`. **Sans Qt, compatible python 3.9** : tourne aussi sur le Pi. Importé par `FMCW_Radar_CFAR.py`, `FMCW_Radar_Scan.py` et `web_scan/server.py`. `setup_hardware` désactive la RAM et le séquenceur des ADAR1000 au démarrage, au cas où un serveur web se serait arrêté sans nettoyer. Contient un alias `numpy._core` : les `.pkl` écrits par numpy 2 (Mac) ne se relisent pas avec numpy 1.23 (Pi) sans lui. |
| `FMCW_Radar_Scan.py` | **Appli Qt abandonnée, ne plus y toucher** (section 2). « Radar lidar » piloté depuis le Mac : balaie le faisceau RX en aller-retour (−60…60°, pas de 2°) et trace la cible la plus proche par angle (vue de dessus et B-scan). Lenteur : le Pi est joint en Wi-Fi et pyadi fait 10 allers-retours par pointage, d'où 0.1 à 0.2 s par angle (`ParallelSteer` écrit les 8 phases en parallèle). Sur le banc, la fuite TX → RX apparaît vers 0.55–0.7 m : « Min range » vaut 0.8 m par défaut. Les arcs de lobes secondaires ne sont pas corrigés, seulement expliqués. |

### 8.2 `web_scan/` : radar en application web servie par le Pi

Fichiers :

| Fichier | Rôle |
|---|---|
| `server.py` | Bibliothèque standard seulement. Le balayage tourne dans un thread, chaque angle part en SSE (`/api/stream`). Réglages par `POST /api/settings` et `/api/background`. Options : `--sim`, `--sim-stale`, `--steer ram-seq\\|ram-static\\|spi`, `--port`, `--sdr`, `--phaser`, `--configs`, `--logs`, `--run-for`. |
| `static/` | HTML, CSS et JS sans dépendance (le Pi n'a pas Internet). |
| `sim.py` | Sert à `--sim`. |
| `deploy.sh` | rsync vers `$PI:~/aeris_scan` (`PI` vaut `analog@phaser.local` par défaut, `DEST` `aeris_scan`), puis `ssh -t` qui lance le serveur ; les options sont transmises à `server.py`. Ctrl-C ou une coupure ssh (SIGHUP) désactive la RAM. `COPY_ONLY=1` copie seulement. |
| `bench_steer.py` | Chronomètre les trois modes de pointage (tourne sur le Pi, serveur arrêté). |
| `capture_scene.py` | Capture une scène en `.npz` pour régler hors ligne (tourne sur le Pi, serveur arrêté). |
| `diag.py` | Journal et chien de garde (voir « Diagnostic »). |
| `configs.example.json` | Configurations de départ (« drone », « drone rapide », « extérieur 12-12 »). |
| `zr30_bridge.py` | Pont vers la caméra (voir « Pont ZR30 »). |

Où tourne le serveur :
- **Pour tourner sur le Pi, la Pluto doit être branchée sur l'USB du Pi.**
- Il tourne aussi sur le Mac (Pluto sur le Mac, Phaser par le réseau) : `python web_scan/server.py`, puis http://localhost:8080.

**Pipeline** :
- Le fil matériel pointe et capture ; un fil de traitement fait FFT/CFAR/publication. Le pointage suivant n'attend pas la FFT.
- `n_samples` (4096/8192/16384) : un tampon long au lieu de plusieurs moyennés ; garde, référence et lissage CFAR restent en cases de 4096.
- `scan_mode` full/adaptive : passe grossière au pas `coarse_step`, puis passe fine autour des détections.
- `POST /api/settle_test` : le premier tampon après pointage est-il frais ? Décide si `settle_reads = 0` est sûr (non mesuré sur le matériel, voir section 10).

**Fenêtre « Spectre · CFAR · gains »** (bouton dans la barre latérale, ou `?spectre=1`) :
- spectre d'un angle avec le seuil CFAR, les pics et la crête ADC (saturation à partir de −1 dBFS) ;
- gains RX/TX de la Pluto et code max des éléments (`rx_gain`, `tx_gain`, `elem_gain`) ;
- faisceau fixe (`stare`, `stare_angle`). En ram-seq, sauter à un angle réarme le séquenceur puis envoie i+1 impulsions ;
- changer un gain RX/TX efface le fond.

**Gain RX automatique** (`auto_gain`, actif par défaut) : une fois par balayage, ramène la crête ADC vers −9 dBFS si elle sort de −18…−3. La crête vient surtout de la fuite TX → RX (forte vers +60°), pas de la scène.

**Bouton « Calibration auto »** (`POST /api/autocal`, optionnel `{min, max}`, défaut 2–5 objets) :
1. Gains matériels : pour chaque code éléments 127/96/64/40, TX remis à 0 dB, RX puis TX baissés jusqu'à une crête ADC vers −9 dBFS, puis contraste des 5 meilleures cases sur le bruit CFAR. Le code le plus haut à 1 dB du meilleur gagne.
2. Trois balayages.
3. Pour chaque lissage (0, 5, 9), nombre d'objets en fonction du biais CFAR (3…40 dB). Les objets sont les groupes connexes de détections sur une grille angle × 0,3 m.
4. Il garde le milieu de la plus longue plage de biais valable sur les 3 balayages.
- Environ 25 s en simulation.

**Calibration sur points connus** (demande de Lucas du 2026-12-13 ; `POST /api/autocal {points: [{r, a}], tol_r, tol_a}`, r en m, a en degrés, > 0 = gauche ; défauts 0,6 m et 20°) :
- Dans la page : champ « Points connus » sous le bouton (`3 0 ; 5 -20`), Maj+clic sur la vue de dessus ajoute un point. Les zones de tolérance sont dessinées, puis, après la calibration, vert/rouge et un losange à la position mesurée.
- Gains : même boucle, mais le contraste est celui du **point le plus faible** (meilleur rapport dans sa zone), pas des 5 meilleures cases.
- Biais/lissage : erreur par balayage = 1000 × points manqués + objets en trop (groupes qui ne touchent aucune zone) ; le pire des 3 balayages compte ; milieu de la plus longue plage minimale (`choose_bias_err`). Les points manqués s'additionnent sur les balayages (vu 2/3 vaut mieux que 0/3), les objets en trop : pire balayage. Si la plage monte jusqu'à 40 dB (scène vide, `points: []` seulement par l'API : champ vide = ancienne calibration), début de plage + 3 dB. Si aucun point n'est vu, gains et CFAR restent inchangés, et le statut donne la détection la plus forte à deux fois la tolérance.
- Piège du blob : à biais très bas tout fusionne en un groupe qui touche toutes les zones. Un groupe ne compte pour un point que si au moins la moitié de ses cases sont dans les zones (`match_points`), et le plancher « pas sous le biais du maximum d'objets » reste.
- Résultat : statut + événement SSE `autocal` `{points: [{r, a, seen, n, r_mes, a_mes}], bias, smooth, false}` ; Δr/Δθ mesurés donnent aussi l'écart angulaire (rapport 02 : −7 à −15°). Tolérance θ large par défaut pour cette raison.
- Testé seulement sur grilles synthétiques (2 cibles + 1 fouillis, blob fusionné, scène vide) ; pas encore sur le matériel.

**Mode de balayage « visée »** (`scan_mode: "aim"`, demande de Lucas du 2026-12-13) : réglages `aim_width` = « Précision » (largeur de la bande, défaut 20°) et `aim_persist` = « Persistance » (défaut 3).
- Recherche globale (tous les angles) ; à la fin de chaque cycle, le fil matériel attend le traitement (`_aim_update`) puis suit la meilleure détection du cycle, au sens niveau + 40·log10(r) (écho le plus fort pour sa distance).
- En suivi, seuls les angles à ±`aim_width`/2 du centre sont balayés (passe `aim`), et le centre devient l'angle de la meilleure détection de la bande. Après `aim_persist` balayages de bande sans aucune détection : retour à la recherche globale.
- Événement `sweep` : `mode: "aim"` et `aim: {state: search|track, center, width, r, miss, persist}` (état après ce balayage). Messages de statut seulement aux changements d'état.
- Pas de suivi en distance : la bande prend la détection la plus forte (corrigée) qu'elle voit. Logique testée sur un objet factice, pas sur le matériel.

**Configurations nommées** (cadre « Configurations » en haut de la barre latérale ; `GET /api/configs`, `POST /api/configs {action: save|load|delete|default, name, default}`) :
- tous les réglages sauf pause, stockés dans `~/aeris_scan/configs.json` sur le Pi (hors de `web_scan/`, donc conservés par `deploy.sh`) ;
- la configuration « par défaut » (★) est chargée au démarrage du serveur ;
- si le fichier n'existe pas, il est créé à partir de `web_scan/configs.example.json` : « drone » par défaut (portée 15 m, CFAR biais 7 dB, lissage 31, 4 lectures moyennées), « drone rapide », « extérieur 12-12 » (portée 6 m, réglée sur des personnes) ;
- `--configs` change le fichier (tests) ;
- défauts du code = réglages de l'essai extérieur du 2026-12-12 (biais 12, garde 26, référence 33, lissage 5, RX 41) ;
- **« drone » ne se modifie pas** (section 2).

**Correction de distance** (`range_corr`, m, champ « Correction distance » sous « Portée min », 2026-12-18) : retirée à toutes les distances en plus du câble de 1,5 m de `fmcw_core.cable_length` (qui ne retire que 1,5 / (2 × 0,69) ≈ 1,09 m). 0 par défaut (ancienne antenne) ; **cornet 10 GHz : 0,7 m** (objet à 3,5 m affiché à 4,2 m, fuite à 0,8 m). Changer la valeur reconstruit la grille et efface le fond. Portée max : glissière jusqu'à 125 m, mais limite d'échantillonnage ≈ 25,5 m à 500 MHz, 136 m à 100 MHz.

**Config « cornet 90 m »** (2026-12-18) : « cornet » + bande 100 MHz (portée max 136 m), portée 3–100 m, 16384 échantillons.

**MTI** (case « MTI » du cadre CFAR, réglages `mti`, `mti_notch` en m/s, 2026-12-18 ; `web_scan/detect/rd.py`) :
- La Pluto n'est pas synchronisée avec les rampes : `sync_offset` retrouve les rampes sur la **fuite** (sa fréquence change de signe à chaque retournement), puis une synchro fine au centième d'échantillon par la phase de la fuite entre montées et descentes.
- Chaque demi-rampe (montées, et descentes **retournées dans le temps**) donne un profil de distance ; FFT d'une rampe à l'autre = Doppler ; la moyenne sur les rampes est retirée (fuite, sol, troncs) et les vitesses sous `mti_notch` (0,5 m/s : feuillage) sont ignorées. Le profil MTI est remis sur les cases du spectre habituel : CFAR, cibles, fin de balayage inchangés, fond ignoré.
- Un drone **parfaitement immobile** disparaît aussi (un drone en stationnaire dérive en général assez).
- Tampons 32768 / 65536 ajoutés : plus d'énergie par faisceau.
- Résultats en simulation (rapport à venir) : sans MTI, la fuite masque tout ; avec, drone de 0,02 m² vu jusqu'à 40–50 m (niveau de référence supposé), plancher = bruit thermique.

**Enregistrement** (`--record DIR`, `--record-max-mb`, `POST /api/mark {text}`, 2026-12-18) : IQ bruts de chaque angle (`.npz` par balayage) + repères horodatés, pour le rejeu et les réglages hors ligne. Protocole terrain : `rapports/protocole-enregistrement-terrain.md`.

**Simulateur réaliste et banc** (2026-12-18) : `web_scan/simu/` (scène JSON : sol, lisière au vent, points fixes, drone / intrus sur trajectoire ; physique FMCW triangulaire non synchronisée, cornet, 8 patchs, 2 voies, fuite, bruit calé sur −103 dBFS, ADC), `web_scan/scenarios/*.json`, `web_scan/banc.py` (le vrai `Scanner` sans page, horloge virtuelle ; Pd par distance, fausses alarmes et leur position, choix de la fin de balayage, confirmation M sur N, grilles en parallèle : `--grid cfar_bias=5,7,9`). Le niveau absolu des échos (`radar.snr_ref_db`) est **supposé** tant que la plaque du protocole n'a pas été mesurée.

**Fond** : « Enregistrer le fond » mémorise la scène vide puis la soustrait (une cible immobile disparaît aussi : un fond enregistré efface une personne immobile).

**Diagnostic** (`diag.py`, 2026-12-12) :
- Tout ce que le serveur affiche va aussi, horodaté, dans `~/aeris_scan/logs/server-<date>.log` sur le Pi (un fichier par lancement, 30 gardés), lisible aussi sur http://phaser.local:8080/api/log.
- Un chien de garde écrit une ligne quand un problème commence et quand il finit :

| Étiquette | Signification |
|---|---|
| [MATERIEL] | fil matériel bloqué (dans `sdr.rx` = Pluto, pointage = Phaser) ou mort |
| [TRAITEMENT] | fil de traitement |
| [PLUTO] | iiod injoignable ou lecture > 1 s |
| [USB] | Pluto disparue |
| [RESEAU] | interface `eth1`/`wlan0` qui change |
| [ALIM] | sous-tension (`vcgencmd`) |
| [WIFI] | signal < −75 dBm, changement d'AP, power save |
| [NOYAU] | lignes `dmesg` utiles |
| [CLIENT] | pages connectées, événements perdus, envoi bloqué > 1 s |
| [PAGE] | ce que le navigateur signale (`POST /api/clientlog` : flux coupé, plus de données > 3 s, page bloquée > 300 ms, onglet caché, mémoire) |
| [ARRET] | signal reçu (SIGHUP = ssh de `deploy.sh` coupé, ce qui arrête le serveur) |
| [ETAT] | résumé toutes les 30 s |

- Le serveur envoie un événement SSE `ping` par seconde.
- Constaté le 2026-12-12 : power save Wi-Fi du Pi activé (voir 3.2).

**Pont ZR30** (`zr30_bridge.py`, tourne **sur le Mac**, bibliothèque standard) :
- Lit `/api/stream` du serveur (`--radar`, défaut `http://phaser.local:8080`), garde une seule cible (la détection la plus forte du dernier balayage, avec une préférence pour la piste suivie et un angle affiné par moyenne pondérée sur les faisceaux voisins) et l'envoie en UDP JSON au PC Windows qui pilote la caméra (`{"r", "theta" depuis le zénith, "unite": "deg", "t"}`, port 5005, 5 msg/s au plus).
- Il charge la config « drone » au démarrage (`--config`).
- `--axis azimuth` (défaut : φ = angle, θ = 90 = horizon) ou `elevation` (θ = 90 − angle, pas de φ) ; `--sign`, `--offset`, `--elevation`, `--dry-run`, `--run-for`.
- Radar supposé au même endroit que la caméra. Plage caméra θ 0…115°, au-delà rien n'est envoyé.
- PC cible par défaut : `FOND015.local` (résolu une fois au démarrage puis toutes les 30 s, car il est en DHCP). `--pc` accepte un nom ou une IP. Adresses actuelles : section 3.2.

**Fin de balayage** (demande de Lucas du 2026-12-13, spec `rapports/fin-balayage-spec.md`, implémentation `rapports/fin-balayage-impl.md`, `rapports/ui-pont-impl.md`) : case « Fin de balayage » (`fin_balayage`, décochée par défaut) et réglages `fb_*` repliés dessous.
- Au marqueur de fin de cycle : regroupement des détections par distance (`fb_rtol`), marquage des fantômes (flanc et lobes `lobeN`, fenêtres ±`fb_win` en sin θ calculées sur le diagramme de la pondération active, borne `fb_bound` + `fb_margin`), angle fin par parabole en sin θ (`fb_method` 1.67 = médiane des lectures + poids, 1.5 forcée si une lecture), garde-fou `fb_guard` pas, choix avec porte de piste (`fb_gate_m`, `fb_gate_deg`, `fb_keep_db`). Événement SSE `cibles` (rejoué), page : fantômes grisés, sources entourées, cible choisie marquée, avertissement si la pondération n'est pas Uniforme. En mode visée, recentrage sur la source choisie.
- Le pont suit `sources[choix]` quand la case est cochée (lue via `/api/config` toutes les 2 s), rien si `choix` est null, renvoi à 5 Hz jusqu'à `--cibles-age` (6 s) ou `--cibles-miss` balayages sans choix ; case décochée : Tracker comme avant.
- Config « drone uniforme » (= « drone » + Uniforme + fin_balayage) dans `configs.example.json` ; absente du `configs.json` du Pi tant qu'elle n'est pas enregistrée depuis la page.
- Simulation (`web_scan/tests/t_fin.py`, 102/104) : garde-fou ±1 pas (spec) → erreur moyenne 1,07°, p95 3,3° ; ±2 pas → 0,32° / 0,61° (les 2 échecs). `fb_win` 0,07 laisse des trous entre lobes (fantômes non marqués à fort SNR), 0,2 les marque tous. Non validé sur le matériel.

**Élévation caméra par YOLO** (demande de Lucas du 2026-12-13, `rapports/camera-elevation-impl.md`) : `web_scan/zr30_elevation.py`, branché par `zr30_video.py` sur `detection.py` du paquet sans le modifier. **YOLO ne règle que le tangage et le zoom ; l'azimut vient toujours du radar.** Modes `radar` (défaut, inchangé), `yolo` (recherche depuis 0° jusqu'à `elev_max` puis aller-retour ; saut d'azimut > `saut_az` 20° → reprise à 0° ; suivi vertical + zoom max avec le drone entier ; perte → zoom de recherche, recherche autour puis toute la plage), `fixe` (élévation imposée). `POST /commande` (port 8090, relais `POST /video/commande` du Pi) et bloc `elevation` de `/etat` ; panneau caméra de la page. Options `--cam-args "--elevation-mode yolo --elev-max 60 --saut-az 20"`. À vérifier d'abord sur un objet fixe : signe de l'écart vertical en montage inversé. Tests : `web_scan/tests/t_elev.py`, `t_video.py`.

**RAM de faisceaux des ADAR1000** (mesuré sur notre carte le 2026-12-12, avec le niveau reçu et non la relecture des registres) :
- `beam_pos_save` = `"k, atten, gain, phase"` : atten vaut 1 quand l'atténuateur est contourné (gain > 0). **La phase doit avoir 6 décimales**, car le driver lit `%d.%d` en micro-degrés. Il y a 121 positions (0…120).
- `beam_mem_enable` = 1 bascule sur la RAM.
- `static_rx_beam_pos_load = k` ne s'applique qu'après `rx_load_spi`.
- Séquenceur : `sequence_start`/`sequence_end` (canal voltage0 en entrée), puis `sequencer_enable = 1`.
  - Chaque **front montant** du GPIO `RX_LOAD` (one-bit-adc-dac `out_voltage1`) doit être **suivi d'un `gen_clk_cycles`** (8 coups d'horloge SPI). Sans eux, l'état n'est pas chargé.
  - Un seul `gen_clk` suffit pour les deux puces.
  - Après l'armement, la première impulsion charge `start`, puis l'index avance de 1 à chaque impulsion et revient de `end` à `start`.
  - Réarmer (enable 0 puis 1) remet l'index à `start`.
- Les profils sont identiques au pointage SPI (corrélation 0.97–0.99, écart de puissance médian 0.1 dB).
- **Si la RAM reste active, les labs qui pointent en SPI sont ignorés sans aucune erreur.**
- API du serveur : `GET /api/stream` (SSE : événements `config`, `step` par angle avec `detections`, `sweep`, `cibles`, `autocal`, `status`, `ping`), `POST /video/commande`, `GET /api/config`, `POST /api/settings`, `/api/background`, `/api/autocal`, `/api/settle_test`, `/api/clientlog`, `GET /api/log`, `GET|POST /api/configs`.

## 9. Mesures de référence

Pointage d'un angle (RAM de 121 positions) :

| Mode | Mac en Wi-Fi | Pi en local |
|---|---|---|
| spi (pyadi) | 184 ms | 3.6 ms |
| ram-static | 41 ms | 0.73 ms |
| ram-seq | 59 ms | 0.53 ms |

- La table de 61 états s'écrit en 0.08 s sur le Pi et en 2.3 s depuis le Mac.

Balayage de la config « drone » (61 angles, `avg_reads` 4, settle 1, ram-seq) :

| Mesure | Valeur |
|---|---|
| Balayage complet | ≈ 5,0 s |
| Pointage, par angle | 1,4 ms |
| Capture, par angle | 73 ms (5 rx ≈ 14,7 ms dont 6,8 ms d'acquisition) |
| Traitement, par angle | 6,8 ms |

Autres mesures :
- Intérieur, 2026-12-12 : personne vers 2,5 m, à gauche : −52° dans l'ancienne convention (angles négatifs = gauche), donc **+52° dans la convention actuelle**, 9 dB au-dessus du fond local.
- Bruit RX, rampe FMCW, tensions : voir section 5.

## 10. À faire / points ouverts

- **`settle_test` jamais lancé sur le matériel** : on ne sait pas si `settle_reads = 0` est sûr.
- **« drone rapide »** pas encore dans `~/aeris_scan/configs.json` du Pi (à enregistrer via la page).
- **Logs diag** (`diag.py`) pas encore vus sur le matériel.
- **SIGHUP** : le ssh de `deploy.sh`, coupé par le Wi-Fi, arrête le serveur. Envisager tmux, ou le câble Ethernet (3.2).
- **Hub Dell DA310** : à brancher directement en USB-C sur le Mac (3.2).
- **Power save Wi-Fi du Pi** : à couper par Lucas (`sudo iw dev wlan0 set power_save off`).
- **Monopulse** : plus tard (`goals.md`).
- Pipeline final (fond glissant, suivi Kalman) : `goals.md`.
- **Enregistrement terrain** (protocole `rapports/protocole-enregistrement-terrain.md`) : caler la simulation (fuite avec et sans mousse, plaque à 10/20/40 m), puis régler le MTI et le CFAR sur données réelles.
- **MTI jamais essayé sur le matériel** : vérifier `mti_q` (qualité de la synchro, dans les événements `step`) et que la fuite disparaît.
