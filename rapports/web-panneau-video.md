# Panneau vidéo de la page web (web_scan/static)

- `?video=<url du flux MJPEG>` dans l'URL de la page : un panneau « Caméra ZR30 + YOLO » apparaît en haut de la zone des vues (`#wrapVideo`, au-dessus de la vue de dessus et du B-scan). Sans le paramètre, il reste `hidden`, rien ne change.
- `index.html` : bloc `#wrapVideo` (img `#vidImg`, état `#vidState`, bouton `#vidBig`). `style.css` : mêmes styles que les autres vues ; le bouton passe le panneau de flex 1 à 3. `app.js` : `initVideo()`, appelée juste avant `bindControls()`.
- État : `fetch(new URL('/etat', flux))` toutes les 2 s : « en attente de la première position radar » si `images` vaut 0, sinon « N images, dernière il y a X s ». Erreur (fetch ou `<img>`) : « flux vidéo indisponible » et rechargement de l'image toutes les 3 s avec un paramètre anti-cache.
- Mise en page mobile (< 820 px, colonne) inchangée : le panneau est un `.view` de plus dans la colonne `#views`.
- Vérifié : `node --check app.js` OK, HTML relu. Pas de test dans un navigateur. `server.py` non modifié.
