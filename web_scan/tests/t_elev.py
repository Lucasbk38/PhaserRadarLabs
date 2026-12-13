# -*- coding: utf-8 -*-
"""Tests de zr30_elevation.py sans caméra (numpy seulement, pas de cv2/onnx). Lancer : python3 t_elev.py"""
import math, os, sys, types, json, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import numpy as np   # noqa: F401  (demandé : numpy seul)
import zr30_elevation as ze

W, H = 1920, 1080
OK = []


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)
    OK.append(msg)


class Horloge:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class FauxClient:
    """Nacelle simulée : 40 deg/s, 0,1 s de latence de commande, zoom 4x/s, bornes de tangage."""

    def __init__(self, hor, limites=(-90.0, 25.0), vit=40.0):
        self.hor, self.lim, self.vit = hor, limites, vit
        self.state = {"yaw": 0.0, "pitch": 0.0, "zoom": 1.0, "zoom_cible": None, "zoom_max": 30.0}
        self.appels, self.zooms = [], []
        self.ordre = None       # (t_effet, yaw, pitch)
        self.zc = None
        self.vrai = []          # historique exact (t, yaw, pitch, zoom)

    def limites_tangage(self):
        return self.lim

    def set_angles(self, yaw=None, pitch=None):
        self.appels.append((self.hor.t, yaw, pitch))
        yaw = self.state["yaw"] if yaw is None else yaw
        pitch = self.state["pitch"] if pitch is None else pitch
        pitch = max(self.lim[0], min(self.lim[1], pitch))
        self.ordre = (self.hor.t + 0.1, yaw, pitch)

    def zoom_abs(self, z):
        self.zooms.append((self.hor.t, z))
        self.zc = z
        self.state["zoom_cible"] = z

    def avancer(self, dt):
        s = self.state
        if self.ordre and self.hor.t >= self.ordre[0]:
            for k, v in (("yaw", self.ordre[1]), ("pitch", self.ordre[2])):
                d = v - s[k]
                s[k] += max(-self.vit * dt, min(self.vit * dt, d))
        if self.zc is not None:
            d = self.zc - s["zoom"]
            s["zoom"] += max(-4 * dt, min(4 * dt, d))
            if abs(self.zc - s["zoom"]) < 0.05:
                s["zoom"] = self.zc
                self.zc = None
                s["zoom_cible"] = None
        self.vrai.append((self.hor.t, s["yaw"], s["pitch"], s["zoom"]))

    def pose_vraie(self, t):
        h = self.vrai
        for e in reversed(h):
            if e[0] <= t:
                return e[1:]
        return h[0][1:]


def boite(az_d, el_d, r, pose, taille=0.5):
    """Boîte (pixels) d'un drone à (azimut, élévation) vu depuis la pose ; None si le centre est hors image."""
    yaw, pitch, zoom = pose
    hf, vf = ze.champ_de_vision(zoom)
    alpha = 2 * math.degrees(math.atan(taille / (2 * r)))
    cx = W / 2 - math.tan(math.radians(az_d - yaw)) / math.tan(math.radians(hf / 2)) * W / 2
    cy = H / 2 - math.tan(math.radians(el_d - pitch)) / math.tan(math.radians(vf / 2)) * H / 2
    bw, bh = alpha / hf * W, alpha / vf * H
    if bh < 0.012 * H or not (0 <= cx <= W and 0 <= cy <= H):
        return None
    x1, y1, x2, y2 = max(0, cx - bw / 2), max(0, cy - bh / 2), min(W, cx + bw / 2), min(H, cy + bh / 2)
    return ("drone", 0.8, x1, y1, x2, y2)


class Monde:
    """Boucle fermée : radar 5 Hz, images 10 Hz avec 0,3 s de latence vidéo, historique 50 Hz."""

    def __init__(self, limites=(-90.0, 25.0), reg=None, elev=35.0, az=10.0, az_radar=None, r=60.0, vit=40.0):
        self.hor = Horloge()
        self.cl = FauxClient(self.hor, limites, vit)
        self.reg = reg or ze.Reglages()
        if self.reg.latence is None:
            self.reg.latence = 0.3
        self.ctrl = ze.ControleurElevation(self.cl, self.reg, horloge=self.hor)
        self.elev, self.az, self.r = elev, az, r
        self.az_radar = az if az_radar is None else az_radar
        self.visible = True
        self.dernier = None
        self.n = 0
        self.cl.avancer(0.0)

    def pas(self, duree=0.1):
        for _ in range(int(round(duree / 0.02))):
            self.hor.t += 0.02
            self.cl.avancer(0.02)
            self.ctrl.echantillonner()
        self.n += 1
        if self.n % 2 == 1:
            self.ctrl.sur_radar(self.r, self.az_radar, True, 2.0)
        if self.visible and self.reg.mode == "yolo":
            pose = self.cl.pose_vraie(self.hor.t - self.reg.latence)
            b = boite(self.az, self.elev, self.r, pose)
            self.dernier = b
            self.ctrl.image([b] if b else [], W, H, t_appel=self.hor.t)
        elif self.reg.mode == "yolo":
            self.ctrl.image([], W, H, t_appel=self.hor.t)

    def jusqua(self, cond, tmax=120.0):
        t0 = self.hor.t
        while self.hor.t - t0 < tmax:
            self.pas()
            if cond():
                return True
        return False

    def courir(self, duree):
        t0 = self.hor.t
        while self.hor.t - t0 < duree:
            self.pas()


def yolo(**kw):
    reg = ze.Reglages()
    reg.mode = "yolo"
    reg.latence = 0.3
    for k, v in kw.items():
        setattr(reg, k, v)
    return reg


def marges(b):
    """(plus petite marge des QUATRE bords, hauteur de la boîte)."""
    return min(b[2] / W, 1 - b[4] / W, b[3] / H, 1 - b[5] / H), (b[5] - b[3]) / H


# 0. optique : mêmes valeurs que le vrai paquet (vérifiées sur le PC) -------------------------------------------
hf, vf = ze.champ_de_vision(1.0)
check(abs(hf - 62) < 1e-6 and abs(vf - 37.35) < 0.02, "champ 1x = 62 x 37.35")
hf5, vf5 = ze.champ_de_vision(5.0)
check(abs(hf5 - 13.7) < 0.1 and abs(vf5 - 7.73) < 0.05, "champ 5x = 13.7 x 7.73")
check([ze.zoom_recherche_pour(d) for d in (40, 80, 200)] == [1.0, 2.1, 5.4], "zoom de recherche 40/80/200 m = 1.0/2.1/5.4")
check(ze.ecart_angle(100, 101) == 1 and abs(ze.ecart_angle(100, -80) - 180) < 1e-9 and ze.ecart_angle(179, -179) == 2,
      "écart d'azimut modulo 360")

# 1. recherche -> montée -> suivi -> zoom jusqu'aux marges -----------------------------------------------------
m = Monde(limites=(-25.0, 90.0), reg=yolo(), elev=35.0, az=10.0, az_radar=11.0, r=60.0)
m.pas()
check(m.ctrl.etat == "recherche" and m.ctrl.phase == "montee", "départ : recherche, montée")
check(m.cl.appels[0][2] == 0.0, "départ à 0° d'élévation")
zs = ze.zoom_recherche_pour(60.0)
check(m.cl.state["zoom_cible"] is not None or m.cl.state["zoom"] > 1.0, "zoom de recherche envoyé (r=60 m -> %.1fx)" % zs)
check(abs(m.ctrl.zoom_envoye - max(1.0, zs)) < 1e-9, "zoom de recherche = max(1, zoom_recherche_pour(r))")
check(m.jusqua(lambda: m.ctrl.etat == "suivi", 40), "drone trouvé en montant")
paliers = sorted({round(a[2], 1) for a in m.cl.appels})
check(paliers[0] == 0.0 and all(p <= 60.0 for p in paliers), "paliers croissants depuis 0° : %s" % paliers[:5])
p1 = [a[2] for a in m.cl.appels if a[2] > 1.0][0]
check(abs(p1 - 0.6 * ze.champ_de_vision(zs)[1]) < 1.0, "premier palier ~ 0,6 x champ vertical (%.1f°)" % p1)
z_avant = m.cl.state["zoom"]
m.courir(40)
check(abs(m.cl.state["pitch"] - 35.0) < 1.0, "centré en hauteur (tangage %.1f° pour 35°)" % m.cl.state["pitch"])
check(m.cl.state["zoom"] > z_avant * 1.8, "zoom augmenté (%.1fx -> %.1fx)" % (z_avant, m.cl.state["zoom"]))
b = m.dernier
mh, hfr = marges(b)
check(mh >= 0.05, "marges latérales >= 5 %% (%.3f)" % mh)
check(hfr <= 0.72, "hauteur de boîte <= ~70 %% (%.3f)" % hfr)
nz = len(m.cl.zooms)
m.courir(15)
check(len(m.cl.zooms) == nz, "zoom stabilisé : aucun ordre de zoom en 15 s")
tolerance = [abs(b[1] - a[1]) / a[1] for a, b in zip(m.cl.zooms, m.cl.zooms[1:])]
check(all(t > 0.10 for t in tolerance), "zoom renvoyé seulement s'il change de plus de 10 %%")
check(m.ctrl.etat == "suivi", "reste en suivi")

# 2. erreur d'azimut radar : le zoom s'arrête avant que la boîte sorte par les côtés -----------------------------
m2 = Monde(limites=(-25.0, 90.0), reg=yolo(), elev=20.0, az=10.0, az_radar=13.0, r=50.0)
m2.jusqua(lambda: m2.ctrl.etat == "suivi", 40)
m2.courir(60)
mh2, hf2 = marges(m2.dernier)
hfov_fin = ze.champ_de_vision(m2.cl.state["zoom"])[0]
check(mh2 >= 0.045 and m2.cl.state["zoom"] < 12, "erreur d'azimut 3° : zoom %.1fx, marge latérale %.3f" % (m2.cl.state["zoom"], mh2))
nz2 = len(m2.cl.zooms)
m2.courir(20)
check(len(m2.cl.zooms) - nz2 <= 1, "pas d'oscillation zoom/dézoom (%d ordres en 20 s)" % (len(m2.cl.zooms) - nz2))

# 2b. drone qui monte lentement (0,5°/s) : suivi continu, quatre marges >= 5 %, pas d'oscillation de zoom
m2b = Monde(limites=(-25.0, 90.0), reg=yolo(), elev=20.0, az=10.0, az_radar=11.0, r=50.0)
m2b.jusqua(lambda: m2b.ctrl.etat == "suivi", 40)
m2b.courir(30)
pires, nz_av = [], len(m2b.cl.zooms)
for _ in range(400):                 # 40 s
    m2b.elev += 0.05
    m2b.pas()
    if m2b.dernier:
        pires.append(marges(m2b.dernier)[0])
check(m2b.ctrl.etat == "suivi", "drone qui monte de 0,5°/s : toujours en suivi")
check(min(pires) >= 0.045, "quatre marges >= 5 %% pendant la montée lente (pire %.3f)" % min(pires))
check(len(m2b.cl.zooms) - nz_av <= 3, "pas d'oscillation de zoom (%d ordres en 40 s)" % (len(m2b.cl.zooms) - nz_av))
check(abs(m2b.cl.state["pitch"] - m2b.elev) < 2.0, "tangage suit le drone (%.1f° pour %.1f°)" % (m2b.cl.state["pitch"], m2b.elev))

# 2d. l'azimut vient du radar SEUL : la position horizontale de la boîte ne change jamais le lacet envoyé
m2d = Monde(limites=(-25.0, 90.0), reg=yolo(), elev=20.0, az=10.0, az_radar=11.0, r=50.0)
m2d.jusqua(lambda: m2d.ctrl.etat == "suivi", 40)
for i in range(60):                       # boîte collée au bord gauche, puis au bord droit
    x = (0.0, 40.0) if i < 30 else (W - 40.0, float(W))
    m2d.hor.t += 0.1
    m2d.cl.avancer(0.1); m2d.ctrl.echantillonner()
    m2d.ctrl.image([("drone", 0.9, x[0], 480.0, x[1], 600.0)], W, H, t_appel=m2d.hor.t)
    if i % 2:
        m2d.ctrl.sur_radar(50.0, 11.0, True, 2.0)
check({a[1] for a in m2d.cl.appels} == {11.0}, "lacet envoyé = consigne radar (11°) même avec la boîte tout à gauche / tout à droite : %s" % sorted({a[1] for a in m2d.cl.appels}))
check(m2d.cl.state["yaw"] == 11.0, "la nacelle est restée à l'azimut radar (11°)")
check(m2d.ctrl.zoom_envoye <= 2.0 or m2d.cl.zooms[-1][1] < m2d.cl.zooms[-2][1] if len(m2d.cl.zooms) > 1 else True, "boîte au bord : le zoom peut baisser, pas le lacet bouger")

# 2c. boîte décentrée en hauteur : le zoom avant ne la pousse pas hors de l'image
m2c = Monde(limites=(-25.0, 90.0), reg=yolo(), elev=20.0, r=50.0)
m2c.ctrl.cible_tangage = 0.0
box = ("drone", 0.9, 900.0, 80.0, 1020.0, 80.0 + 0.10 * H)     # petite, près du haut (décalée de 0,4 H)
m2c.cl.state["zoom"] = 2.0
m2c.ctrl.zoom_envoye = 2.0
f_av = []
orig_zoom = m2c.cl.zoom_abs
m2c.cl.zoom_abs = lambda z: (f_av.append(z), orig_zoom(z))
m2c.ctrl.r, m2c.ctrl.etat = 50.0, "suivi"
for i in range(60):
    m2c.hor.t += 0.02; m2c.cl.avancer(0.02); m2c.ctrl.echantillonner()
y1p = (box[3] - H / 2) * (f_av[0] / 2.0 if f_av else 1.0) + H / 2 if f_av else None
m2c.ctrl._decider_zoom(m2c.hor.t, m2c.hor.t, (0.0, 0.0, 2.0), box[2:], W, H, ay=15.0, vfov=ze.champ_de_vision(2.0)[1])
check(not f_av or (box[3] - H / 2) * (f_av[0] / 2.0) + H / 2 >= 0.07 * H - 1, "zoom avant : marge haute prévue >= 7 %% (%s)" % (f_av,))

# 3. perte -> zoom de recherche -> autour -> élargie -> retrouvé --------------------------------------------------
m3 = Monde(limites=(-25.0, 90.0), reg=yolo(), elev=35.0, az=10.0, r=60.0)
m3.jusqua(lambda: m3.ctrl.etat == "suivi", 40)
m3.courir(25)
zoom_suivi = m3.ctrl.zoom_envoye
last = m3.ctrl.cible_tangage
m3.visible = False
t_perte = m3.hor.t
check(m3.jusqua(lambda: m3.ctrl.etat == "perdu", 5), "perdu après ~1,5 s sans détection")
check(1.4 <= m3.hor.t - t_perte <= 2.2, "délai de perte %.1f s" % (m3.hor.t - t_perte))
check(m3.ctrl.phase == "autour", "recherche autour")
zr = max(1.0, ze.zoom_recherche_pour(60.0))
check(abs(m3.ctrl.zoom_envoye - zr) < 1e-9 and zoom_suivi > zr, "dézoom au zoom de recherche (%.1fx -> %.1fx)" % (zoom_suivi, zr))
n0 = len(m3.cl.appels)
m3.jusqua(lambda: m3.ctrl.phase == "large", 80)
ps = [a[2] for a in m3.cl.appels[n0:]]
check(all(last - 12.0 - 1e-6 <= p <= last + 12.0 + 1e-6 for p in ps[:-1]), "recherche autour dans ±12° de %.1f° (min %.1f max %.1f)" % (last, min(ps), max(ps)))
check(m3.ctrl.etat == "recherche", "puis recherche élargie")
m3.courir(30)
ps = [a[2] for a in m3.cl.appels[n0:]]
check(max(ps) > last + 12.5 or min(ps) < last - 12.5, "la recherche élargie sort de la zone autour (%.1f..%.1f)" % (min(ps), max(ps)))
m3.elev = 50.0
m3.visible = True
check(m3.jusqua(lambda: m3.ctrl.etat == "suivi", 90), "drone retrouvé ailleurs (50°) : suivi")
m3.courir(15)
check(abs(m3.cl.state["pitch"] - 50.0) < 1.5, "recentré sur 50° (%.1f)" % m3.cl.state["pitch"])

# 4. saut d'azimut ------------------------------------------------------------------------------------------------
m4 = Monde(limites=(-25.0, 90.0), reg=yolo(), elev=35.0, az=100.0, r=60.0)
m4.jusqua(lambda: m4.ctrl.etat == "suivi", 40)
m4.courir(10)
p_avant = m4.ctrl.cible_tangage
m4.az_radar = 101.0
m4.courir(1.0)
check(m4.ctrl.etat == "suivi" and abs(m4.ctrl.cible_tangage - p_avant) < 1.0, "100° -> 101° : on continue (suivi)")
m4.az, m4.az_radar = -80.0, -80.0
m4.pas(); m4.pas()
check(m4.ctrl.etat == "recherche" and m4.ctrl.phase == "montee", "100° -> -80° : reprise (recherche)")
check(m4.cl.appels[-1][2] == 0.0 and m4.ctrl.cible_tangage == 0.0, "reprise à 0°")
check(abs(m4.ctrl.zoom_envoye - max(1.0, ze.zoom_recherche_pour(60.0))) < 1e-9, "reprise au zoom de recherche")
# petit changement pendant la recherche : on continue la montée, sans repartir de 0
m4b = Monde(limites=(-25.0, 90.0), reg=yolo(), elev=70.0, az=100.0, r=60.0)
m4b.courir(8)
p1 = m4b.ctrl.cible_tangage
check(p1 > 0, "recherche en cours (%.1f°)" % p1)
m4b.az_radar = 101.0
m4b.courir(0.6)
check(m4b.ctrl.cible_tangage >= p1, "100° -> 101° en recherche : la montée continue")

# 5. saut paramétrable ---------------------------------------------------------------------------------------------
m5 = Monde(limites=(-25.0, 90.0), reg=yolo(saut_az=5.0), elev=35.0, az=10.0)
m5.jusqua(lambda: m5.ctrl.etat == "suivi", 40)
m5.az_radar = 17.0
m5.pas(); m5.pas()
check(m5.ctrl.etat == "recherche", "saut_az=5 : 7° suffit pour reprendre")

# 6. mode fixe -----------------------------------------------------------------------------------------------------
reg = ze.Reglages(); reg.mode = "fixe"; reg.elevation_fixe = 20.0
f = Monde(limites=(-90.0, 25.0), reg=reg)
t, z = f.ctrl.sur_radar(80.0, 33.0, True, 2.1)
check((t, z) == (20.0, 2.1), "fixe : élévation 20°, zoom = celui du radar (2.1x)")
check(f.cl.appels[-1][1:] == (33.0, 20.0), "fixe : set_angles(azimut radar, 20°)")
pilote = ze.Pilote(reg); pilote.controleur = f.ctrl
code, rep = pilote.commande({"mode": "fixe", "elevation": 40})
check(code == 200 and f.cl.appels[-1][2] == 25.0, "fixe : 40° borné à +25° (montage normal), envoyé tout de suite")
f.hor.t += 1
t, z = f.ctrl.sur_radar(80.0, 34.0, True, 2.2)
check(z == 2.1, "fixe : zoom non renvoyé pour moins de 10 %% de variation (2.1 -> 2.2)")
check(len(f.cl.zooms) == 1, "un seul ordre de zoom")
check(rep["etat"] == "fixe" and rep["mode"] == "fixe", "état fixe")

# 7. bornes de tangage : montage normal (+25) et inversé (+90, -25) -----------------------------------------------
for lim, attendu in (((-90.0, 25.0), 25.0), ((-25.0, 90.0), 60.0)):
    m7 = Monde(limites=lim, reg=yolo(), elev=0.0)
    m7.visible = False
    m7.courir(150)
    ps = [a[2] for a in m7.cl.appels]
    sans_doublons = [p for i, p in enumerate(ps) if i == 0 or p != ps[i - 1]]
    check(max(ps) == attendu and min(ps) >= 0.0, "montage %s : recherche entre 0 et %.0f° (max %.1f, min %.1f)" % (lim, attendu, max(ps), min(ps)))
    check(all(lim[0] <= p <= lim[1] for p in ps), "montage %s : aucune consigne hors limites" % (lim,))
    aller_retour = sum(1 for a, b, c in zip(sans_doublons, sans_doublons[1:], sans_doublons[2:]) if (b - a) * (c - b) < 0)
    check(aller_retour >= 2, "montage %s : aller-retour continu (%d demi-tours en 150 s)" % (lim, aller_retour))
# drone sous l'horizon, montage inversé : le suivi peut aller jusqu'à -25
m7b = Monde(limites=(-25.0, 90.0), reg=yolo(), elev=-10.0, r=40.0)
m7b.reg.elev_max = 60.0
m7b.jusqua(lambda: m7b.ctrl.etat == "suivi", 100)
m7b.courir(20)
check(m7b.ctrl.etat == "suivi" and abs(m7b.cl.state["pitch"] + 10.0) < 1.5,
      "montage inversé : suivi d'un drone à -10° (tangage %.1f°)" % m7b.cl.state["pitch"])

# 8. les DEUX axes sont toujours envoyés ---------------------------------------------------------------------------
tous = []
check({a[1] for a in m.cl.appels} == {11.0} and {a[1] for a in m2.cl.appels} == {13.0}, "lacet toujours = consigne radar dans les scénarios de suivi")
for mm in (m, m2, m3, m4, m7b):
    tous += mm.cl.appels
check(len(tous) > 300 and all(a[1] is not None and a[2] is not None for a in tous), "set_angles : jamais d'axe None (%d appels)" % len(tous))
m8 = Monde(reg=yolo())
m8.ctrl.lacet = None            # pas encore de lacet radar : on renvoie l'attitude actuelle, pas None
m8.ctrl.cible_tangage = 3.0
m8.ctrl._envoyer()
check(m8.cl.appels[-1][1] == m8.cl.state["yaw"] and m8.cl.appels[-1][2] == 3.0, "lacet inconnu -> attitude actuelle (pas None)")

# 9. POST /commande : validation, état au format du contrat --------------------------------------------------------
p = ze.Pilote()
code, rep = p.commande(b'{"mode": "yolo"}')
check(code == 200 and rep["mode"] == "yolo" and rep["etat"] == "recherche", "POST mode yolo")
check(set(["mode", "etat", "tangage", "zoom", "azimut"]) <= set(rep), "état : mode, etat, tangage, zoom, azimut")
check(p.commande(b'{"mode": "inconnu"}')[0] == 400, "mode inconnu -> 400")
check(p.commande(b'{"elev_max": 200}')[0] == 400 and p.reglages.elev_max == 60.0, "elev_max hors bornes -> 400, inchangé")
check(p.commande(b'{"elev_max": true}')[0] == 400, "booléen refusé")
check(p.commande(b'pas du json')[0] == 400 and p.commande(b'[1]')[0] == 400, "JSON invalide -> 400")
code, rep = p.commande({"mode": "radar", "saut_az": 30, "truc": 1})
check(code == 200 and p.reglages.saut_az == 30.0 and rep["ignores"] == ["truc"] and rep["etat"] == "radar", "réglage + clé ignorée")
check(p.commande({"mode": "fixe", "saut_az": 0})[0] == 400 and p.reglages.mode == "radar", "tout ou rien")
class A: pass
a = A()
for opt, nom in ze.OPTIONS:
    setattr(a, opt[2:].replace("-", "_"), None)
a.elevation_fixe = 15.0
r_ = ze.reglages_depuis_args(a)
check(r_.mode == "fixe" and r_.elevation_fixe == 15.0, "--elevation-fixe seul -> mode fixe")
a.elevation_fixe = None
check(ze.reglages_depuis_args(a).mode == "radar", "défaut : mode radar")

# 10. crochets (faux module detection, sans cv2) -----------------------------------------------------------------------
class Orig:
    def __init__(self, client, args):
        self.c, self.a, self.degres = client, args, True
        self._lock = __import__("threading").Lock()
        self.consigne = None; self.nb = 0; self.lacet_sans_phi = None; self.zoom_envoye = None
        self.nouvelle = __import__("threading").Event(); self.jour = []

    def viser(self, r, theta, phi, taille=None):
        self.jour.append("orig")
        k = {"lacet": phi, "tangage": 90 - theta, "zoom": 4.0}
        self.c.set_angles(k["lacet"], k["tangage"])
        self.c.zoom_abs(4.0)
        self.zoom_envoye = 4.0
        self.nb += 1                      # comme le paquet : la consigne publiée remplace la précédente
        k.update(r=r, num=self.nb)
        with self._lock:
            self.consigne = k
        self.nouvelle.set()
        return k

    def _journal(self, k):
        pass


class FauxDet:
    def detecter(self, img, conf):
        return [("drone", 0.9, 100.0, 100.0, 140.0, 130.0), ("oiseau", 0.5, 1, 1, 5, 5)]

    def est_drone(self, nom):
        return nom == "drone"


class Img:
    shape = (1080, 1920, 3)


fake_P = types.SimpleNamespace(
    champ_de_vision=ze.champ_de_vision, zoom_recherche_pour=ze.zoom_recherche_pour, journal=lambda s: None,
    calculer_consigne=lambda client, r, theta, phi, taille, degres, fraction, inc, hfov, zr, fr: {
        "lacet": phi, "tangage": 90 - theta, "zoom": 4.0, "sans_phi": phi is None, "tangage_demande": 90 - theta,
        "hors_portee": False, "limites_tangage": [-90, 25]})
vus = []
det = types.SimpleNamespace(AsservissementRadar=Orig, DetecteurYOLOv5=FauxDet, P=fake_P, deg=lambda v, d: v,
                            annoter=lambda img, dets, conf, bandeau, cible=None: vus.append((bandeau, cible)) or "vue")
pil = ze.Pilote()
ze.installer(det, pil)
ze.installer(det, pil)   # idempotent
args = types.SimpleNamespace(latence=0.3, hfov=62.0, fraction_recherche=0.02, taille=0.5, zoom_recherche=None,
                             fraction=0.15, incertitude=0.0)
hor = Horloge()
cl = FauxClient(hor, (-90.0, 25.0))
ctrl_t = det.AsservissementRadar(cl, args)
ctrl_t.elev.horloge = hor
check(pil.controleur is ctrl_t.elev, "le pilote récupère le contrôleur créé par detection.main()")
k = ctrl_t.viser(60.0, 80.0, 12.0)           # mode radar
check(ctrl_t.jour == ["orig"] and cl.appels[-1][1:] == (12.0, 10.0) and cl.zooms[-1][1] == 4.0
      and ctrl_t.elev.cible_tangage is None and ctrl_t.elev.etat is None, "mode radar : viser d'origine appelé, contrôleur inerte")
dets = det.DetecteurYOLOv5().detecter(Img(), 0.25)
check(len(dets) == 2 and ctrl_t.elev.derniere_cible is None, "mode radar : detecter inchangé, rien envoyé au contrôleur")
check(det.annoter(Img(), dets, False, "B") == "vue" and vus[-1] == ("B", None), "mode radar : annoter inchangé")
pil.commande({"mode": "yolo"})
n = len(cl.appels)
k = ctrl_t.viser(60.0, 80.0, 12.0)           # mode yolo : tangage et zoom du contrôleur, azimut du radar
check(ctrl_t.jour == ["orig"] and cl.appels[n][1:] == (12.0, 0.0), "yolo : azimut du radar (12°), tangage 0° du contrôleur")
check(k["tangage"] == 0.0 and k["zoom"] == ctrl_t.elev.zoom_envoye and k["zoom"] != 4.0, "yolo : consigne publiée = contrôleur (zoom %.1f)" % k["zoom"])
check(all(c in k for c in ("t", "num", "r", "theta_deg", "phi_deg", "sans_phi", "hors_portee", "tangage_demande", "limites_tangage")),
      "yolo : toutes les clés de la consigne présentes")
hor.t += 0.5
det.DetecteurYOLOv5().detecter(Img(), 0.25)
check(ctrl_t.elev.derniere_cible is not None and ctrl_t.elev.derniere_cible[0] == "drone", "yolo : detecter alimente le contrôleur (drones filtrés)")
det.annoter(Img(), dets, False, "B")
check("ELEV yolo" in vus[-1][0] and vus[-1][1] is ctrl_t.elev.derniere_cible, "yolo : annoter affiche l'état et marque la cible")
pil.commande({"mode": "radar"})
ctrl_t.viser(60.0, 80.0, 12.0)
cl.state["yaw"] = 55.0           # le paquet a envoyé la caméra ailleurs pendant le mode radar
n = len(cl.appels)
pil.commande({"mode": "yolo"})
check(all(a[1] != 12.0 for a in cl.appels[n:]), "radar -> yolo à chaud : l'ancien azimut radar (12°) n'est pas renvoyé (%d ordres)" % len(cl.appels[n:]))
pil.commande({"mode": "fixe", "elevation": 40})
k = ctrl_t.viser(60.0, 80.0, 12.0)
check(k["tangage"] == 25.0 and k["tangage_demande"] == 40.0 and k["hors_portee"], "fixe : 40° demandé, borné à 25° -> hors_portee signalé")
check(pil.commande({"latence": None})[0] == 400 and pil.reglages.latence == 0.3, "latence null refusée")
pil.commande({"mode": "radar"})
cl.appels.clear(); ctrl_t.jour.clear()
ctrl_t.viser(60.0, 80.0, 12.0)
check(ctrl_t.jour == ["orig"] and ctrl_t.zoom_envoye == 4.0, "retour au mode radar à chaud : comportement d'origine")

# 11. sans radar : consigne d'attente (vidéo) et mode fixe -----------------------------------------------------------
def neuf(yaw=7.0, pitch=2.0, lim=(-90.0, 25.0)):
    h = Horloge()
    c = FauxClient(h, lim)
    c.state.update(yaw=yaw, pitch=pitch)
    return h, c, det.AsservissementRadar(c, args)

hor, cl, a1 = neuf()
k = a1.consigne
check(k is not None and a1.nouvelle.is_set() and cl.appels == [] and cl.zooms == [],
      "sans radar : consigne d'attente créée au lancement, aucun set_angles ni zoom")
check(k["lacet"] == 7.0 and k["tangage"] == 2.0 and k["zoom"] == 1.0 and k["num"] == 0 and k["phi_deg"] is None
      and k["r"] != k["r"], "consigne d'attente = attitude actuelle (7°, 2°, 1x), r = nan")
a1.elev.horloge = hor
a1.viser(60.0, 80.0, 12.0)
check(a1.consigne["num"] == 1 and a1.consigne["r"] == 60.0 and a1.consigne["lacet"] == 12.0 and cl.appels[-1][1] == 12.0,
      "le premier message radar remplace la consigne d'attente et reprend la main")
# attitude inconnue : rien n'est créé ni envoyé, la consigne apparaît dès que l'attitude est lue
ze.ATTENTE_PERIODE = 0.01
hor, cl, a2 = neuf(yaw=None, pitch=None)
time.sleep(0.1)
check(a2.consigne is None and cl.appels == [] and cl.zooms == [], "attitude inconnue : pas de consigne, aucun ordre")
cl.state.update(yaw=None, pitch=5.0)
time.sleep(0.1)
check(a2.consigne is None, "lacet encore inconnu : toujours pas de consigne")
cl.state.update(yaw=-30.0, pitch=5.0)
for _ in range(100):
    if a2.consigne is not None:
        break
    time.sleep(0.01)
check(a2.consigne is not None and a2.consigne["lacet"] == -30.0 and a2.consigne["tangage"] == 5.0 and cl.appels == [],
      "attitude lue plus tard : consigne d'attente créée, toujours aucun ordre")
# un message radar arrivé avant la lecture de l'attitude n'est pas écrasé par la consigne d'attente
hor, cl, a3 = neuf(yaw=None, pitch=None)
a3.elev.horloge = hor
cl.state.update(yaw=0.0, pitch=0.0)
a3.viser(60.0, 80.0, 12.0)
time.sleep(0.1)
check(a3.consigne["num"] == 1 and a3.consigne["r"] == 60.0, "la consigne d'attente n'écrase pas une consigne radar")

# fixe sans radar : appliqué sur POST /commande avec le lacet actuel
hor, cl, a4 = neuf(yaw=7.0, pitch=2.0)
pil4 = pil                       # le pilote branché par installer() : ses réglages sont ceux du contrôleur
code, rep = pil4.commande({"mode": "fixe", "elevation": 10})
check(code == 200 and cl.appels == [(hor.t, 7.0, 10.0)] and cl.zooms == [] and "attente" not in rep,
      "fixe sans radar : set_angles(lacet actuel 7°, 10°), aucun zoom, pas d'attente")
code, rep = pil4.commande({"elevation": 40})
check(cl.appels[-1][1:] == (7.0, 25.0) and cl.zooms == [], "fixe sans radar : tangage borné par limites_tangage (40° -> 25°)")
# attitude inconnue : rien d'envoyé et l'état le dit
hor, cl, a5 = neuf(yaw=None, pitch=None)
pil5 = pil
code, rep = pil5.commande({"mode": "fixe", "elevation": 10})
check(code == 200 and cl.appels == [] and rep["etat"] == "fixe" and rep["attente"] == "attitude caméra inconnue",
      "fixe, attitude inconnue : aucun ordre, etat fixe + attente")
check(pil5.etat()["attente"] == "attitude caméra inconnue", "/etat porte aussi l'attente")
cl.state.update(yaw=3.0, pitch=0.0)
code, rep = pil5.commande({"elevation": 12})
check(cl.appels[-1][1:] == (3.0, 12.0) and "attente" not in rep, "attitude lue : appliqué, plus d'attente")
pil6 = ze.Pilote(); pil6.commande({"mode": "fixe"})
check(pil6.etat()["attente"] == "attitude caméra inconnue", "fixe avant la caméra : attente signalée")
# yolo sans radar : inchangé (rien d'envoyé)
hor, cl, a7 = neuf()
pil.commande({"mode": "yolo"})
check(cl.appels == [], "yolo sans radar : rien envoyé")
pil.commande({"mode": "radar"})

print("OK : %d vérifications" % len(OK))
