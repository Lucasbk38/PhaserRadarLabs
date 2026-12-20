# Phase A : nos mesures du 2026-12-18 passées dans tous les traitements (2026-12-20)

Question posée : ses mesures + son algo marchent, ses mesures + notre algo marchent, nos mesures + nos algos
marchent à peine (humain) ou pas (drone). **Le problème vient-il de la mesure ou du traitement ?**

Scripts (dans `kraft/bis/`, aucun changement dans `radar/` ni dans `kraft/origine/`) :

| Script | Rôle | Figure |
|---|---|---|
| `nos_donnees.py` | A1 et A2 : nos séquences passées dans 6 traitements | `img/nos-donnees-drone.png`, `img/nos-donnees-humain.png` |
| `bilan_mesure.py` | A3 : niveaux, fuite, bruit, fond, comparés à ses données | `img/bilan-mesure.png` |
| `acquisition_kraft.py` | préparation de la phase B : sa forme d'onde sur notre matériel | — |

```bash
python kraft/bis/nos_donnees.py donnees/terrain-2026-12-18/20261218-151424 CACHE.npz rapports/dev/img
python kraft/bis/bilan_mesure.py donnees/terrain-2026-12-18/20261218-151424 rapports/dev/img/bilan-mesure.png
```

## Traitements comparés

`kraft` (son `pulse_canceller` + `freq_process`, importés de `origine/`, sur nos captures découpées en chirps),
`mti` (notre `rd.mti_profile`), `spectre` (FFT longue du serveur), `coherent` (chirps alignés + fond complexe),
et `kraft+fond`, `mti+fond` (les mêmes, moins le fond du champ vide f, comme le fond MTI du serveur). Niveau =
dB au-dessus du bruit CFAR (CA, garde 2 m, référence 6 m), fenêtre [R−4 m, R+2 m] autour de la distance annoncée,
angles ±8°, témoin = même fenêtre dans f (champ vide).

## A1 : drone (g 30 m, h 45 m, i2 60 m, k 20 m)

**Aucun traitement ne fait sortir le drone.**

- La raie parasite à 18,3 kHz (voir `kraft-decoupage.md`) domine `kraft` et `mti` vers 11 m et 25 m, **f compris**.
- `k` en cohérent : 39 % des balayages au-dessus de 10 dB, mais le pic est à 21,5 m, de −24° à +8°, au même endroit
  dans g, h, l et m2 : c'est un **artefact du fond f** (quelque chose bougeait à 21,5 m pendant f), pas le drone.
- `i2` en `mti+fond` : médiane 6,0 dB, 12 % des balayages au-dessus de 10 dB, contre 2,7 dB et 0 % pour le témoin.
  Faible, **non concluant**.

## A2 : humain (c 10 m, d 20 m, e 40 m)

- **Seul le cohérent le voit.** d en cohérent : 13,1 dB en médiane, 87 % des balayages (témoin 0 %), à 17,5–18 m,
  0° et +8°, propre à d. c à 10 m : net partout. e : traînée vers 38 m en cohérent seulement.
- `kraft`, `mti` et leurs versions `+fond` : rien de net à 20 et 40 m. Normal : un humain **debout** bouge peu, un
  MTI 2 impulsions l'efface presque (comme le drone stationnaire chez Kraft [05:01]).
- `spectre` (le serveur actuel) : rien au-delà de 10 m.

## A3 : la mesure elle-même

| | Kraft (partie 7) | Nous (2026-12-18) |
|---|---|---|
| Fuite / bruit | 36,6 dB | 69,4 dB |
| Fluctuation du fond au-delà de 25 m, rapportée au bruit attendu | > 20 dB partout, même à 150–190 m | **0,8–2 dB** (+9 dB à 5–15 m : fouillis) |
| Échos par case (puissance moyenne) | jusqu'à 180 m, 20 à 40 dB au-dessus du plancher | bruit plat (~ −72 dBFS) au-delà de ~30 m, bosses à 47 et 60 m |
| Échelle ADC | crête +8,6 dBFS : non comparable | crête −3,5 dBFS |

Lecture :

1. **Au-delà de 25 m, nos mesures sont limitées par le bruit** : le fond ne fluctue pas plus que le bruit
   thermique attendu. Aucun traitement ne peut sortir un écho qui n'est pas au-dessus de ce bruit : **il faut plus
   de signal (ou moins de bruit) à la mesure**.
2. Chez lui, le « plancher » est fait d'échos du décor qui se répètent d'un chirp à l'autre ; son MTI les retire,
   d'où sa portée. Chez nous il n'y a rien à retirer : c'est du vrai bruit.
3. Notre fuite est 33 dB plus haute que la sienne par rapport au bruit : la fuite (TX → RX) occupe la dynamique.

Même matériel que lui : GPIO `tx_sw=0`, `vctrl` 1/1, TX2 à 0 dB, amplitude 2¹⁴, LO 12 GHz. **Ce qui diffère** :

| | Kraft | Nous | Effet attendu |
|---|---|---|---|
| Forme d'onde | dent de scie 300 µs déclenchée (TDD) | triangle continu 500 µs | fuite, cohérence d'un chirp à l'autre |
| Bande / échantillonnage | 500 MHz, 4 MS/s | 100 MHz, 0,6 MS/s | cases 5× plus fines chez lui : moins de bruit par case |
| **Gain RX Pluto** | **60 dB** | **45 dB** | à 45 dB, le bruit propre de la Pluto peut dominer le bruit de l'antenne |
| Chirps intégrés | 256 | 54–109 par faisceau | +4 à +7 dB pour lui |
| Ampli | HMC451 dans ses données (+22 dB) ; drone vu à ~100 m sans | aucun | |

## Conclusion et suite

- **Traitement** : le cohérent est le meilleur des nôtres sur l'humain (seul à voir 20 m). Garder le cohérent ; le
  MTI seul ne convient pas à une cible quasi immobile.
- **Mesure** : c'est elle qui limite au-delà de 25 m. Premier suspect, le moins cher à tester : **le gain RX
  (45 contre 60 dB)**, puis la forme d'onde (sa dent de scie TDD), puis la bande.
- Phase B (banc, matériel requis) : `rapports/protocole-banc-kraft.md`. Phase C (terrain) :
  `rapports/protocole-terrain-kraft.md`. Phase D (architecture, accord requis) : `rapports/dev/options-source-tdd.md`.
