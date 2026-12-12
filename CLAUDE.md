# CLAUDE.md : Phaser CN0566 + PlutoSDR (labs radar)

Ce fichier sert de mémoire aux agents Claude qui travaillent sur ce dépôt. Le README est la version pour les humains.

## Règles de travail

- **Premier réflexe devant un bug : `python health_check.py`** (environ 11 s, OK/WARN/FAIL avec un indice ; `--no-rf` saute le seul test qui émet). Ne pas enchaîner des commandes bash au hasard avant.
- **Un seul processus à la fois sur le matériel.** Deux scripts qui écrivent sur la Pluto ou sur le PLL faussent les mesures l'un de l'autre. Vérifier avec `ps aux | grep -i python` avant de lancer un test. Ne jamais arrêter un lab que l'utilisateur a lancé lui-même.
- Lancer les labs **depuis ce dossier** : `load_gain_cal()` et `load_phase_cal()` lisent les `.pkl` dans le dossier courant. Sans eux, les labs tournent sans calibration, sans afficher d'erreur.
- Environnement : `mamba activate phaser` (python 3.11, pyadi-iio 0.0.21, pylibiio 0.26). Utiliser **mamba**, pas conda. `py` est un alias de `python3`.
- Avant toute modification matérielle : diagnostiquer, expliquer, puis corriger seulement si on est sûr. Lucas veut comprendre ce qui se passe.
- Les erreurs pyright `Import "adi" could not be resolved` viennent de l'interpréteur choisi dans l'IDE. Ce ne sont pas des bugs.

## Banc

| Élément | Adresse / rôle |
|---|---|
| PlutoSDR (Rev C, firmware v0.39, mode 2r2t) | branchée en USB sur le **Mac** : `ip:192.168.2.1` |
| Raspberry Pi du Phaser (Kuiper) | `ip:phaser.local`, pilote la carte par SPI. Pas de redirection `:50901` |
| Adresses | centralisées dans `utils.py` (`rpi_ip`, `sdr_ip`) |
| Accès au Pi | `ssh analog@phaser.local` (clé déjà installée), Raspberry Pi 4, python 3.9, numpy 1.23, pyadi-iio 0.0.21, libiio 0.24, en Wi-Fi |

Chaîne du signal :
- **8 patchs** espacés de d = 14 mm (≈ 0.49 λ à 10.4 GHz).
- **2 × ADAR1000** appliquent le gain (pas de 0.5 dB) et la phase (7 bits, pas de 2.8°) **en RF, par élément**. Chacun additionne 4 éléments.
- **ADF4159 + VCO** = LO du Phaser (`frequency` = LO/4). Il génère aussi les rampes FMCW.
- Les mixers ramènent le signal en FI (environ 2 GHz).
- La **Pluto** numérise Rx1 et Rx2 (chacune est la somme de 4 éléments).
- En TX, la sortie de la Pluto (environ 2.1 GHz) est remontée vers 10 GHz par le Phaser, puis émise sur TX_OUT_2 (`gpio_tx_sw = 0`).

## Erreurs courantes (toutes rencontrées et résolues)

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

Pièges de diagnostic :
- Un petit pic résiduel au bin DC (512 sur 1024) n'est pas un signal. Pour vérifier, **décaler le LO** : un vrai signal se déplace, le résidu DC reste.
- Un bouclage Pluto TX → Phaser → RX prouve que la chaîne RX fonctionne, **pas que le LO est verrouillé** (le même LO sert dans les deux sens).
- Ne pas accuser trop vite l'HB100 : Lucas l'a vérifié, il marche (pic net vers 10.43 GHz, qui disparaît quand on le coupe).

## Vérifier la carte sans source RF

- Moniteur **AD7291** (côté Pi) : les valeurs brutes sont mesurées derrière des ponts diviseurs (facteurs dans `adi/cn0566.py`). Valeurs nominales de notre carte : 1.8, 3.0, 3.3 et 4.5 V, alimentation des amplis environ 13.8 V, entrée 5.1 V, environ 1.3 A, environ 40 °C.
- **Verrouillage du PLL** : `voltage7 × 7.98` = Vtune. Verrouillé, Vtune suit la fréquence (10 GHz → 1 V, 12 GHz → 9.2 V, 12.5 GHz → 13.2 V). Décroché, il reste collé au rail (13.8 V).
- `gpio_muxout` ne sert à rien (il lit 0 même avec MUXOUT sur DVDD).
- La **chaîne RX est vivante** si le bruit monte de plus de 6 dB quand on passe le gain des éléments de 0 à 127, la Pluto étant à 70 dB (mesuré : +12 dB). Au gain 30 des labs, le bruit est vers −103 dBFS, sous l'axe −60…0 dB des GUI : une courbe invisible est normale tant que rien n'est émis.
- Bout en bout, LO 12 GHz sans rampe, TX2 à 0 dB : battement à 100 kHz vers −10 / −15 dBFS. Avec la rampe FMCW : vers −25 dBFS sur 100–110 kHz.

## Ce que Lucas a compris (à réutiliser pour expliquer)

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

## Calibration (faite, considérée comme bonne)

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

## Fichiers du dépôt

- `utils.py` : adresses.
- `tdd_reset.py` : `reset_tdd(uri)`.
- `health_check.py` : diagnostic complet.
- `gain_cal_val.pkl`, `phase_cal_val.pkl` : calibration de **notre** carte.
- Labs sans TDD : `CW_`, `FMCW_` et `CFAR_RADAR_Waterfall.py`.
- `FMCW_Radar_CFAR.py` : version propre du FMCW sans TDD (LO 12.0–12.5 GHz, sous la limite de verrouillage), avec CA/SO-CFAR vectorisé en puissance linéaire et distance des cibles (centroïde du paquet de raies). Les fonctions de traitement (`ca_cfar`, `find_targets`) s'importent sans matériel.
- `fmcw_core.py` : réglages, `setup_hardware(sdr_uri, phaser_uri)`, `Radar`, `spectrum_magnitude`, `ca_cfar`, `find_targets`. **Sans Qt, compatible python 3.9** : il tourne aussi sur le Pi. Importé par `FMCW_Radar_CFAR.py`, `FMCW_Radar_Scan.py` et `web_scan/server.py`. `setup_hardware` désactive la RAM et le séquenceur des ADAR1000 au démarrage, au cas où un serveur web se serait arrêté sans nettoyer. Il contient aussi un alias `numpy._core` : les `.pkl` écrits par numpy 2 (Mac) ne se relisent pas avec numpy 1.23 (Pi) sans lui.
- `FMCW_Radar_Scan.py` : « radar lidar » en Qt, piloté depuis le Mac. Il balaie le faisceau RX en aller-retour (−60…60°, pas de 2°) et trace la cible la plus proche par angle (vue de dessus et B-scan).
  - Lenteur : le Pi est joint en Wi-Fi (ping 21 ms, parfois bien pire) et pyadi fait 10 allers-retours par pointage, d'où 0.1 à 0.2 s par angle. `ParallelSteer` écrit les 8 phases en parallèle.
  - Sur le banc, la fuite TX → RX apparaît vers 0.55–0.7 m : « Min range » vaut 0.8 m par défaut.
  - Les arcs de lobes secondaires ne sont pas corrigés, seulement expliqués.
- `web_scan/` : la même chose en **application web servie par le Pi**.
  - `server.py` : bibliothèque standard seulement. Il fait tourner le balayage dans un thread et envoie chaque angle en SSE (`/api/stream`). Réglages par `POST /api/settings` et `/api/background`.
  - `static/` : HTML, CSS et JS sans dépendance (le Pi n'a pas Internet).
  - `sim.py` : sert à `--sim`.
  - `deploy.sh` : rsync vers `analog@phaser.local:~/aeris_scan`, puis `ssh -t` qui lance le serveur. Ctrl-C ou une coupure ssh (SIGHUP) désactive la RAM.
  - `bench_steer.py` : chronomètre les trois modes de pointage.
  - Fenêtre « Spectre · CFAR · gains » (bouton dans la barre latérale, ou `?spectre=1`) : spectre d'un angle avec le seuil CFAR, les pics et la crête ADC (saturation à partir de −1 dBFS) ; gains RX/TX de la Pluto et code max des éléments (`rx_gain`, `tx_gain`, `elem_gain`) ; faisceau fixe (`stare`, `stare_angle`). En ram-seq, sauter à un angle réarme le séquenceur puis envoie i+1 impulsions. Changer un gain RX/TX efface le fond.
  - Gain RX automatique (`auto_gain`, actif par défaut) : une fois par balayage, ramène la crête ADC vers −9 dBFS si elle sort de −18…−3. La crête vient surtout de la fuite TX → RX (forte vers +60°), pas de la scène.
  - Bouton « Calibration auto » (`POST /api/autocal`, optionnel `{min, max}`, défaut 2–5 objets) : gains matériels (pour chaque code éléments 127/96/64/40 : TX remis à 0 dB, RX puis TX baissés jusqu'à une crête ADC vers −9 dBFS, puis contraste des 5 meilleures cases sur le bruit CFAR ; le code le plus haut à 1 dB du meilleur gagne), puis 3 balayages, puis pour chaque lissage (0, 5, 9) le nombre d'objets en fonction du biais CFAR (3…40 dB). Les objets sont les groupes connexes de détections sur une grille angle × 0,3 m. Il garde le milieu de la plus longue plage de biais valable sur les 3 balayages. Environ 25 s en simulation.
  - Configurations nommées (cadre « Configurations » en haut de la barre latérale ; `GET /api/configs`, `POST /api/configs {action: save|load|delete|default, name, default}`) : tous les réglages sauf pause, stockés dans `~/aeris_scan/configs.json` sur le Pi (hors de `web_scan/`, donc conservés par `deploy.sh`). La configuration « par défaut » est chargée au démarrage du serveur. Si le fichier n'existe pas, il est créé à partir de `web_scan/configs.example.json` (« drone » par défaut, « extérieur 12-12 »). `--configs` change le fichier (tests). Défauts du code = réglages de l'essai extérieur du 2026-12-12 (biais 12, garde 26, référence 33, lissage 5, RX 41).
  - Convention d'angle (2026-12-12) : repère trigonométrique vu de dessus, **angle > 0 = gauche**, 0 = droit devant (`fmcw_core.Radar.phase_diff`, sim, UI web et Qt). Pas fixe en degrés voulu (pas de grille en sin θ, décision de Lucas).
  - Pipeline : le fil matériel pointe et capture, un fil de traitement fait FFT/CFAR/publication ; le pointage suivant n'attend pas la FFT. Réglages `n_samples` (4096/8192/16384, un tampon long au lieu de plusieurs moyennés ; garde/référence/lissage CFAR restent en cases de 4096), `scan_mode` full/adaptive (passe grossière au pas `coarse_step`, puis passe fine autour des détections), `POST /api/settle_test` (le premier tampon après pointage est-il frais ? décide si `settle_reads = 0` est sûr ; non mesuré sur le matériel au 2026-12-12). Config « drone rapide » dans configs.example.json ; « drone » inchangée.
  - `zr30_bridge.py` (tourne **sur le Mac**, bibliothèque standard) : lit `/api/stream` du serveur, garde une seule cible (la détection la plus forte du dernier balayage, avec une préférence pour la piste suivie et un angle affiné par moyenne pondérée sur les faisceaux voisins) et l'envoie en UDP JSON au PC Windows qui pilote la caméra ZR30 (`{"r", "theta" depuis le zénith, "unite": "deg", "t"}`, port 5005, 5 msg/s au plus). Il charge la config « drone » au démarrage (`--config`). `--axis azimuth` (défaut : φ = angle, θ = 90 = horizon) ou `elevation` (θ = 90 − angle, pas de φ), `--sign`, `--offset`, `--dry-run`. Radar supposé au même endroit que la caméra. PC cible par défaut : `FOND015.local` (résolu une fois au démarrage puis toutes les 30 s, car il est en DHCP ; le 2026-12-12 au soir il valait 192.168.21.120, Mac en 192.168.21.82). `--pc` accepte un nom ou une IP. Plage caméra θ 0…115°, au-delà rien n'est envoyé.
  - Mesuré à l'intérieur le 2026-12-12 : personne vers 2,5 m et −52° (angles négatifs = gauche), 9 dB au-dessus du fond local. Un fond enregistré efface une personne immobile.
  - **Diagnostic (diag.py, 2026-12-12)** : tout ce que le serveur affiche va aussi, horodaté, dans `~/aeris_scan/logs/server-<date>.log` sur le Pi (un fichier par lancement, 30 gardés), lisible aussi sur http://phaser.local:8080/api/log. Un chien de garde écrit une ligne quand un problème commence et quand il finit : [MATERIEL] fil matériel bloqué (dans sdr.rx = Pluto, pointage = Phaser) ou mort, [TRAITEMENT], [PLUTO] iiod injoignable ou lecture > 1 s, [USB] Pluto disparue, [RESEAU] interface eth1/wlan0 qui change, [ALIM] sous-tension (vcgencmd), [WIFI] signal < −75 dBm / changement d'AP / power save, [NOYAU] lignes dmesg utiles, [CLIENT] pages connectées, événements perdus, envoi bloqué > 1 s, [PAGE] ce que le navigateur signale (POST /api/clientlog : flux coupé, plus de données > 3 s, page bloquée > 300 ms, onglet caché, mémoire), [ARRET] signal reçu (SIGHUP = ssh de deploy.sh coupé, ce qui arrête le serveur), [ETAT] résumé toutes les 30 s. Le serveur envoie un événement SSE `ping` par seconde. Constaté le 2026-12-12 : power save Wi-Fi du Pi activé.
  - Le serveur tourne aussi sur le Mac (Pluto sur le Mac, Phaser par le réseau) : `python web_scan/server.py`, puis http://localhost:8080.
  - **Pour tourner sur le Pi, la Pluto doit être branchée sur l'USB du Pi.**
- **RAM de faisceaux des ADAR1000** (mesuré sur notre carte le 2026-12-12, avec le niveau reçu et non la relecture des registres) :
  - `beam_pos_save` = `"k, atten, gain, phase"` : atten vaut 1 quand l'atténuateur est contourné (gain > 0). **La phase doit avoir 6 décimales**, car le driver lit `%d.%d` en micro-degrés. Il y a 121 positions (0…120).
  - `beam_mem_enable` = 1 bascule sur la RAM.
  - `static_rx_beam_pos_load = k` ne s'applique qu'après `rx_load_spi`.
  - Séquenceur : `sequence_start`/`sequence_end` (canal voltage0 en entrée), puis `sequencer_enable = 1`.
    - Chaque **front montant** du GPIO `RX_LOAD` (one-bit-adc-dac `out_voltage1`) doit être **suivi d'un `gen_clk_cycles`** (8 coups d'horloge SPI). Sans eux, l'état n'est pas chargé.
    - Un seul `gen_clk` suffit pour les deux puces.
    - Après l'armement, la première impulsion charge `start`, puis l'index avance de 1 à chaque impulsion et revient de `end` à `start`.
    - Réarmer (enable 0 puis 1) remet l'index à `start`.
  - Les profils sont identiques au pointage SPI (corrélation 0.97–0.99, écart de puissance médian 0.1 dB).
  - Pointage par angle :

    | Mode | Mac en Wi-Fi | Pi en local |
    |---|---|---|
    | spi (pyadi) | 184 ms | 3.6 ms |
    | ram-static | 41 ms | 0.73 ms |
    | ram-seq | 59 ms | 0.53 ms |

    La table de 61 états s'écrit en 0.08 s sur le Pi et en 2.3 s depuis le Mac.
  - **Si la RAM reste active, les labs qui pointent en SPI sont ignorés sans aucune erreur.**
- Labs avec TDD : `*_ChirpSync.py`, `Range_Doppler_Plot.py`.
- Hors ligne : `Range_Doppler_Processing.py`.
- `target_detection_dbfs.cfar()` renvoie toujours `(threshold, targets, noise_variance)`.
