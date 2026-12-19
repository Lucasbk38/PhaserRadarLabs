# Humain à 10 / 20 / 40 m : détection de changement cohérente (2026-12-19)

Données : terrain du 2026-12-18, séquences c (10 m), d (20 m), e (40 m) et f (champ vide, juste après),
humain annoncé à 0°. 100 MHz, 32768 échantillons, 7 angles de -24 à +24°, 23 balayages (1,3 s) par séquence.

```bash
python kraft/bis/humain_coherent.py donnees/terrain-2026-12-18/20261218-151424 rapports/dev/img/humain-coherent.png
```

![changement cohérent](img/humain-coherent.png)

## Méthode (`radar/traitements/coherent.py`, le même code dans le serveur, en rejeu et sur le terrain)

1. Chaque capture est découpée en montées (`decoupeur.py`), ramenée à 0 Hz avec l'indice **absolu**
   d'échantillon, FFT de chaque montée puis **moyenne cohérente** des 54 montées : un profil complexe par angle.
2. **Alignement en phase** sur la moyenne du champ vide f. La phase du ton est quelconque au début de chaque
   capture (constante sur toutes les distances) et le début de la rampe tombe entre deux échantillons (phase
   linéaire en distance) : on ajuste `a + b × case` sur les cases fortes (le fouillis fixe sert de repère).
3. Changement = |profil − moyenne de f|² / fluctuation de f à cette distance. 0 dB = champ vide normal.

Sur le champ vide, la soustraction complexe retire **15 à 22 dB** de fouillis (moitié de f contre l'autre
moitié) ; la soustraction en puissance (ce que fait le serveur) n'en retire presque rien.

## Résultats (faisceau 0°)

| Séquence | Annoncé | Vu | Changement moyen | Balayages > 6 dB | Témoin f au même endroit |
|---|---|---|---|---|---|
| c | 10 m | 10,1 m | +26 dB | 96 % | +1,9 dB, 13 % |
| d | 20 m | 17,5 m (0° et +8°) | +13 dB | 91 % | +0,4 dB, 4 % |
| e | 40 m | 38,2 m (0° seulement) | +7 dB | 61 % | +1,0 dB, 9 % |

- Distances : 10,1 / 17,5 / 38,2 m pour 10 / 20 / 40 m annoncés (mêmes conventions que le serveur :
  `range_offset` contient déjà `range_corr`). La première version de ce rapport retirait `range_corr` deux fois
  (0,7 m de trop).
- **Inconnu** : dans c (+10 dB) et surtout d (+15 dB, 100 % des balayages), quelque chose à **40,0–40,4 m, 0°**,
  absent de f et décalé à 38,2 m dans e. Rien ne devait s'y trouver (arbres de la clairière sur les côtés) :
  à surveiller. Une deuxième personne vers 40 m pendant c et d ?
- Peigne 9,6 / 13,2 / 16,7 m dans certains balayages de d (et un de f) : la raie parasite à 18,3 kHz, qui ne se
  moyenne pas toujours sur les montées.
- L'écho « fixe » à 21,5 m, -8° / -16° : il **fluctue dans f** (variance 12 à 22 dB au-dessus de c, d, e) ;
  quelque chose bougeait là pendant f. Ce n'est pas l'humain.

## Conclusion

L'humain est **mesurable** à 10, 20 et 40 m avec les réglages du 2026-12-18. Ce qui empêchait de le voir, c'est
le traitement : FFT longue sur des rampes non synchronisées et fond soustrait en puissance. Il faut un traitement
cohérent (découpage en chirps, alignement de phase, fond complexe).

## Dans le serveur (case « Cohérent », config « humain rejeu »)

Réglage `coherent` (prioritaire sur `mti`) : profil cohérent remis sur les cases de la FFT longue, puis CFAR, affichage
et fin de balayage inchangés. Fond : « Fond = cette séquence » (rejeu) ou « Enregistrer un fond » (terrain :
6 balayages × 4 lectures, scène vide). Testé en simulation de scène (fond enregistré, découpage à 0,2–0,6 échantillon).

Rejeu, fond = f, `fin_balayage`, sources de la fin de balayage dans une fenêtre autour de l'humain (±12°) :

| Biais / lissage | c (10 m) | d (20 m) | e (40 m) | f (vide) | Fausses sources / balayage |
|---|---|---|---|---|---|
| 6 / 5 | 100 % | 96 % | 74 % | 0 % | ~14 |
| **10 / 9 (config)** | 100 % | 83 % | 39 % | 0 % | ~1,3 |
| 12 / 9 | 100 % | 57 % | 17 % | 0 % | ~0,3 |

f est comparé à son propre fond : son taux de fausses sources est optimiste. Changement normalisé ~ loi
exponentielle : à 6 dB, ~1,8 % des cases passent le seuil, d'où les fausses sources.
