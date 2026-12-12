# Objectifs finaux

## Pipeline radar

1. sweep le ciel, plusieurs fois au même steer n_static, plusieurs sweeps n_init_bg_sweeps
2. CFAR
3. on supprime le bg noise
4. on garde un ring buffer des steer_n dernière valeurs par angle et on reconstruit le background en continu à l'aide de ça (avg n+1 = avg_n + (u_(n+1) - u_(n-steer_n) / n_steer))
5. on trouve (après avoir supprimé le bg) le point de plus grosse intensité et on steer en continu sur une fenêtre de target_window centré sur sa position estimée (Kalman)

## À faire plus tard : monopulse

- Décidé le 2026-12-12 : pas maintenant.
- Idée : utiliser Σ = Rx1 + Rx2 et Δ = Rx1 − Rx2 (déjà capturés par la Pluto) pour mesurer l'angle à l'intérieur du faisceau : angle ≈ arg(x1·x2*), base 56 mm, sans ambiguïté sur ±15°, précision attendue ±0,3–1°.
- Usage visé : balayage au pas d'une largeur de faisceau (~13°, environ 10 angles sur ±60°), puis suivi en faisceau fixe.
- Prérequis : calibrer la phase entre les deux moitiés ; une seule cible par faisceau.
