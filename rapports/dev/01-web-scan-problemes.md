# Balayage de faisceau FMCW « web_scan » : problèmes et limites de la nouvelle architecture

*Rapport technique (Phaser CN0566 + PlutoSDR). Public visé : étudiant ingénieur qui veut comprendre le **pourquoi** de chaque limite. Toutes les figures sont régénérées par `rapports/figures.py` (les nombres cités y sont imprimés).*

**Légende des étiquettes de fiabilité** : **[mesuré]** donné par le banc ; **[calculé]** formule ou calcul numérique exact à partir des données du banc ; **[simulé]** résultat d'une simulation dont les hypothèses sont écrites ; **[estimé]** ordre de grandeur non mesuré (à vérifier sur le Pi) ; **[à vérifier]** hypothèse dont dépend une conclusion.

---

## 0. Contexte, notations, ce qui change

### 0.1 Le système

| Grandeur | Valeur | Remarque |
|---|---|---|
| Réseau | 8 patchs, $d = 14$ mm, ouverture $L = 8d = 112$ mm | |
| Bande RF | 9,9 – 10,4 GHz (LO 12,0 – 12,5 GHz moins FI 2,1 GHz) | centre $f_0 = 10{,}15$ GHz |
| Longueur d'onde | $\lambda_0 = 29{,}5$ mm ($29{,}4$ mm à 10,2 GHz) | $d/\lambda = 0{,}462$ à 9,9 GHz ; $0{,}474$ à 10,15 ; $0{,}486$ à 10,4 |
| Déphaseurs | 7 bits, pas $360/128 = 2{,}8125^\circ$ ; gain entier 0–127 | 2 × ADAR1000, 4 voies chacun |
| Chirp | triangulaire continu, $B = 500$ MHz, $T = 500\ \mu$s par rampe | $S = B/T = 10^{12}$ Hz/s |
| Acquisition | $f_s = 600$ kHz, $N = 4096$ (6,83 ms), 146,5 Hz/bin = 0,022 m/bin | non synchronisée avec les rampes |
| Balayage | $-60^\circ \dots +60^\circ$ par pas de $2^\circ$ = 61 angles (`FMCW_Radar_Scan.py`) | la table RAM contient 121 positions |

Dans tout le rapport, les phases sont calculées à $f_0 = 10{,}15$ GHz (centre de la rampe).

### 0.2 Ancienne et nouvelle architecture

**Avant** : un Mac pilote le Pi du Phaser en Wi-Fi (libiio réseau, `iiod`). Chaque pointage = 10 allers-retours réseau (8 phases + 2 verrous « latch »). **Après** :

1. les 61 états de faisceau (gain par élément = taper × calibration, phase = pointage + calibration) sont écrits **une fois** dans la RAM de positions de faisceau des ADAR1000 (121 positions par voie). Le balayage avance avec le séquenceur : une impulsion sur la GPIO RX_LOAD du Pi (broche LDRX) passe à l'état suivant ;
2. le traitement tourne dans un serveur Python **sur le Pi** (Raspberry Pi 4, 4 cœurs ARM, Python 3.9, numpy 1.23), qui parle au matériel en local et envoie les résultats en Server-Sent Events (SSE, HTTP) à une page JavaScript sur le Mac. La Pluto doit alors être branchée sur l'USB 2 du Pi.

**État du code au moment de la rédaction** : le serveur existe déjà (`web_scan/server.py`, bibliothèque standard seule ; `deploy.sh`, `bench_steer.py`, `sim.py`). Il implémente trois modes de pointage (`spi`, `ram-static`, `ram-seq`), le ré-armement du séquenceur à chaque balayage, une vérification **logicielle** de l'indice attendu, `set_kernel_buffers_count(1)`, un seul fil qui touche au matériel et des files SSE bornées. Le rapport signale ce qui est **déjà traité** et ce qui reste ouvert.

Ce rapport ne dit pas « c'est mieux » (c'est bien plus rapide) : il cherche ce qui **ne s'arrange pas**, ce qui **empire**, et ce qu'il faut **vérifier**. Les sections suivent le chemin du signal : temps (1), table RAM (2), antenne (3, 4, 5), distance (6), détection (7), calcul et flux (8), système (9), synthèse (10).

### 0.3 Les quatre résultats à retenir

1. Après la RAM, le temps par angle est dominé par la **durée physique d'une capture** (6,83 ms), pas par l'électronique (pointage mesuré : 0,53 ms en RAM séquencée sur le Pi, contre 184 ms en SPI série depuis le Mac) : le plancher est 0,42 s par balayage de 61 angles ; le serveur actuel, qui traite en série et écarte un tampon, devrait donner environ **1,0 s** sur le Pi (1,4 s si la lecture coûte sur le Pi les 20 ms mesurées sur le Mac pour 2 tampons), contre **6,1 s** mesurés en pyadi série au premier essai et **13 à 17 s** mesurés aujourd'hui avec le même code, le Wi-Fi étant plus lent. Écarter un tampon double presque le temps de capture ; le recouvrement capture/traitement (0,87 s) et la suppression de l'écart (0,45 s) sont les deux gains restants.
2. La table RAM fige la calibration, et la **calibration a été faite à 10,43 GHz**, au bord (et même un peu au-delà) de la bande 9,9 – 10,4 GHz balayée. Si les chemins RF diffèrent d'une quinzaine de ps entre éléments (hypothèse bornée par les offsets mesurés), l'erreur de phase résiduelle est de 1,5° à 3° et ramène les lobes du taper Blackman de $-44$ dB à $-39$ / $-33$ dB ; à mesurer.
3. Les **fantômes de lobes secondaires** (arcs à distance constante) restent le défaut principal de la vue « point le plus proche » : ils ne dépendent pas de la vitesse, ils dépendent du contraste de réflectivité et du niveau des lobes. Il faut environ 23 dB de contraste avec un taper uniforme et environ 45 dB avec le Blackman réel pour qu'un arc dépasse le seuil CFAR ; un réflecteur de 50 dB de SNR (simulation) en trace un sur 60 des 61 angles avec les deux tapers.
4. Une **désynchronisation** entre l'indice logiciel et l'indice matériel du séquenceur décale silencieusement tous les angles : le serveur ré-arme déjà à chaque balayage (l'erreur ne dure qu'un balayage), mais sa vérification d'indice est **purement logicielle** : une impulsion perdue côté matériel reste invisible. Il manque un test d'intégrité physique (balises).

---

## 1. Budget temporel par angle

### 1.1 Modèle

Pour chaque angle, les étapes s'enchaînent :

$$T_{\text{angle}} = T_{\text{pointage}} + T_{\text{écarté}} + T_{\text{capture}} + T_{\text{traitement}}$$

- **pointage** : changer l'état du faisceau ;
- **écarté** (« settle / dropped read ») : un tampon de 4096 échantillons lu puis jeté, pour être sûr que les données conservées ne contiennent pas la transition ;
- **capture** : le tampon utile ;
- **traitement** : FFT + CFAR + (avant) tracé.

La capture est incompressible : le Pluto échantillonne à $f_s = 600$ kHz, donc

$$T_{\text{capture}} = \frac{N}{f_s} = \frac{4096}{600\,000} = 6{,}83\ \text{ms}.$$

### 1.2 D'où viennent les 184 ms et les 100 ms de l'ancienne version ?

Trois mesures sont disponibles :

- le balayage de 61 angles durait **6,1 s**, soit $6{,}1/61 = 100$ ms par angle au total ; en retirant $2 \times 6{,}83$ (écarté + utile) et 8 ms (traitement + tracé), il reste **≈ 78 ms** de pointage ;
- `bench_steer.py` mesure le pointage seul depuis le Mac : **184 ms** en SPI pyadi (10 transactions), **41 ms** en `ram-static` et **59 ms** en `ram-seq` ;
- le ping moyen vaut 21,6 ms (min 6,4 ; max 73).

**Quel mode a donné les 6,1 s ? [mesuré, tranché]** Du **pyadi en série** : ce balayage a été mesuré avant l'écriture de `ParallelSteer`, qui n'a jamais été chronométré sur le banc (seulement sur une maquette : 240 → 50 ms). C'est donc la lecture 2 ci-dessous qui est la bonne. Mesures de ce jour, faites avec `server.py` lancé sur le Mac (Pluto sur le Mac, Phaser en Wi-Fi), même scène, environ 40 s par mode :

| Mode | pointage médian | moyenne | max | balayages de 61 angles |
|---|---|---|---|---|
| `spi` (pyadi) | 184 ms | 215 ms | 806 ms | 13,2 et 16,7 s |
| `ram-static` | 41 ms | 72 ms | 629 ms | 4,6 à 7,4 s |
| `ram-seq` | 59 ms | 98 ms | 493 ms | 6,0 à 8,6 s |

Dans les trois modes, la lecture (1 tampon écarté + 1 utile) prend **20 ms** au lieu des 13,7 ms théoriques (surcoût libiio/USB d'environ 3 ms par `rx()`), et le traitement 1,3 à 1,6 ms sur le Mac. La queue de la distribution (max 0,5 à 0,8 s) est la gigue Wi-Fi de la §1.3, observée en vrai. Les deux lectures envisagées étaient :

1. **Lecture « un seul régime Wi-Fi »** (écartée) : RTT du régime « ping » (moyenne 21,6 ms). Le modèle de la §1.3 prédit alors 216 ms en série et 77 ms en parallèle ; les 6,1 s auraient alors été mesurés avec `ParallelSteer`. **Faux** : `ParallelSteer` n'existait pas encore lors de cette mesure.
2. **Lecture « deux régimes »** : si les 6,1 s sont du pyadi série (7,8 ms par transaction), le Wi-Fi a changé de régime entre les deux mesures (RTT 7,8 ms puis 18 ms, rapport 2,4), par exemple par économie d'énergie de la radio.

Dans les deux lectures, **la durée d'un balayage Wi-Fi n'est pas reproductible à mieux qu'un facteur 2**, ce qui est en soi un argument pour sortir le Wi-Fi de la boucle. On retient donc la lecture 2 (scénarios A et B ci-dessous : même code pyadi, deux régimes Wi-Fi). Le nombre de transactions par mode se lit sur le code : `ram-seq` = 3 (front montant, `gen_clk_cycles`, front descendant), soit 59/3 ≈ 20 ms chacune ; `ram-static` = 4 (deux attributs écrits sur chacune des deux puces), soit 41/4 ≈ 10 ms chacune ; le SPI = 184/10 ≈ 18 ms. L'écart entre 10 et 20 ms illustre la gigue.

### 1.3 Pourquoi des allers-retours en série s'additionnent

Chaque écriture attend la réponse avant que la suivante parte (une seule connexion libiio, protocole texte requête/réponse). Si $R_i$ est le temps du $i$-ème aller-retour :

$$T = \sum_{i=1}^{n} R_i,\qquad \mathbb{E}[T] = n\,\mu_R,\qquad \operatorname{Var}[T] = n\,\sigma_R^2 \ \ (\text{aller-retours indépendants}).$$

La moyenne croît comme $n$, l'écart-type comme $\sqrt{n}$, donc la gigue relative $\sigma_T/\mathbb{E}[T] = \sigma_R/(\mu_R\sqrt n)$ **diminue** : le coût est surtout un décalage, pas du hasard. Mais deux choses aggravent :

- **la queue** : un aller-retour Wi-Fi n'est pas gaussien : minimum net (6,4 ms) puis queue à décroissance à peu près exponentielle (retransmissions, files d'attente). Avec $R = 6{,}4 + \mathrm{Exp}(\mu_e)$ : $\sigma_R = \mu_e$, et $T$ suit une loi d'Erlang (somme de $n$ exponentielles) dont le 99ᵉ centile est nettement au-dessus de la moyenne ;
- **la corrélation** : les mauvais moments du Wi-Fi sont groupés (interférences, canal occupé). Si les $R_i$ sont positivement corrélés, $\operatorname{Var}[T] > n\sigma_R^2$ : la formule ci-dessus est un **minimum** de gigue.

**Écrire en parallèle ne donne pas « 1 aller-retour ».** Les 8 phases peuvent partir ensemble, mais (i) il faut attendre la **plus lente** des 8, dont la moyenne est $\mu_e H_8$ au-dessus du minimum ($H_n$ = nombre harmonique, $H_8 = 2{,}72$ ; $\mathbb{E}[\max_n] \approx \mu_e \ln n$) ; (ii) les 2 verrous (latch) ne peuvent partir qu'**après** les phases (sinon l'ADAR1000 applique un état mélangé). Modèle : $T_{\text{par}} = \max_8 R + \max_2 R$.

Simulation Monte-Carlo **[simulé]** (200 000 tirages, $R = 6{,}4 + \mathrm{Exp}$) :

| Modèle de RTT | Pointage | moyenne | $\sigma$ | 99ᵉ centile |
|---|---|---|---|---|
| « Rafale » (excédent moyen 1,4 ms, RTT moyen 7,8 ms) | 10 écritures en série | 78,0 ms | 4,4 ms | 90 ms |
| | 8 phases en parallèle puis 2 verrous ($\max_8 + \max_2$) | 18,7 ms | 2,3 ms | 26 ms |
| « Ping » (excédent 15,2 ms, RTT moyen 21,6 ms) | 10 en série | 216 ms | 48 ms | 350 ms |
| | 8 phases en parallèle puis 2 verrous | 77 ms | 25 ms | 154 ms |

(Contrôle analytique : $\sqrt{10} \times 1{,}4 = 4{,}4$ et $\sqrt{10}\times 15{,}2 = 48$ ms, c'est bien la sortie du Monte-Carlo.) Le modèle « ping » prédit 216 ms en série (banc aujourd'hui : 184 ms) ; le modèle « rafale » prédit 78 ms en série, ce qui correspond au premier essai (6,1 s). Le parallèle n'a pas été mesuré sur le banc.

![Gigue Wi-Fi sur le pointage](fig/fig02_gigue_wifi.png)

*Lecture : à gauche le régime « ping » (RTT moyen 21,6 ms), qui colle à la mesure de ce jour (184 ms en série) ; à droite le régime « rafale » (RTT 7,8 ms), qui colle au premier essai (78 ms en série, balayage de 6,1 s). Dans les deux cas le parallèle gagne un facteur 3 à 4, mais le temps d'un angle reste aléatoire : une queue de plusieurs dizaines de ms dans un balayage rend sa durée imprévisible.*

### 1.4 Les scénarios

Statut des chiffres : **A** : pointage **mesuré** (184 ms, `bench_steer`) avec les autres étapes **[estimées]** ; **B** : pointage **déduit** de la mesure de 6,1 s (pyadi série, premier essai, Wi-Fi en régime « rafale ») : 78 ms ; **C** et **D** utilisent les pointages **mesurés sur le Pi** (3,6 ms en SPI pyadi, 0,53 ms en RAM séquencée, médianes de `bench_steer`) ; le traitement sur le Pi (2,3 ms) est **[mesuré]** par `t_proc_ms` avec le même code en mode `--sim` sur le Pi ; **D'** suppose qu'on peut supprimer le tampon écarté (voir §2.5, **à valider**). Pour A et B, le traitement + tracé de 8 ms est celui de la brief.

| Scénario | pointage | écarté | capture | traitement | Total en série | par angle avec recouvrement | balayage de 61 angles (série) |
|---|---|---|---|---|---|---|---|
| A. Mac + Wi-Fi + pyadi série (10 écritures) | 184 | 6,8 | 6,8 | 8,0 | 205,7 ms | — | 12,5 s |
| B. Mac + Wi-Fi + pyadi série, premier essai | 78,4 | 6,8 | 6,8 | 8,0 | **100,0 ms** | — | **6,10 s** |
| C. Pi local, SPI pyadi | 3,6 | 6,8 | 6,8 | 2,3 | 19,6 ms | 17,3 ms | 1,19 s |
| D. Pi + séquenceur RAM, 1 tampon écarté (**serveur actuel**) | 0,53 | 6,8 | 6,8 | 2,3 | 16,5 ms | 14,2 ms | **1,01 s** |
| D'. idem, sans tampon écarté | 0,53 | 0 | 6,8 | 2,3 | 9,7 ms | 7,4 ms | 0,59 s (0,45 s avec recouvrement) |

**Réserve [mesuré sur le Mac]** : chaque `rx()` coûte environ 3 ms de plus que la capture (20 ms mesurées pour 2 tampons). Si c'est pareil sur le Pi, D vaut environ 23 ms par angle, soit **1,4 s** par balayage. La première mesure à faire sur le Pi avec la Pluto branchée est `t_rx_ms`.

(« Avec recouvrement » : le traitement de l'angle $k$ se fait pendant le pointage et l'écarté de l'angle $k+1$, voir fig. 4. Le serveur actuel exécute `_step()` en série dans un seul fil : le recouvrement est une **optimisation encore à faire**. Il n'a pas de sens sur le Mac, qui traite et dessine dans le même fil.)

**La RAM depuis le Mac ne suffit pas** : `ram-static` coûte 41 ms et `ram-seq` 59 ms par angle en Wi-Fi (mesuré), car chaque écriture reste un aller-retour réseau. Le gain de la RAM n'existe que **avec le Pi local** : 0,53 ms. Les deux changements de l'architecture se complètent : la RAM réduit le **nombre** de transactions (de 10 à 3), le Pi local réduit le **coût** de chacune (de ~10 à 20 ms à ~0,18 ms).

![Budget temporel par angle](fig/fig01_budget_temps.png)

![Durée d'un balayage](fig/fig03_duree_balayage.png)

### 1.5 Borne inférieure et cadence maximale

La borne inférieure vient de la physique de l'acquisition : il faut au moins un tampon utile par angle :

$$T_{\min} = \frac{N}{f_s} = 6{,}83\ \text{ms}\ \Rightarrow\ \frac{1}{T_{\min}} = 146{,}5\ \text{angles/s}\ \Rightarrow\ 61\ T_{\min} = 0{,}416\ \text{s par balayage} \ (2{,}4\ \text{balayages/s}).$$

Avec un tampon écarté : $2T_{\min} = 13{,}65$ ms, **73,2 angles/s, 0,83 s par balayage** (1,2 balayage/s) ; avec le pointage (0,53 ms) et le traitement (2,3 ms) en série, 61 angles/s. C'est le cadre « ~60 – 150 pas/s » du §8.

Conséquences :

- Le séquenceur RAM ne gagne plus que 3 ms par rapport au Pi local en SPI (C → D : 3,6 → 0,53 ms de pointage, 20,3 → 17,2 ms par angle). Le gros du gain (A → C) vient de **la suppression du Wi-Fi de la boucle de commande**. Le séquenceur apporte surtout la **régularité** (3 transactions locales au lieu de 10, moins d'occasions pour l'ordonnanceur Linux de perturber un angle) et la possibilité de piloter un jour le pointage par un signal matériel.
- Pour aller plus vite, il faut toucher à $N$ ou $f_s$ : par exemple $N = 2048$ (3,4 ms) donne 293 Hz/bin = 0,044 m/bin, toujours bien inférieur à la résolution de 0,3 m, au prix de 3 dB de gain d'intégration et d'un peigne (§6) moins bien échantillonné (3,4 bins entre raies).

![Pipeline sur le Pi](fig/fig04_pipeline.png)

*(Fig. 4 : ordonnancement **possible** ; le serveur actuel n'a pas encore ce recouvrement.)*

---

## 2. La table de faisceau en RAM

### 2.1 Ce qui est stocké

Pour chaque angle $\theta_m$ ($m = 0 \dots 60$) et chaque élément $k = 0 \dots 7$ :

$$\text{code gain}_{k,m} = \operatorname{round}\!\big(a_k\,g_k^{\text{cal}}\big),\qquad
\text{code phase}_{k,m} = \operatorname{round}\!\Big(\frac{-k\,\Delta\varphi_m - \varphi_k^{\text{cal}}}{2{,}8125^\circ}\Big) \bmod 128,$$

avec $a_k$ le taper (Blackman [8, 34, 84, 127, 127, 84, 34, 8]), $g_k^{\text{cal}}$ les gains calibrés [0,84 … 1,0], $\varphi_k^{\text{cal}}$ les offsets de phase mesurés [0, −14, −65, −73, 104, 98, 73, 121]° et $\Delta\varphi_m = 360\,d\,f_0 \sin\theta_m / c$ le pas de phase entre éléments voisins. La calibration est **cuite** dans la table. Les 121 positions du RX permettent par exemple $\pm 60^\circ$ par pas de $1^\circ$, ou les 61 angles actuels (pas de $2^\circ$) plus 60 positions libres (balises, §2.4, table Hamming alternative, angles intercalés). Seule la table **RX** est concernée : le TX est fixe.

*(Mise en œuvre mesurée sur la carte, d'après `CLAUDE.md` et `server.py` : le pilote expose bien la RAM via l'attribut `beam_pos_save` au format « k, atten, gain, phase » ; la phase doit s'écrire avec **6 décimales** car le pilote lit des micro-degrés ; 121 positions ; `beam_mem_enable` bascule sur la RAM ; `sequence_start/end` et `sequencer_enable` pilotent le séquenceur. La table de 61 états s'écrit en **0,08 s sur le Pi** et **2,3 s depuis le Mac** [mesuré]. La phase est donnée en degrés « continus » : c'est la puce qui la ramène aux 128 pas, la quantification de la §2.2 s'applique donc au pas de 2,8125° — **[à confirmer]** que l'arrondi du pilote est bien au plus proche et non une troncature, ce qui ajouterait un biais de $-\delta/2$.)*

### 2.2 Quantification : ce qu'on perd

**Phase.** L'erreur de quantification est uniforme sur $[-\delta/2, +\delta/2]$ avec $\delta = 2{,}8125^\circ$ :

$$\sigma_\varphi = \frac{\delta}{\sqrt{12}} = 0{,}81^\circ = 0{,}0142\ \text{rad}.$$

Pour des erreurs aléatoires indépendantes d'écart-type $\sigma_\varphi$ par élément, la puissance **moyenne** des lobes secondaires induits vaut, relativement au pic principal,

$$\text{plancher} \approx \frac{\sigma_\varphi^2 \sum_k a_k^2}{\big(\sum_k a_k\big)^2} = \frac{\sigma_\varphi^2}{N_{\text{eff}}},\qquad N_{\text{eff}} = \frac{(\sum a_k)^2}{\sum a_k^2}.$$

(*Pourquoi* : le pic cohérent vaut $(\sum a_k)^2$ ; l'erreur ajoute une contribution **incohérente** de puissance $\sigma_\varphi^2 \sum a_k^2$, étalée sur tous les angles.) Uniforme : $N_{\text{eff}} = 8$ ; Blackman : $N_{\text{eff}} = 5{,}25$. Numériquement **[calculé]** : $-46{,}0$ dB (uniforme) et $-44{,}2$ dB (Blackman) pour la quantification seule. Vérification Monte-Carlo (400 tirages, $\sigma = 5^\circ$, Blackman) : $-28{,}4$ dB mesuré par simulation, $-28{,}4$ dB par la formule.

**Gain.** Les codes sont entiers et la calibration multiplie par $g_k^{\text{cal}}$ : par exemple $8 \times 0{,}84 = 6{,}72 \to 7$, donc le gain effectif est $7/0{,}84 = 8{,}33$ au lieu de 8 (+4,2 %). Gains effectifs Blackman : [8,33 ; 34,15 ; 83,53 ; 127,17 ; 127,16 ; 83,75 ; 33,75 ; 8,00], erreur relative maximale +4,2 % sur l'élément de bord (pire cas théorique $0{,}5/6{,}72 = 7{,}4\ \%$). *(On suppose ici que le code de gain est **linéaire en amplitude**, comme le suggère le taper en code ; si le code est en échelle dB (pas de 0,5 dB) l'erreur est $\le 0{,}25$ dB soit $\le 3$ %, de même ordre. **[à vérifier]**)*

### 2.3 Erreur de pointage et lobes à 23°

**[calculé]** Pointage à 23° : pic exact à 22,98° (Blackman comme uniforme). Sur tout $[-60^\circ, +60^\circ]$ par pas de 1° : erreur de pointage maximale $0{,}22^\circ$ (Blackman, vers $+51^\circ$), $0{,}15^\circ$ (uniforme), rms $0{,}08^\circ$ / $0{,}04^\circ$. C'est 1 % de la largeur du faisceau (22°) et un dixième du pas du balayage : **négligeable**.

Niveau des lobes secondaires à 23° **[calculé]** :

| Cas | Blackman | Uniforme |
|---|---|---|
| Idéal | $-44{,}6$ dB | $-12{,}8$ dB |
| Quantifié (table RAM) | $-39{,}8$ dB | $-12{,}8$ dB |
| Quantifié + résidu de cal. (5° rms de phase, 4 % rms de gain) | $-34{,}5$ dB | — |

![Diagramme à 23°](fig/fig05_quantification.png)

Le taper Blackman paie la quantification sur ses lobes (les creux profonds se comblent), alors que le taper uniforme n'a rien à perdre. Le point important est **la courbe (b) de la figure suivante** : le plancher $\sigma_\varphi^2 / N_{\text{eff}}$ dépasse les lobes idéaux du Blackman dès $\sigma_\varphi \approx 0{,}8^\circ$. **Toute erreur de phase de quelques degrés (calibration imparfaite, dérive en fréquence) annule l'avantage du taper**, la quantification seule est déjà à la limite.

![Erreur de pointage et plancher](fig/fig06_pointage_plancher.png)

### 2.4 Calibration cuite, désynchronisation, intégrité

**Table = fonction de la calibration.** Si on recalibre (nouveau $\varphi^{\text{cal}}$, $g^{\text{cal}}$), les 61 × 8 × 2 valeurs doivent être réécrites. L'écriture est rare et rapide (0,08 s sur le Pi, mesuré), mais elle doit se faire **sans que personne d'autre n'utilise le SPI**, et la table devrait porter la version de la calibration (un hachage des fichiers `.pkl`, **non implémenté**) pour que l'interface refuse d'afficher un balayage calculé avec une autre calibration. Piège voisin : les `.pkl` écrits avec numpy 2 (Mac) ne se relisent pas avec numpy 1.23 (Pi) sans l'alias `numpy._core` que `fmcw_core.py` ajoute. Rappel : les `.pkl` sont lus depuis le dossier courant, **sans erreur** s'ils manquent.

**Désynchronisation.** Le séquenceur avance d'un cran à chaque impulsion, **sans acquittement**. Si le logiciel pense être à l'indice $i_{sw}$ et que le matériel est à $i_{hw} = i_{sw} + \delta$ ($\delta \neq 0$ après une impulsion perdue ou doublée), **tous les angles suivants** sont décalés de $\delta \times 2^\circ$ : la carte entière est tournée, sans aucune alarme. Ordre de grandeur : si une impulsion se perd avec une probabilité $p$, la probabilité qu'un balayage soit affecté est $\approx 61\,p$ ; avec $p = 10^{-4}$ et 1,2 balayage/s, cela fait environ **26 balayages par heure** **[calculé sur une hypothèse de $p$ à mesurer]**. Un bruit sur la ligne GPIO, un rebond ou un double passage de boucle logicielle suffisent.

Parades :

1. **Réarmement connu au début de chaque balayage** : **déjà fait** (`start_sweep()` : `sequencer_enable` 0 puis 1, ce qui remet l'indice à `start` ; la première impulsion charge `start`, puis l'indice avance de 1 à chaque impulsion et revient de `end` à `start`). Une erreur ne dure donc qu'un balayage. *Limite* : le contrôle `expected` de `goto()` compare l'indice **demandé** au compteur **logiciel** ; il détecte une faute de programme, pas une impulsion perdue côté matériel.
2. **Balises** (**non implémenté**) : réserver 2 à 4 positions de la RAM (il y en a 60 de libres) à un état « aveugle » (gain nul sur tous les éléments). Insérées tous les 16 états, elles doivent donner une puissance reçue inférieure de plus de 20 dB : si ce n'est pas à l'indice attendu, le balayage est rejeté et le séquenceur réarmé. Coût : 4 pas sur 65.
3. **Deux puces** : les deux ADAR1000 doivent recevoir **chaque** impulsion. Si les deux broches LDRX sont sur une **même** ligne du Pi, elles voient les mêmes fronts (bon). Si ce sont deux lignes, un front perdu sur une seule puce laisse les deux moitiés du réseau sur deux états différents : le faisceau est alors incohérent (pire qu'un décalage global : le lobe principal se casse). **[À vérifier sur le schéma de la carte.]** Les balises (puissance à l'état aveugle de chaque moitié) détectent aussi ce cas si on les teste voie par voie.
4. **Deuxième mode de défaut, propre à ce matériel** (mesuré) : chaque **front montant** de `RX_LOAD` doit être **suivi** d'un `gen_clk_cycles` (8 coups d'horloge SPI) ; sans eux l'état n'est **pas chargé**. Un front sans `gen_clk` laisse donc l'état précédent en place (angle dupliqué, et on ne sait pas si l'indice interne a avancé : **[à vérifier]**). Un seul `gen_clk` suffit pour les deux puces (`adar1000_0`). Le séquenceur avance sur **front montant** (mesuré). Ces trois écritures (front montant, `gen_clk`, front descendant) forment le pointage de 0,53 ms.

### 2.5 Le tampon écarté, la stabilisation et les tampons du noyau

Le déphaseur ADAR1000 change d'état en quelques ns à µs **[à vérifier]** : la transition elle-même est invisible à l'échelle de 6,83 ms. Ce qui pose problème, c'est le **vieux contenu** : libiio garde plusieurs tampons noyau en file (4 par défaut) ; après un changement de faisceau, le premier `rx()` peut rendre des données capturées **avant** le changement. Écarter un tampon ne règle le problème que si le nombre de tampons noyau vaut 1.

**Déjà traité** : `server.py` (ligne 548) fait `radar.sdr._rxadc.set_kernel_buffers_count(1)` (comme `FMCW_Radar_Scan.py`) ; `fmcw_core.py` ne le fait pas, donc **tout autre programme** qui réutilise `fmcw_core` sans cette ligne est exposé. Le réglage `settle_reads` du serveur vaut 1 par défaut.

Avec un seul tampon noyau et une impulsion GPIO **synchrone** (les trois écritures sont terminées avant le `rx()`), on peut en principe supprimer l'écarté (scénario D' : de 1,01 s à 0,59 s par balayage). **À valider expérimentalement** : balayer une cible fixe forte, comparer le diagramme mesuré avec `settle_reads = 0` et `= 1`.

---

## 3. Dépointage en fréquence (« beam squint ») pendant la rampe

### 3.1 Le mécanisme

Un déphaseur applique une **phase constante**, pas un **retard**. Pour viser $\theta_0$ à la fréquence de réglage $f_0$, on impose entre éléments voisins $\Delta\varphi = 2\pi\, d \sin\theta_0 / \lambda_0 = 2\pi\, d\, f_0 \sin\theta_0/c$ (ce qui est $360\,d\,f\sin\theta/c$ en degrés). À une autre fréquence $f$, le front d'onde incident à l'angle $\theta$ produit un déphasage $2\pi d f \sin\theta / c$ ; le maximum est atteint quand ce déphasage compense $\Delta\varphi$ :

$$\sin\theta(f) = \sin\theta_0\,\frac{f_0}{f}.$$

Un vrai retard (ligne à retard) donnerait un $\theta$ indépendant de $f$ ; ici, le faisceau « glisse » pendant que le chirp balaie. Au premier ordre : $\Delta\theta \approx -\tan\theta_0\ \Delta f / f_0$, avec $\Delta f/f_0 = 500/10150 = 4{,}9\ \%$ sur toute la bande, soit $\pm 2{,}5\ \%$ en $\sin\theta$ autour du centre.

### 3.2 Chiffres

**[calculé]**, réglage à $f_0 = 10{,}15$ GHz :

| $\theta_0$ | $\theta(9{,}9)$ | $\theta(10{,}4)$ | étalement total |
|---|---|---|---|
| 0° | 0° | 0° | 0° |
| 30° | 30,84° | 29,21° | 1,63° |
| 60° | 62,61° | 57,69° | 4,92° |

Comparaison avec la largeur du faisceau : à 30°, l'étalement est 6 % (Blackman, 25,7° de largeur) à 10 % (uniforme, 15,6°) du faisceau ; à 60°, 14 % (Blackman : $2 \times$ la demi-largeur visible = 35°) à 16 % (uniforme : 31°). Le gain dans la direction nominale aux bords de bande ne baisse que de 0,01 dB (30°) à 0,09 dB (60°, uniforme).

![Squint](fig/fig07_squint.png)

### 3.3 Conclusion et ce qui reste à surveiller

Le squint est **petit devant la largeur du faisceau** : il ne change ni le gain (< 0,1 dB) ni la position (centre de rampe correct). Deux effets de second ordre :

- **Les creux et lobes secondaires bougent pendant la rampe** : le niveau moyen sur la bande « remplit » les zéros du diagramme (les arcs fantômes du §5 en sont légèrement lissés). Les nulls ne sont pas utilisables comme rejection fine.
- **L'asymétrie montée/descente** : sur la rampe descendante le faisceau glisse en sens inverse ; la moyenne sur la période triangulaire est symétrique, tant que les deux rampes sont traitées ensemble.

La **menace plus sérieuse** est la calibration : les phases par élément ont été mesurées avec un HB100 à **10,4289 GHz**, c'est-à-dire **au-dessus** de la bande de chirp (9,9 – 10,4 GHz). Les offsets cuits dans la table sont ceux de 10,43 GHz ; à 9,9 GHz on est à 0,53 GHz de la fréquence de calibration. Cependant, la FI reste fixe (≈ 2,1 GHz) pendant le chirp : les différences de chemin **en FI et dans la Pluto** (y compris l'essentiel du saut de 177° entre les deux moitiés du réseau) ne varient pas avec la fréquence RF. Seul compte le **retard différentiel côté RF** entre éléments d'une même moitié, où les offsets mesurés s'étalent sur 73° (éléments 0–3) et 48° (éléments 4–7). Même si cet étalement était **entièrement** du retard, il vaudrait $73^\circ/(360 \times 10{,}43\ \text{GHz}) \approx 19$ ps. L'erreur de phase résiduelle vaut

$$\sigma_\varphi \approx 360^\circ\ \Delta f\ \delta\tau_{\text{rms}}.$$

**Hypothèse (non mesurée)** : $\delta\tau_{\text{rms}} = 15$ ps (borne : 20 ps). Alors, avec $\Delta f = 0{,}28$ GHz (centre de bande) et 0,53 GHz (bord bas) :

| $\delta\tau_{\text{rms}}$ | $\sigma_\varphi$ au centre | $\sigma_\varphi$ au bord bas | plancher Blackman correspondant (fig. 6b) |
|---|---|---|---|
| 15 ps | 1,5° | 2,9° | $-39$ dB $\to$ $-33$ dB |
| 20 ps (borne) | 2,0° | 3,8° | $-36$ dB $\to$ $-31$ dB |

Le taper Blackman perd donc **6 à 14 dB** de ses $-44$ dB théoriques selon la position dans la bande. C'est moins grave qu'un résidu de 5°, mais cela s'ajoute à la quantification. À **mesurer** : répéter la calibration HB100 à deux autres fréquences (par exemple 10,0 et 10,2 GHz) et comparer les phases.

---

## 4. Perte de balayage, élargissement et lobes de réseau

### 4.1 Géométrie

La phase entre éléments dépend de $u = \sin\theta$ : le réseau « voit » l'espace en $u$ avec une résolution fixe, de largeur $\Delta u \approx 0{,}886\,\lambda/(N d)$ (uniforme). Une largeur constante en $u$ devient en angle :

$$\Delta\theta \approx \frac{\Delta u}{\cos\theta_0}\ \Rightarrow\ \theta_{3\text{dB}}(\theta_0) \approx \frac{\theta_{3\text{dB}}(0)}{\cos\theta_0}.$$

Mathématiquement : $d u = \cos\theta\, d\theta$. **[calculé]** :

| | 0° | 30° | 60° |
|---|---|---|---|
| Uniforme, $\theta_{3\text{dB}}$ numérique | 13,5° | 15,6° | 31,1° |
| (formule $1/\cos$) | 13,5° | 15,6° | 27,0° |
| Blackman, $\theta_{3\text{dB}}$ numérique | 22,0° | 25,7° | $> 35^\circ$ (`*`) |
| (formule $1/\cos$) | 22,0° | 25,4° | 44,0° |

(`*` À 60°, le point haut à $-3$ dB du Blackman sort de l'espace visible ($u > 1$) : la largeur n'est plus définie, la demi-largeur basse vaut 17,5°.) À 60° la formule est optimiste et l'approximation de petits angles ne tient plus ; la forme exacte est $\theta_{\pm} = \arcsin(\sin\theta_0 \pm \Delta u/2)$.

À cet élargissement s'ajoute la **perte de balayage** : la surface effective de l'ouverture vue de l'angle $\theta_0$ est $A\cos\theta_0$, donc le gain varie en $\cos\theta_0$ (puissance) ; l'élément (patch) est plus directif (modèle $\cos^2\theta$ en pire cas). **[modèle]** : $-0{,}62$ / $-3{,}0$ dB à 30° / 60° (cos), $-1{,}25$ / $-6{,}0$ dB (cos²). Le facteur d'élément réel est à **mesurer** (balayer une cible fixe, relever l'amplitude vs angle).

![Largeur et perte](fig/fig09_largeur_perte.png)

![Facteur de réseau](fig/fig08_facteur_reseau.png)

*Lecture (fig. 8) : à 0°, le Blackman a un lobe principal large (22°) mais des lobes à $-45$ dB ; l'uniforme est étroit (13,5°) mais à $-13$ dB. À 60°, le Blackman voit apparaître une bosse à $-12$ dB vers $-75^\circ$ (voir §4.2).*

### 4.2 Lobes de réseau (« grating lobes »)

Le diagramme d'un réseau est périodique en $u$ de période $\lambda/d$. Un deuxième lobe principal (**lobe de réseau**) apparaît à $u_g = \sin\theta_0 - \lambda/d$ (côté négatif pour un pointage positif). Il est invisible si $\lvert u_g \rvert > 1$ :

$$\frac{d}{\lambda} < \frac{1}{1 + \lvert \sin\theta_{\max} \rvert}.$$

À 60° : seuil $1/1{,}866 = 0{,}536$. Le rapport $d/\lambda$ vaut 0,462 / 0,474 / 0,486 à 9,9 / 10,15 / 10,4 GHz : **le critère est respecté sur toute la bande** (et même à 90°, puisque $d/\lambda < 0{,}5$). Lobe de réseau à $u_g = -1{,}30$ / $-1{,}24$ / $-1{,}19$ (hors de $[-1, 1]$).

Mais **la marge n'est que de 0,19 en $u$ à 10,4 GHz**, de l'ordre d'une demi-largeur de faisceau (Blackman : $\Delta u_{3\text{dB}}/2 \approx 0{,}19$ à $0^\circ$). Le **flanc** du lobe de réseau entre dans l'espace visible : en pointant à 60°, la réponse du réseau seul à $-90^\circ$ vaut **$-5{,}0$ dB (Blackman) et $-21{,}6$ dB (uniforme) à 10,15 GHz, $-4{,}0$ / $-14{,}1$ dB à 10,4 GHz**. Le facteur d'élément $\to 0$ à $\pm 90^\circ$ masque le dernier point, mais il subsiste une bosse à $-12$ dB vers $-75^\circ$ (fig. 8, à droite). **Une cible forte vers $-75^\circ$ fabriquerait un fantôme quand le faisceau est à 60°.** D'où la recommandation d'un **secteur réduit à $\pm 45^\circ$ avec le Blackman** si les fantômes gênent, ou d'accepter $\pm 60^\circ$ en connaissance de cause. L'uniforme a ici un meilleur comportement en grand angle (lobes plus étroits).

---

## 5. Fantômes de lobes secondaires dans la vue de dessus

### 5.1 Le modèle

Le faisceau RX pointé en $\theta_s$ reçoit une puissance venant de la direction $\theta_k$ proportionnelle au diagramme **en puissance** $\lvert B(\theta_s,\theta_k)\rvert^2$ (le TX est fixe, donc **un seul** diagramme intervient). Une cible forte d'amplitude $a_k$ à la distance $R_0$ produit donc, dans la case de distance $R_0$ et pour **chaque** direction de pointage :

$$y(\theta_s) = \sum_k a_k\,\lvert B(\theta_s,\theta_k)\rvert^2 + n,\qquad \text{soit } \mathbf{y} = \mathbf{G}\,\mathbf{a} + \mathbf{n},\quad G_{sk} = \lvert B(\theta_s,\theta_k)\rvert^2.$$

Une détection apparaît pour chaque $\theta_s$ tel que $y(\theta_s) > \alpha P_n$, c'est-à-dire, en dB, tel que

$\underbrace{a_k^{\text{dB}}}_{\text{SNR de la cible forte}} + \underbrace{G_{\text{lobe}}^{\text{dB}}(\theta_s,\theta_k)}_{\text{niveau du diagramme, négatif}} > \underbrace{10\log_{10}\alpha}_{\approx 10{,}3\ \text{dB}}.$

Les détections sont toutes à la même distance $R_0$, donc sur un **arc de cercle centré sur le radar**, d'où le nom. Le **contraste** $a_k^{\text{dB}}$ nécessaire est donc $-G_{\text{lobe}}^{\text{dB}} + 10{,}3$ dB :

- uniforme ($-12{,}8$ dB) : $23$ dB suffisent ;
- Blackman idéal ($-44{,}6$ dB) : 55 dB ; Blackman réel (quantifié + cal. 5°, $-34{,}5$ dB) : **45 dB** ;
- un réflecteur métallique (mur, armoire, coin) à 3 m peut dépasser **40 à 50 dB** de SNR dans la case de distance (le SNR dépend de $\sigma/R^4$, un mur de 10 m$^2$ à 3 m vs une personne de 1 m$^2$ à 5 m donne déjà $10 + 8{,}9 = 19$ dB d'avance).

### 5.2 Simulation

**[simulé]** Réflecteur fort (SNR 50 dB à $-25^\circ$, 3 m) + personne (SNR 22 dB à $+20^\circ$, 5 m). 61 angles de $-60^\circ$ à $+60^\circ$, poids réels (quantifiés, erreurs de calibration fixes de 3,5° rms et 3 % rms), seuil CFAR idéal $\alpha = 10{,}67$ ($P_{fa} = 10^{-4}$, $N = 32$), réponse en distance gaussienne (largeur 0,3 m) pour isoler l'effet de l'antenne, bruit exponentiel. Vue « point le plus proche par direction ».

![Fantômes](fig/fig10_fantomes.png)

Détection : pour chaque direction, les cases au-dessus du seuil forment des paquets contigus ; on garde le **pic** de chaque paquet (comme `find_targets` du serveur), puis le paquet le plus proche.

Résultats :

| Pondération | Angles où une détection de l'arc à 3 m apparaît (réflecteur ou arc) | Personne (5 m, $+20^\circ$) détectée ? |
|---|---|---|
| Uniforme | **60 sur 61** (12 dans le lobe principal, 48 fantômes) | **non** : le plus proche est l'arc à 3,0 m |
| Blackman | **60 sur 61** (12 + 48) | oui, **de justesse** |

Le point le plus important : **avec un contraste de 50 dB, le Blackman ne supprime pas l'arc**, il le laisse sur 48 angles hors du lobe principal, comme l'uniforme. Niveau du réflecteur vu par le faisceau à 25–45° de sa direction : médiane $-16{,}8$ dB (uniforme), $-26{,}6$ dB (Blackman) ; au-delà de 45° : $-20{,}0$ / $-32{,}5$ dB. Un SNR de 50 dB laisse 7 à 20 dB au-dessus du seuil (50 − 20 − 10,3 ≈ 20 dB pour l'uniforme à 25–45° ; 50 − 32,5 − 10,3 ≈ 7 dB pour le Blackman au-delà de 45°) : l'arc est net dans les deux cas.

La personne n'apparaît avec le Blackman que par hasard de position. Quand le faisceau pointe à $+20^\circ$, le réflecteur (à $-25^\circ$) y est vu à $-40{,}4$ dB (Blackman, avec les erreurs de calibration), donc un fantôme à $50 - 40{,}4 = 9{,}6$ dB de SNR, sous le seuil de 10,3 dB avec **0,7 dB de marge seulement**. Avec l'uniforme, le même fantôme est à $-28{,}4$ dB, donc 21,6 dB de SNR : il cache la personne. Le niveau de $-40{,}4$ dB ne varie pas sur la bande (9,9 – 10,4 GHz) : le squint n'aide pas. Un réflecteur 1 dB plus fort ou une erreur de calibration un peu plus grande ferait disparaître la personne.

Le taper Blackman remonte surtout le contraste nécessaire de $\approx 23$ dB (uniforme) à $\approx 45$ dB.

Pourquoi le plus proche et non pas le plus fort ? La vue « plus proche point » **ne garde qu'une détection par direction** : le fantôme à 3 m **cache** une vraie cible à 5 m dans la même direction. C'est une perte d'information, pas seulement une fausse alarme.

**Nuance** : cette simulation isole l'effet d'antenne ; elle n'inclut pas les lobes de distance (§6.3), qui élargissent l'arc le long de la distance.

### 5.3 Parades (non implémentées)

- **Suppression des non-maxima en angle**, bon marché : pour chaque case de distance, ne garder que les maxima locaux sur l'axe des angles ; un fantôme est une copie **plus faible** du maximum situé à l'angle de la vraie cible. Valable tant que deux cibles ne sont pas à la même distance.
- **Déconvolution** (travail futur) : on connaît $\mathbf{G}$, résoudre $\min_{\mathbf{a}\ge 0}\lVert \mathbf{y} - \mathbf{G}\mathbf{a}\rVert^2$ (NNLS), ou la méthode **CLEAN** (retirer itérativement le maximum multiplié par son diagramme). $\mathbf{G}$ est mal conditionnée (faisceau de 22° pour un pas de 2° : colonnes presque colinéaires), donc régularisation nécessaire ; et $\mathbf{G}$ dépend de la calibration et de la fréquence (§3).
- **Tronquer** la plage de distance (portée maximale) et du secteur.

---

## 6. Distance : résolution, peigne, lobes, champ proche, fuite

### 6.1 Relations de base

$$R = \frac{c\,f_b}{2S},\qquad S = \frac{B}{T} = 10^{12}\ \text{Hz/s}\ \Rightarrow\ R = 1{,}5\times10^{-4}\ \text{m/Hz}.$$

| Quantité | Valeur |
|---|---|
| 1 kHz de battement | 0,15 m |
| 1 bin FFT (146,5 Hz) | 0,022 m |
| Résolution $c/2B$ (soit $f_b = 1/T = 2$ kHz) | 0,30 m = environ 14 bins |
| Portée max. (Nyquist, décalage de 100 kHz) | $(300-100)$ kHz $\to$ 30 m |

**Pourquoi 0,3 m et pas 0,022 m ?** Deux cibles séparées de $\Delta R$ donnent deux battements espacés de $\Delta f = 2S\Delta R/c$. On ne les sépare que si $\Delta f \gtrsim 1/T$ (la durée utile d'un battement est $T$, une rampe), d'où $\Delta R = c/(2ST) = c/(2B)$. **La FFT de 4096 points est sur-échantillonnée d'un facteur ~14 par rapport à la résolution** : les 0,022 m/bin sont un pas d'échantillonnage, pas une résolution. Conséquence directe : les bins voisins sont corrélés (cela compte pour le CFAR, §7).

### 6.2 Le peigne : capture non synchronisée

**Modèle retenu.** Un battement de fréquence $f_b$ n'existe que pendant les rampes montantes (sur la rampe descendante, il se retrouve de l'autre côté du décalage de 100 kHz ; le raisonnement vaut pour chaque côté). C'est donc un **signal porteur modulé par une porte périodique** de période $2T = 1$ ms et de durée $T$ (rapport cyclique 1/2) :

$$s(t) = e^{j2\pi f_b t}\,g(t),\quad g(t) = \sum_m \mathrm{rect}\!\Big(\frac{t-2mT}{T}\Big)\ \Rightarrow\ g(t) = \sum_k c_k\,e^{j2\pi k t/(2T)},\quad c_k = \tfrac12\,\mathrm{sinc}\!\big(\tfrac{k}{2}\big),$$

où $\mathrm{sinc}(x) = \sin(\pi x)/(\pi x)$. Le spectre est un **peigne** : raies à $f_b + k/(2T)$ (tous les 1 kHz = 0,15 m), d'amplitude relative $\mathrm{sinc}^2(k/2)$, enveloppe $\mathrm{sinc}^2(fT)$ de largeur $1/T = 2$ kHz. Les raies **paires** ($k = \pm 2, \pm 4$) tombent sur les zéros de l'enveloppe (rapport cyclique exactement 1/2) ; restent $k = 0, \pm1, \pm3, \pm5 \dots$.

**[calculé]** Niveaux des raies, relatif à la raie centrale : $k=\pm1$ : $-3{,}9$ dB ; $\pm3$ : $-13{,}5$ dB ; $\pm5$ : $-17{,}9$ dB ; $\pm7$ : $-20{,}8$ dB. Simulation FFT 4096 points avec fenêtre de Hann, **quatre décalages de départ différents** : les amplitudes sont **identiques** (la position de départ ne change que les phases des raies, pas leurs niveaux).

![Peigne](fig/fig11_peigne.png)

Conséquences :

- Une cible n'est pas une raie mais un **paquet de 3 raies** (0, $\pm 1$ kHz) à moins de 4 dB l'une de l'autre : le maximum de bruit peut sauter d'une raie à l'autre, soit $\pm 0{,}15$ m. **Pour estimer la distance, il faut le centroïde du paquet** (c'est ce que fait `FMCW_Radar_CFAR.py`), pas le bin maximum.
- **Pas de cohérence de phase** entre captures (pas de synchronisation) : on ne peut qu'additionner des **puissances**, jamais moyenner le signal complexe. Pas de gain d'intégration cohérente, pas de Doppler par FFT lente.
- La résolution reste $c/2B = 0{,}3$ m, quoi qu'on fasse avec les 4096 points.

### 6.3 Lobes de distance d'une cible forte

Avec le modèle de porte, la puissance des raies décroît en $\mathrm{sinc}^2(k/2) \approx 4/(\pi k)^2$ : **$-20{,}8$ dB à 1,05 m, $-24{,}8$ dB à 1,65 m, $-34{,}3$ dB à 4,95 m** du pic. C'est une décroissance **lente** ($1/\Delta R^2$). Une cible forte de 50 dB de SNR a donc encore +29 dB à 1 m : au-dessus du seuil CFAR (10 dB), des « lobes de distance » apparaissent le long de la direction de la cible forte, dans la case de distance et ses voisines.

**À mesurer** : le pied réel peut différer du modèle de porte pour de vraies raisons (non-linéarité de la rampe, temps d'établissement de la PLL au retournement, qui rend une partie de la rampe inutilisable, bruit de phase du LO). Il faut le relever avec une cible métallique isolée. Une fenêtre de pondération sur la FFT **n'efface pas** ces lobes (ils sont dans le signal, pas dans le spectre de la fenêtre) ; une synchronisation de la capture sur la rampe (labs « ChirpSync » avec TDD, avec le piège du §9) permettrait de retirer le retournement.

### 6.4 Champ proche (sous 0,9 m)

Pour une cible à la distance $R$, le front d'onde est sphérique : l'écart de chemin au bord de l'ouverture ($\pm L/2$) par rapport au centre est $\Delta = (L/2)^2/(2R) = L^2/(8R)$, soit une erreur de phase

$$\delta\varphi = \frac{2\pi L^2}{8R\lambda} = \frac{\pi L^2}{4R\lambda}\quad\Big(= \frac{360^\circ L^2}{8R\lambda}\Big).$$

Le critère usuel « champ lointain » prend $\delta\varphi \le \pi/8 = 22{,}5^\circ$ (soit $\lambda/16$), ce qui donne exactement $R \ge 2L^2/\lambda$. **[calculé]** : $L = 0{,}112$ m, $\lambda = 29{,}5$ mm $\to 2L^2/\lambda = 0{,}85$ m. Erreur de phase : 38,2° à 0,5 m ; **23,9° à 0,8 m** ; 21,2° à 0,9 m ; 9,6° à 2 m.

Conséquences en dessous de 0,85 m : le faisceau est **défocalisé** (la phase en $x^2$ n'est pas compensée par le pointage, qui est linéaire en $x$) : le lobe s'élargit, le gain baisse, les creux se comblent. On pourrait focaliser en ajoutant un terme quadratique à la table de phases, mais pour **une** distance.

![Champ proche](fig/fig12_champ_proche.png)

### 6.5 Fuite TX → RX et portée minimale

La fuite apparaît entre 0,55 et 0,7 m (« distance apparente »), à **tous les angles**, puisque le TX est fixe et le couplage ne dépend pas de la direction du faisceau RX (en gros). 0,6 m de distance apparente est $f_b = 0{,}6/1{,}5\times 10^{-4} = 4$ kHz, soit un retard de 4 ns : une différence de longueur de câbles et de plan de masse d'environ 1,2 m dans l'air (0,8 m en câble). Avec le peigne (±0,15 m à $-4$ dB), l'enveloppe ($\pm 0{,}3$ m) et les raies $\pm 3$ kHz ($\pm 0{,}45$ m, $-13{,}5$ dB), la fuite déborde jusque vers 0,85 à 1 m. La **portée minimale de 0,8 m** est donc un compromis : juste au-delà du champ proche (0,85 m) et de l'essentiel de la fuite, mais la fuite **forte** (plus forte que les cibles) laisse un pied jusqu'à plus loin. Parade : enregistrer un **fond à vide** et le soustraire en puissance (la fuite est statique).

---

## 7. CFAR

### 7.1 Le seuil et pourquoi $\alpha = N(P_{fa}^{-1/N}-1)$

En l'absence de cible, une case de la FFT de puissance (somme de deux voies, bruit gaussien complexe) a une puissance **exponentielle** de moyenne $P_n$ : $p(x) = e^{-x/P_n}/P_n$. Le CA-CFAR estime $P_n$ par la moyenne $Z = \frac1N\sum_{i=1}^N x_i$ de $N$ cellules de référence, et compare à $T = \alpha Z$. La probabilité de fausse alarme est $P_{fa} = \mathbb{E}\big[e^{-\alpha Z/P_n}\big]$ ; comme $NZ/P_n$ suit une loi Gamma de paramètre $N$, la fonction génératrice des moments donne

$$P_{fa} = \Big(1 + \frac{\alpha}{N}\Big)^{-N}\quad\Longleftrightarrow\quad \alpha = N\big(P_{fa}^{-1/N}-1\big).$$

Aucune connaissance de $P_n$ n'est nécessaire : le taux de fausses alarmes est **constant** (d'où « CFAR »). **[calculé]** pour $N = 32$ :

| $P_{fa}$ | $\alpha$ | seuil au-dessus du bruit moyen |
|---|---|---|
| $10^{-2}$ | 4,95 | 6,9 dB |
| $10^{-3}$ | 7,71 | 8,9 dB |
| $10^{-4}$ | 10,67 | 10,3 dB |
| $10^{-6}$ | 17,28 | 12,4 dB |

Perte CFAR (comparée à un seuil connu $-\ln P_{fa}$, 9,64 dB pour $10^{-4}$) : $N = 8$ : $\alpha = 17{,}3$ (12,4 dB, perte 2,8 dB) ; $N = 16$ : 11,0 dB ; $N = 32$ : 10,3 dB (perte 0,64 dB) ; $N = 64$ : 10,0 dB.

### 7.2 Sensibilité au biais d'estimation

Si le bruit **réel** à la case sous test dépasse de $b$ dB (facteur $g = 10^{b/10}$) celui estimé par les cellules de référence, la probabilité réelle devient

$$P_{fa}^{\text{réel}} = \Big(1 + \frac{\alpha}{N g}\Big)^{-N}.$$

**[calculé]** ($N = 32$) : pour $P_{fa}$ nominale $10^{-4}$, un biais de $+3$ dB donne $7{,}1\times10^{-3}$ (soit **71 fois** plus) ; $+6$ dB : $7{,}6\times10^{-2}$ (762 fois). Pour $10^{-6}$ : $4{,}7\times10^{-4}$ (+3 dB, 470 fois) et $1{,}7\times10^{-2}$ (+6 dB). **Plus la $P_{fa}$ visée est faible, plus le biais est destructeur** (on est sur la queue de la loi).

![CFAR : Pfa vs biais](fig/fig13_cfar.png)

D'où viennent les biais ici ?

- **Bord d'un fouillis ou d'un pied de cible** : la case sous test est dans le pied du lobe de distance d'une cible forte (§6.3) ou dans un arc fantôme (§5), alors que les cellules de référence, plus loin, voient seulement du bruit : biais positif, rafales de fausses alarmes.
- **Auto-masquage** : à l'inverse, si le peigne de la cible lui-même (raies à $\pm 1$ et $\pm 3$ kHz) tombe dans les cellules de référence, $Z$ est trop grand, le seuil monte, la cible est perdue (biais négatif sur le test : perte de détection).
- **Corrélation entre bins** : la fenêtre (Hann, bande équivalente de bruit ≈ 1,5 bin) corrèle les cases voisines ; $N = 32$ cellules corrélées valent $N_{\text{eff}} \approx 21$ cellules indépendantes, pour lesquelles ($\alpha = 10{,}67$ conservé) la $P_{fa}$ réelle est $(1 + 10{,}67/21)^{-21} \approx 1{,}8\times10^{-4}$ au lieu de $10^{-4}$ (soit 1,8 fois). Il faut recalculer $\alpha$ avec $N_{\text{eff}}$ ($\alpha = 11{,}56$, 10,6 dB).

### 7.3 Cellules de garde

Les cellules de garde existent pour que la cible testée ne pollue pas son propre seuil. Ici la cible occupe, en bins : l'enveloppe principale $\pm 1/T$ = $\pm 2$ kHz = **$\pm 13{,}7$ bins** ; le peigne $k = \pm 1$ à $\pm 6{,}8$ bins ; $k = \pm 3$ à $\pm 20{,}5$ bins ($-13{,}5$ dB) ; $k = \pm 5$ à $\pm 34$ bins ($-17{,}9$ dB). Recommandation : **garde de $\pm 20$ bins ($\pm 0{,}44$ m) au moins**, 16 + 16 cellules de référence au-delà. Compromis : plus la garde est grande, plus la fenêtre de référence s'éloigne de la case testée et moins elle suit un changement local de bruit (biais).

### 7.4 Nombre de fausses alarmes par balayage

Plage 0,8 – 20 m : $(20-0{,}8)/0{,}022 = 874$ bins ; 61 angles ; **53 300 cases** par balayage. Mais l'indépendance statistique est à l'échelle de la résolution : $(20-0{,}8)/0{,}3 = 64$ cellules indépendantes par direction, soit 3 900 cellules indépendantes par balayage.

| $P_{fa}$ | fausses alarmes / balayage (toutes les cases) | (cellules indépendantes) |
|---|---|---|
| $10^{-2}$ | 533 | 39 |
| $10^{-3}$ | 53 | 3,9 |
| $10^{-4}$ | 5,3 | 0,39 |
| $10^{-5}$ | 0,53 | 0,04 |
| $10^{-6}$ | 0,05 | 0,004 |

(La vérité est entre les deux : des cases corrélées donnent des fausses alarmes **groupées** ; un événement de bruit fort en fait plusieurs d'un coup.) À 1,2 balayage/s, $P_{fa} = 10^{-4}$ donne 0,5 à 6 fausses alarmes par seconde. Dans une vue « point le plus proche », une fausse alarme à courte distance **cache** la vraie cible de sa direction : préférer $P_{fa} \le 10^{-5}$ **et** une persistance sur plusieurs balayages (la scène est statique : exiger 2 détections sur 3 balayages réduit la $P_{fa}$ effective de plusieurs ordres de grandeur pour un coût de latence ≈ 1 s).

---

## 8. Charge côté Pi et flux vers le navigateur

### 8.1 Calcul sur un Raspberry Pi 4

**Mesuré** : `t_proc_ms` médian de **2,3 ms** sur le Pi (même code de traitement, mode `--sim`, max 4,3 ms) et de 1,3 à 1,6 ms sur le Mac. La décomposition ci-dessous reste **[estimée]** :

| Étape | Estimation (Pi 4, numpy 1.23) |
|---|---|
| Lecture libiio locale 4096 × 2 voies (32 ko) et conversion | ~0,1 ms |
| Somme des 2 voies + fenêtre | ~0,1 ms |
| FFT complexe de 4096 points (pocketfft) | 0,3 – 0,6 ms (de l'ordre de 50 µs sur un PC récent, 5 à 10 fois plus lent sur un cœur A72) |
| $\lvert\cdot\rvert^2$, CFAR par sommes cumulées, regroupement | 0,5 – 1 ms |
| Extraction des ~275 valeurs utiles + sérialisation JSON | 0,2 – 0,5 ms |
| **Total** | **1,5 à 3 ms** (on a pris 3 ms) |

Le serveur actuel exécute le traitement **dans le même fil** que la capture (`Scanner._step`, « le seul fil qui touche au matériel ») : le temps de traitement s'ajoute donc au temps de capture (17,2 ms par angle) et le serveur mesure lui-même `t_steer_ms`, `t_rx_ms`, `t_proc_ms` par pas : **ce sont les valeurs à lire pour remplacer mes estimations**. Le traitement occupe **22 %** d'un cœur à 73 pas/s (13,65 ms par pas) et **44 %** à 143 pas/s (6,83 ms par pas). Il tient dans le temps de capture, mais avec une marge de seulement un facteur 2,3 au plus rapide.

**GIL.** Python n'exécute qu'un fil à la fois. Les appels libiio (ctypes) **relâchent** le GIL pendant que le DMA remplit le tampon ; le thread de traitement peut donc tourner en même temps que la capture. En revanche, les appels numpy ne relâchent pas toujours le GIL (la FFT pocketfft de numpy 1.23 : **[à vérifier]**) : un fil qui veut le GIL attend la fin d'un appel (< 1 ms ici) ; l'intervalle de commutation forcée de Python vaut 5 ms. Risque : une latence jusqu'à ~1 ms sur le `rx()` suivant. Parades : un fil de capture et un fil de traitement avec une file de taille 2 ; ou un processus séparé (4 cœurs) si on observe des pertes.

### 8.2 Flux SSE

Profil : ~275 flottants par pas (profil de distance utile + détections), 73 à 143 pas/s.

| | par pas | à 73 pas/s | à 143 pas/s |
|---|---|---|---|
| Binaire (float32, 4 octets) | 1,1 ko | 80 ko/s | 157 ko/s |
| JSON texte (~9 octets/valeur) | 2,5 ko | 181 ko/s (1,4 Mbit/s) | 354 ko/s (2,8 Mbit/s) |

Négligeable pour un Wi-Fi à plusieurs dizaines de Mbit/s. Les vrais points d'attention :

- **Contre-pression** : un client lent ne doit jamais bloquer la boucle d'acquisition. **Déjà fait** : une file bornée par navigateur (4000 messages, soit ≈ 65 s à 61 pas/s) ; quand elle est pleine, le serveur abandonne les anciens messages ; l'écriture groupe jusqu'à 64 messages déjà en attente (moins d'appels système).
- **Latence du Wi-Fi** : elle n'est **plus dans la boucle de commande** ; elle ne fait que retarder l'affichage de 20 à 70 ms. La gigue n'a plus d'effet sur la mesure. C'est le gain majeur de l'architecture.
- **Navigateur** : le rendu vise 60 images/s, soit 16 ms par image. 143 messages/s ne doivent pas déclencher 143 dessins : recevoir, mettre à jour un modèle en mémoire, redessiner une fois par `requestAnimationFrame`. Dessiner 61 arcs de points est trivial (< 2 ms) ; le coût vient du JSON.parse (2,5 ko × 143/s) et d'un éventuel B-scan en `canvas` (à faire par colonne).
- Envoi en **un message par balayage** (61 pas) possible (~150 ko JSON à 1,2 Hz) si on préfère une carte complète à une mise à jour incrémentale.

---

## 9. Pièges matériels et système

1. **Un seul propriétaire du matériel.** Un seul processus doit parler à la Pluto et aux ADAR1000/PLL (`CLAUDE.md` du dépôt). Avec le serveur sur le Pi : ne pas laisser tourner en même temps `iiod` sollicité depuis le Mac (anciens scripts) ni deux instances du serveur. Le séquenceur RAM ajoute un propriétaire potentiel du **bus SPI** (pilote noyau vs `spidev`).
2. **Pluto sur l'USB 2 du Pi.** Débit nécessaire : 2 voies × 600 kéch/s × 4 octets (I et Q en int16) = **4,8 Mo/s**, très inférieur aux ~35 Mo/s pratiques de l'USB 2.0 haute vitesse (14 %). Le Wi-Fi du Pi 4 est sur un bus séparé (SDIO), il ne concurrence pas l'USB. À vérifier : l'URI de la Pluto vue depuis le Pi (`usb:` ou l'Ethernet-sur-USB `ip:192.168.2.1`), le courant d'alimentation de la Pluto depuis les ports du Pi, et que la Pluto (mode 2r2t) reste détectée après un rebranchement.
3. **Horloge et thermique du Pi.** Le Pi 4 réduit sa fréquence vers 80 – 85 °C. La carte est à ~40 °C (moniteur AD7291). Charge de 25 à 45 % d'un cœur : pas de problème attendu ; surveiller `vcgencmd get_throttled` et la tension d'alimentation (sous-tension = ralentissement).
4. **Limite de verrouillage du PLL : 12,55 GHz.** Le LO vaut RF + FI = jusqu'à 12,5 GHz ; **la marge n'est que de 50 MHz**. Au-dessus de ~12,55 GHz le VCO décroche (Vtune sature) et le signal disparaît sans message : les labs « FMCW » du dépôt montent à 12,645 GHz et sont signalés WARN par `health_check`. Le serveur doit **refuser** toute configuration de chirp dont le LO max dépasse 12,55 GHz.
5. **TDD laissé armé.** Les labs ChirpSync / Range_Doppler laissent le TDD de la Pluto armé : le canal 1 bloque le DMA RX (`OSError: Errno 110` ou attente infinie), le canal 2 bloque le TX (zéros émis). Appeler `reset_tdd()` **au démarrage du serveur**, **Attention** : `fmcw_core.py` fait `sdr._ctx.set_timeout(0)`, c'est-à-dire une attente **infinie** : si le DMA se bloque malgré tout, le fil du balayage se fige sans message. Un délai borné (quelques centaines de ms) + un message d'erreur SSE rendrait la panne visible.
6. **Scène statique.** Le balayage prend $T_{\text{bal}}$ ; une cible qui bouge de plus d'un faisceau (tangentiellement) ou d'une résolution (radialement) pendant ce temps est floue ou apparaît à deux endroits. Vitesse limite : $v_{\tan} = \theta_{3\text{dB}}\,R/T_{\text{bal}}$ (faisceau 22° = 0,384 rad) et $v_{\text{rad}} = 0{,}3/T_{\text{bal}}$ **[calculé]** :

   | Scénario | $T_{\text{bal}}$ | $v_{\tan}$ à 3 m | $v_{\tan}$ à 5 m | $v_{\text{rad}}$ |
   |---|---|---|---|---|
   | A (pyadi série) | 12,5 s | 0,09 m/s | 0,15 m/s | 0,02 m/s |
   | B (pyadi série, premier essai, mesuré) | 6,10 s | 0,19 m/s | 0,31 m/s | 0,05 m/s |
   | C | 1,24 s | 0,93 m/s | 1,55 m/s | 0,24 m/s |
   | D (serveur actuel) | 1,01 s | 1,15 m/s | 1,91 m/s | 0,30 m/s |
   | D avec recouvrement | 0,87 s | 1,33 m/s | 2,22 m/s | 0,35 m/s |
   | D' | 0,63 s | 1,82 m/s | 3,04 m/s | 0,47 m/s |

   Une personne qui marche (~1 m/s) était **floue** avant (0,1 à 0,3 m/s de limite) ; pour D elle est à la limite (1,1 m/s à 3 m), et à peu près figée pour D' (1,8 m/s). La limite radiale (0,3 m/s) reste, elle, **plus basse que la marche** : une personne qui avance vers le radar change de case de distance pendant un balayage. L'effet Doppler lui-même est négligeable : 1 m/s donne $2v/\lambda = 68$ Hz (moins d'un bin de 146 Hz) et un décalage de distance de 0,01 m.
7. **Multi-trajets et sol.** Un radar à hauteur de table reçoit aussi le rebond sur le sol (les patchs ont un diagramme vertical large). Pour une antenne et une cible à la hauteur $h_a$, $h_t$, l'écart de chemin est $\approx 2h_ah_t/R$ : 0,4 m pour $h_a = h_t = 1$ m, $R = 5$ m. C'est de l'ordre de la résolution (0,3 m) : le rebond **se mélange** à la cible (évanouissements en $\lambda/2 = 15$ mm de déplacement, biais de distance de l'ordre de 0,1 à 0,2 m). Les rebonds sur murs créent des cibles fantômes **plus loin**, qui sont invisibles dans une vue « plus proche point » mais gênent une vue à toutes les distances. **[estimé]**.
8. **L'antenne TX est fixe**, seul le faisceau **RX** balaie. Le diagramme est donc **à sens unique** : les lobes secondaires ne sont atténués qu'**une** fois (en puissance : $-12{,}8$ dB pour l'uniforme ; un TX et un RX tous deux balayés donneraient le produit des deux diagrammes, soit $-26$ dB). L'éclairement du TX joue de plus un rôle de pondération supplémentaire sur la scène (les cibles hors axe sont moins éclairées). Le SNR d'une cible dépend du TX **et** du RX : à 60° on cumule la perte du faisceau RX et celle de l'éclairement TX.
9. **La RAM masque le pointage SPI, sans erreur.** Tant que la RAM des faisceaux reste active (`beam_mem_enable = 1`), les labs qui pointent en SPI (`set_beam_phase_diff`) sont **ignorés** : le faisceau ne bouge plus et aucune erreur n'est levée. Parade en place : `setup_hardware` désactive la RAM et le séquenceur au démarrage, `close()` du serveur les désactive à l'arrêt, Ctrl-C ou SIGHUP aussi (`deploy.sh`) ; un arrêt brutal (coupure d'alimentation, `kill -9`) la laisse active jusqu'au prochain `setup_hardware`.
10. **Saturation des voies de la Pluto.** Une cible très forte proche (SNR 50 dB) se rapproche de la pleine échelle du convertisseur : l'écrêtage crée des harmoniques qui ressemblent aux fantômes. À surveiller par le niveau crête du tampon.

---

## 10. Synthèse : tableau des risques

Probabilité (P) : F = faible, M = moyenne, É = élevée. Impact (I) : F, M, G = grand.

| # | Risque | P | I | Parade |
|---|---|---|---|---|
| 1 | Désynchronisation indice logiciel / matériel (impulsion perdue ou doublée, ou front sans `gen_clk`) : carte entière décalée sans alarme | M | G | **Déjà fait** : ré-armement à chaque balayage. **Reste** : balises « aveugles » tous les 16 états (le contrôle `expected` est logiciel seulement) |
| 2 | Deux ADAR1000 non synchrones (une seule puce rate une impulsion) : faisceau cassé | F | G | Une seule ligne GPIO vers les deux LDRX (**à vérifier sur le schéma**) ; balises testées voie par voie |
| 3 | Tampons noyau libiio > 1 : données de l'angle précédent mélangées | F | G | **Déjà fait** dans `server.py` (`set_kernel_buffers_count(1)`) ; à reprendre dans tout autre programme qui utilise `fmcw_core` ; test d'une cible fixe avec/sans écarté |
| 4 | Calibration faite à 10,43 GHz, hors bande de chirp : phases résiduelles de 1,5 à 4° (hypothèse $\delta\tau \le 20$ ps), lobes Blackman à $-39$ / $-31$ dB | M | M | Calibrer à deux autres fréquences, mesurer $\delta\tau$ ; calibrer au centre de bande ; recalculer la table |
| 5 | Table RAM obsolète après recalibration (calibration cuite) | M | M | Hachage des `.pkl` stocké avec la table ; refus d'afficher si désaccord |
| 6 | RAM restée active après un arrêt brutal : les labs SPI sont ignorés sans erreur | M | M | `setup_hardware` désactive RAM + séquenceur au démarrage ; ne pas lancer d'autre lab avant d'avoir arrêté proprement le serveur |
| 7 | Fantômes de lobes secondaires cachant une cible plus lointaine (vue « plus proche point ») : 60 angles sur 61 avec un réflecteur de 50 dB, quel que soit le taper | É | G | Blackman (ne suffit pas à 50 dB) ; suppression des non-maxima en angle ; fond à vide ; NNLS / CLEAN en travail futur |
| 8 | Lobes de distance d'une cible forte (pied de $1/\Delta R^2$ du peigne) | M | M | Garde de ±20 bins ; mesurer le pied réel avec une cible isolée ; synchronisation de capture (futur) |
| 9 | Biais du CFAR (+3 dB = 71 fois plus de fausses alarmes à $10^{-4}$) | É | M | $N_{\text{eff}}$ ; garde 20 bins ; $P_{fa} \le 10^{-5}$ ; persistance 2 sur 3 |
| 10 | Fuite TX → RX et champ proche (0,55 – 0,85 m) | É | F | Portée minimale 0,8 m ; fond à vide ; focalisation en champ proche seulement si besoin |
| 11 | Perte de balayage et élargissement à grand angle (−3 à −6 dB, faisceau > 35° à 60°) ; lobe de réseau (bosse à $-12$ dB vers $-75^\circ$) | É | M | Limiter le secteur à $\pm 45^\circ$ pour le Blackman ; corriger le SNR par $1/\cos\theta$ ; mesurer le facteur d'élément |
| 12 | Squint de $\pm 2{,}5^\circ$ à 60° | É | F | Rien à faire (14 % du faisceau) ; régler les phases au centre de bande |
| 13 | GIL / latence numpy sur le Pi (perte de buffers) | F | M | Threads capture / traitement, file courte ; processus séparé si besoin |
| 14 | Client SSE lent bloque l'acquisition | F | M | **Déjà fait** : files bornées, abandon des anciens messages ; côté page, un dessin par `requestAnimationFrame` |
| 15 | Matériel pris par un autre processus (iiod depuis le Mac, deux serveurs) ou TDD armé ; DMA bloqué avec timeout infini (`set_timeout(0)`) | M | G | Verrou de fichier au démarrage ; `reset_tdd()` (déjà dans `setup_hardware`) ; délai de lecture borné + erreur SSE |
| 16 | LO au-dessus de 12,55 GHz : PLL décroché, signal absent sans erreur | F | G | Validation de la configuration ; `health_check` avant chaque démarrage |
| 17 | Cible mobile > $v_{\tan}$ ou $v_{\text{rad}}$ : image floue | M | F | Cadence 1,0 à 1,4 s (0,87 s avec recouvrement, 0,59 s sans écart) ; avertir l'utilisateur ; ne pas interpréter la vitesse |
| 18 | Pi : thermique, alimentation USB de la Pluto, rebranchement | F | M | `vcgencmd get_throttled` ; alimentation dédiée ; reconnexion automatique |
| 19 | Lecture `rx()` plus lente que la capture sur le Pi (+3 ms par tampon sur le Mac) : balayage 1,4 s au lieu de 1,0 s | M | F | Déjà instrumenté (`t_proc_ms` par pas) : lire les valeurs ; recouvrir capture et traitement si besoin |

### Plan de vérification court (ce qu'il faut mesurer avant de se fier à ce rapport)

1. Lire `t_proc_ms` et `t_rx_ms` affichés par le serveur sur le Pi (valide les 3 ms et le coût de l'écarté) ; le pointage (3,6 ms et 0,53 ms) est déjà mesuré par `bench_steer.py`.
2. Diagramme d'une cible fixe avec `settle_reads = 0` puis `1` (valide D').
3. Test d'intégrité du séquenceur : balises, injection volontaire d'une impulsion en trop et d'un front sans `gen_clk`.
4. Re-calibration à deux fréquences (valide l'hypothèse $\delta\tau$ du §3.3).
5. Pied des lobes de distance d'une cible métallique seule (valide le modèle de porte du §6.3) et amplitude de la fuite vs angle.
6. Niveau des fantômes (SNR contre angle) avec un réflecteur fort à distance connue : comparer au diagramme calculé ici.
7. Rejouer `bench_steer.py` depuis le Mac à plusieurs moments, pour savoir si le Wi-Fi a bien deux régimes (§1.2 : 78 ms au premier essai, 184 ms aujourd'hui pour le même pointage pyadi).

*Fin du rapport. Générateur de figures : `rapports/figures.py` (python de l'environnement `phaser`, backend Agg).*
