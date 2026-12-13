# Calibration auto par points connus : interface web

Fichiers touchés : web_scan/static/index.html, web_scan/static/app.js (style.css inchangé : la classe .grid2 existante suffit). server.py non touché.

## Fait
- index.html (fieldset du bouton Calibration auto) : champ texte acPoints (placeholder « 3 0 ; 5 -20 »), champs acTolR (0.6, pas 0.1, 0.2 à 5) et acTolA (12, pas 1, 1 à 60) côte à côte, ligne hint, title du bouton mis à jour.
- app.js :
  - parsePoints(txt) -> {pts, err} : points séparés par ; ou retour ligne ; r et θ séparés par espace/tab ; la virgule sépare r et θ seulement si le point n'a pas d'espace (« 3,-20 ») ; sinon c'est la virgule décimale (« 3,5 -20 »). Suffixes m et ° ignorés. r dans ]0,100], |θ| <= 90. Testé sous node sur 11 cas (extrait de la fonction).
  - btnAutocal : champ vide -> comportement d'avant ; sinon parse, erreur -> showMsg(err, true) sans poster ; sinon message « calibration sur N points en cours (environ 30 s)... » et post('/api/autocal', {points, tol_r, tol_a}) (tolérances bornées aux min/max des champs).
  - localStorage : aeris.acPoints, aeris.acTolR, aeris.acTolA, restaurés dans acInit() (appelé en fin de la partie boutons de bindControls), sauvegardés à chaque événement input.
  - Maj+clic sur cvTop : ajoute « r θ » (0,1 m / 1°) au champ, sans pickAngle ; clic simple inchangé.
  - drawAcPoints(c, px, py, R), appelée dans drawTop avant le repère radar, avec les px/py de drawTop (donc miroir et θ>0 à gauche identiques) : croix rose + numéro + zone de tolérance en pointillé (secteur θ±tol_a, r±tol_r). Fond du canvas toujours sombre, donc une seule palette.
  - SSE « autocal » ajouté à la liste des événements et à dispatch() -> onAutocal(d). Résultat gardé seulement si le champ contient encore les points postés (clé r,a) ; effacé dès que le champ change. Avec résultat : zone et croix en vert (vu) ou rouge (jamais vu), libellé « k  seen/n », losange plein à (r_mes, a_mes) relié à la croix par un trait fin.
  - redraw à chaque input des trois champs.

## Vérifications
- node --check web_scan/static/app.js : OK (code 0).
- Pas de dépôt git ici (git diff impossible) : relecture manuelle des 7 éditions ; handlers existants intacts (seuls ajouts : la liste SSE, une branche de dispatch, le corps de btnAutocal, un bloc shiftKey qui retourne avant pickAngle).
- Aucun serveur ni --sim lancé, page non ouverte dans un navigateur : rendu non vu.

## Limites
- Les résultats sont associés par index (le serveur doit renvoyer les points dans l'ordre envoyé, même nombre) ; sinon ignorés.
- Si le serveur arrondit r/a, ça marche (comparaison sur le champ, pas sur la réponse).
- Un résultat reçu après modification du champ est ignoré sans message.
- Rendu des pointillés/labels non vérifié visuellement.
