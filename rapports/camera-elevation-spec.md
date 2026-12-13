# Caméra : élévation par YOLO (demande de Lucas, 2026-12-13)

Texte de Lucas (dicté) :

> Actuellement on n'a rien qui permette de gérer l'angle en phi [= l'élévation, la hauteur]. Au début tu essaies d'y aller avec un zoom à 0. Si tu ne trouves pas de drone avec un zoom à 0, tu te lèves jusqu'à en trouver un. Si tu ne trouves pas, tu continues d'aller de haut en bas en continu.
>
> Il faut une sorte de distance : si tu as un angle qui au début est à 100° et ensuite un à 101°, c'est la même vague en haut et en bas [on continue la recherche en élévation]. Mais si tu en as un à 100 et un à -80, tu reprends 0.
>
> À partir du moment où tu as trouvé ton drone dans ton champ de vision, tu le centres et tu zoomes dessus autant que possible, jusqu'à ce que tu l'aies en entier dans ton champ de vision.
>
> C'est que pour la hauteur. Pour l'azimut tu le fais entièrement à l'aide du radar. YOLO à 100 % pour la hauteur, pas pour l'azimut. Fais en sorte que ce soit une option, et qu'on puisse envoyer nous-mêmes à la main une élévation constante dans l'UI.

Attention aux noms : dans le pont (zr30_bridge.py), φ = azimut et θ = angle depuis le zénith (90 = horizon). Lucas appelle « phi » la hauteur. Dans le code et les rapports on écrit « élévation » (tangage) et « azimut » (lacet) pour éviter la confusion.
