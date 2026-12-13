import os
# Test de zr30_video.py sans réseau : faux cv2, faux serveur HTTP (le handler est piloté à la main).
import io, json, sys, types
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import numpy as np
cv2 = types.ModuleType("cv2")
for n in ("FONT_HERSHEY_SIMPLEX", "LINE_AA", "IMWRITE_JPEG_QUALITY", "INTER_AREA"):
    setattr(cv2, n, 0)
cv2.putText = lambda *a, **k: None
cv2.resize = lambda img, *a, **k: img
cv2.imencode = lambda *a, **k: (True, np.zeros(4, np.uint8))
sys.modules["cv2"] = cv2
import zr30_video as zv
import zr30_elevation as ze

capt = {}
class FauxSrv:
    def __init__(self, adr, H):
        capt["H"] = H
    def serve_forever(self): pass
zv.ThreadingHTTPServer = FauxSrv
class T:
    def __init__(self, *a, **k): pass
    def start(self): pass
zv.threading.Thread = T

pil = ze.Pilote()
diff = types.SimpleNamespace(jpeg=b"x", etat=lambda: {"images": 3, "age_s": 0.1, "fenetre": False})
zv.serveur(diff, "127.0.0.1", 0, pil)
H = capt["H"]

def appel(methode, chemin, corps=None):
    h = H.__new__(H)
    h.path, h.request_version, h.requestline, h.client_address = chemin, "HTTP/1.1", methode + " " + chemin, ("x", 0)
    h.command = methode
    h.headers = {"Content-Length": str(len(corps))} if corps is not None else {}
    h.rfile, h.wfile = io.BytesIO(corps or b""), io.BytesIO()
    getattr(h, "do_" + methode)()
    brut = h.wfile.getvalue()
    tete, _, corps_rep = brut.partition(b"\r\n\r\n")
    return int(tete.split()[1]), corps_rep

code, rep = appel("GET", "/etat")
e = json.loads(rep)
assert code == 200 and e["images"] == 3 and e["elevation"]["mode"] == "radar" and e["elevation"]["etat"] == "radar", e
assert set(["mode", "etat", "tangage", "zoom", "azimut"]) <= set(e["elevation"])
code, rep = appel("POST", "/commande", json.dumps({"mode": "yolo", "elev_max": 45}).encode())
assert code == 200 and json.loads(rep)["mode"] == "yolo" and pil.reglages.elev_max == 45.0, rep
code, rep = appel("POST", "/commande", b'{"mode": "zzz"}')
assert code == 400 and "erreur" in json.loads(rep) and pil.reglages.mode == "yolo"
assert appel("POST", "/commande", b"")[0] == 400
assert appel("POST", "/autre", b"{}")[0] == 404
assert appel("GET", "/etat")[0] == 200 and json.loads(appel("GET", "/etat")[1])["elevation"]["etat"] == "recherche"
assert appel("OPTIONS", "/commande")[0] == 204

import argparse
ap = argparse.ArgumentParser(allow_abbrev=False)
ap.add_argument("--port-video", type=int, default=8090)
ze.ajouter_arguments(ap)
a, reste = ap.parse_known_args(["--elevation-mode", "yolo", "--elev-max", "45", "--degres", "--latence", "0.3", "--perdu-apres", "2"])
assert reste == ["--degres", "--latence", "0.3", "--perdu-apres", "2"], reste
r = ze.reglages_depuis_args(a)
assert r.mode == "yolo" and r.elev_max == 45.0 and r.perdu_apres == 1.5
print("OK : zr30_video (HTTP, /etat, POST /commande, options consommées)")
