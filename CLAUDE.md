# CLAUDE.md : Aeris, radar Phaser CN0566 + PlutoSDR

Mémoire des agents Claude sur ce dépôt (le README est la version pour les humains). Lire ce fichier en entier,
puis le `CLAUDE.md` du sous-système touché : [radar/CLAUDE.md](radar/CLAUDE.md) (serveur, page, sources,
traitements, matériel) ou [kraft/CLAUDE.md](kraft/CLAUDE.md) (code et données de Jon Kraft).
Ancienne version complète, avant la réorganisation du 2026-12-19 : `rapports/dev/CLAUDE-avant-reorganisation.md`.

## 1. Organisation

| Dossier | Contenu |
|---|---|
| `radar/` | Le bloc radar : **un** serveur (`server.py`), **une** page (`page/`), `sources/` (vrai Phaser `phaser.py`, simulateurs `sim.py` et `simu/`), `traitements/` (`rd.py` : MTI), `calibration/` (`.pkl`), `scenarios/`, `outils/`, `tests/`. Seul dossier copié sur le Pi (`~/aeris_scan/radar`). |
| `kraft/` | `origine/` = copie exacte de github.com/jonkraft/PhaserRadarLabs (**ne jamais modifier**), `equipe/` = versions modifiées par Lucas + applis Qt abandonnées, `bis/` = nos adaptations, `videos/` = transcriptions + `SYNTHESE.md`. |
| `windows/` | `radar.ps1` : point d'entrée unique (terrain et local). `setup_env.ps1`, `setup_ssh.ps1`. |
| `donnees/` | `terrain-2026-12-18/` (versionné) ; `kraft-partie7/` (340 Mo, local seulement, ignoré par git). |
| `rapports/` | Comptes rendus (`terrain-2026-12-18.md`, `protocole-enregistrement-terrain.md`, journal des demandes `00-…`) ; `rapports/dev/` : notes de développement et historique. |

## 2. Commandes

```powershell
.\windows\radar.ps1                                         # terrain : copie radar/ vers le Pi, serveur, page
.\windows\radar.ps1 --local --scene clairiere_stationnaire  # sans radar : même serveur + page sur localhost:8080
```

Dans Git Bash : `E=~/miniforge3/envs/phaser; export PATH="$E:$E/Library/bin:$PATH"; export PYTHONIOENCODING=utf-8`.

| Vérification | Commande |
|---|---|
| Tests fin de balayage (99/101 : 2 échecs connus de précision d'angle) | `python radar/tests/t_fin.py` |
| Tests de la page | `node radar/tests/t_ui_dom.js` |
| Serveur sans matériel, s'arrête seul | `python radar/server.py --scene clairiere_stationnaire --port 8091 --run-for 25` |
| Banc de détection | `python radar/outils/banc.py radar/scenarios/clairiere_approche.json` |
| Diagnostic matériel (premier réflexe devant un bug) | `python radar/outils/health_check.py [--no-rf]` |

Toujours passer des chemins absolus ou relatifs à la racine (un `--configs` relatif mal placé crée un fichier
parasite).

## 3. Règles de travail

- Répondre **en français**, messages courts sur le terrain.
- **Choix d'architecture : les expliquer avant de coder** (2–3 options + recommandation), attendre l'accord.
- **Tout doit être applicable au terrain** : ce qui tourne en simulation ou en rejeu doit tourner tel quel sur le
  vrai radar, avec la même commande (`radar.ps1`, avec ou sans `--local`), le même serveur et la même page.
- **Un seul processus à la fois sur le matériel.** Vérifier avant de lancer. **Ne jamais arrêter un processus
  lancé par Lucas ou l'équipe** ; n'arrêter que ses propres tâches.
- **Ne rien laisser tourner** : lancer, tester, arrêter (`--run-for`). Un serveur oublié sur le Pi bloque la Pluto.
- **Avant toute modification matérielle** : diagnostiquer, expliquer, corriger seulement si on est sûr.
- **LO jamais au-dessus de 12.55 GHz** (le PLL décroche). LO = `frequency × 4` ; dans les labs ChirpSync,
  `output_freq + signal_freq + center_freq`.
- TDD : canal 1 = RX, canal 2 = TX, les deux à polarité 1 hors TDD (`radar/sources/tdd_reset.py`).
- Environnement : **mamba**, pas conda (env `phaser`, python 3.11). **Aucune VM** (Docker, WSL, etc.).
- Le Pi a python 3.9 : pas de syntaxe 3.10+ dans `radar/` (vérifiable avec `ast.parse(..., feature_version=(3, 9))`).

## 4. Décisions validées

| Sujet | Décision |
|---|---|
| Config « drone » | **Ne pas la modifier.** En créer d'autres. |
| Convention d'angle | Vu de dessus : **angle > 0 = gauche**, 0 = droit devant (`sources.phaser.Radar.phase_diff`). |
| Grille d'angle | Pas constant en degrés (pas en sin θ). |
| Appli Qt `FMCW_Radar_Scan.py` | **Abandonnée** (dans `kraft/equipe/`, ne plus y toucher). |
| Scripts de Jon Kraft | **Intacts** dans `kraft/origine/` ; on travaille dans `kraft/bis/` ou dans `radar/`. |
| Détection | Pas de micro-Doppler ; priorité au **drone stationnaire** ; autocal sur objet fixe ; sensibilité d'abord (quelques fausses alarmes acceptées). |
| Simulations et rejeu | Voulus : l'utilisateur juge lui-même, sur localhost, si le drone est visible. |
| Monopulse | Plus tard (`rapports/dev/goals.md`). |
| Caméra ZR30 | Abandonnée, code retiré. |

## 5. Architecture visée (validée le 2026-12-19)

PAGE unique ↔ SERVEUR unique → MOTEUR : angle → **Source** → **Trame** → **Traitement** → **Résultat** → page.

- **Source** `capturer(angle, réglages) → Trame` : Phaser continu (actuel), Phaser déclenché (TDD, façon Kraft),
  Scène (simulateur), Rejeu Aeris (`.npz` de `--record`), Rejeu Kraft (`.npy`).
- **Trame** : signal continu + paramètres de rampe, ou matrice de chirps (chirps × échantillons).
- **Traitement** `traiter(Trame, réglages) → Résultat` : Aeris (CFAR + fond, MTI) et Kraft (distance-vitesse + MTI
  avec **ses** fonctions importées de `kraft/origine`, test d'identité avec son GitHub).
- **Résultat** : carte distance × angle, distance × vitesse si elle existe, détections, niveaux.
- **Enregistreur** : écrit des Trames quelle que soit la source ; tout enregistrement se rejoue sous la même page.

Étapes (chacune finit par tests + simulation + rejeu + commit) :
1. Réorganisation (faite le 2026-12-19).
2. Trame et Source : vrai Phaser, scène et rejeu Aeris derrière une même interface (`--rejeu DOSSIER`).
3. Traitement Aeris sorti de `server.py` vers `radar/traitements/aeris.py`, test avant/après identique.
4. Kraft : découpeur (nos captures continues → chirps), rejeu `.npy`, distance-vitesse dans la page, source TDD
   (seule étape qui demande le radar au banc).

## 6. Banc et réseau (FOND015, depuis le 2026-12-18)

- PC portable Windows 11, un port Ethernet relié au Pi (`169.254.80.10/16`). Pi : `analog@169.254.15.234`
  (`phaser.local` ne se résout pas ici ; `radar.ps1` bascule tout seul). Clé ssh déjà sur le Pi ; `sudo` demande
  un mot de passe.
- La **Pluto est sur l'USB du Pi** (Pi `192.168.2.10` ↔ Pluto `192.168.2.1`). Adresses : `radar/utils.py`.
- Pi : Raspberry Pi 4 Kuiper, python 3.9, numpy 1.23, pyadi-iio 0.0.21. Réseau `dhcpcd` (pas NetworkManager).
- Sur le Pi : `~/aeris_scan/radar/` (copié), `~/aeris_scan/configs.json` et `~/aeris_scan/logs/` (conservés).
- Python du PC : `%USERPROFILE%\miniforge3`, env `phaser`. Sans activation, `import adi` plante (`libiio.dll`).
- Anciennes machines (Mac, PC DESKTOP-R8JVEBS) et anciens réseaux : `rapports/dev/CLAUDE-avant-reorganisation.md` § 3.

## 7. Git

- Branche **`mathieu-modif`**, jamais `main`. Commits partiels, par étape.
- Auteur : `Matthieu Moussaoui`, avec l'email déjà configuré dans git. Fin de message :
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Dépôt **PUBLIC** : jamais de mot de passe, d'email ni de chemin personnel dans les fichiers (écrire
  `%USERPROFILE%` ou `~`). Ne jamais versionner `kraft/videos/raw/*.info.json` (IP du PC dans les liens).
- Ne pas commiter `.vscode/settings.json`.
- Push : limite de 2 Go par push (pousser en plusieurs fois si besoin).
- Remote `kraft` = github.com/jonkraft/PhaserRadarLabs (`git show kraft/main:<fichier>`).

## 8. À faire / points ouverts

- **Pas de matériel pour l'instant (2026-12-20)** : on travaille en simulation et sur les enregistrements ; ne pas
  demander de brancher le Pi. Tout se montre sur localhost (`--local --rejeu` ou `--scene`).
- **Matériel à changer** (`rapports/dev/phase-a-mesure.md`, dernière section) : isolation TX/RX meilleure que les mousses du 18/12 d'abord (la fuite
  bloque le gain RX à 45 dB), puis ampli d'émission type HMC451, puis raie parasite. Résultats données × traitements :
  `python -m http.server 8094 -d rapports/dev` → http://localhost:8094/resultats.html.
- **Raie parasite à ±18,3 kHz du ton** (le « 12,3 m » de tous les enregistrements du 2026-12-18) : fréquence fixe,
  même niveau en montée et en descente, non synchronisée avec la rampe → en distance-vitesse à 11,2 m, +2,7 m/s
  (harmonique à 24,9 m, +7 m/s), le MTI ne l'efface pas. Le fond fixe l'efface. Source à trouver (alimentation,
  horloge, USB ?) ; test terrain : changer la bande, elle doit changer de distance. Voir `rapports/dev/kraft-decoupage.md`.
- **Humain vu à 10, 20 et 40 m en traitement cohérent** (chirps + phase alignée + fond complexe, `rapports/dev/humain-coherent.md`) ; le serveur (FFT longue, fond en puissance) ne le voit pas au-delà de 10 m. **Drone pas au-dessus du champ vide dans les enregistrements du 2026-12-18** en FFT longue : à refaire en cohérent avant
  de conclure qu'il manque du signal.
- **Plan « mesure contre traitement » (2026-12-20)** : phase A faite (`rapports/dev/phase-a-mesure.md`) : au-delà
  de 25 m nos mesures sont **limitées par le bruit** (fond à 0,8–2 dB du bruit attendu ; Kraft > 20 dB) → il faut
  plus de signal à la mesure ; le cohérent reste notre meilleur traitement (seul à voir l'humain à 20 m). Premier
  suspect : **gain RX 45 dB contre 60 chez lui**. Phase B (banc, balayage du gain) : `rapports/protocole-banc-kraft.md` ;
  phase C (terrain, sa mesure puis la nôtre) : `rapports/protocole-terrain-kraft.md` ; tous deux bloqués matériel.
  Phase D (source « Phaser déclenché ») : options dans `rapports/dev/options-source-tdd.md`, **en attente d'accord,
  rien de codé**. Sa forme d'onde sur notre matériel, hors serveur : `kraft/bis/acquisition_kraft.py` (sur le Pi).
- Calibration à 100 MHz : pas sous ~8 m ; objet à 10 m mesuré à 10,35 m, −2,7° : correction distance 1,05 m à
  confirmer.
- Recaler le simulateur sur les niveaux mesurés (humain 10/20/40 m, drone 20/30 m) ; plaque métallique au prochain
  essai.
- `settle_test` jamais lancé sur le matériel.
- Mode TDD (source « Phaser déclenché ») à essayer au banc.
