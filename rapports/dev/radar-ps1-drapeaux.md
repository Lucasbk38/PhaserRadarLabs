# radar.ps1 : une commande, des drapeaux

- `windows/radar.ps1` réécrit : drapeaux `--serveur --cam --pont --page --copie --sans-fenetre --pi --serveur-args --cam-args --pont-args` (alias `--server --camera --bridge`), anciens appels positionnels conservés (premier plan).
- Règles : sans option = `--serveur` ; `--serveur --cam` ajoute pont + page `?video=http://127.0.0.1:8090/video.mjpg` ; `--cam` seul ouvre http://127.0.0.1:8090/.
- ssh/scp en `BatchMode=yes` (clé, pas de mot de passe) ; serveur du Pi en `ssh -n` en arrière-plan, attente de http://<pi>:8080/ (40 s max).
- Au premier plan jusqu'à Ctrl-C ou arrêt d'un composant ; le `finally` arrête seulement les processus lancés (Stop-Process -Id) et le serveur du Pi (pkill -INT puis -KILL).
- Fichier ASCII, CRLF. Non exécuté (pas de pwsh sur la machine, relu seulement) ; dépend de `web_scan/zr30_video.py` et du panneau vidéo de `web_scan/static` (autres agents).
