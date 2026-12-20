# Protocole terrain : mêmes scènes, sa mesure puis la nôtre (phase C)

But : sur les **mêmes scènes**, enregistrer avec **sa** méthode (faisceau fixe 0°, dent de scie déclenchée TDD,
256 chirps, `kraft/bis/acquisition_kraft.py`) et avec **la nôtre** (serveur, config « cornet coherent »), puis
rejouer les deux enregistrements dans les trois traitements (Kraft, notre MTI, cohérent). On saura alors si
l'écart vient de la mesure ou du traitement, cible réelle à l'appui.

Prérequis : banc fait (`protocole-banc-kraft.md`), gain RX retenu (noté **G** ci-dessous ; sans banc : G = 60 et
refaire `f` et `d` à 45 pour comparer). Bases du terrain (montage, horloge, repères) : `protocole-enregistrement-terrain.md`.

## 0. Préparation

- Même lieu que le 2026-12-18 si possible. Marquer au sol, **dans l'axe 0°**, 10, 20, 30, 40, 45, 60 m (mètre ruban
  ou télémètre) : la même position sert aux deux méthodes.
- Personne ne bouge dans le champ pendant les champs vides (le 18/12, un mouvement à 21,5 m pendant `f` a pollué
  tout le cohérent).
- Si G ≠ 45 : dans la page, charger « cornet coherent », mettre RX = G, **enregistrer sous « cornet coherent gG »**
  (ne pas modifier « drone » ni « cornet coherent »).

## 1. Notre méthode (environ 25 min)

```powershell
.\windows\radar.ps1 --serveur --serveur-args "--record ~/aeris_rec"
function repere($t) { Invoke-RestMethod -Method Post -Uri "http://169.254.15.234:8080/api/mark" -ContentType "application/json; charset=utf-8" -Body ([Text.Encoding]::UTF8.GetBytes((@{text=$t} | ConvertTo-Json))) }
```

Config « cornet coherent » (ou « … gG »), **balayage normal** (−24 à +24°, pas de 8° : 7 faisceaux, comme le 18/12).
Pour chaque ligne : `repere "<nom> debut"`, durée, `repere "<nom> fin"`. **Mêmes noms que le 18/12** : les
scripts d'analyse les attendent tous (`kraft/bis/nos_donnees.py`).

| Nom | Scène | Durée |
|---|---|---|
| `f` | champ vide | 45 s |
| `c` | humain debout à 10 m, 0° | 30 s |
| `d` | humain debout à 20 m, 0° | 30 s |
| `e` | humain debout à 40 m, 0° | 30 s |
| `k` | drone stationnaire 20 m, 0°, altitude 3 m | 30 s |
| `g` | drone stationnaire 30 m, 0°, 3,7 m | 45 s |
| `h` | drone stationnaire 45 m, 0°, 3,7 m | 45 s |
| `i2` | drone stationnaire 60 m, 0°, 3,7 m | 45 s |
| `l` | drone allers-retours 15 ↔ 25 m dans l'axe | 45 s |
| `m2` | drone approche 60 → 10 m dans l'axe, ~1 m/s | 50 s |
| `n` | drone va-et-vient latéral ±20° sur une ligne à 20 m | 45 s |
| `f2` | champ vide (contrôle de dérive) | 45 s |

Ctrl-C dans `radar.ps1`.

## 2. Sa méthode (environ 30 min)

Serveur arrêté. `scp kraft/bis/acquisition_kraft.py analog@169.254.15.234:aeris_scan/` (une fois), puis sur le Pi :

```bash
cd ~/aeris_scan/radar/calibration
acq() { MPLBACKEND=Agg python3 ~/aeris_scan/acquisition_kraft.py --rx-gain 60 --sortie ~/aeris_scan/enregistrements_terrain "$@"; }
acq --trames 40 --nom f_vide
acq --trames 40 --nom c_humain10
acq --trames 40 --nom d_humain20
acq --trames 40 --nom e_humain40
acq --trames 40 --nom k_drone20
acq --trames 40 --nom g_drone30
acq --trames 40 --nom h_drone45
acq --trames 40 --nom i2_drone60
acq --trames 77 --nom l_allers_retours
acq --trames 77 --nom m2_approche
acq --trames 40 --nom f2_vide
```

- `--rx-gain 60` : son réglage (on compare sa méthode entière). Ajouter `d_humain20_gG` à G si G ≠ 60.
- Lancer quand la cible est en place (drone déjà en vol stationnaire) ; noter la durée réelle d'un fichier (mesurée au banc).
- Faisceau fixe 0° : pas de `n` (latéral) pour lui.
- 40 trames ≈ 180 Mo : prévoir ~3 Go sur la carte SD du Pi (`df -h ~`).
- S'il est interrompu : `python3 ~/aeris_scan/radar/sources/tdd_reset.py` avant de relancer le serveur.

## 3. Rapatrier

```powershell
scp -r analog@169.254.15.234:~/aeris_rec .\aeris_rec
scp -r analog@169.254.15.234:~/aeris_scan/enregistrements_terrain .\enregistrements_terrain
```

Hors Git (trop gros, dépôt public) : clé USB, avec `NOTES.md` (heure, météo, drone, ce qu'il y avait derrière).

## 4. Rejeu et analyse (PC, sans matériel)

Notre enregistrement dans la page (mêmes commande et serveur que sur le terrain) : copier `aeris_rec\<date-heure>`
dans `donnees\terrain-AAAA-MM-JJ\` (ne pas le commiter sans regarder sa taille), puis :

```powershell
.\windows\radar.ps1 --local --rejeu terrain-AAAA-MM-JJ --sequence g --config "cornet coherent"
```

Les trois traitements sur nos séquences, et les siens sur ses fichiers :

```bash
mkdir -p rapports/dev/img/terrain-AAAA-MM-JJ   # pas dans img/ : écraserait les figures du 18/12 (titre « 2026-12-18 » en dur)
python kraft/bis/nos_donnees.py donnees/terrain-AAAA-MM-JJ/<date-heure> cache-terrain-AAAA-MM-JJ.npz rapports/dev/img/terrain-AAAA-MM-JJ
SEQ=f KRAFT_NPY=enregistrements_terrain/f_vide_..._256.npy python kraft/bis/bilan_mesure.py donnees/terrain-AAAA-MM-JJ/<date-heure>
KRAFT_NPY=enregistrements_terrain/m2_approche_..._256.npy python kraft/bis/voir_comparaison.py
KRAFT_NPY=enregistrements_terrain/m2_approche_..._256.npy python kraft/bis/comparaison_kraft.py
```

À regarder :

| Question | Réponse |
|---|---|
| Sa méthode voit-elle le drone en mouvement (`m2`, `l`) au-delà de 30 m sur **notre** matériel ? | oui : notre matériel suffit, c'est notre forme d'onde ; non : matériel ou réglage (gain, antenne) |
| Notre MTI et notre cohérent, sur **ses** fichiers, font-ils aussi bien que lui ? | même question qu'à l'étape 3, sur nos scènes |
| Le drone stationnaire (`g`, `h`, `k`) sort-il en cohérent avec notre mesure au gain G ? | c'est la priorité du projet |
| `f2` contre `f` | si le fond a dérivé, le cohérent doit utiliser un fond plus récent |

Puis : `rapports/dev/terrain-kraft.md` et décision de la phase D (source « Phaser déclenché » dans le serveur).
