# Jon Kraft — série « Drone Tracking Radar » : ce qu'il faut retenir pour Aeris

Chaîne : https://www.youtube.com/channel/UCDIF0ZdNn4L45OugpQr75FQ — code : https://github.com/jonkraft/PhaserRadarLabs
Transcriptions complètes (anglais, horodatées) : `transcriptions/` ; sous-titres bruts et descriptions : `raw/`.
Récupéré le 2026-12-19 (22 vidéos, 21 avec transcription ; les 2 vidéos « X Band Monopulse » de 2020 n'ont pas de sous-titres).

## Son installation pour le drone à ~100 m (partie 7, oct. 2024)

| | Kraft (partie 7) | Nous (terrain 18/12) |
|---|---|---|
| Drone | DJI Mini 3 Pro, 249 g, plastique | drone, alt. 3,7 m |
| Antenne émission | cornet Pasternack PE9856 (~1000 $) puis cornet X « sat amateur » eBay (~100 $), gain comparable | cornet |
| Ampli émission | **aucun d'abord : drone déjà vu à ~100 m avec le cornet seul** [06:31] (Phaser seul ≈ −3 dBm ≈ 0,5 mW) ; ensuite HMC451 +22 dB → ~100 mW [07:02] : « return a bit better », saturation de près | aucun (TX 0) |
| Réception | réseau 8 éléments du Phaser, **faisceau fixe à 0°**, taper Blackman | balayage −24…+24° pas 8° |
| Fréquence | ~10,3 GHz | 12 GHz |
| Largeur de bande | **500 MHz** | 100 MHz |
| Échantillonnage | **4 MS/s** | 0,6 MS/s |
| Rampe | **dent de scie unique, 300 µs, déclenchée (TDD)**, PRI 0,5 ms | triangulaire continue, 500 µs, non déclenchée |
| Rafale | **256 chirps** par trame (CPI 128 ms) | 32768 éch. continus par angle (~54 ms) |
| Traitement | range-Doppler (FFT 2D) + **MTI 2 impulsions** (ou 3) | CFAR + fond, MTI logiciel (en échec) |
| Gain réception | fixe ; saturation près du radar avec l'ampli | RX 45 |
| Terrain | parc ~110 m dégagé | champ |

Données brutes de la partie 7 publiées : « Phaser radar data with transmit amplifier »,
https://ez.analog.com/adiacademy/university-program/m/file-uploads/3426 (fichier attendu par le script :
`amp_4MSPS_500M_300u_256_m3dB_slow.npy` + `_config.npy`). **Site injoignable depuis le réseau de FOND015**
(connexion coupée) : à télécharger depuis un navigateur.

## Points techniques clés, par vidéo

- **Partie 2 (CW)** : équation radar ; puissance du Phaser très faible ; le Pluto seul est limité à ~30 MHz de bande,
  d'où la rampe analogique (ADF4159) + « stretch processing ».
- **Partie 3 (FMCW)** : 500 MHz, rampe 500 µs ; passer de triangulaire à **dent de scie** pour n'avoir qu'un pic de battement.
- **Partie 4 (synchro des chirps) — essentiel** : la rampe analogique n'est pas linéaire au début (retour + dépassement).
  Un buffer pris au hasard contient cette partie non linéaire → « déchets » dans la FFT. Solution matérielle :
  le Pi envoie une impulsion **burst** (GPIO) au Pluto ; le **moteur TDD du Pluto** génère les impulsions **TX data**
  vers l'ADF4159 (`tx_trig_en = 1`, `ramp_mode = "single_sawtooth_burst"`), et démarre le buffer de réception.
  Chaque chirp commence alors à un instant connu ; on ne garde que la **partie linéaire** (on jette ~10 % du début).
  Câblage : burst = broche L12N du Pluto, TX data = L10P (connecteur 14 broches). Firmware Pluto ≥ 0.38.
  Script : `FMCW_RADAR_Waterfall_ChirpSync.py`.
- **Partie 5 (CFAR)** : CA-CFAR, réglages guard / référence / bias à la main ; gros objets → plus de cellules de garde.
- **Partie 6 (range-Doppler)** : chirps rangés en colonnes (temps rapide × temps lent), FFT 2D ; 128 chirps ; voiture,
  vélo, drone dans un jardin de 20 m ; fuite TX→RX visible à 0 m ; **micro-Doppler des hélices** visible même en
  stationnaire. Puissance émise mesurée −3 dBm.
- **Partie 7 (portée + MTI)** : MTI suggéré par Matt Ritchie (UCL) ; 2 impulsions = chirp(n+1) − chirp(n), avec un
  **réalignement de phase par corrélation** avant la soustraction (son ajout) ; 3 impulsions = on recommence.
  Le fouillis et la fuite disparaissent, le drone garde son niveau. Drone **stationnaire invisible** en MTI
  (seul le micro-Doppler reste). Avec cornet bon marché : drone visible vers 100 m ; avec l'ampli : retour meilleur.
  Script : `Range_Doppler_Processing.py` (rejeu des données enregistrées).

## Ce que ça implique pour nous

1. Son traitement suppose des **chirps synchronisés par le TDD** (début de chirp connu, partie linéaire seule).
   Nos enregistrements du 18/12 sont en rampe **triangulaire continue sans TDD** : son code ne peut pas les lire tel quel,
   il faut un adaptateur qui découpe nos buffers en chirps (c'est exactement ce que `sync_offset` tentait).
2. **L'ampli n'est pas la raison de sa portée** : drone vu à ~100 m avec le cornet seul, à une puissance comparable
   à la nôtre (gain de notre cornet face au sien : non vérifié). Ce qui nous sépare : la forme d'onde (dent de scie
   300 µs déclenchée, 500 MHz, 4 MS/s), l'intégration cohérente (256 chirps, FFT 2D, ~24 dB) et le MTI, plus le
   faisceau fixe (nous balayons 7 angles : moins de temps par angle).
   Attention : son MTI efface un drone **immobile** [05:01–05:22] (reste le micro-Doppler, écarté chez nous) ; notre
   priorité est le drone stationnaire : à compléter (dérive naturelle, fond fixe sans MTI, intégration longue).
   Ses données publiées (« amp ») sont **avec** ampli : environ 22 dB d'écho en plus que notre configuration.
3. Le rejeu de **ses propres données** (si on les obtient) donnerait une référence : son code + ses données = son
   drone à 100 m, à comparer ensuite avec son code + nos données.
