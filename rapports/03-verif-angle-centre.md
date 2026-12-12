# 03 — Vérification de la chaîne d'angle radar → caméra (« centre à 93° au lieu de 0 »)

Date : 2026-12-12. Mesures en lecture seule (GET /api/config, /api/stream 40 s ; pont en `--dry-run --config ""` 25 s). Rien n'a été modifié dans le dépôt, sur le Pi ou sur la Pluto, rien n'a été envoyé en UDP.

## Conclusion

1. **Cause la plus probable : une convention mal lue, pas un bug.** Dans la spec caméra, θ est mesuré depuis le zénith : **θ = 0° = vertical, θ = 90° = horizon, droit devant**. Le pont envoie θ = 90 − (offset + sign·angle_radar) (`zr30_bridge.py` l. 103-109). Une cible droit devant (angle radar 0°) sort donc à **θ = 90**, jamais à 0. **θ = 93 correspond à un angle radar d'environ −3°**, soit 3° de dépointage, pas 93°.
2. **Un vrai décalage du zéro radar est possible, mais non mesuré aujourd'hui.** Le rapport 02 donne des biais de −7° à −15° (humain annoncé à 0° vu à −12/−15° ; personne à 45° à gauche vue à −52°). Un −3° lu sur la caméra est cohérent avec cela, mais ce n'est pas une mesure du zéro. Pour le corriger, il faut un repère connu (voir « Correction proposée »).
3. **Question ouverte qui change tout : l'orientation de montage.** Tous les essais précédents (personne à gauche = angle négatif, humain à 0° en extérieur) étaient en balayage **horizontal**. Si le radar est toujours monté à l'horizontale, le pont par défaut (`--axis elevation`) transforme gauche/droite en haut/bas : il faut alors `--axis azimuth`. Cela ne peut pas se voir depuis le Mac.
4. **Pas de bug dans `to_message`** (hypothèse 4 écartée, table ci-dessous).

## Preuves

### H1 : convention (confirmée)

- Spec (section 3) : « θ = 0° : à la verticale. θ = 90° : à l'horizontale », « élévation → θ = 90° − élévation ».
- Sortie réelle de `to_message(5.0, angle, …)` (script exécuté avec le Python du Mac, offset 0, sign 1) :

| angle radar | −60 | −25 | −12 | **−3** | **0** | +3 | +20 | +60 |
|---|---|---|---|---|---|---|---|---|
| `--axis elevation` : θ | hors champ (150) | 115 | 102 | **93** | **90** | 87 | 70 | 30 |
| `--axis azimuth` : (θ, φ) | (90, 60) | (90, 25) | (90, 12) | **(90, 3)** | **(90, 0)** | (90, −3) | (90, −20) | (90, −60) |

- Le README (l. 144) annonce « cible simulée à 20° → θ = 70 » : identique à la table.
- La caméra n'accepte que θ ∈ [0, 115] : en mode élévation, tout angle radar < −25° est ignoré (message « hors du champ », vu à −60° pendant le dry-run).

### H4 : bug dans la conversion (écartée)

`to_message` : `ang = offset + sign·angle` ; élévation : θ = 90 − ang ; azimut : φ = −ang, θ = 90 − `--elevation`. La table ci-dessus est conforme à la spec (φ positif à gauche, radar négatif = gauche). L'affinage `Tracker.best` est une moyenne pondérée en puissance sur ±6° et ±0,3 m autour du pic : sans biais pour un faisceau symétrique (léger biais possible si une fuite plus forte d'un côté est incluse, de l'ordre du degré, non quantifié).

### H2 : décalage réel de l'angle 0 du radar (possible, non mesurable aujourd'hui)

Chaîne de pointage (code lu) : `Radar.phase_diff(a) = 360·0.014·sin(a)·f_c/c` avec f_c = 12,0 + 0,25 − 2,1 = 10,15 GHz (`fmcw_core.py` l. 93-97) ; la phase de l'élément ch est `rint(Δ·ch / pas) · pas + pcal[ch]` (`server.py` l. 96-98, table RAM), `pcal` = `phase_cal_val.pkl`. À 0°, Δ = 0 : le faisceau pointe sur la direction où la calibration a mis les éléments en phase, c'est-à-dire **la direction du HB100 pendant la calibration** (10,43 GHz, « dans l'axe »). Un HB100 mal aligné de δ déplacerait donc le 0° radar de δ ; cela ne peut pas être vérifié avec les fichiers. Le signe (négatif = gauche) n'est pas déductible du code seul (inversion de spectre du LO haut, convention ADAR1000) ; il n'a été vérifié qu'expérimentalement (rapport 02).

Valeurs de `pcal` : [0, −14,1, −64,7, −73,1, 104,1, 98,4, 73,1, 120,9]°. La pente par élément est −27°/élément sur les éléments 0-3 et +2,5°/élément sur 4-7 : une erreur de pointage du HB100 donnerait la même pente sur les deux moitiés, donc ces valeurs relèvent plutôt de différences matérielles de chemin. Je ne les retiens pas comme cause (l'ajustement sur 8 éléments donne −3,7° « équivalent », coïncidence non discriminante).

**Mesures d'aujourd'hui : elles ne testent pas le zéro.** Flux de 40 s : 567 pas, 8 balayages, 61 angles de −60° à +60° par 2°, réglages actuels : `rx_gain 31, tx_gain 0, elem_gain 127, taper Blackman, biais CFAR 7`. Presque toutes les détections sont à **r ≈ 0,86 m** (juste au-dessus de `min_range` 0,8 m) à presque tous les angles, entre −35 et −60 dB : fuite TX→RX ou fouillis du banc, pas une cible. Les plus fortes : +32° (1,15 m, −34,9 dB), +36° (1,02 m, −35,4), +28° (−36,7), +26° (−37,1), +38° (0,86 m, −38). La fuite augmente vers +60° (CLAUDE.md). Le pont en dry-run a envoyé θ = 52 à 72 (angle radar +18° à +38°) à 0,8-1,15 m, c'est-à-dire qu'il suit cette fuite et pas une cible. Il n'y a pas de cible à un angle connu : ni le flux ni le dry-run ne confirment ni n'infirment un décalage du zéro.

### H3 : mauvais axe (non tranchable depuis le Mac)

Les essais sur le banc ont tous été faits en balayage horizontal (négatif = gauche). Le pont par défaut suppose un balayage vertical (README l. 105). En mode élévation, une cible à 20° à droite part en θ = 70 (« 20° au-dessus de l'horizon »), pas en φ = −20°. Le processus pont de Lucas (PID 18459, lancé sans option) est en `--axis elevation --sign 1 --offset 0` ; je n'y ai pas touché.

## Correction proposée (non appliquée)

1. **Décider l'axe.** Radar monté à l'horizontale : relancer le pont avec `--axis azimuth` (φ = −angle, θ = 90 − `--elevation`, défaut 0 donc θ = 90). Radar monté à la verticale : `--axis elevation` (défaut) ; vérifier le signe en levant une cible réfléchissante : θ doit diminuer, sinon ajouter `--sign -1`.
2. **Mesurer le zéro.** Placer une cible (réflecteur ou personne) à un angle 0° mesuré au mètre/rapporteur, à 2-3 m, la regarder dans le B-scan et noter l'angle du pic a0 (le rapport 02 a observé −12 à −15° en extérieur à 3 m).
3. **Corriger avec `--offset`.** Le code calcule `offset + sign·angle`, donc `--offset = −a0` : si le centre se lit à −3°, `--offset 3` ; en extérieur avec a0 = −13°, `--offset 13`. Exemple : `python3 web_scan/zr30_bridge.py --axis azimuth --offset 3` (ajouter `--dry-run` pour vérifier que la cible à 0° sort en φ ≈ 0, θ = 90 avant d'envoyer).
4. Solution plus propre à terme : retoucher l'alignement mécanique ou refaire la calibration de phase avec le HB100 mesuré à 0°, au lieu de compenser dans le pont.

## Commandes exécutées

- `curl -s http://phaser.local:8080/api/config` (GET) ; `curl -s -N -m 40 http://phaser.local:8080/api/stream` (GET, 1 Mo).
- `/Users/lucasbk38/miniforge3/envs/phaser/bin/python web_scan/zr30_bridge.py --dry-run --config "" --run-for 25` : 95 messages simulés, aucun envoi, aucun POST.
- Script Python local (`to_message` sur 8 angles, lecture de `phase_cal_val.pkl`, analyse du flux).
