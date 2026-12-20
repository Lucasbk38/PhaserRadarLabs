# Protocole de banc : sa mesure contre la nôtre, même cible (phase B)

But : savoir **ce qui, dans la mesure, nous coûte des dB** par rapport à Jon Kraft (bilan : `dev/phase-a-mesure.md`).
Au-delà de 25 m nous sommes limités par le bruit : on cherche le réglage qui monte le rapport signal sur bruit
d'une cible connue. Premier suspect, le moins cher : le **gain RX de la Pluto** (nous 45 dB, lui 60 dB).

Durée : environ 1 h 30. Personne : 1 au PC + 1 pour placer la cible.

## 0. Matériel

- Radar (Phaser + Pluto sur l'USB du Pi), cornet comme le 2026-12-18, PC FOND015 relié au Pi.
- Cible connue : plaque métallique (≥ 30 × 30 cm) ou coin réflecteur, sur un support non métallique, à **5 m** puis
  **15 m** dans l'axe (0°). Mètre ruban. Couloir ou extérieur dégagé ; **noter ce qu'il y a derrière la cible**.
- Pas d'ampli pour ce banc (mêmes conditions que nos mesures).

Vérifications au début :

```powershell
ping 169.254.15.234                                   # le Pi répond
ssh analog@169.254.15.234 "pgrep -af server.py; pgrep -af python3"   # rien ne tourne (sinon : à qui est-ce ? ne pas l'arrêter si ce n'est pas à nous)
```

## 1. Notre forme d'onde, balayage du gain RX (environ 30 min)

```powershell
.\windows\radar.ps1 --serveur --serveur-args "--record ~/aeris_rec"
```

Repères (dans un second PowerShell, comme sur le terrain ; le premier mot est le nom de la séquence) :

```powershell
function repere($t) { Invoke-RestMethod -Method Post -Uri "http://169.254.15.234:8080/api/mark" -ContentType "application/json; charset=utf-8" -Body ([Text.Encoding]::UTF8.GetBytes((@{text=$t} | ConvertTo-Json))) }
```

Dans la page :

1. config **« cornet coherent »** (gain automatique coupé) ; **faisceau fixe**, angle 0° ;
2. **sans cible** (rien dans l'axe) : `repere "f debut"`, 30 s, `repere "f fin"` ;
3. cible à **5 m** ; pour chaque gain RX 30, 40, 45, 50, 55, 60, 65, 70 dB (curseur RX) : attendre 3 s,
   `repere "G30 debut"`, 20 s, `repere "G30 fin"` (puis `G40`, …). **Noter la crête ADC affichée** à chaque gain :
   « SATURATION » au-delà de −1 dBFS (la fuite sature) : garder la séquence mais le noter. Noter aussi le niveau de
   la plaque au-dessus du seuil (B-scan de la page) ;
4. cible à **15 m** : refaire le vide (`f15 debut` / `f15 fin`) puis les gains 45, 55, 60, 65 (`H45`, …).
   Une séquence ratée : `repere "G50 annule"`, puis la refaire.

Ctrl-C dans `radar.ps1` (il arrête aussi le serveur du Pi). Rapatrier :

```powershell
scp -r analog@169.254.15.234:~/aeris_rec .\aeris_rec
```

## 2. Sa forme d'onde (environ 30 min)

Serveur **arrêté** (étape 1 finie). Copier le script et lancer, **sur le Pi**, depuis le dossier des `.pkl` :

```powershell
scp kraft/bis/acquisition_kraft.py analog@169.254.15.234:aeris_scan/
ssh analog@169.254.15.234
```

```bash
cd ~/aeris_scan/radar/calibration
# sans cible, puis cible à 5 m, au gain de Kraft (60) puis au nôtre (45) ; ~30 s par fichier
MPLBACKEND=Agg python3 ~/aeris_scan/acquisition_kraft.py --trames 40 --rx-gain 60 --sortie ~/aeris_scan/enregistrements --nom vide_g60
MPLBACKEND=Agg python3 ~/aeris_scan/acquisition_kraft.py --trames 40 --rx-gain 60 --sortie ~/aeris_scan/enregistrements --nom plaque5m_g60
MPLBACKEND=Agg python3 ~/aeris_scan/acquisition_kraft.py --trames 40 --rx-gain 45 --sortie ~/aeris_scan/enregistrements --nom plaque5m_g45
# cible à 15 m
MPLBACKEND=Agg python3 ~/aeris_scan/acquisition_kraft.py --trames 40 --rx-gain 60 --sortie ~/aeris_scan/enregistrements --nom plaque15m_g60
# quelqu'un qui marche lentement de 5 à 20 m dans l'axe (son MTI doit le montrer)
MPLBACKEND=Agg python3 ~/aeris_scan/acquisition_kraft.py --trames 77 --rx-gain 60 --sortie ~/aeris_scan/enregistrements --nom marche_g60
```

- Chaque fichier : `NOM_<date>_4MSPS_500M_300u_256.npy` (≈ 180 Mo pour 40 trames) + `_config.npy`.
- Le script **désarme le TDD à la fin** (message `enregistré : ...`). S'il est interrompu (Ctrl-C ou erreur),
  lancer à la main : `python3 ~/aeris_scan/radar/sources/tdd_reset.py`, sinon le serveur ne lit plus rien.
- LO = 12,0001 GHz (sous la limite de 12,55 GHz).

Rapatrier : `scp -r analog@169.254.15.234:~/aeris_scan/enregistrements .\enregistrements_kraft`, puis
vider le Pi si la carte SD est pleine.

## 3. Temps de traitement sur le Pi (5 min)

Serveur relancé avec « cornet coherent », case **Cohérent** cochée, balayage normal : noter la cadence affichée
(balayages/s) avec et sans la case. Sur le PC : 6,7 ms par capture.

## 4. Analyse (sur le PC, sans matériel)

Environnement : `E=~/miniforge3/envs/phaser; export PATH="$E:$E/Library/bin:$PATH"; export PYTHONIOENCODING=utf-8`.

```bash
# notre forme d'onde : fuite, bruit, fond par séquence (une par gain), comparés à un de ses fichiers
for s in f G30 G40 G45 G50 G55 G60 G65 G70; do
  SEQ=$s KRAFT_NPY=enregistrements_kraft/vide_g60_..._256.npy python kraft/bis/bilan_mesure.py aeris_rec/<date-heure>
done
# sa forme d'onde : son rendu, avec son code
KRAFT_NPY=enregistrements_kraft/marche_g60_..._256.npy python kraft/bis/voir_comparaison.py
```

À regarder :

| Question | Où | Réponse attendue |
|---|---|---|
| Le gain RX limite-t-il ? | bruit par case selon le gain (sans cible) | le bruit monte d'1 dB par dB de gain tant que l'antenne domine ; s'il monte de moins, la Pluto domine et **plus de gain aide** |
| Quel gain garder ? | niveau de la plaque et crête ADC notés à l'étape 1 | le plus haut gain sans saturer la fuite |
| Sa forme d'onde fait-elle mieux, à même gain ? | « bruit par case » et fond de `plaque5m_g45` (côté Kraft du bilan) contre `G45` | écart en dB = gain de sa forme d'onde (bande, déclenchement, 256 chirps) ; le niveau de la plaque elle-même se lit sur la figure de `voir_comparaison.py` |
| Sa fuite est-elle plus basse ? | « fuite / bruit » des deux | lui 36,6 dB (ses données), nous 69,4 dB |

Puis : écrire `rapports/dev/banc-kraft.md` (tableau des dB par gain et par forme d'onde) et choisir les
réglages de la phase C (`protocole-terrain-kraft.md`).
