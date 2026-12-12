# PhaserRadarLabs (fork)

Labs radar d'ADI pour le **Phaser CN0566** et la **PlutoSDR**, adaptés et débogués sur notre banc.

> Origine (upstream [jonkraft/PhaserRadarLabs](https://github.com/jonkraft/PhaserRadarLabs)) : example radar programs for the Phaser (www.analog.com/cn0566).
> Getting started : https://wiki.analog.com/phaser · vidéos : https://www.youtube.com/@jonkraft ·
> données d'exemple pour `Range_Doppler_Processing.py` : https://ez.analog.com/adieducation/university-program/m/file-uploads

## Installation (première fois)

Matériel : un Phaser CN0566 (Raspberry Pi 4 sous Kuiper, joignable en `phaser.local`, utilisateur `analog`) et une PlutoSDR.

```bash
# environnement Python sur le Mac ou le PC (versions testées)
mamba create -n phaser -c conda-forge python=3.11 libiio=0.26 pylibiio=0.26 pyadi-iio=0.0.21 \
      numpy scipy matplotlib "pyqt=5" pyqtgraph
ssh-copy-id analog@phaser.local   # accès ssh par clé au Pi (mot de passe : voir la doc Kuiper d'ADI)
```

Sous Linux, `pixi install` lit `pixi.toml` à la place. Sur le Pi, l'image Kuiper fournit déjà python 3.9, numpy et pyadi-iio : rien à installer pour `web_scan`.

## Démarrage rapide

```bash
mamba activate phaser          # python 3.11, pyadi-iio 0.0.21, pylibiio 0.26, PyQt5, pyqtgraph, scipy
cd PhaserRadarLabs             # toujours lancer depuis ce dossier (les .pkl de calibration y sont lus)
python health_check.py         # ~11 s : tout doit être OK
python FMCW_RADAR_Waterfall.py # puis n'importe quel lab
```

Les adresses sont dans `utils.py` : Pluto en USB sur le Mac pour les labs (`ip:192.168.2.1`), Raspberry Pi du Phaser en `ip:phaser.local`. Pour `web_scan`, la Pluto est branchée sur l'USB du Pi (voir « Réseau »).

## Réseau

Adresses relevées le 2026-12-13 (DHCP : à revérifier).

| Machine | Wi-Fi « OnePlus 13R B200 » (partage de connexion) | Wi-Fi du hackathon (avant) | Câble Ethernet |
|---|---|---|---|
| Raspberry Pi (Phaser) | 10.109.28.80 | 192.168.21.253 | 169.254.15.234 (`eth0`) |
| Mac | 10.109.28.131 | 192.168.21.82 | 169.254.204.218 (`en5`) |
| PC caméra FOND015 (Windows) | 10.109.28.46 | 192.168.21.120 | |
| Caméra ZR30 (SIYI) | | | 192.168.144.25 (fixe) |
| Pluto sur l'USB du Pi | `192.168.2.1` (le Pi est en `192.168.2.10` sur `eth1`) | | |

- `phaser.local` ne marche que si le Mac et le Pi sont sur le **même Wi-Fi**. Le Wi-Fi est irrégulier (ping 40–150 ms) ; le Pi a l'économie d'énergie Wi-Fi activée (à couper : `sudo iw dev wlan0 set power_save off`).
- **Par câble** : le RJ45 du Pi n'a pas de DHCP et prend une adresse automatique `169.254.15.234`. Avec un adaptateur USB-C Ethernet sur le Mac (testé : Belkin 6-en-1, puce ASIX AX88179A), le ping tombe à 0,3 ms :

```bash
ssh analog@169.254.15.234
PI=analog@169.254.15.234 ./web_scan/deploy.sh           # puis http://169.254.15.234:8080
python3 web_scan/zr30_bridge.py --radar http://169.254.15.234:8080
```

- Un hub Dell DA310 branché derrière un hub USB 2.0 n'apparaît pas sur le Mac : le brancher directement en USB-C.
- **Caméra ZR30** : Ethernet, IP fixe `192.168.144.25`. Pour la joindre, le Mac doit avoir une adresse `192.168.144.x` : `sudo ifconfig en5 alias 192.168.144.100 255.255.255.0` (perdue au débranchement) ou IPv4 manuel dans Réglages Système. Ports ouverts : 23, 8554 (RTSP), 37260 (SDK SIYI). Le pont envoie au PC FOND015 (UDP 5005), pas à la caméra.

## En cas de bug : `python health_check.py`

Une seule commande, environ 11 s. Elle affiche OK / WARN / FAIL avec un indice pour chaque test et renvoie le code 1 s'il y a un FAIL. `--no-rf` saute le seul test qui émet.

| Groupe | Ce qui est vérifié |
|---|---|
| Connexions | ports IIO de la Pluto et du Pi (en parallèle) |
| Fichiers | `.pkl` de calibration présents et cohérents ; plage de LO de chaque lab ≤ 12.55 GHz |
| Pluto | firmware et mode 2r2t ; état TDD (remis à zéro si les portes sont fermées) ; DMA RX ; DMA TX (bouclage numérique) |
| Phaser | présence des composants IIO ; tensions 1.8/3.0/3.3/4.5/5 V, courant et température (AD7291) ; verrouillage du PLL (tension Vtune du VCO) ; LO maximal verrouillable |
| Chaîne complète | bruit RX avec gain des éléments à 127 puis à 0 ; équilibre RX1/RX2 ; battement à 100 kHz TX → antenne → RX |

Le script laisse toujours la Pluto en mode normal. Les tests qui touchent le même appareil s'exécutent l'un après l'autre.

## Problèmes connus et solutions

| Symptôme | Cause | Solution |
|---|---|---|
| La fenêtre d'un lab s'ouvre puis tourne indéfiniment, ou `Errno 110` | Après un lab **ChirpSync** ou **Range_Doppler**, le TDD de la Pluto reste armé : le **canal 1** bloque le DMA RX | Automatique : les labs CW, FMCW et CFAR appellent `reset_tdd()` au démarrage. Sinon `python tdd_reset.py`, ou débrancher puis rebrancher la Pluto |
| Le lab tourne mais le spectre est vide (pas de pic à 100 kHz) | Le **canal 2** du TDD bloque le DMA TX : la Pluto émet des zéros. La séquence de sortie d'ADI rouvre le RX mais pas le TX | Comme ci-dessus : `reset_tdd()` ouvre les deux portes |
| Signal bruité ou absent en haut de la rampe | Sur notre carte, le PLL/VCO **décroche au-dessus de ~12.55 GHz** (mesuré avec Vtune). Quatre labs montent jusqu'à 12.6–12.65 GHz | Baisser `output_freq` : 12.0e9 pour FMCW/CFAR Waterfall, 9.9e9 pour les ChirpSync. `health_check.py` signale ces labs en WARN |
| `BrokenPipeError` au lancement | Le Pi n'a pas encore libéré la connexion du script précédent | Relancer |
| Segfault (code 139) à la fermeture | Bug de libiio à la fermeture, sans gravité | Aucune |
| Labs non calibrés | `load_gain_cal()` lit les `.pkl` dans le **dossier courant** | Lancer depuis ce dossier |

## Calibration (HB100)

Les fichiers `gain_cal_val.pkl` et `phase_cal_val.pkl` sont propres à **notre** carte. Ils ont été mesurés le 2026-12-12 avec un HB100 (10.4289 GHz) placé dans l'axe, en champ lointain.

- Outil utilisé : `pyadi-iio/examples/phaser/phaser_examples.py cal`, qui ne fait pas partie de ce dépôt. Pour le faire marcher, il a fallu :
  - `config.py` : `Rx_freq = 2.0e9` au lieu de 2.2e9, sinon le LO vaut 12.63 GHz et le PLL décroche ;
  - `use_tx = False` : le HB100 est la source ; avec TX activé, la fuite du LO de la Pluto passe pour un signal ;
  - `phaser_functions.py` : `signal.windows.kaiser` (SciPy ≥ 1.13), et une recherche du pic limitée à ±10 bins.
- Résultats :
  - gains de 0.80 à 1.00 (environ 2 dB d'écart) ;
  - phases `[0, -14, -65, -73, 104, 98, 73, 121]°` ;
  - le saut d'environ 177° entre les éléments 4 et 5 correspond au passage d'un sous-réseau (ADAR1000) à l'autre, il est normal.
- Pour une autre carte : refaire la calibration puis copier les deux `.pkl` ici.

## Radar à balayage dans le navigateur (`web_scan/`)

Le Pi fait tourner le radar FMCW, balaie le faisceau de −60° à +60° et sert une page web (vue de dessus, B-scan, spectre et seuil CFAR, réglages). Tout le traitement tourne sur le Pi ; le navigateur ne fait qu'afficher.

```bash
# 1. brancher la Pluto sur un port USB du Pi (pas sur le Mac)
# 2. depuis ce dossier, sur le Mac :
./web_scan/deploy.sh            # copie vers ~/aeris_scan sur le Pi, arrête un ancien serveur, lance le nouveau
# 3. ouvrir http://phaser.local:8080 (ou l'adresse du Pi, voir « Réseau »)   — Ctrl-C dans le terminal arrête le serveur proprement
```

Sans matériel, en simulation (trois cibles fixes) : `python web_scan/server.py --sim` puis http://localhost:8080.

- **Configurations nommées** (cadre en haut de la barre latérale) : enregistrer les réglages sous un nom, les recharger, choisir celle chargée au démarrage (★). Fichier `~/aeris_scan/configs.json` sur le Pi, créé au premier lancement à partir de `web_scan/configs.example.json` : configuration « drone » (portée 15 m, CFAR biais 7 dB, lissage 31, 4 lectures moyennées) par défaut, et « extérieur 12-12 » (portée 6 m, réglée sur des personnes).
- **Calibration auto** : règle les gains puis le biais CFAR pour voir 2 à 5 objets.
- **Fond** : « Enregistrer le fond » mémorise la scène vide puis la soustrait (une cible immobile disparaît aussi).
- Outils : `web_scan/bench_steer.py` (vitesse des modes de pointage), `web_scan/capture_scene.py` (capture d'une scène en .npz pour régler hors ligne). Tous deux tournent sur le Pi, serveur arrêté.

Un seul programme à la fois doit parler au matériel : arrêter le serveur avant de lancer un lab ou `health_check.py`.

## Pont vers la caméra ZR30 (`web_scan/zr30_bridge.py`)

Envoie la cible radar à un PC Windows qui pointe une caméra ZR30 (projet séparé, `detection.py` côté PC). Tourne **sur le Mac** (bibliothèque standard seulement), pendant que le serveur `web_scan` tourne sur le Pi :

```bash
python3 web_scan/zr30_bridge.py                             # PC FOND015.local (défaut), nom résolu par Bonjour/mDNS
python3 web_scan/zr30_bridge.py --pc <nom.local ou IP>       # autre PC (ipconfig sur le PC : « Adresse IPv4 » Wi-Fi)
python3 web_scan/zr30_bridge.py --radar http://<IP du Pi>:8080   # serveur web_scan joint par une autre adresse (câble)
python3 web_scan/zr30_bridge.py --dry-run                    # affiche les messages sans rien envoyer
```

- Protocole : UDP port 5005, un JSON par datagramme : `{"r": m, "theta": degrés depuis le zénith, "unite": "deg", "t": horodatage}`. Au plus 5 messages par seconde. Le Mac et le PC doivent être sur le même réseau.
- Au démarrage, il charge la configuration radar « drone » (`--config` pour une autre, `--config ""` pour garder l'actuelle).
- Cible : l'écho le plus fort du dernier balayage, en restant sur la cible suivie sauf si un autre écho est plus fort de 6 dB. L'angle est affiné par moyenne pondérée sur les faisceaux voisins.
- **Le Phaser ne mesure qu'un angle** (trigonométrique vu de dessus : > 0 = gauche). `--axis azimuth` (défaut) : balayage horizontal, φ = angle (φ positif à gauche) et θ = 90° − `--elevation`. `--axis elevation` : le réseau balaie verticalement, θ = 90° − angle, pas de φ. `--sign -1` inverse le sens, `--offset` ajoute l'inclinaison de l'axe du radar.
- Le radar est supposé au même endroit que la caméra. La caméra accepte θ de 0 à 115° ; au-delà rien n'est envoyé.

## Fichiers ajoutés

- `tdd_reset.py` : `reset_tdd(uri)` remet la Pluto en mode normal (TDD coupé, portes RX/TX ouvertes). Peut aussi se lancer seul.
- `health_check.py` : le diagnostic décrit plus haut.
- `fmcw_core.py` : réglages FMCW, `setup_hardware()`, `Radar`, CFAR (`ca_cfar`) et extraction des cibles (`find_targets`). Sans Qt, compatible python 3.9 (tourne aussi sur le Pi). Le traitement s'importe sans matériel.
- `FMCW_Radar_CFAR.py` : lab FMCW propre, sans TDD, avec CFAR et distance des cibles.
- `FMCW_Radar_Scan.py` : « radar lidar » en Qt piloté depuis le Mac (balayage du faisceau, vue de dessus). Abandonné (lent en Wi-Fi) : utiliser `web_scan`.
- `web_scan/` : radar à balayage servi par le Pi, et pont vers la caméra ZR30 (sections ci-dessus).
- `rapports/` : comptes rendus (problèmes de `web_scan` et leurs solutions, essai extérieur et calibration auto, diagnostic) et `00-journal-des-demandes.md` (toutes les demandes faites aux agents). `rapports/figures.py` régénère les figures.
- `goals.md` : objectifs finaux du pipeline radar (fond glissant, suivi Kalman).

## Historique du fork

Du plus ancien au plus récent, depuis `73f318a` (dernier commit upstream) :

1. **IPs dans utils.py** : les adresses de la Pluto et du Pi sont centralisées, et chaque lab les importe.
2. **.gitignore** pour `__pycache__`.
3. **Fins de ligne en LF** pour les deux fichiers qui étaient en CRLF (aucun changement de contenu).
4. **Erreurs pyright corrigées** dans tous les labs : imports explicites, GPIO typés `Any`, imports PyQt5 directs, API matplotlib à jour. Aucun changement de comportement.
5. **`cfar()`** renvoie toujours 3 valeurs `(threshold, targets, noise_variance)`. Les deux labs CFAR sont adaptés.
6. **Range_Doppler_Plot** : `rx_gain` passe de 60 à 20 dB (à 60 dB, environ 70 % des échantillons saturaient l'ADC) et `max_range` vaut 3 m, pour les tests en intérieur.
7. **FMCW_RADAR_Waterfall** : spectre zoomé sur 100–110 kHz, là où tombent les battements des cibles proches.
8. **VS Code** : mots du domaine ajoutés au correcteur orthographique.
9. **Calibration HB100** de notre carte (fichiers `.pkl`).
10. **`tdd_reset.py`**, appelé au démarrage des labs CW, FMCW et CFAR.
11. **`health_check.py`**.
12. Ce README.
13. **fmcw_core + FMCW_Radar_CFAR** : traitement FMCW commun (CFAR, distance des cibles), utilisable sans matériel.
14. **FMCW_Radar_Scan** : balayage du faisceau en Qt depuis le Mac.
15. **web_scan** : serveur sur le Pi, pointage par la RAM des ADAR1000 (0.5 ms par angle), page web, gain auto, calibration auto, configurations nommées.
16. **Pont ZR30** : envoi de la cible à la caméra.
17. Rapports et objectifs.

## Notes pour un agent (Claude)

- **Lire `CLAUDE.md` en premier** : banc, erreurs déjà rencontrées et leurs causes, mesures faites, détails de `web_scan` (RAM des ADAR1000, séquenceur, API HTTP). Puis `goals.md` pour la suite, et `rapports/` pour l'historique des essais.
- Vérifier sans matériel : `python web_scan/server.py --sim --port 8091 --run-for 30` (s'arrête seul), puis `python3 web_scan/zr30_bridge.py --radar http://127.0.0.1:8091 --dry-run --run-for 15`. La cible simulée à 20° doit sortir à `"theta": 90, "phi": 20` (axe azimut par défaut).
- API du serveur : `GET /api/stream` (SSE : événements `config`, `step` par angle avec `detections`, `sweep`, `status`), `GET /api/config`, `POST /api/settings`, `/api/background`, `/api/autocal`, `GET|POST /api/configs`.
- Ne pas laisser tourner de serveur ou de lab après un test : lancer, tester, arrêter. Un serveur oublié sur le Pi bloque la Pluto (`Device or resource busy`) ; `deploy.sh` l'arrête avant de relancer.
- Un seul script à la fois doit parler au matériel : deux processus qui écrivent sur la Pluto ou le PLL faussent leurs mesures.
- Avant tout diagnostic, lancer `python health_check.py`.
- Le LO du Phaser vaut `my_phaser.frequency × 4`. Dans les labs ChirpSync, il vaut `output_freq + signal_freq + center_freq`. Ne jamais dépasser 12.55 GHz sur cette carte.
- Le canal 1 du TDD contrôle le RX, le canal 2 le TX, et les deux doivent être à polarité 1 hors TDD. Ne pas laisser `sdr.loopback = 1` : ça bloque le RX.
- Les tensions de `ad7291` sont lues derrière des ponts diviseurs (facteurs dans `adi/cn0566.py`). `voltage7` × 7.98 donne Vtune.
