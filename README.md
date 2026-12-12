# PhaserRadarLabs (fork)

Labs radar d'ADI pour le **Phaser CN0566** et la **PlutoSDR**, adaptés et débogués sur notre banc.

> Origine (upstream [jonkraft/PhaserRadarLabs](https://github.com/jonkraft/PhaserRadarLabs)) : example radar programs for the Phaser (www.analog.com/cn0566).
> Getting started : https://wiki.analog.com/phaser · vidéos : https://www.youtube.com/@jonkraft ·
> données d'exemple pour `Range_Doppler_Processing.py` : https://ez.analog.com/adieducation/university-program/m/file-uploads

## Démarrage rapide

```bash
mamba activate phaser          # python 3.11, pyadi-iio 0.0.21, pylibiio 0.26, PyQt5, pyqtgraph, scipy
cd PhaserRadarLabs             # toujours lancer depuis ce dossier (les .pkl de calibration y sont lus)
python health_check.py         # ~11 s : tout doit être OK
python FMCW_RADAR_Waterfall.py # puis n'importe quel lab
```

Les adresses sont dans `utils.py` : Pluto en USB sur le Mac (`ip:192.168.2.1`), Raspberry Pi du Phaser en `ip:phaser.local`.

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

## Fichiers ajoutés

- `tdd_reset.py` : `reset_tdd(uri)` remet la Pluto en mode normal (TDD coupé, portes RX/TX ouvertes). Peut aussi se lancer seul.
- `health_check.py` : le diagnostic décrit plus haut.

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

## Notes pour un agent (Claude)

- Un seul script à la fois doit parler au matériel : deux processus qui écrivent sur la Pluto ou le PLL faussent leurs mesures.
- Avant tout diagnostic, lancer `python health_check.py`.
- Le LO du Phaser vaut `my_phaser.frequency × 4`. Dans les labs ChirpSync, il vaut `output_freq + signal_freq + center_freq`. Ne jamais dépasser 12.55 GHz sur cette carte.
- Le canal 1 du TDD contrôle le RX, le canal 2 le TX, et les deux doivent être à polarité 1 hors TDD. Ne pas laisser `sdr.loopback = 1` : ça bloque le RX.
- Les tensions de `ad7291` sont lues derrière des ponts diviseurs (facteurs dans `adi/cn0566.py`). `voltage7` × 7.98 donne Vtune.
