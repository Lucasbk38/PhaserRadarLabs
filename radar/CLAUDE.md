# radar/ : le bloc radar (serveur, page, sources, traitements)

Règles générales et architecture visée : [../CLAUDE.md](../CLAUDE.md). Ce fichier : ce qu'il faut savoir pour
toucher au code de `radar/` ou au matériel.

## Fichiers

| Fichier | Rôle |
|---|---|
| `server.py` | **Le** serveur (bibliothèque standard seulement) : balayage dans un thread, SSE `/api/stream`, réglages `POST /api/settings`. Met `radar/` dans `sys.path` : tous les imports partent de là (`from sources import phaser`, `from traitements import rd`). Options : `--scene NOM` (scénario de `scenarios/`, par nom ou chemin), `--sim`, `--sim-stale`, `--steer ram-seq\|ram-static\|spi`, `--port`, `--record DIR`, `--record-max-mb`, `--sdr`, `--phaser`, `--configs`, `--logs`, `--run-for`. |
| `page/` | HTML, CSS, JS sans dépendance (le Pi n'a pas Internet). |
| `sources/phaser.py` | Ex `fmcw_core.py` : réglages, `setup_hardware()` (lit `calibration/*.pkl` par chemin absolu), `Radar`, spectre, CFAR. Sans Qt, python 3.9. Désactive la RAM des ADAR1000 au démarrage. Alias `numpy._core` pour relire les `.pkl` de numpy 2 sur le Pi. |
| `sources/tdd_reset.py` | `reset_tdd(uri)` ; se lance aussi seul. |
| `sources/sim.py` | `--sim` : trois cibles fixes. |
| `sources/simu/` | Simulateur réaliste (`scene.py` : scène JSON + vérité terrain ; `radar.py` : FakePhaser/SceneSDR, même interface que le matériel). |
| `traitements/rd.py` | MTI : synchro logicielle des rampes sur la fuite, range-Doppler, retrait de la moyenne. |
| `diag.py` | Journal horodaté + chien de garde. |
| `utils.py` | Adresses (`rpi_ip`, `sdr_ip`). |
| `configs.example.json` | Configurations de départ (« drone », « drone rapide », « cornet », « cornet 90 m », …). |
| `calibration/` | `gain_cal_val.pkl`, `phase_cal_val.pkl` de **notre** carte. |
| `outils/` | `banc.py`, `rapide.py`, `terrain.py`, `analyse_terrain.py`, `capture_scene.py`, `bench_steer.py`, `health_check.py`, `deploy.sh`. Chacun met `radar/` dans `sys.path`. |
| `tests/` | `t_fin.py` (fin de balayage), `t_ui_dom.js` (page). |

Sur le Pi : `~/aeris_scan/radar/` est remplacé à chaque copie ; `~/aeris_scan/configs.json` et `~/aeris_scan/logs/`
restent (le serveur les cherche dans le dossier parent de `radar/`). En local, ce sont `configs.json` et `logs/` à
la racine du dépôt (ignorés par git).

Pièges :
- **RAM des ADAR1000 active = pointage SPI ignoré sans erreur** (voir « RAM de faisceaux » plus bas).
- Les erreurs pyright `Import "adi" could not be resolved` viennent de l'interpréteur de l'IDE, pas du code.
- Un premier tampon après pointage peut être périmé : `settle_reads`, `POST /api/settle_test`.

## Erreurs courantes (toutes rencontrées et résolues)

| Symptôme | Cause | Solution |
|---|---|---|
| La fenêtre d'un lab Qt s'ouvre puis tourne indéfiniment, ou `OSError: [Errno 110]` sur `rx()` | Les labs ChirpSync et Range_Doppler laissent le TDD de la Pluto armé. **Le canal 1 du TDD bloque le DMA RX.** Les labs simples utilisent `set_timeout(0)` (attente infinie) | `reset_tdd()` (déjà appelé par CW, FMCW et CFAR Waterfall), `python radar/sources/tdd_reset.py`, ou débrancher puis rebrancher la Pluto |
| Le lab tourne mais le spectre est vide, pas de pic à 100 kHz | **Le canal 2 du TDD bloque le DMA TX** : la Pluto émet des zéros. Signature : en bouclage numérique (`sdr.loopback = 1`), le signal relu vaut exactement 0 | `reset_tdd()`. La séquence de sortie d'ADI (ch1 = 1, ch2 = 0) **ne suffit pas** : il faut les deux polarités à 1 |
| Signal absent ou bruité, la calibration ne trouve qu'un pic de bruit | **Le LO décroche au-dessus d'environ 12.55 GHz** sur cette carte : Vtune sature vers 13.8 V à partir de 12.65 GHz | LO = signal + FI ≤ 12.55 GHz. FMCW et CFAR Waterfall montent à 12.645 GHz (`output_freq` 12.145e9 + 500 MHz) et les deux ChirpSync à 12.6 GHz : `health_check` les signale en WARN |
| `BrokenPipeError` au démarrage | Le Pi n'a pas encore libéré la connexion du script précédent | Relancer après 2–3 s |
| Segfault (code 139) à la sortie | Bug de libiio à la fermeture, sans gravité | Aucune. `os._exit(code)` l'évite dans nos scripts |
| Plantage `Fatal Python error: PyEval_RestoreThread` (scripts Tk/matplotlib sur Mac) | Mélange de Tk et du backend matplotlib macosx | `MPLBACKEND=TkAgg python ...` |
| `scipy.signal.kaiser` introuvable | Supprimé de SciPy récent | `scipy.signal.windows.kaiser` |
| `rx()` bloque après un test de bouclage | `sdr.loopback = 1` laissé actif | Toujours remettre `loopback = 0` dans un `finally` |
| `Device or resource busy` sur la Pluto | Un serveur `radar/server.py` oublié tourne sur le Pi | `radar.ps1` / `deploy.sh` l'arrête avant de relancer |
| Le serveur s'arrête quand le ssh de `radar.ps1` / `deploy.sh` est coupé | SIGHUP (le Wi-Fi coupe le ssh) | Câble Ethernet (radar.ps1) |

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


## Détails du serveur et de la page

Où tourne le serveur :
- **Pour tourner sur le Pi, la Pluto doit être branchée sur l'USB du Pi.**
- Il tourne aussi sur le Mac (Pluto sur le Mac, Phaser par le réseau) : `python radar/server.py`, puis http://localhost:8080.

**Pipeline** :
- Le fil matériel pointe et capture ; un fil de traitement fait FFT/CFAR/publication. Le pointage suivant n'attend pas la FFT.
- `n_samples` (4096/8192/16384) : un tampon long au lieu de plusieurs moyennés ; garde, référence et lissage CFAR restent en cases de 4096.
- `scan_mode` full/adaptive : passe grossière au pas `coarse_step`, puis passe fine autour des détections.
- `POST /api/settle_test` : le premier tampon après pointage est-il frais ? Décide si `settle_reads = 0` est sûr (non mesuré sur le matériel, non mesuré).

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
- tous les réglages sauf pause, stockés dans `~/aeris_scan/configs.json` sur le Pi (hors de `radar/`, donc conservés par `radar.ps1` / `deploy.sh`) ;
- la configuration « par défaut » (★) est chargée au démarrage du serveur ;
- si le fichier n'existe pas, il est créé à partir de `radar/configs.example.json` : « drone » par défaut (portée 15 m, CFAR biais 7 dB, lissage 31, 4 lectures moyennées), « drone rapide », « extérieur 12-12 » (portée 6 m, réglée sur des personnes) ;
- `--configs` change le fichier (tests) ;
- défauts du code = réglages de l'essai extérieur du 2026-12-12 (biais 12, garde 26, référence 33, lissage 5, RX 41) ;
- **« drone » ne se modifie pas** (CLAUDE.md racine).

**Correction de distance** (`range_corr`, m, champ « Correction distance » sous « Portée min », 2026-12-18) : retirée à toutes les distances en plus du câble de 1,5 m de `sources.phaser.cable_length` (qui ne retire que 1,5 / (2 × 0,69) ≈ 1,09 m). 0 par défaut (ancienne antenne) ; **cornet 10 GHz : 0,7 m** (objet à 3,5 m affiché à 4,2 m, fuite à 0,8 m). Changer la valeur reconstruit la grille et efface le fond. Portée max : glissière jusqu'à 125 m, mais limite d'échantillonnage ≈ 25,5 m à 500 MHz, 136 m à 100 MHz.

**Config « cornet 90 m »** (2026-12-18) : « cornet » + bande 100 MHz (portée max 136 m), portée 3–100 m, 16384 échantillons.

**MTI** (case « MTI » du cadre CFAR, réglages `mti`, `mti_notch` en m/s, 2026-12-18 ; `radar/traitements/rd.py`) :
- La Pluto n'est pas synchronisée avec les rampes : `sync_offset` retrouve les rampes sur la **fuite** (sa fréquence change de signe à chaque retournement), puis une synchro fine au centième d'échantillon par la phase de la fuite entre montées et descentes.
- Chaque demi-rampe (montées, et descentes **retournées dans le temps**) donne un profil de distance ; FFT d'une rampe à l'autre = Doppler ; la moyenne sur les rampes est retirée (fuite, sol, troncs) et les vitesses sous `mti_notch` (0,5 m/s : feuillage) sont ignorées. Le profil MTI est remis sur les cases du spectre habituel : CFAR, cibles, fin de balayage inchangés, fond ignoré.
- Un drone **parfaitement immobile** disparaît aussi (un drone en stationnaire dérive en général assez).
- Tampons 32768 / 65536 ajoutés : plus d'énergie par faisceau.
- Résultats en simulation (rapport à venir) : sans MTI, la fuite masque tout ; avec, drone de 0,02 m² vu jusqu'à 40–50 m (niveau de référence supposé), plancher = bruit thermique.

**Enregistrement** (`--record DIR`, `--record-max-mb`, `POST /api/mark {text}`, 2026-12-18) : IQ bruts de chaque angle (`.npz` par balayage) + repères horodatés, pour le rejeu et les réglages hors ligne. Protocole terrain : `rapports/protocole-enregistrement-terrain.md`.

**Simulateur réaliste et banc** (2026-12-18) : `radar/sources/simu/` (scène JSON : sol, lisière au vent, points fixes, drone / intrus sur trajectoire ; physique FMCW triangulaire non synchronisée, cornet, 8 patchs, 2 voies, fuite, bruit calé sur −103 dBFS, ADC), `radar/scenarios/*.json`, `radar/outils/banc.py` (le vrai `Scanner` sans page, horloge virtuelle ; Pd par distance, fausses alarmes et leur position, choix de la fin de balayage, confirmation M sur N, grilles en parallèle : `--grid cfar_bias=5,7,9`). Le niveau absolu des échos (`radar.snr_ref_db`) est **supposé** tant que la plaque du protocole n'a pas été mesurée.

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
| [ARRET] | signal reçu (SIGHUP = ssh de `radar.ps1` / `deploy.sh` coupé, ce qui arrête le serveur) |
| [ETAT] | résumé toutes les 30 s |

- Le serveur envoie un événement SSE `ping` par seconde.
- Constaté le 2026-12-12 : power save Wi-Fi du Pi activé .

**Fin de balayage** (demande de Lucas du 2026-12-13, spec `rapports/fin-balayage-spec.md`, implémentation `rapports/fin-balayage-impl.md`) : case « Fin de balayage » (`fin_balayage`, décochée par défaut) et réglages `fb_*` repliés dessous.
- Au marqueur de fin de cycle : regroupement des détections par distance (`fb_rtol`), marquage des fantômes (flanc et lobes `lobeN`, fenêtres ±`fb_win` en sin θ calculées sur le diagramme de la pondération active, borne `fb_bound` + `fb_margin`), angle fin par parabole en sin θ (`fb_method` 1.67 = médiane des lectures + poids, 1.5 forcée si une lecture), garde-fou `fb_guard` pas, choix avec porte de piste (`fb_gate_m`, `fb_gate_deg`, `fb_keep_db`). Événement SSE `cibles` (rejoué), page : fantômes grisés, sources entourées, cible choisie marquée, avertissement si la pondération n'est pas Uniforme. En mode visée, recentrage sur la source choisie.
- Config « drone uniforme » (= « drone » + Uniforme + fin_balayage) dans `configs.example.json` ; absente du `configs.json` du Pi tant qu'elle n'est pas enregistrée depuis la page.
- Simulation (`radar/tests/t_fin.py`, 102/104) : garde-fou ±1 pas (spec) → erreur moyenne 1,07°, p95 3,3° ; ±2 pas → 0,32° / 0,61° (les 2 échecs). `fb_win` 0,07 laisse des trous entre lobes (fantômes non marqués à fort SNR), 0,2 les marque tous. Non validé sur le matériel.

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
- API du serveur : `GET /api/stream` (SSE : événements `config`, `step` par angle avec `detections`, `sweep`, `cibles`, `autocal`, `status`, `ping`), `GET /api/config`, `POST /api/settings`, `/api/background`, `/api/autocal`, `/api/settle_test`, `/api/clientlog`, `GET /api/log`, `GET|POST /api/configs`.


## Mesures de référence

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
- Bruit RX, rampe FMCW, tensions : voir « Vérifier la carte sans source RF ».

