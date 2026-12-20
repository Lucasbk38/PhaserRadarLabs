# Phase D : options pour une source « Phaser déclenché » (TDD) dans le serveur — À VALIDER

**Rien n'est codé.** Ce document propose 3 options et une recommandation ; j'attends ton accord avant d'écrire une
ligne. À trancher de préférence **après le banc** (phase B) : s'il montre que le gain RX suffit, la source TDD
devient moins urgente.

## Le besoin

Pouvoir mesurer avec **sa** forme d'onde (dent de scie 300 µs déclenchée par TDD, 4 MS/s, 500 MHz, 256 chirps)
**dans notre serveur et notre page**, avec nos traitements (MTI, cohérent) et le sien, en balayage ou faisceau fixe,
et que la même chose tourne en simulation, en rejeu et sur le terrain (exigence « applicable au terrain »).

## Ce qui existe

- Une source = un objet `core.Radar` (Pluto + Phaser) ; le serveur (`Scanner`) pointe le faisceau puis appelle
  `radar.sdr.rx()`. Le simulateur (`sources/simu`) et le rejeu (`sources/rejeu.py`) sont de **faux `Radar`** : le
  moteur ne voit pas la différence. C'est ce qui rend « le même code » possible aujourd'hui.
- Les traitements travaillent déjà sur des **chirps** : `traitements/rd.py` (`mti_rampes`), `traitements/coherent.py`
  (découpage des montées de notre triangle), `kraft/bis/decoupeur.py`, `kraft/bis/kraft_coeur.py` (son code).
- `sources/phaser.py` : forme d'onde codée en dur (`continuous_triangular`, `tx_trig_en = 0`, `sample_rate = 600e3`
  constante de module, utilisée par les grilles de distance). `sources/tdd_reset.py` sait désarmer le TDD.
- `kraft/bis/acquisition_kraft.py` : sa forme d'onde sur notre matériel, **hors serveur** (phase B).

## Options

### Option 1 : un réglage « forme d'onde » dans la source Phaser actuelle (recommandée)

- `sources/phaser.py` gagne un réglage `forme_onde` : `"continue"` (actuel, par défaut, inchangé) ou `"declenchee"`
  (sa configuration : TDD, `single_sawtooth_burst`, `tx_trig_en = 1`, 4 MS/s). Une config de la page, par ex.
  « cornet declenche », le choisit ; « drone » et « cornet coherent » ne bougent pas.
- Une seule fonction nouvelle, `chirps(capture, méta) → matrice chirps × échantillons` : pour la forme continue,
  le découpage qui existe ; pour la forme déclenchée, un simple découpage par période (PRI 0,5 ms). MTI, cohérent et
  Kraft prennent cette matrice.
- Enregistreur : inchangé (il écrit les IQ bruts + les méta, dont la forme d'onde) → **le rejeu marche tout seul**.
  Simulateur : il apprend à produire des rafales déclenchées (même scène, autre forme d'onde).
- Coût : petit à moyen (~2–3 jours avec tests). `sample_rate` devient un réglage au lieu d'une constante : c'est le
  point délicat (grilles, `n_samples`, tests `t_fin.py` à garder à 99/101).
- Risque : `server.py` grossit encore (l'étape 3, traitement sorti du serveur, n'est pas faite).

### Option 2 : d'abord l'interface Source / Trame (étapes 2 et 3 de l'architecture validée), puis la source TDD

- On fait ce qui était prévu au § 5 de `CLAUDE.md` : `Source.capturer(angle, réglages) → Trame`, traitement sorti
  de `server.py` (`traitements/aeris.py`, test avant/après identique), puis une classe `PhaserDeclenche` à côté de
  `Phaser`, `Scene`, `RejeuAeris`, `RejeuKraft`.
- Le plus propre, et la cible de toute façon.
- Coût : grand (~1–2 semaines) **avant** le premier gain mesurable sur le terrain ; risque de régression sur un
  serveur qui marche (2 600 lignes).

### Option 3 : rester hors du serveur

- On garde `acquisition_kraft.py` (Pi) + rejeu et rendu hors ligne (`voir_comparaison.py`, `lancer_kraft.py`).
- Coût : nul, déjà prêt.
- Mais : pas de page en direct, pas de balayage, deux chaînes de code. **Contraire à l'exigence « même code, même
  page sur le terrain »** : acceptable seulement pour la phase C (mesure de comparaison), pas comme solution.

## Recommandation

**Option 3 pour les phases B et C (c'est déjà prêt), puis option 1 si le banc et le terrain montrent que sa forme
d'onde apporte des dB.** L'option 1 est faite de façon à être la première brique de l'option 2 : la fonction
`chirps()` *est* la « Trame » de l'architecture validée, sous sa forme minimale ; on la sortira de `server.py` à
l'étape 3.

Si le banc montre que **le gain RX seul** comble l'écart : ni l'option 1 ni l'option 2 ne sont urgentes ; on règle le
gain dans « cornet coherent » (après accord) et on reprend l'architecture dans l'ordre prévu.

## Questions pour toi

1. D'accord pour l'option 1 (après le banc) ? Ou préfères-tu faire l'option 2 d'abord ?
2. En mode déclenché, garder le **balayage** (7 faisceaux × ~0,2–0,3 s, soit ~2 s par balayage) ou commencer en
   **faisceau fixe** comme lui ?
3. Bande : sa valeur (500 MHz, cases de 0,3 m) ou la nôtre (100 MHz) en mode déclenché ?
