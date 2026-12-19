# Kraft de A à Z : son code sur ses données, puis sur les nôtres (2026-12-19)

Code : `kraft/bis/kraft_coeur.py` (son cœur, tel quel), `kraft/bis/decoupeur.py` (nos captures → chirps).
Données : `donnees/kraft-partie7/` (les siennes, locales), `donnees/terrain-2026-12-18/20261218-151424/` (les nôtres).

## 1. Son code sur ses données : résultats reproduits

- `kraft_coeur.py` lit `kraft/origine/Range_Doppler_Processing.py`, en extrait `pulse_canceller` et `freq_process`
  par l'AST et les exécute **sans en changer un caractère**. Ses axes (distance, vitesse) sont recopiés et vérifiés
  contre son script exécuté (`python kraft/bis/kraft_coeur.py` → « axes identiques »).
- Sur ses 77 trames (MTI 2 impulsions, comme lui) : drone qui s'éloigne à ~7 m/s de 7 m à **~89 m** (trame 36,
  pic net), puis revient à −8 m/s. Niveau du drone au-dessus du bruit local : ~45 dB vers 20 m, ~30–36 dB vers
  40–60 m (trames 15–24).

![son code sur ses données](img/kraft-partie7-son-code.png)

- Défaut de son code, contourné sans le modifier : `pulse_canceller` crée ses matrices avec `np.empty` et ne
  remplit pas la dernière ligne (2 impulsions) ni les deux dernières (3 impulsions). Sur nos données, cette mémoire
  non initialisée contenait des NaN qui envahissaient toute l'image : `Kraft.trame()` met ces lignes à zéro entre
  ses deux fonctions.
- Son `imshow` étire l'image sur `linspace(dist.min(), dist.max())` : l'axe des distances est décalé d'environ une
  case (négligeable chez lui, 0,3 m ; ~1,2 m avec nos cases de 1,7 m). Nos analyses utilisent l'axe exact des
  cases FFT.

## 2. Le découpeur : nos captures continues → chirps

Notre rampe est triangulaire, continue, non déclenchée : 300 échantillons de montée, 300 de descente (0,6 MS/s,
500 µs). Une capture de 32768 échantillons contient ~54 montées qui commencent n'importe où.

1. Voie somme (voie 0 + voie 1, comme Kraft), ramenée à 0 Hz autour du ton.
2. La fréquence instantanée de la fuite est un créneau de ±600 Hz qui bascule à chaque changement de sens.
3. La demi-période est celle du PLL : **300,000 échantillons** (mesuré sur 6 faisceaux par ajustement libre). On ne
   cherche que le décalage, par moyenne circulaire des bascules (robuste aux faux fronts), puis médiane des écarts.
   Résultat sur les 7 faisceaux d'un balayage : 110 bascules retrouvées sur 110, écart RMS 1 à 1,8 échantillon.
4. Chaque montée devient un chirp : on saute 10 % (30 échantillons, comme Kraft), on garde 264 points. Matrice
   **54 chirps × 264 points** par faisceau. Config au format de Kraft : `config_kraft()` (PRI = 1 ms).
5. Sens : avec les **montées**, les échos fixes du champ vide sortent du côté des distances positives de sa
   formule ; avec les descentes, en miroir (vérifié sur la séquence a).

Résolution obtenue : distance 1,5 m (cases de 1,7 m), vitesse 0,28 m/s, vitesse max ±7,5 m/s.

## 3. Ce que montre le spectre (distance × angle × vitesse, en dB)

### Le « point à 12,3 m » est une raie parasite, pas un objet

- En fréquence, elle est à **±18,3 kHz autour du ton, au même niveau dans les montées et dans les descentes**. Un
  vrai écho change de côté entre montée et descente : celui-ci non. C'est donc un signal à fréquence fixe.
- Non synchronisée avec la rampe, sa phase tourne d'un chirp à l'autre : en distance-vitesse elle apparaît à
  **11,2 m, +2,70 m/s**, dans toutes les captures, à tous les angles, même dans le champ vide. Son harmonique
  (36,6 kHz) apparaît à **24,9 m, +6,97 m/s**. Le MTI ne peut pas les effacer : c'est l'explication du « pic MTI à
  12,3 m » (CLAUDE.md § 8).
- Le fond fixe (soustraction d'un champ vide) l'efface, puisqu'elle ne change pas.

![parasite et humain, son traitement sur nos données](img/kraft-sur-aeris-humain.png)

### Humains : vus à 10 et 20 m, pas à 40 m

Cartes moyennes d'une séquence, en dB au-dessus du champ vide f (même soir), chirps sommés (vitesse nulle) ou
chirps moins leur moyenne (ce qui bouge) :

| Séquence | Vitesse nulle | Ce qui bouge |
|---|---|---|
| c, humain 10 m, 0° | +9 dB à 7,8 m, 0° / +8° | +11 dB à 7,8 m, 0° |
| d, humain 20 m, 0° | +6 à +7 dB à 19,7–21,4 m, −8° | +8 à +9 dB à 19,7–21,4 m, −16° / −8° |
| e, humain 40 m, 0° | rien (< 2 dB) | rien |

Les distances sont ~2 m trop courtes avec le décalage de la FFT longue (`range_offset` + 0,7 m) : la constante de
distance du traitement par chirps reste à étalonner (≈ +2 m).

### Drone : pas au-dessus du champ vide

- g (30 m), h (45 m), k (stationnaire 20 m) : aucune case au-dessus de +3 dB près de la position annoncée, à 0° ou
  −8°. La zone à +7–10 dB à 19,7–21,4 m, −24° est aussi dans a, g et h : un écho du décor absent de f.
- m2 (approche 60 → 10 m à ~1 m/s) et l (allers-retours 15–25 m) : image distance × temps du surplus de puissance
  aux vitesses 0,4–3 m/s, sur 0° et −8°, avec et sans MTI : **aucune trajectoire**.

![m2 et l, distance × temps](img/aeris-m2-l-distance-temps.png)

- Taux de détection sur g, fausse alarme fixée à 0,1 % sur un autre champ vide : 0 % (FFT longue), 0 % (chirps,
  vitesse nulle), 6 % (chirps, ce qui bouge).

## 4. Conclusion

- Le traitement n'est pas seul en cause : **le drone n'est pas au-dessus du champ vide dans le signal enregistré**.
  L'humain (écho 10 à 20 dB plus fort) n'est déjà plus visible à 40 m.
- Écart de signal avec les données publiées de Kraft, ordre de grandeur : ampli +22 dB ; intégration cohérente
  256 chirps × 1079 points (276 000 échantillons) contre 54 × 264 (14 000) par faisceau, soit ~13 dB ; total
  ~35 dB, en partie repris par la distance (30 m contre 89 m : +19 dB).
- Pistes, par ordre de coût :
  1. Utiliser aussi les descentes (×2 en échantillons, +3 dB) et plusieurs lectures par faisceau (intégration).
  2. Faisceau fixe sur le drone (comme Kraft) avec des captures longues : +10 dB et plus.
  3. Ampli d'émission (+22 dB) ; Kraft voyait déjà le drone à ~100 m sans lui, avec sa forme d'onde et 256 chirps.
  4. Sa forme d'onde (dent de scie déclenchée, 500 MHz, 4 MS/s) : source « Phaser déclenché », au banc.

Scripts d'analyse : refaits à la demande à partir de `kraft_coeur.py` et `decoupeur.py` (cartes distance × angle
par séquence, comparaison au champ vide f, z-scores, images distance × temps).
