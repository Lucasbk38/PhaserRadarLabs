#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Publie en MJPEG les images annotées (YOLO) de detection.py du paquet ZR30.

À lancer sur le PC Windows avec le Python du paquet ZR30 (cv2 + numpy) :
    C:\\Users\\LRC\\aeris\\zr30_windows\\.venv\\Scripts\\python.exe zr30_video.py [options] [options de detection.py]

detection.py n'est pas modifié : cv2.imshow est remplacé par une publication dans un serveur HTTP, puis
detection.main() est appelé. Les options inconnues (ex. --degres) lui sont passées telles quelles.

Routes :  /video.mjpg  flux MJPEG      /image.jpg  dernière image
          /etat        JSON d'état (avec "elevation")     /           petite page avec le flux
          POST /commande   JSON {"mode": "radar"|"yolo"|"fixe", "elevation": deg, ...réglages}  -> état

Élévation par YOLO (option, voir zr30_elevation.py) : --elevation-mode radar|yolo|fixe (défaut radar = comportement
actuel inchangé), --elevation-fixe DEG, --elev-max, --saut-az, ... Ces options sont consommées ici.
"""
import argparse
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import zr30_elevation as elev

import cv2
import numpy as np

try:   # accents dans les messages : pas de plantage si la console ne sait pas les afficher
    sys.stdout.reconfigure(errors="replace")
except AttributeError:
    pass

PAGE = (b"<!doctype html><meta charset=utf-8><title>ZR30 + YOLO</title>"
        b"<body style='margin:0;background:#111'><img src=/video.mjpg style='width:100%'>")


class Diffuseur:
    """Dernière image JPEG + Condition pour réveiller les clients (la détection n'attend jamais personne)."""

    def __init__(self, largeur, qualite, fenetre):
        self.largeur, self.qualite, self.fenetre = largeur, qualite, fenetre
        self.cond = threading.Condition()
        self.jpeg, self.n, self.t = None, 0, None
        self.jpeg = self._encoder(self._attente())

    def _attente(self):
        img = np.zeros((540, 960, 3), np.uint8)
        cv2.putText(img, "En attente de la premiere position radar", (60, 280),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.0, (200, 200, 200), 2, cv2.LINE_AA)
        return img

    def _encoder(self, img):
        h, w = img.shape[:2]
        if self.largeur and w > self.largeur:
            img = cv2.resize(img, (self.largeur, max(1, round(h * self.largeur / w))), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, self.qualite])
        return buf.tobytes() if ok else self.jpeg

    def publier(self, img):
        jpeg = self._encoder(img)
        with self.cond:
            self.jpeg, self.n, self.t = jpeg, self.n + 1, time.time()
            self.cond.notify_all()

    def attendre(self, n, delai=5.0):
        """Bloque jusqu'à une image plus récente que n (ou le délai) ; renvoie (jpeg, numéro)."""
        with self.cond:
            self.cond.wait_for(lambda: self.n != n, delai)
            return self.jpeg, self.n

    def etat(self):
        with self.cond:
            return {"images": self.n, "age_s": None if self.t is None else round(time.time() - self.t, 2),
                    "fenetre": self.fenetre}


def serveur(diff, hote, port, pilote=None):
    class H(BaseHTTPRequestHandler):
        timeout = 10   # un client lent ne bloque que son propre thread

        def log_message(self, *a):
            pass

        def _entetes(self, type_, taille=None, code=200):
            self.send_response(code)
            self.send_header("Content-Type", type_)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Cache-Control", "no-store")
            if taille is not None:
                self.send_header("Content-Length", str(taille))
            self.end_headers()

        def do_GET(self):
            chemin = self.path.split("?")[0]
            try:
                if chemin == "/video.mjpg":
                    self._flux()
                elif chemin == "/image.jpg":
                    jpeg = diff.jpeg
                    self._entetes("image/jpeg", len(jpeg))
                    self.wfile.write(jpeg)
                elif chemin == "/etat":
                    etat = diff.etat()
                    if pilote is not None:
                        etat["elevation"] = pilote.etat()
                    corps = json.dumps(etat).encode()
                    self._entetes("application/json", len(corps))
                    self.wfile.write(corps)
                elif chemin == "/":
                    self._entetes("text/html; charset=utf-8", len(PAGE))
                    self.wfile.write(PAGE)
                else:
                    self._entetes("text/plain; charset=utf-8", 9, 404)
                    self.wfile.write(b"introuvable")
            except OSError:   # client parti (reset, broken pipe, délai) : fin propre
                pass

        def _json(self, code, obj):
            corps = json.dumps(obj).encode()
            self._entetes("application/json", len(corps), code)
            self.wfile.write(corps)

        def do_OPTIONS(self):   # pré-requête CORS d'un navigateur
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_POST(self):
            chemin = self.path.split("?")[0]
            try:
                if chemin != "/commande" or pilote is None:
                    self._json(404, {"erreur": "introuvable"})
                    return
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    n = -1
                if not 0 < n <= 8192:
                    self._json(400, {"erreur": "corps JSON absent ou trop gros"})
                    return
                code, rep = pilote.commande(self.rfile.read(n))
                self._json(code, rep)
            except OSError:
                pass

        def _flux(self):
            self._entetes("multipart/x-mixed-replace; boundary=frame")
            n = -1
            while True:
                jpeg, n = diff.attendre(n)
                self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                 + str(len(jpeg)).encode() + b"\r\n\r\n" + jpeg + b"\r\n")
                self.wfile.flush()

    ThreadingHTTPServer.daemon_threads = True
    srv = ThreadingHTTPServer((hote, port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def mire(diff, duree):
    """Mire synthétique (test sans caméra ni detection)."""
    t0 = time.time()
    while time.time() - t0 < duree:
        t = time.time() - t0
        img = np.full((540, 960, 3), 40, np.uint8)
        x = int(60 + (t * 120) % 760)
        cv2.rectangle(img, (x, 200), (x + 120, 340), (60, 220, 120), 3)
        cv2.putText(img, "mire %.1f s" % t, (30, 60), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (255, 255, 255), 2, cv2.LINE_AA)
        diff.publier(img)
        time.sleep(0.1)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0], allow_abbrev=False,
                                 epilog="Les autres options sont passées à detection.py.")
    ap.add_argument("--zr30", default=os.path.join(os.path.expanduser("~"), "aeris", "zr30_windows"),
                    help="dossier du paquet ZR30 (contient app/detection.py)")
    ap.add_argument("--port-video", type=int, default=8090)
    ap.add_argument("--hote", default="127.0.0.1")
    ap.add_argument("--sans-fenetre", action="store_true", help="pas de fenêtre OpenCV locale")
    ap.add_argument("--largeur", type=int, default=960, help="largeur max des images (0 = pas de redimensionnement)")
    ap.add_argument("--qualite", type=int, default=80)
    ap.add_argument("--test-mire", type=float, metavar="N", help="publie une mire pendant N s (sans detection)")
    elev.ajouter_arguments(ap)
    args, reste = ap.parse_known_args()
    try:
        pilote = elev.Pilote(elev.reglages_depuis_args(args))
    except ValueError as e:
        sys.exit("Option d'élévation invalide : %s" % e)

    diff = Diffuseur(args.largeur, args.qualite, not args.sans_fenetre)
    try:
        srv = serveur(diff, args.hote, args.port_video, pilote)
    except OSError as e:
        sys.exit("Serveur vidéo impossible sur %s:%d : %s" % (args.hote, args.port_video, e))
    print("Flux vidéo : http://%s:%d/video.mjpg" % (args.hote, args.port_video), flush=True)

    try:
        if args.test_mire is not None:
            mire(diff, args.test_mire)
            return
        app = os.path.join(args.zr30, "app")
        if not os.path.isfile(os.path.join(app, "detection.py")):
            sys.exit("detection.py introuvable dans %s (option --zr30)" % app)
        os.chdir(app)
        sys.path.insert(0, app)

        imshow, wait_key = cv2.imshow, cv2.waitKey

        def montrer(nom, img):
            try:
                diff.publier(img)
            except Exception as e:   # ne jamais casser la détection pour la vidéo
                print("[video] image ignorée : %s" % e, flush=True)
            if not args.sans_fenetre:
                imshow(nom, img)

        cv2.imshow = montrer
        if args.sans_fenetre:   # pas de fenêtre : le clavier n'existe pas, waitKey sert juste de pause
            cv2.waitKey = lambda ms=0: time.sleep(max(ms, 1) / 1000) or -1
            cv2.namedWindow = lambda *a, **k: None
            cv2.destroyAllWindows = lambda: None

        import detection
        try:   # élévation par YOLO : sans effet tant que le mode est « radar » (défaut)
            elev.installer(detection, pilote)
            print("Élévation : mode %s (changeable par POST /commande)" % pilote.reglages.mode, flush=True)
        except Exception as e:   # paquet différent de celui analysé : on garde le comportement d'origine
            print("[elevation] désactivée : %s" % e, flush=True)
        sys.argv = [os.path.join(app, "detection.py")] + reste
        detection.main()
    except KeyboardInterrupt:
        pass
    finally:
        srv.shutdown()
        srv.server_close()


if __name__ == "__main__":
    main()
