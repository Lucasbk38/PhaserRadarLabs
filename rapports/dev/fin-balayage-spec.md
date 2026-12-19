# Fin de balayage : marquage des fantômes et angle fin (spécification de Lucas, 2026-12-13)

Ce document décrit ce qu'on ajoute à web_scan pour deux choses :

1. ne plus suivre les fantômes créés par les lobes secondaires ;
2. donner à la caméra un angle plus précis que le pas du balayage.

On garde tout ce qui existe (capture, fond, lissage, CFAR). On ajoute une étape à la fin de chaque balayage.

## 1. Vocabulaire

- θs (s pour steer) : l'angle où le faisceau est pointé pendant une mesure. C'est le radar qui le choisit : −60°, −58°, … +60°.
- θt (t pour target) : l'angle où la cible est vraiment. C'est ce qu'on cherche.
- Le radar place toujours une détection à θs, jamais à θt, puisqu'il ne connaît pas θt.
- Une cible à θt, d'amplitude A, donne dans le faisceau pointé à θs un niveau A × B(θs, θt), où B est le diagramme d'antenne (1 dans l'axe, plus petit ailleurs).

Les mots qu'on utilise :

- source : une vraie cible, à θt ;
- détection principale : une détection à θs ≈ θt, au bon angle ;
- fantôme : une détection à θs loin de θt. La cible est entrée par un lobe secondaire ou par le flanc du lobe principal, et le radar la place à tort à θs.

Exemple : un drone à +20° et 5 m. Le faisceau à +20° le voit à 40 dB, c'est la détection principale. Le faisceau à −40° le voit aussi, à 15 dB : c'est un fantôme, il n'y a rien à −40°.

Un fantôme est toujours à la même distance que sa source. Sur la vue de dessus, une cible forte ne fait pas un point mais un arc de cercle.

## 2. La chaîne complète

| # | Étape | Où | Quand | État |
|---|---|---|---|---|
| 1 | Capture des tampons RX, FFT | Scanner._step, puis _process | à chaque angle | existe |
| 2 | Soustraction du fond | _process | à chaque angle | existe |
| 3 | Lissage puis CFAR le long de la distance | _process | à chaque angle | existe |
| 4 | Regroupement des détections par distance | fil de traitement, marqueur « sweep » | fin de balayage | nouveau |
| 5 | Marquage des fantômes (fenêtres de lobes) | idem | fin de balayage | nouveau |
| 6 | Angle fin des sources (méthode 1,67) | idem | fin de balayage | nouveau |
| 7 | Choix de la cible, puis envoi à la caméra | événement SSE « cibles », pont ZR30 | fin de balayage | nouveau |

Les étapes 1 à 3 tournent en direct, angle par angle, comme aujourd'hui. Les étapes 4 à 7 attendent la fin du balayage, parce qu'elles comparent les faisceaux entre eux. Le fil de traitement reçoit déjà un marqueur « sweep » après le dernier angle : c'est là qu'on les branche. Pendant le balayage, il suffit de garder pour chaque angle la puissance de la bande utile, le bruit CFAR et la liste des détections.

### Pourquoi ce n'est pas redondant avec le CFAR

Le CFAR travaille dans un faisceau, le long de la distance. Il répond à « y a-t-il un écho au-dessus du bruit ici ? ». Un fantôme est un vrai écho, avec une vraie énergie : le CFAR a raison de le détecter. Il ne peut juste pas savoir d'où il vient.

Le marquage travaille à distance fixe, entre faisceaux. Il répond à « cet écho vient-il de là où le faisceau regarde, ou d'une source plus forte ailleurs ? ».

On fait donc le CFAR d'abord, le marquage ensuite, sur la liste des détections. On ne touche pas aux spectres avant le CFAR, ça fausserait son estimation du bruit.

On les règle séparément :

- le CFAR sur une scène vide : aucune fausse alarme due au bruit ;
- le marquage sur un réflecteur seul : toutes les détections hors de sa direction doivent sortir en fantômes.

## 3. Regroupement par distance (étape 4)

On range toutes les détections du balayage par distance. Deux détections vont ensemble si leurs distances diffèrent de moins de la résolution, c/2B = 0,3 m à 500 MHz. Pour un drone qui bouge pendant le balayage (environ 1 s), on élargit à 0,5 m.

Pour chaque groupe, on lit dans chaque faisceau l'énergie de la case distance : la somme de la puissance sur ±1 kHz autour de la fréquence du groupe, ce qui couvre les raies du peigne. On la lit aussi dans les faisceaux sans détection, l'étape 6 en a besoin.

## 4. Marquage des fantômes (étape 5)

### L'idée

La position des lobes secondaires ne dépend que de la géométrie du réseau : 8 éléments, 14 mm, la longueur d'onde. Les erreurs de calibration changent surtout leur niveau, beaucoup moins leur place.

On utilise donc le modèle seulement pour ce qui est fiable :

- où sont les lobes : des fenêtres d'angle ;
- combien au maximum : une borne de niveau, pas une valeur exacte.

Hors des fenêtres, on ne touche à rien.

### Pourquoi en sin θ

Le déphasage entre deux éléments vaut 2π·d·sin θ / λ. Le diagramme ne dépend donc que de l'écart Δu = sin θs − sin θt. En degrés, le lobe s'élargit sur les bords (13,5° dans l'axe en uniforme, environ 19° à 45°). En sin θ, une seule table sert partout.

### Où sont les lobes (pondération uniforme, notre réseau)

| Zone | Écart Δu | Si la cible est à 0° | Niveau théorique |
|---|---|---|---|
| Flanc du lobe principal | jusqu'à ±0,264 (premier zéro) | jusqu'à ±15° | de 0 à −∞ dB |
| 1er lobe | ±0,38 | ±22° | −12,8 dB |
| 2e lobe | ±0,65 | ±41° | −16,4 dB |
| 3e lobe | ±0,92 | ±67° | −17,9 dB |

Les zéros tombent tous les 0,264 en sin θ. Une fenêtre fait environ ±0,07 en sin θ autour de chaque pic. Ça couvre l'incertitude sur θt (1 à 2°) et un petit décalage dû aux erreurs.

### L'algorithme

Pour chaque groupe de distance :

1. Trier les détections de la plus forte à la plus faible.
2. La plus forte est une source, d'angle θt et de niveau A.
3. Pour chaque autre détection du groupe, à l'angle θs et au niveau L :
   - calculer Δu = sin θs − sin θt ;
   - si Δu tombe dans une fenêtre (flanc ou lobe) et L ≤ A + borne de cette fenêtre + marge, c'est un fantôme ;
   - sinon, on n'y touche pas.
4. La plus forte détection non marquée devient la source suivante, et on recommence.
5. Une détection marquée fantôme ne crée jamais ses propres fenêtres.

On marque, on ne soustrait pas. Soustraire un modèle imparfait laisserait des résidus, donc du nouveau bruit sur la carte. Marquer avec une borne haute ne crée rien.

### Le choix de la pondération va avec la méthode

La méthode suppose que les lobes visibles sont ceux du modèle. C'est vrai seulement si les lobes structurels dominent les lobes créés par les erreurs de calibration (vers −25 dB chez nous).

| Pondération | Lobes structurels | Lobe principal (−3 dB) | Compatible |
|---|---|---|---|
| Uniforme | −13 à −18 dB | 13,5° | oui |
| Hamming | −33 dB | 21,6° | non, les erreurs dominent |
| Blackman | −45 dB | 22° (premier zéro à ±47°) | non, et le flanc est énorme |

On passe donc en uniforme. Bonus : le lobe est presque deux fois plus étroit, donc le theta est meilleur.

La config « drone » est en Blackman et ne se modifie pas. On en crée une nouvelle, par exemple « drone uniforme », avec les mêmes réglages sauf la pondération.

### Réglages de départ

| Réglage | Valeur de départ | Comment le vérifier |
|---|---|---|
| Largeur de fenêtre | ±0,07 en sin θ | réflecteur à plusieurs angles |
| Borne de niveau | théorique + 3 à 5 dB | aucun lobe réel ne doit la dépasser |
| Marge | 3 dB | un réflecteur seul : 100 % des autres détections en fantômes |
| Tolérance en distance | 0,3 m (0,5 m si drone rapide) | drone en mouvement |

Il n'y a pas besoin de mesurer tout le diagramme réel : un ou deux balayages sur réflecteur suffisent à vérifier les bornes.

### Ce qu'on accepte de perdre

Une vraie cible faible qui tombe dans une fenêtre d'une source plus forte, à la même distance et sous la borne, sera rangée parmi les fantômes. On perd de la sensibilité seulement dans ces fenêtres étroites, pas partout.

Deux cibles dans la même case s'additionnent en amplitude, donc elles peuvent un peu se renforcer ou se gêner. La marge de 3 dB absorbe ça.

## 5. Angle fin des sources (étape 6, méthode 1,67)

### Le problème

Aujourd'hui, l'angle est celui du faisceau le plus fort. Il est arrondi au pas (2°), et il est bruité : le sommet du lobe est plat. Pour une cible à 21,3°, les faisceaux à 20° et 22° ne diffèrent que de 0,06 dB, donc n'importe quelle fluctuation change le gagnant.

### La méthode

Pour chaque source retenue (non fantôme) :

1. Médiane des lectures. Pour chaque faisceau, on prend l'énergie de la case distance de la source dans chacune des lectures (avg_reads, 4 dans « drone »), en dB, et on garde la médiane au lieu de la moyenne. Un éclat isolé (reflet d'hélice) ne tire plus le faisceau vers le haut.
2. Poids de stabilité. La dispersion des lectures d'un faisceau dit s'il est fiable. Chaque faisceau reçoit un poids égal à 1 / dispersion (avec un minimum pour éviter la division par zéro).
3. Points du sommet. On garde les faisceaux à moins de 6 dB du plus fort (environ 10 points en uniforme avec un pas de 2°), y compris ceux qui n'ont pas passé le CFAR.
4. Parabole pondérée. On passe les angles en u = sin θ et on ajuste L(u) = a·u² + b·u + c aux moindres carrés pondérés.
5. Sommet. u* = −b / (2a), puis θ = arcsin(u*).

Garde-fous :

- si a ≥ 0 (pas de sommet), on garde l'angle du faisceau le plus fort ;
- si le résultat sort de ±1 pas autour du faisceau le plus fort, on garde l'angle du faisceau le plus fort ;
- il faut au moins 3 points ;
- vers ±60°, le sommet n'a des points que d'un côté : on marque l'angle comme peu fiable ;
- avec une seule lecture par faisceau, la médiane et les poids n'existent pas : on fait la parabole simple (méthode 1,5).

À prévoir dans le code : aujourd'hui mag_and_peak moyenne les lectures avant tout traitement. Il faut garder, pour chaque angle, l'énergie de la case de chaque lecture séparément. Ça ne concerne que quelques cases, le coût est négligeable.

### Ce qu'on en attend (simulation)

Uniforme, pas de 2°, 4 lectures par faisceau avec 1 dB de fluctuation chacune :

| Cas | Faisceau le plus fort | Moyenne + parabole (1,5) | Médiane + parabole pondérée (1,67) |
|---|---|---|---|
| sans éclats | jusqu'à ±1° (le pas) + bruit | 0,35° | 0,47° |
| 10 % de lectures avec un éclat de 3 à 8 dB | plusieurs degrés | 2,0° | 1,1° |

Sans éclats, la médiane coûte un peu. Avec des éclats, ce qui est le cas réaliste pour un drone, elle divise l'erreur par deux. À vérifier sur nos données : si la dispersion des 4 lectures sur un drone est souvent faible, la 1,5 suffit.

Ordre de grandeur de la limite théorique, σθ ≈ θ3dB / (1,6 √(2·SNR)) : environ 0,6° à 20 dB de SNR et 0,2° à 30 dB, en uniforme.

## 6. Choix de la cible (étape 7)

Pour l'instant, une seule cible claire :

- on prend la source non fantôme la plus forte ;
- si une piste existe déjà, on garde la source dans sa porte (1 m et 10°), sauf si une autre est plus forte de 6 dB (même logique que l'actuel zr30_bridge.py).

Le serveur publie à chaque fin de balayage un événement SSE « cibles » :

- la liste des sources (distance, angle fin, niveau, SNR, indicateur de fiabilité) ;
- les détections marquées fantômes, avec la source qui les explique.

Le pont ZR30 lit cet événement au lieu de chercher lui-même le maximum. La page peut griser les fantômes et entourer les sources.

Plus tard : un Kalman à vitesse constante sur l'angle et la distance, qui lisse d'un balayage à l'autre et prédit entre deux balayages pour envoyer 5 messages par seconde à la caméra. On pourra aussi ajuster la parabole sur les points des 2 ou 3 derniers balayages.

## 7. Validation

Tout se règle d'abord hors ligne. capture_scene.py enregistre déjà, pour chaque angle, 8 tampons séparés et les trois pondérations : c'est exactement ce qu'il faut pour tester la médiane des lectures et comparer uniforme et Blackman.

| Essai | Ce qu'on doit voir |
|---|---|
| Scène vide | pas de fausse alarme CFAR (réglage du biais) |
| Un réflecteur à angle connu | une seule source, toutes les autres détections marquées fantômes |
| Le même réflecteur à plusieurs angles (−50° à +50°) | aucune détection hors fenêtre, aucun lobe au-dessus de sa borne |
| Deux réflecteurs à la même distance, à des angles différents | deux sources, aucune des deux marquée fantôme |
| Réflecteur à angle connu (x = R·tan θ) | angle fin à moins de 1° de l'angle vrai |
| Drone en vol | regarder la dispersion des 4 lectures pour choisir entre 1,5 et 1,67 |

Rappel : rester en champ lointain, au-delà de 0,9 m, idéalement à 3 ou 5 m. En dessous, le diagramme n'est plus valable.

## 8. Après

Le palier suivant pour l'angle est le monopulse, déjà prévu dans goals.md. Rx1 et Rx2 sont mesurés en même temps, donc les fluctuations du drone s'annulent dans leur rapport (précision visée de ±0,3 à 1°). Il aide aussi à repérer les fantômes : sur un lobe secondaire, l'écart monopulse est grand ou incohérent.

## Pour aller plus loin

- CLEAN (Högbom), et son nom moderne Orthogonal Matching Pursuit : la version complète de notre marquage, avec soustraction d'un diagramme connu.
- Sidelobe blanking (voie de garde) : la méthode standard des radars de surveillance contre les échos qui entrent par les lobes secondaires.
- Beam splitting / amplitude comparison : interpolation de l'angle à partir des faisceaux voisins, la famille de notre méthode 1,67.
- Livres : Skolnik, Radar Handbook ; Richards, Fundamentals of Radar Signal Processing ; Sherman et Barton, Monopulse Principles and Techniques.
