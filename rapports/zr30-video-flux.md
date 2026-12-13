# Flux vidéo ZR30 + YOLO (web_scan/zr30_video.py)

- `web_scan/zr30_video.py` tourne sur le PC Windows avec le Python du paquet ZR30. Il importe `app/detection.py` sans le modifier, remplace `cv2.imshow` par une publication MJPEG, puis appelle `detection.main()`.
- Options : `--zr30 DIR`, `--port-video 8090`, `--hote 127.0.0.1`, `--sans-fenetre`, `--largeur 960`, `--qualite 80`, `--test-mire N`. Le reste va à `detection.py` (ex. `--degres`).
- Routes : `/video.mjpg`, `/image.jpg`, `/etat` (JSON `images`, `age_s`, `fenetre`), `/`. En-têtes `Access-Control-Allow-Origin: *` et `Cache-Control: no-store`. Avant la 1re image, une image d'attente est servie (sans accents : OpenCV ne les dessine pas).
- Avec `--sans-fenetre` : `imshow` ne fait que publier, `waitKey(ms)` dort et renvoie -1, `namedWindow` et `destroyAllWindows` ne font rien. L'option n'est pas passée à `detection.py`. Sans l'option : publication puis `imshow` d'origine.
- Un thread par client (timeout 10 s) ; la détection n'attend jamais un client lent. Une déconnexion se termine sans trace.
- Testé sur le Mac (python de l'env `ros_env` avec cv2 5.0) : `--test-mire 5`, `/etat`, `/image.jpg` et `/video.mjpg` répondent, le processus se termine seul. **Pas testé avec le vrai `detection.py`** (pointage.py absent ici).
