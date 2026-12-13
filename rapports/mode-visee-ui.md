# Mode « visée » : interface web

Fichiers modifiés : web_scan/static/index.html, app.js (style.css inchangé).

- index.html : option `aim` dans sScanMode ; champs sAimWidth (2..120, pas 1, défaut 20) et sAimPersist (1..50, défaut 3) + hint.
- app.js :
  - MAP : sAimWidth/aim_width, sAimPersist/aim_persist ; updateCoarseEnabled active sCoarse en adaptive seulement, les deux champs visée en aim seulement.
  - onchange : POST {aim_width} (si 2..120) et {aim_persist} (entier 1..50).
  - partialOn() (adaptive ou aim) remplace adaptiveOn() dans isStale, le texte « estompé = non visité », le fondu et les barres de passe du B-scan ; adaptiveOn() et aimOn() restent.
  - passTxt('aim') = 'visée' ; barre de passe B-scan violette (#c77dff) pour 'aim', orange fine, bleu sinon ; légende B-scan propre à la visée.
  - Ligne d'info (iCycle) : aimTxt(sweepInfo.aim) : « visée +12° ±10° · 3,1 m (manqué 1/3) » ou « visée : recherche globale », suivi du nombre de pas.
  - drawTop : en suivi, secteur center ± width/2 de 0 à la portée max, remplissage violet à 10 % + contour fin, avant le faisceau courant ; rien en recherche.
- Code « Points connus » (drawAcPoints, onAutocal) non touché.
- Vérifié : `node --check web_scan/static/app.js` OK. Aucun test en simulation ni dans un navigateur (non demandé).
- Doute : le dépôt courant n'est pas un dépôt git ici (git diff indisponible), relecture faite par grep/sed.
