# Essai extérieur, calibration automatique (2026-12-12)

## Contexte

- Matériel : Phaser CN0566 + Pluto sur l'USB du Pi. Pi relié au Mac par câble Ethernet ; le Mac garde son Wi-Fi pour Internet. Serveur web_scan sur le Pi en ram-seq.
- Scène : sol, personne devant au début, puis un humain placé à environ 2,5-3 m et 0° (annoncés).

## Les 3 essais

| Essai | Cible | Gains choisis (RX / TX / éléments) | Biais | Lissage | Objets par balayage | Verdict |
|---|---|---|---|---|---|---|
| 1 : scène vide, avant correctif | 2-5 objets | non relevés / non relevés / non relevés | 4,5 dB | non relevé | détections partout (toutes distances, tous angles) ; à biais très bas, fusion en 1-2 gros objets comptés « 2 objets » | Échec : fausses détections partout. Correctif : choose_bias (server.py) n'accepte que les biais au-dessus du maximum du nombre d'objets. |
| 2 : après correctif, humain arrivé pendant la mesure | 2-5 objets | RX 33 dB / TX 0 dB / éléments 40 (contraste 21,2 dB ; 127 : 12,4 ; 96 : 11,7 ; 64 : 12,1 ; 40 : 21,2) | 7,5 dB (plage valable 3 dB) | 9 | [1, 4, 1] | Cible 2-5 non atteinte partout, en 41 s. Contraste comparé à 40 faussé : la scène a changé pendant la calibration. |
| 3 : humain immobile | 1-3 objets | RX 24 dB / TX 0 dB / éléments 96 (contraste 16,7 dB ; 127 : 14,0 ; 96 : 16,7 ; 64 : 14,1 ; 40 : 13,1) | 8 dB (plage valable 1,5 dB) | 5 | [1, 2, 2] | Calibration OK en 33 s. Cible atteinte. |

Essai 3, itérations du journal (lissage, biais, largeur, objets) : 0 / 12,5 dB / 1,0 dB / [1, 2, 3] ; 5 / 8,0 dB / 1,5 dB / [1, 2, 2] (retenu) ; 9 / 7,0 dB / 1,5 dB / [1, 3, 3]. Erreur 0,0 à chaque fois.

## Détections (essai 3, 10 s, 4-5 balayages)

- Humain vers 3 m, entre -20° et -4°. Détecté 3 à 5 fois sur 5 entre -18° et -14°.
- Arc fantôme à 3 m, de -58° à -24°, vu 1 fois sur 5 (lobe secondaire de l'humain).
- 1 fausse détection à 5 m.
- Crête ADC -9,4 dBFS ; bruit médian -63,8 dB ; balayage de 2-3 s ; lecture de 34 ms par angle.

## Observations

- L'humain annoncé à 0° est vu vers -12° / -15°. À l'intérieur, la personne annoncée à 45° à gauche était vue à -52°. Écart angulaire systématique d'environ -7 à -15°. Cause non identifiée : alignement mécanique, calibration de phase faite à 10,43 GHz, ou position réelle.
- La distance mesurée (3 m) correspond aux 2,5-3 m annoncés.
- Le contraste comparé entre gains d'éléments est faussé si la scène change pendant la calibration (essai 2 : 21 dB à 40, car l'humain est arrivé à ce moment).

## À faire

1. Vérifier l'écart angulaire : mesurer au mètre et au rapporteur la position d'une personne à 0°.
2. Lancer la calibration automatique à scène immobile.
3. Cas scène vide : la cible 2-5 force des fausses alarmes ; utiliser un minimum de 0.
