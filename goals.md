# Objectifs finaux

## Pipeline radar

1. sweep le ciel, plusieurs fois au même steer n_static, plusieurs sweeps n_init_bg_sweeps
2. CFAR
3. on supprime le bg noise
4. on garde un ring buffer des steer_n dernière valeurs par angle et on reconstruit le background en continu à l'aide de ça (avg n+1 = avg_n + (u_(n+1) - u_(n-steer_n) / n_steer))
5. on trouve (après avoir supprimé le bg) le point de plus grosse intensité et on steer en continu sur une fenêtre de target_window centré sur sa position estimée (Kalman)