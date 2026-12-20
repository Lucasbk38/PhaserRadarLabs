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

## Pourquoi des résultats si différents, et quoi changer en matériel (2026-12-20)

Par ordre d'importance :

1. **Ses données publiées sont prises avec l'ampli HMC451 (≈ +22 dB à l'émission).** Chez lui, le décor ressort de
   20 à 40 dB au-dessus du plancher jusqu'à 180 m ; chez nous, bruit dès 30 m. C'est la plus grosse différence
   chiffrée entre ses données et les nôtres. Ce n'est **pas** la raison de sa portée (sans ampli, il voit déjà un
   drone **en mouvement** à ~100 m), mais nos comparaisons sont faites contre ses données avec ampli.
2. **Sa cible bouge, les nôtres non.** Son MTI sépare le drone du décor par la vitesse. Un humain debout ou un drone
   stationnaire doit sortir du bruit tout seul, par différence avec un fond enregistré : c'est de la physique, pas du
   traitement, et c'est notre priorité.
3. **La fuite TX → RX fixe notre gain.** La fuite seule met déjà la crête ADC à −3,7 dBFS : le gain RX est bloqué à
   45 dB (lui 60) ; plus haut, l'ADC sature sur la fuite, pas sur les échos (l'équipe avait déjà vu, avec son
   `Range_Doppler_Plot.py` en intérieur, ~70 % des échantillons saturés à 60 dB). À vérifier au banc : si à 45 dB le
   bruit propre de la Pluto domine, la fuite nous coûte directement des dB.
4. **Raie parasite à 18,3 kHz** : notre chaîne (alimentation, horloge ou USB), masque 11 et 25 m partout.
5. Mineur, réglage : ~24 ms de signal utile intégré par faisceau contre 69 ms chez lui (≈ 4,6 dB) ; montées seules.

Ce n'est **pas** le traitement : nos traitements font presque aussi bien que le sien sur ses données (MTI 93 % contre
100 %) ; aucun, le sien compris, n'y arrive sur nos données au-delà de 25 m.

**À changer en matériel, dans cet ordre :**

1. **Isoler mieux l'émission de la réception.** Attention : le 2026-12-18, des mousses isolantes étaient **déjà**
   posées entre le cornet et le réseau pendant tout l'enregistrement (`rapports/terrain-2026-12-18.md` § 1) ; la fuite
   mesurée ici est donc celle **avec** ces mousses. Il faut plus : cornet TX écarté de plusieurs dizaines de cm de
   l'antenne RX (support séparé, sur le côté), et un vrai absorbant hyperfréquence bande X à la place des mousses
   isolantes (leur effet à 10 GHz n'a pas été mesuré, à confirmer). But : baisser la fuite pour monter le gain RX
   vers 60 dB. C'est ce qui débloque le reste.
2. **Ampli d'émission** type HMC451 (+22 dB, ~100 mW). Sans l'isolation, il sert peu : la fuite monte de 22 dB aussi
   et oblige à baisser le gain RX d'autant. Vérifier la réglementation d'émission.
3. **Supprimer la raie parasite** : alimentation séparée et propre du Phaser, câble USB court blindé avec ferrites.
   Critère : 11 et 25 m disparaissent sur un champ vide.

Limites : le classement « ampli » contre « gain bloqué par la fuite » est déduit des données, pas mesuré ; et même
avec tout ça, un drone stationnaire restera plus dur à voir que son drone en mouvement.
