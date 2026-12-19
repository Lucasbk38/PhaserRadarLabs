# Notre post-traitement sur les données de Kraft (2026-12-20)

Données : partie 7 de Kraft (`donnees/kraft-partie7/`, prise **avec** ampli), 77 trames × 256 chirps × 1079 points,
4 MS/s, 500 MHz, dent de scie de 300 µs déclenchée, faisceau fixe. Le drone s'éloigne à ~7 m/s jusqu'à ~92 m, puis
revient à ~-8 m/s.

```bash
python kraft/bis/comparaison_kraft.py rapports/dev/img/kraft-comparaison.png
```

![comparaison](img/kraft-comparaison.png)

## Les quatre traitements

| | Traitement | Code |
|---|---|---|
| Kraft | MTI 2 impulsions + distance-vitesse ; niveau mesuré **dans la colonne de vitesse du drone** (avantage : il connaît la vitesse) | ses fonctions, `kraft_coeur.py` |
| notre spectre | puissance moyenne des chirps, fond en puissance (moyenne des 77 trames) + plancher médian, comme le mode habituel du serveur | `comparaison_kraft.py` |
| notre cohérent | moyenne complexe des chirps (vitesse nulle), fond complexe aligné, changement normalisé | `radar/traitements/coherent.py` |
| notre MTI | moyenne des chirps retirée, FFT en vitesse (Hann), \|v\| < 0,5 m/s coupé, **max sur les vitesses** | `radar/traitements/rd.py`, `mti_rampes` (le code du serveur) |

Mesure : niveau au-dessus du bruit CFAR (CA, garde ±2 m, référence 6 m de chaque côté) à la distance du drone
(±1 m) ; détecté si la plus forte case au-dessus de 10 dB, au-delà de 5 m, tombe à ±1,5 m du drone. Position du
drone : pic de l'image de Kraft hors vitesse nulle et hors bord de l'axe des vitesses.

## Résultats (59 trames où le drone ressort chez Kraft, dont 21 au-delà de 50 m)

| | Détecté | Au-delà de 50 m | Niveau médian | Au-delà de 50 m |
|---|---|---|---|---|
| Kraft | 100 % | 100 % | 22,5 dB | 22,6 dB |
| **notre MTI** | **93 %** | **90 %** | **20,0 dB** | **18,0 dB** |
| notre spectre | 20 % | 0 % | 2,7 dB | 0,7 dB |
| notre cohérent | 2 % | 0 % | 2,7 dB | 2,3 dB |

- **Notre MTI fait presque aussi bien que Kraft** : 2 à 5 dB de moins, surtout parce que nous prenons le max sur
  toutes les vitesses (le bruit monte aussi) là où son niveau est lu dans la bonne colonne.
- **Spectre et cohérent sont aveugles à un drone qui bouge** : ils regardent la vitesse nulle, où se trouve tout le
  fouillis ; à 7 m/s la moyenne cohérente sur 128 ms efface le drone. Le cohérent ne le voit qu'à la dernière trame
  (drone presque arrêté : +13 dB). C'est la limite attendue : le cohérent sert aux cibles immobiles (humain, drone
  en stationnaire), le MTI aux cibles en mouvement.
- Dans 18 trames (25–29, 38–45, 50, 52–53, 58–59), le drone ne ressort chez personne (hors du faisceau ?).

## Ce que ça dit de nos essais du 2026-12-18

Notre traitement MTI n'est pas en cause : sur ses données, il retrouve le drone jusqu'à ~92 m. L'écart vient de
l'acquisition. Dans ces données-là (avec ampli) : +22 dB d'ampli, 256 chirps cohérents (~109 chez nous à 65536
points, 54 à 32768) et une rampe déclenchée. Kraft voit aussi le drone à ~100 m sans ampli (vidéo) : la forme d'onde
et l'intégration comptent. À vérifier : passer g, h, k, m2 dans notre MTI et notre cohérent.
