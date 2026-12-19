# kraft/ : code, données et vidéos de Jon Kraft

Règles générales : [../CLAUDE.md](../CLAUDE.md).

## Règle absolue

**Ne jamais modifier `origine/`.** C'est la copie exacte de https://github.com/jonkraft/PhaserRadarLabs (remote
git `kraft`, branche `kraft/main`). Vérifier à tout moment :

```bash
for f in kraft/origine/*; do git show kraft/main:$(basename $f) | cmp -s - $f || echo "DIFFÉRENT : $f"; done
```

Pour adapter un script : copie dans `bis/`, qui **importe** les fonctions de traitement de `origine/` au lieu de
les recopier (le cœur doit rester strictement le sien).

## Contenu

| Dossier | Contenu |
|---|---|
| `origine/` | Ses 8 scripts + README, tels quels. |
| `equipe/` | Les mêmes scripts **modifiés par Lucas** (anciennement à la racine du dépôt), plus `FMCW_Radar_CFAR.py`, `FMCW_Radar_Scan.py` (appli Qt abandonnée) et `utils.py` (adresses, copie de `radar/utils.py`). |
| `bis/` | Nos adaptations : `kraft_coeur.py` (son traitement, tel quel), `decoupeur.py` (nos captures → chirps). |
| `videos/` | `SYNTHESE.md` (ce qu'il faut retenir, tableau Kraft contre nous), `transcriptions/` (21 vidéos, parties 1–7 de « Drone Tracking Radar »), `raw/` (sous-titres, descriptions ; les `.info.json` restent en local). |

Écarts `equipe/` contre `origine/` (lignes ajoutées/supprimées, hors espaces et fins de ligne) :

| Fichier | +/− | Nature |
|---|---|---|
| `CFAR_RADAR_Waterfall.py` | 35/24 | `utils`, `reset_tdd`, pyright |
| `CFAR_RADAR_Waterfall_ChirpSync.py` | 39/23 | idem |
| `CW_RADAR_Waterfall.py` | 29/19 | idem |
| `FMCW_RADAR_Waterfall.py` | 93/33 | + spectre zoomé 100–110 kHz |
| `FMCW_RADAR_Waterfall_ChirpSync.py` | 35/19 | idem |
| `Range_Doppler_Plot.py` | 25/24 | `rx_gain` 60→20, `max_range` 100→3, objet gpios, `utils` |
| `Range_Doppler_Processing.py` | 3/3 | |
| `target_detection_dbfs.py` | 1/4 | `cfar()` renvoie toujours 3 valeurs |

## Lancer ses labs (matériel)

- Les labs lisent `gain_cal_val.pkl` / `phase_cal_val.pkl` dans le **dossier courant** : lancer depuis
  `radar/calibration/` (`python ../../kraft/equipe/CW_RADAR_Waterfall.py`). Sans eux : pas de calibration, sans
  message d'erreur.
- `equipe/` importe `utils.py` (adresses) ; `origine/` a les adresses en dur (`ip:192.168.2.1`,
  `ip:phaser.local`) : Pluto sur l'USB du PC qui lance le lab.
- **LO** : FMCW et CFAR Waterfall montent à 12.645 GHz, les deux ChirpSync à 12.6 GHz : au-dessus de la limite de
  12.55 GHz de notre carte (`health_check.py` les signale en WARN).
- Les labs ChirpSync et Range_Doppler laissent le **TDD armé** : ensuite `python radar/sources/tdd_reset.py`.
- Un seul processus sur le matériel : arrêter le serveur radar avant.

## Partie 7 (drone à ~100 m) : réglages et données

- 4 MS/s, 500 MHz, **dent de scie unique de 300 µs déclenchée par TDD** (`ramp_mode = "single_sawtooth_burst"`,
  `tx_trig_en = 1`), PRI 0,5 ms, 256 chirps par trame, faisceau fixe 0°, taper Blackman.
- Matériel : cornet. **Drone déjà vu à ~100 m avec le cornet seul, sans ampli** ([06:31] de la transcription) ;
  l'ampli HMC451 (+22 dB, ~100 mW) ajouté ensuite améliore un peu l'écho et sature de près. **Ne pas présenter
  l'ampli comme la raison de sa portée** : ce sont la forme d'onde, l'intégration (256 chirps, ~24 dB) et le MTI.
- Traitement : range-Doppler + MTI 2 impulsions avec réalignement de phase par corrélation. Son MTI efface un drone
  **immobile** [05:01] : insuffisant seul pour notre priorité (drone stationnaire).
- Données : `donnees/kraft-partie7/phaser_amp_4MSPS_500M_300u_256_m3dB.npy` (77 trames × 256 chirps × 1079
  points, complex128, 340 Mo, **non versionné**) et `..._config.npy` =
  `[sample_rate, signal_freq, output_freq, num_chirps, chirp_BW, ramp_time_s, frame_length_ms]`
  = `[4e6, 1e5, 9.9e9, 256, 5e8, 3e-4, 0.5]`. Source : zip « amp_radar_data » d'ez.analog.com (file-uploads 3426,
  site injoignable depuis FOND015 : téléchargement par navigateur). Préfixe « amp » : prise **avec** ampli (≈ 22 dB
  d'écho en plus que nous) ; la prise sans ampli ne semble pas publiée (à vérifier sur la page).
- Format : `all_data[trame] = rx_bursts` (chirps × points de la partie linéaire, somme ch0 + ch1).

## Nous contre lui

| | Kraft partie 7 | Aeris (`radar/sources/phaser.py`) |
|---|---|---|
| Rampe | dent de scie 300 µs, déclenchée (TDD) | triangulaire continue 500 µs, non déclenchée (`tx_trig_en = 0`) |
| Bande, échantillonnage | 500 MHz, 4 MS/s | 100 MHz (cornet 90 m), 0,6 MS/s |
| Émission | cornet seul : drone à ~100 m ; puis +22 dB d'ampli (données publiées) | cornet, aucun ampli |
| Faisceau | fixe | balayage |

**Découpage de nos captures en chirps : fait** (`bis/decoupeur.py`, détails et résultats dans
`rapports/dev/kraft-decoupage.md`). Demi-période fixe de 300,000 échantillons (PLL), décalage trouvé par moyenne
circulaire des bascules de la fuite (110/110 bascules, écart RMS < 2 échantillons) ; montées seulement, 10 % sautés :
54 chirps × 264 points par faisceau. Les montées donnent les distances positives de sa formule.

**Son cœur** : `bis/kraft_coeur.py` exécute `pulse_canceller` et `freq_process` extraits de `origine/` par l'AST
(aucune copie). Ses données reproduites (drone à ~89 m, trame 36). Son `pulse_canceller` laisse la dernière ligne
(2 impulsions) non initialisée (`np.empty`) : mise à zéro entre ses deux fonctions, sinon des NaN.

## Les 4 façons de faire tourner son code (validé le 2026-12-19)

1. Son code sur ses données (`origine/Range_Doppler_Processing.py` sur `donnees/kraft-partie7/`).
2. Son code sur nos enregistrements, via le découpeur.
3. Dans la page du serveur unique (`radar/`), traitement « Kraft » : sources Rejeu Kraft ou Rejeu Aeris découpé.
4. Sur le terrain : source « Phaser déclenché » (TDD) dans `radar/`, qui enregistre au format de Kraft.
