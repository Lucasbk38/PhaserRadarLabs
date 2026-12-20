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

Sous Linux, `pixi install` lit `pixi.toml` à la place. Sur le Pi, l'image Kuiper fournit déjà python 3.9, numpy et pyadi-iio : rien à installer pour `radar/`.

## Démarrage rapide

Depuis le PC Windows, à la racine du dépôt (PowerShell) :

```powershell
.\windows\radar.ps1                                        # terrain : copie vers le Pi, radar, page http://<pi>:8080
.\windows\radar.ps1 --local --scene clairiere_stationnaire # sans radar : simulation sur http://localhost:8080
```

La même page et le même serveur (`radar/server.py`) servent dans les deux cas ; la configuration (« cornet 90 m »,
etc.) se choisit dans la page. Scénarios de simulation : `radar/scenarios/`.

Labs de Jon Kraft (Pluto en USB sur le PC) : voir `kraft/CLAUDE.md`. Les `.pkl` de calibration sont dans
`radar/calibration/` : lancer les labs depuis ce dossier.

```bash
mamba activate phaser
python radar/outils/health_check.py   # ~11 s : tout doit être OK
```

Les adresses sont dans `radar/utils.py` (copie pour les labs : `kraft/equipe/utils.py`).

## Organisation du dépôt

| Dossier | Contenu |
|---|---|
| `radar/` | **Le radar** : un serveur (`server.py`), une page (`page/`), les sources (`sources/` : vrai Phaser, simulateurs), les traitements (`traitements/`), la calibration, les scénarios, les outils et les tests. Seul dossier copié sur le Pi. |
| `kraft/` | Code de Jon Kraft : `origine/` (copie exacte de son GitHub, ne jamais modifier), `equipe/` (versions modifiées par l'équipe), `bis/` (adaptations), `videos/` (transcriptions et synthèse de sa série). |
| `windows/` | `radar.ps1` (point d'entrée unique), installation du PC. |
| `donnees/` | Enregistrements (`terrain-2026-12-18/` ; `kraft-partie7/` en local seulement, trop gros pour GitHub). |
| `rapports/` | Comptes rendus d'essais ; `rapports/dev/` : notes de développement. |

## Réseau

Adresses relevées le 2026-12-13 (DHCP : à revérifier).

| Machine | Wi-Fi « OnePlus 13R B200 » (partage de connexion) | Wi-Fi du hackathon (avant) | Câble Ethernet |
|---|---|---|---|
| Raspberry Pi (Phaser) | 10.109.28.80 | 192.168.21.253 | 169.254.15.234 (`eth0`) |
| Mac | 10.109.28.131 | 192.168.21.82 | 169.254.204.218 (`en5`) |
| PC FOND015 (Windows) | 10.109.28.46 | 192.168.21.120 | |
| Pluto sur l'USB du Pi | `192.168.2.1` (le Pi est en `192.168.2.10` sur `eth1`) | | |

- `phaser.local` ne marche que si le Mac et le Pi sont sur le **même Wi-Fi**. Le Wi-Fi est irrégulier (ping 40–150 ms) ; le Pi a l'économie d'énergie Wi-Fi activée (à couper : `sudo iw dev wlan0 set power_save off`).
- **Par câble** : le RJ45 du Pi n'a pas de DHCP et prend une adresse automatique `169.254.15.234`. Avec un adaptateur USB-C Ethernet sur le Mac (testé : Belkin 6-en-1, puce ASIX AX88179A), le ping tombe à 0,3 ms :

```bash
ssh analog@169.254.15.234
PI=analog@169.254.15.234 ./radar/outils/deploy.sh      # puis http://169.254.15.234:8080
```

- Un hub Dell DA310 branché derrière un hub USB 2.0 n'apparaît pas sur le Mac : le brancher directement en USB-C.

## En cas de bug : `python radar/outils/health_check.py`

Une seule commande, environ 11 s. Elle affiche OK / WARN / FAIL avec un indice pour chaque test et renvoie le code 1 s'il y a un FAIL. `--no-rf` saute le seul test qui émet.

| Groupe | Ce qui est vérifié |
|---|---|
| Connexions | ports IIO de la Pluto et du Pi (en parallèle) |
| Fichiers | `.pkl` de calibration présents et cohérents ; plage de LO de chaque lab de `kraft/` ≤ 12.55 GHz |
| Pluto | firmware et mode 2r2t ; état TDD (remis à zéro si les portes sont fermées) ; DMA RX ; DMA TX (bouclage numérique) |
| Phaser | présence des composants IIO ; tensions 1.8/3.0/3.3/4.5/5 V, courant et température (AD7291) ; verrouillage du PLL (tension Vtune du VCO) ; LO maximal verrouillable |
| Chaîne complète | bruit RX avec gain des éléments à 127 puis à 0 ; équilibre RX1/RX2 ; battement à 100 kHz TX → antenne → RX |

Le script laisse toujours la Pluto en mode normal. Les tests qui touchent le même appareil s'exécutent l'un après l'autre.

## Problèmes connus et solutions

| Symptôme | Cause | Solution |
|---|---|---|
| La fenêtre d'un lab s'ouvre puis tourne indéfiniment, ou `Errno 110` | Après un lab **ChirpSync** ou **Range_Doppler**, le TDD de la Pluto reste armé : le **canal 1** bloque le DMA RX | Automatique : les labs CW, FMCW et CFAR appellent `reset_tdd()` au démarrage. Sinon `python radar/sources/tdd_reset.py`, ou débrancher puis rebrancher la Pluto |
| Le lab tourne mais le spectre est vide (pas de pic à 100 kHz) | Le **canal 2** du TDD bloque le DMA TX : la Pluto émet des zéros. La séquence de sortie d'ADI rouvre le RX mais pas le TX | Comme ci-dessus : `reset_tdd()` ouvre les deux portes |
| Signal bruité ou absent en haut de la rampe | Sur notre carte, le PLL/VCO **décroche au-dessus de ~12.55 GHz** (mesuré avec Vtune). Quatre labs montent jusqu'à 12.6–12.65 GHz | Baisser `output_freq` : 12.0e9 pour FMCW/CFAR Waterfall, 9.9e9 pour les ChirpSync. `health_check.py` signale ces labs en WARN |
| `BrokenPipeError` au lancement | Le Pi n'a pas encore libéré la connexion du script précédent | Relancer |
| Segfault (code 139) à la fermeture | Bug de libiio à la fermeture, sans gravité | Aucune |
| Labs non calibrés | `load_gain_cal()` lit les `.pkl` dans le **dossier courant** | Lancer les labs depuis `radar/calibration/` |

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
- Pour une autre carte : refaire la calibration puis copier les deux `.pkl` dans `radar/calibration/`.

## Radar à balayage dans le navigateur (`radar/`)

Le Pi fait tourner le radar FMCW, balaie le faisceau de −60° à +60° et sert une page web (vue de dessus, B-scan, spectre et seuil CFAR, réglages). Tout le traitement tourne sur le Pi ; le navigateur ne fait qu'afficher.

- Lancement : `.\windows\radar.ps1` (PC Windows) ou `./radar/outils/deploy.sh` (bash). Les deux copient `radar/` vers `~/aeris_scan` sur le Pi, arrêtent un ancien serveur et lancent le nouveau. La Pluto doit être sur l'USB du Pi.
- Sans matériel : `.\windows\radar.ps1 --local --scene clairiere_stationnaire`, ou `python radar/server.py --scene clairiere_stationnaire` puis http://localhost:8080 (`--sim` : trois cibles fixes).
- **Configurations nommées** (cadre en haut de la barre latérale) : fichier `~/aeris_scan/configs.json` sur le Pi (`configs.json` à la racine en local), créé au premier lancement à partir de `radar/configs.example.json`.
- **Calibration auto**, **fond**, **MTI**, **enregistrement** (`--record DIR`) : voir `radar/CLAUDE.md`.
- Outils (`radar/outils/`) : `banc.py` (banc de détection sur scénario), `rapide.py`, `terrain.py` (pilotage d'un essai), `analyse_terrain.py` (dépouillement), `bench_steer.py` et `capture_scene.py` (sur le Pi, serveur arrêté), `health_check.py`, `deploy.sh`.

Un seul programme à la fois doit parler au matériel : arrêter le serveur avant de lancer un lab ou `health_check.py`.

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
16. **Pont ZR30** : envoi de la cible à la caméra (retiré le 2026-12-18 avec tout le code caméra : la ZR30 n'est plus utilisée).
17. Rapports et objectifs.
18. **Réorganisation (2026-12-19)** : `web_scan/` et les fichiers communs deviennent `radar/` ; les scripts de Jon Kraft vont dans `kraft/` (`origine/` exacte, `equipe/` modifiée).
19. **Traitement cohérent (2026-12-19)** : chirps alignés en phase + fond complexe (`radar/traitements/coherent.py`, case « Cohérent », config « cornet coherent ») : humain vu à 10 et 20 m dans les enregistrements du 2026-12-18.
20. **Kraft contre nous (2026-12-20)** : son code sur ses données, nos traitements sur ses données, tous les traitements sur nos données (`kraft/bis/`, page `rapports/dev/resultats.html`). Conclusion : au-delà de 25 m, nos mesures sont limitées par le bruit ; à changer en matériel : isolation TX/RX, puis ampli, puis raie parasite (`rapports/dev/phase-a-mesure.md`).

## Notes pour un agent (Claude)

Lire `CLAUDE.md` à la racine, puis `radar/CLAUDE.md` ou `kraft/CLAUDE.md` selon le sous-système.
