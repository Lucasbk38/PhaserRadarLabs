# Protocole : enregistrement terrain (cornet, drone jusqu'à 90 m)

À suivre par l'agent Claude du PC de terrain, avec l'équipe. Lire d'abord les sections 1 et 2 du `CLAUDE.md` (un seul processus sur le matériel, ne rien laisser tourner, ne pas modifier la config « drone »).

**But** : enregistrer les **IQ bruts** de vraies scènes, avec des repères horodatés, pour :
- caler le simulateur (`web_scan/simu/`) : niveau de la fuite TX → RX, niveau d'un écho connu, bruit, fouillis de la clairière ;
- régler le CFAR et le post-traitement **hors ligne**, sur des données réelles, avec `web_scan/banc.py` ;
- savoir jusqu'où on voit vraiment le drone.

Rien n'est réglé pendant l'essai : on enregistre, c'est tout. Les réglages se feront ensuite sur les enregistrements.

## 0. Avant de partir

1. **Code** : il faut les commits « Serveur : --record DIR … » et « Config « cornet 90 m » … ». Vérifier avec `git log --oneline -6`. S'ils ne sont pas sur GitHub, les appliquer depuis les fichiers `.patch` fournis : `git am <dossier>/*.patch`.
2. **Place sur le Pi** : `ssh phaser "df -h ~"`. Il faut au moins 3 Go libres : environ 100 Mo par minute avec « cornet 90 m ».
3. **Matériel** : un mètre ruban ou un télémètre laser, des piquets pour marquer 10 / 20 / 30 / 45 / 60 / 90 m dans l'axe, et une plaque métallique plate d'au moins 30 × 30 cm (plaque de cuisson, tôle) ou un réflecteur en coin si vous en avez un.
4. **Montage** :
   - Mousse noire entre le cornet et le réseau de patchs. **Elle est conductrice** : aucun contact avec la carte (PCB, connecteurs, composants).
   - Mesurer et noter l'écart cornet ↔ réseau, l'inclinaison du cornet et la hauteur du radar au-dessus du sol.
   - Prendre une photo du montage.

## 1. Lancer le radar en enregistrement

Depuis le PC, dans le dépôt :

```powershell
.\windows\radar.ps1 --serveur --serveur-args "--record ~/aeris_rec"
```

Le serveur écrit un dossier `~/aeris_rec/<date-heure>/` sur le Pi : un `sweep_XXXXX.npz` par balayage, et `marks.jsonl` pour les repères. Il s'arrête d'enregistrer au-delà de 3 Go (`--record-max-mb` pour changer).

**Config « cornet 90 m »** : si elle n'est pas dans la liste de la page (le `configs.json` du Pi a été créé avant elle), la créer une fois :

```powershell
$pi = "http://169.254.15.234:8080"   # IPv4 directe : phaser.local est lent sous PowerShell 5.1
$cfg = '{"scan_start":-24,"scan_stop":24,"scan_step":4,"taper":"Uniforme","bw_mhz":100,"max_range":100,"min_range":3,"range_corr":0.7,"n_samples":16384,"avg_reads":1,"settle_reads":1,"cfar_bias":10,"cfar_guard":26,"cfar_ref":45,"cfar_smooth":5,"elem_gain":127,"tx_gain":0,"auto_gain":true,"fin_balayage":true,"scan_mode":"full"}'
Invoke-RestMethod -Method Post -Uri "$pi/api/settings" -ContentType "application/json" -Body $cfg
Invoke-RestMethod -Method Post -Uri "$pi/api/configs" -ContentType "application/json" -Body '{"action":"save","name":"cornet 90 m"}'
```

**Repères** : définir cette fonction une fois dans le PowerShell, puis l'appeler à chaque événement :

```powershell
function repere($t) { Invoke-RestMethod -Method Post -Uri "http://169.254.15.234:8080/api/mark" -ContentType "application/json; charset=utf-8" -Body ([Text.Encoding]::UTF8.GetBytes((@{text=$t} | ConvertTo-Json))) }
repere "synchro : top chrono téléphone"
```

**Synchronisation de l'horloge** : le Pi n'a pas d'horloge sauvegardée. Au début, faire `repere "synchro"` en même temps qu'un top sur un téléphone, et noter l'heure du téléphone. Pareil à la fin.

## 2. Séquence d'enregistrement

Faire un repère au **début** et à la **fin** de chaque étape, avec la distance, l'angle et l'altitude (« fin » aussi). Ne pas toucher aux réglages pendant une étape. Avant les étapes 2 à 7, charger la config « cornet 90 m ».

| # | Étape | Durée | Pourquoi |
|---|---|---|---|
| 1 | **Fuite TX → RX** : scène vide, `auto_gain` **décoché**, RX fixé à 36 dB. 30 s **sans** mousse puis 30 s **avec** mousse | 2 × 30 s | Niveau de la fuite et de ses « jupes » : c'est elle qui masque tout dans le simulateur. On mesure aussi le gain apporté par la mousse |
| 2 | **Clairière vide** : personne ni rien qui bouge dans ±25°, de 0 à 100 m | 2 min | Fausses alarmes, fond, statistiques du fouillis (sol, lisière) |
| 3 | **Écho de référence** : plaque métallique face au radar, à la hauteur du radar, dans l'axe (0°), à 10 m puis 20 m puis 40 m | 30 s par distance | Cale le niveau absolu des échos du simulateur (c'est le chiffre le plus incertain) |
| 4 | **Drone en stationnaire** dans l'axe, altitude 10 m, à 15 / 30 / 45 / 60 / 90 m (repères au sol) | 30 s par distance | Portée réelle, fluctuation de l'écho du drone |
| 5 | **Drone qui s'éloigne puis revient** dans l'axe, 10 → 100 → 10 m, environ 5 m/s, altitude 10 m | 1 à 2 min | Détection en mouvement, Doppler, erreur de distance |
| 6 | **Drone qui traverse** le secteur de −25° à +25°, à 30 m puis à 60 m | 2 × 30 s | Bords du cornet, suivi en angle |
| 7 | **Drone + intrus** : drone stationnaire à 45 m pendant qu'une personne marche entre 15 et 30 m | 1 min | Sélection de l'objet d'intérêt |

Si le temps manque, l'ordre de priorité est : 2, 1, 4, 3, 5, 7, 6.

## 3. Notes de terrain (à remplir, à rendre avec les données)

Créer `NOTES.md` dans le dossier d'enregistrement rapatrié :

- date, lieu, météo, vent (le vent fait bouger herbe et arbres : il compte pour le fouillis) ;
- montage : mousse oui ou non, écart cornet ↔ réseau, inclinaison du cornet, hauteur du radar, photo ;
- drone : modèle, taille, et si possible le **journal de vol GPS** (DJI : export de la flight record) ;
- plaque ou réflecteur : dimensions ;
- clairière : distance de la lisière d'arbres, objets fixes et leur position (piquets, voiture, tables…) ;
- heure du téléphone aux tops de synchro ;
- incidents : coupure, drone hors du secteur, quelqu'un dans le champ pendant la scène vide…

## 4. Rapatrier

À la fin, Ctrl-C dans `radar.ps1` (il arrête aussi le serveur du Pi), puis :

```powershell
scp -r phaser:~/aeris_rec .\aeris_rec
```

Ne **pas** mettre les enregistrements dans Git (trop gros, dépôt public). Les passer par clé USB ou dossier partagé, avec `NOTES.md`. Ensuite, on peut vider le Pi : `ssh phaser "rm -r ~/aeris_rec/<date-heure>"`.

## 5. Contenu d'un fichier (pour l'analyse)

`np.load("sweep_00012.npz")` :

| Champ | Contenu |
|---|---|
| `t` | heure du Pi (s, epoch) de chaque angle |
| `i` | indice du faisceau |
| `angle` | angle du faisceau (deg, > 0 = gauche) |
| `iq` | `int16`, forme (angles, lectures, 2 voies Rx1/Rx2, échantillons, I/Q) : comptes ADC bruts |
| `rx_gain`, `tx_gain` | gains Pluto de chaque angle (le gain auto peut changer en cours de route) |
| `meta` | JSON : réglages du serveur, `bw`, `ramp_time_s`, `tone_freq`, `range_offset`, `sample_rate` |
