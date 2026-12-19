# Humain à 10 / 20 / 40 m : détection de changement cohérente (2026-12-19)

Données : terrain du 2026-12-18, séquences c (10 m), d (20 m), e (40 m) et f (champ vide, juste après),
humain annoncé à 0°. 100 MHz, 32768 échantillons, 7 angles de -24 à +24°, 23 balayages (1,3 s) par séquence.

```bash
python kraft/bis/humain_coherent.py donnees/terrain-2026-12-18/20261218-151424 rapports/dev/img/humain-coherent.png
```

![changement cohérent](img/humain-coherent.png)

## Méthode (`kraft/bis/coherent.py`)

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
| c | 10 m | 8,9 m | +24 dB | 100 % | +2,6 dB, 4 % |
| d | 20 m | 16,8 m (0° et +8°) | +13 dB | 91 % | +1,9 dB, 13 % |
| e | 40 m | 37,5 m (0° seulement) | +8 dB | 70 % | +1,0 dB, 9 % |

- Distances mesurées 1 à 3 m plus courtes que les distances annoncées (même écart qu'avec le traitement par
  chirps de Kraft : constante à étalonner).
- **Inconnu** : dans c (+10 dB) et surtout d (+15 dB, 100 % des balayages), quelque chose à **39,3–39,7 m, 0°**,
  absent de f et décalé à 37,5 m dans e. Une deuxième personne vers 40 m pendant c et d ?
- Peigne 8,9 / 12,5 / 16,0 m dans certains balayages de d (et un de f) : la raie parasite à 18,3 kHz, qui ne se
  moyenne pas toujours sur les montées.
- L'écho « fixe » à 20,8 m, -8° / -16° : il **fluctue dans f** (variance 12 à 22 dB au-dessus de c, d, e) ;
  quelque chose bougeait là pendant f. Ce n'est pas l'humain.

## Conclusion

L'humain est **mesurable** à 10, 20 et 40 m avec les réglages du 2026-12-18. Ce qui empêchait de le voir, c'est
le traitement : FFT longue sur des rampes non synchronisées et fond soustrait en puissance. Il faut un traitement
cohérent (découpage en chirps, alignement de phase, fond complexe).
