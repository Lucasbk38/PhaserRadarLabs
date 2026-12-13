#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Élévation et zoom de la ZR30 pilotés par YOLO ; l'azimut reste celui du radar.

Module sans cv2, onnx ni pointage : la logique (machine à états, historique d'attitude, validation des
commandes) se teste sans caméra, avec une horloge injectable et un client factice. Le branchement sur
detection.py du paquet ZR30 (paquet inchangé) est fait par installer(), appelée par zr30_video.py :

  - detection.AsservissementRadar  -> sous-classe (viser)        : azimut du radar, élévation/zoom du contrôleur ;
  - DetecteurYOLOv5.detecter       -> enveloppe (fil principal)   : donne les détections et la taille d'image ;
  - detection.annoter              -> enveloppe (facultative)     : affiche l'état dans le bandeau.

Modes (réglage 'mode', modifiable à chaud par POST /commande) :
  radar  comportement actuel du paquet, strictement inchangé (défaut) ;
  yolo   azimut = radar ; élévation et zoom = contrôleur (recherche -> suivi -> perdu) ;
  fixe   azimut = radar ; élévation imposée ; zoom = celui du radar (calculé sur r).

Conventions (celles de ZR30Client) : lacet + = gauche, tangage + = haut, degrés physiques (le montage inversé
est déjà corrigé par le client ; seules les bornes changent : client.limites_tangage()).
"""
import json
import math
import threading
import time
from collections import deque

# --- optique : copie de pointage.py (PT 61-62, 110-117, 120-146) pour ne pas importer cv2 ------------------- #
HFOV_1X = 62.0          # champ horizontal au zoom 1x (non vérifié précisément, CLAUDE.md du paquet)
RATIO_IMAGE = 16 / 9
TAILLE_DEFAUT = 0.5     # m
FRACTION_RECHERCHE = 0.02
ZOOM_MAX = 30.0


def champ_de_vision(zoom, hfov1=HFOV_1X):
    """(hfov, vfov) en degrés au zoom donné (focale proportionnelle au zoom)."""
    t = math.tan(math.radians(hfov1) / 2.0) / max(1.0, zoom)
    return 2.0 * math.degrees(math.atan(t)), 2.0 * math.degrees(math.atan(t / RATIO_IMAGE))


def zoom_recherche_pour(distance, taille=TAILLE_DEFAUT, fraction=FRACTION_RECHERCHE, zoom_max=ZOOM_MAX,
                        hfov1=HFOV_1X):
    """Zoom le plus large pour lequel un objet de taille m à distance m fait au moins fraction de la hauteur."""
    if distance <= 0 or taille <= 0:
        return 1.0
    alpha = 2.0 * math.degrees(math.atan(taille / (2.0 * distance)))
    vfov1 = champ_de_vision(1.0, hfov1)[1]
    voulu = alpha / fraction
    if voulu >= vfov1:
        return 1.0
    z = math.tan(math.radians(vfov1) / 2.0) / math.tan(math.radians(voulu) / 2.0)
    return round(max(1.0, min(float(zoom_max), z)), 1)


def ecart_angle(a, b):
    """Écart absolu entre deux angles (°), modulo 360."""
    return abs(((a - b + 180.0) % 360.0) - 180.0)


# --- réglages ---------------------------------------------------------------------------------------------- #
MODES = ("radar", "yolo", "fixe")
# nom : (type, minimum, maximum, défaut, description)
CHAMPS = {
    "elevation_fixe":   (float, -90.0, 90.0, 0.0, "mode fixe : élévation imposée (deg)"),
    "elev_max":         (float, 0.0, 90.0, 60.0, "plage de recherche 0 -> elev_max (deg, bornée par le client)"),
    "saut_az":          (float, 1.0, 180.0, 20.0, "saut d'azimut radar qui relance la recherche à 0 (deg)"),
    "palier":           (float, 0.1, 1.0, 0.6, "pas de montée, en fraction du champ vertical"),
    "marge":            (float, 0.0, 0.3, 0.05, "marge minimale de la boîte à chaque bord (fraction de l'image)"),
    "marge_zoom":       (float, 0.0, 0.3, 0.07, "marge prévue après un zoom avant (hystérésis > marge)"),
    "hauteur_max":      (float, 0.2, 0.95, 0.70, "hauteur maximale de la boîte après zoom (fraction)"),
    "pas_zoom":         (float, 1.15, 3.0, 1.35, "facteur de zoom maximal par pas"),
    "zoom_min":         (float, 1.0, 30.0, 1.0, "zoom minimal"),
    "zoom_max":         (float, 1.0, 30.0, 30.0, "zoom maximal"),
    "vote":             (int, 1, 5, 2, "détections (images) pour confirmer un drone"),
    "perdu_apres":      (float, 0.3, 10.0, 1.5, "secondes sans détection avant 'perdu'"),
    "latence":          (float, 0.0, 2.0, None, "retard de la vidéo (s) ; None = --latence de detection.py"),
    "stabilite":        (float, 0.0, 1.0, 0.1, "attitude stable avant l'image jugée (s, ~1 passage YOLO)"),
    "autour":           (float, 1.0, 90.0, 12.0, "perdu : demi-amplitude de la recherche autour (deg)"),
    "perte_reflexions": (int, 1, 10, 3, "perdu : demi-tours avant d'élargir à toute la plage"),
    "attente_max":      (float, 1.0, 30.0, 8.0, "temps maximal par palier sans image valable (s)"),
    "anticipation":     (float, 0.0, 1.0, 0.0, "suivi : avance (s) ajoutée à la latence pour viser où sera le drone"),
    "decentre":         (float, 0.1, 0.5, 0.3, "dézoom si le drone reste 1 s à plus de cette fraction du champ du centre ou collé au bord haut/bas"),
    "zone_morte":       (float, 0.0, 0.2, 0.02, "pas de correction sous cette fraction du champ vertical"),
    "zoom_recherche":   (float, 1.0, 30.0, None, "zoom de recherche imposé ; None = zoom_recherche_pour(r)"),
}
ALIAS = {"elevation": "elevation_fixe"}
ATTENTE_ATTITUDE = "attitude caméra inconnue"
ATTENTE_PERIODE = 0.2     # s : sans radar, délai entre deux lectures de l'attitude avant la consigne d'attente


def consigne_attente(state, horloge=time.time):
    """Consigne « ne bouge pas » à partir de l'attitude lue ; None tant que lacet ou tangage n'ont pas été lus.
    Elle ne sert qu'à débloquer la boucle vidéo de detection.py sans radar : aucun ordre n'est envoyé."""
    yaw, pitch = state.get("yaw"), state.get("pitch")
    if yaw is None or pitch is None:
        return None
    return {"lacet": yaw, "tangage": pitch, "zoom": float(state.get("zoom") or 1.0),
            "r": float("nan"), "theta_deg": float("nan"), "phi_deg": None, "sans_phi": True,
            "t": horloge(), "num": 0}


class Reglages:
    """Réglages partagés (lus par le contrôleur, modifiés par POST /commande ou les arguments)."""

    def __init__(self):
        self.mode = "radar"
        for nom, (_t, _a, _b, defaut, _d) in CHAMPS.items():
            setattr(self, nom, defaut)
        self.verrou = threading.Lock()

    @staticmethod
    def verifier(nom, valeur):
        """Valide un réglage (ValueError si invalide) et renvoie la valeur convertie."""
        if nom == "mode":
            if valeur not in MODES:
                raise ValueError("mode inconnu %r (attendu : %s)" % (valeur, ", ".join(MODES)))
            return valeur
        if nom not in CHAMPS:
            raise KeyError(nom)
        typ, lo, hi, defaut, _ = CHAMPS[nom]
        if valeur is None and nom == "zoom_recherche":
            return None             # seul réglage où None a un sens (« selon r »)
        if isinstance(valeur, bool) or not isinstance(valeur, (int, float)):
            raise ValueError("%s doit être un nombre (reçu %r)" % (nom, valeur))
        v = float(valeur)
        if not math.isfinite(v) or not lo <= v <= hi:
            raise ValueError("%s hors bornes [%g, %g] (reçu %r)" % (nom, lo, hi, valeur))
        return int(round(v)) if typ is int else v

    def appliquer(self, d):
        """Applique un dict {nom: valeur} tout ou rien. Renvoie la liste des clés ignorées."""
        propre, ignores = {}, []
        for cle, val in d.items():
            nom = ALIAS.get(cle, cle)
            if nom != "mode" and nom not in CHAMPS:
                ignores.append(cle)
                continue
            propre[nom] = self.verifier(nom, val)
        bas, haut = propre.get("zoom_min", self.zoom_min), propre.get("zoom_max", self.zoom_max)
        if bas > haut:
            raise ValueError("zoom_min > zoom_max")
        with self.verrou:
            for nom, val in propre.items():
                setattr(self, nom, val)
        return ignores

    def dict(self):
        d = {"mode": self.mode}
        d.update({nom: getattr(self, nom) for nom in CHAMPS})
        d["elevation"] = self.elevation_fixe
        return d


# --- historique d'attitude et balayage --------------------------------------------------------------------- #
class Historique:
    """(t, lacet, tangage, zoom, zoom_en_cours) de la nacelle, pour la pose à l'instant de l'image."""

    def __init__(self, n=2000):
        self.h = deque(maxlen=n)

    def ajouter(self, t, yaw, pitch, zoom, regule):
        if self.h and t <= self.h[-1][0]:
            return
        self.h.append((t, yaw, pitch, zoom, regule))

    def pose(self, t):
        """(lacet, tangage, zoom) interpolés à l'instant t ; None si l'historique est vide."""
        h = list(self.h)
        if not h:
            return None
        if t <= h[0][0]:
            return h[0][1:4]
        if t >= h[-1][0]:
            return h[-1][1:4]
        for i in range(len(h) - 1, 0, -1):
            if h[i - 1][0] <= t:
                a, b = h[i - 1], h[i]
                u = (t - a[0]) / max(1e-9, b[0] - a[0])
                return tuple(a[k] + u * (b[k] - a[k]) for k in (1, 2, 3))
        return h[0][1:4]

    def fenetre(self, t0, t1):
        return [e for e in list(self.h) if t0 <= e[0] <= t1]


class Balayage:
    """Aller-retour entre lo et hi par pas ; compte les demi-tours (réflexions)."""

    def __init__(self, lo, hi, pos, sens=1):
        self.lo, self.hi, self.pos, self.sens = lo, hi, pos, sens
        self.reflexions = 0

    def suivant(self, pas):
        pas = max(0.5, pas)
        if self.hi - self.lo < 0.1:      # plage réduite à un point : on le compte comme un demi-tour
            self.reflexions += 1
            self.pos = self.lo
            return self.pos
        if self.sens > 0 and self.pos >= self.hi - 1e-6:
            self.sens, self.reflexions = -1, self.reflexions + 1
        elif self.sens < 0 and self.pos <= self.lo + 1e-6:
            self.sens, self.reflexions = 1, self.reflexions + 1
        self.pos = max(self.lo, min(self.hi, self.pos + self.sens * pas))
        return self.pos


# --- contrôleur -------------------------------------------------------------------------------------------- #
def _zoom_rech_defaut(r, taille, zmax):
    return zoom_recherche_pour(r, taille, FRACTION_RECHERCHE, zmax)


class ControleurElevation:
    """Machine à états de l'élévation et du zoom (mode yolo) ; applique aussi le mode fixe.

    client : state (yaw, pitch, zoom, zoom_cible, zoom_max), limites_tangage(), set_angles(yaw, pitch), zoom_abs(z).
    Trois fils l'appellent : écoute UDP (sur_radar), fil principal (image), HTTP (appliquer) : un seul verrou.
    """

    def __init__(self, client, reglages, horloge=time.time, fov=champ_de_vision, zoom_rech=_zoom_rech_defaut,
                 taille=TAILLE_DEFAUT, journal=None):
        self.client, self.reg, self.horloge = client, reglages, horloge
        self.fov, self.zoom_rech, self.taille = fov, zoom_rech, taille
        self.journal = journal or (lambda m: None)
        self.verrou = threading.RLock()
        self.hist = Historique()
        self.mode_vu = None
        self.etat = None                 # 'recherche' | 'suivi' | 'perdu' (mode yolo) ; None = à (re)initialiser
        self.phase = None                # 'montee' | 'aller-retour' | 'autour' | 'large' | 'suivi'
        self.scan = None
        self.r = self.lacet = self.az_prev = None
        self.cible_tangage = None        # dernier tangage ordonné
        self.zoom_envoye = None
        self.t_ordre = self.t_zoom = -1e9
        self.t_vu = None
        self.n_neg = 0
        self.hits = deque(maxlen=20)
        self.pixel = None
        self.t_pixel = -1e9
        self.monde = None                # élévation filtrée du drone (deg), sa vitesse (deg/s), son instant
        self.vit = 0.0
        self.t_monde = 0.0
        self.t_decentre = None
        self.derniere_cible = None
        self.derniere_derive = None

    # -- accès ---------------------------------------------------------------------------------------------- #
    @property
    def mode(self):
        return self.reg.mode

    def _bornes(self):
        """(lo, hi, pmin, pmax) : recherche dans [max(0, pmin), min(elev_max, pmax)], limites physiques du client."""
        pmin, pmax = self.client.limites_tangage()
        lo = min(max(0.0, pmin), pmax)
        hi = max(lo, min(self.reg.elev_max, pmax))
        return lo, hi, pmin, pmax

    def _zmax(self):
        return max(self.reg.zoom_min, min(self.reg.zoom_max, float(self.client.state.get("zoom_max") or ZOOM_MAX)))

    def _zoom_recherche(self):
        zmax = self._zmax()
        if self.reg.zoom_recherche:
            z = self.reg.zoom_recherche
        else:
            z = max(1.0, self.zoom_rech(self.r or 0.0, self.taille, zmax))
        return round(max(self.reg.zoom_min, min(zmax, z)), 1)

    def _zoom_actuel(self):
        return max(1.0, float(self.client.state.get("zoom") or 1.0))

    def _vfov(self, zoom=None):
        return self.fov(self._zoom_actuel() if zoom is None else zoom)[1]

    # -- envois (toujours sous le verrou, toujours les DEUX axes) --------------------------------------------- #
    def _lacet_envoi(self):
        return self.lacet if self.lacet is not None else self.client.state["yaw"]

    def _envoyer(self):
        tang = self.cible_tangage if self.cible_tangage is not None else self.client.state["pitch"]
        self.client.set_angles(self._lacet_envoi(), tang)

    def _ordre_tangage(self, p, envoyer=True):
        pmin, pmax = self.client.limites_tangage()
        self.cible_tangage = max(pmin, min(pmax, float(p)))
        self.t_ordre = self.horloge()
        self.n_neg = 0
        if envoyer:
            self._envoyer()

    def _envoyer_zoom(self, z, force=False):
        """Zoom renvoyé seulement s'il change de plus de 10 % (règle du paquet) ; pas d'autofocus."""
        z = round(max(self.reg.zoom_min, min(self._zmax(), z)), 1)
        if (not force and self.zoom_envoye is not None
                and abs(z - self.zoom_envoye) <= 0.1 * self.zoom_envoye + 1e-9):
            return False
        self.client.zoom_abs(z)
        self.zoom_envoye = z
        self.t_zoom = self.horloge()
        return True

    def _log(self, msg):
        try:
            self.journal("ELEV " + msg)
        except Exception:
            pass

    # -- historique ------------------------------------------------------------------------------------------ #
    def echantillonner(self, t=None):
        s = self.client.state
        self.hist.ajouter(self.horloge() if t is None else t, s["yaw"], s["pitch"],
                          float(s.get("zoom") or 1.0), s.get("zoom_cible") is not None)

    def demarrer_historique(self, periode=0.01):
        def boucle():
            while True:
                try:
                    self.echantillonner()
                except Exception:
                    pass
                time.sleep(periode)
        threading.Thread(target=boucle, daemon=True).start()

    def _pose(self, t):
        p = self.hist.pose(t)
        if p is None:
            s = self.client.state
            return s["yaw"], s["pitch"], float(s.get("zoom") or 1.0)
        return p

    def _stable(self, t_img, pose, avec_tangage=True):
        """L'image décrit-elle une caméra arrivée et immobile (zoom, et tangage = consigne) ?"""
        if t_img < self.t_zoom or (avec_tangage and t_img < self.t_ordre):
            return False
        w = self.hist.fenetre(t_img - self.reg.stabilite, t_img)
        if not w:
            return False
        z = pose[2]
        if any(e[4] or abs(e[3] - z) > 0.03 * z for e in w):
            return False
        if avec_tangage:
            tol = max(0.5, 0.1 * self._vfov(z))
            ps = [e[2] for e in w] + [pose[1]]
            if max(ps) - min(ps) > tol or abs(pose[1] - self.cible_tangage) > tol:
                return False
        return True

    # -- changements de mode et reprises --------------------------------------------------------------------- #
    def _synchroniser(self):
        if self.reg.mode == self.mode_vu:
            return
        ancien, self.mode_vu = self.mode_vu, self.reg.mode
        self.etat, self.phase, self.scan = None, None, None
        self.zoom_envoye = None          # le zoom a pu être changé par l'autre mode : renvoyer au besoin
        if self.mode_vu == "radar":      # le paquet pilote l'azimut : ne pas renvoyer un azimut périmé au retour
            self.lacet = self.az_prev = None
        self._log("mode %s -> %s" % (ancien, self.mode_vu))

    def _reprendre(self, envoyer=True):
        """Recherche depuis 0° au zoom de recherche (début, saut d'azimut, changement de mode)."""
        lo, hi, _, _ = self._bornes()
        self.etat, self.phase = "recherche", "montee"
        self.scan = Balayage(lo, hi, lo, 1)
        self.t_vu, self.pixel, self.monde, self.t_decentre = None, None, None, None
        self.hits.clear()
        self._envoyer_zoom(self._zoom_recherche(), force=self.zoom_envoye is None)
        self._ordre_tangage(lo, envoyer)

    def appliquer(self):
        """Après un POST /commande : applique tout de suite (sans attendre le message radar suivant)."""
        with self.verrou:
            self._synchroniser()
            if self.reg.mode == "radar":
                return
            if self.lacet is None and not (self.reg.mode == "fixe" and self._attitude_connue()):
                return              # yolo : il faut l'azimut du radar ; fixe sans radar : il faut l'attitude lue
            if self.reg.mode == "fixe":
                pmin, pmax = self.client.limites_tangage()
                self.cible_tangage = max(pmin, min(pmax, self.reg.elevation_fixe))
            elif self.etat is None:
                self._reprendre(envoyer=False)
            self._envoyer()

    def _attitude_connue(self):
        """Lacet et tangage déjà lus sur la caméra (sinon l'attitude actuelle ne veut rien dire)."""
        s = self.client.state
        return s.get("yaw") is not None and s.get("pitch") is not None

    # -- fil d'écoute radar ----------------------------------------------------------------------------------- #
    def sur_radar(self, r, lacet, avec_phi, zoom_radar, taille=None):
        """Un message radar (modes yolo et fixe). Renvoie (tangage, zoom) à mettre dans la consigne publiée.

        lacet : consigne d'azimut du radar (calculée comme le paquet) ; zoom_radar : zoom que le paquet
        aurait demandé (utilisé par le mode fixe)."""
        with self.verrou:
            self._synchroniser()
            if taille:
                self.taille = taille
            ancien = self.az_prev
            self.r, self.lacet = r, lacet
            if avec_phi:
                self.az_prev = lacet
            self.echantillonner()
            if self.reg.mode == "fixe":
                self.etat = "fixe"
                pmin, pmax = self.client.limites_tangage()
                self.cible_tangage = max(pmin, min(pmax, self.reg.elevation_fixe))
                self._envoyer_zoom(zoom_radar)
            else:
                saut = avec_phi and ancien is not None and ecart_angle(lacet, ancien) > self.reg.saut_az
                if self.etat is None or saut:
                    if saut:
                        self._log("saut d'azimut %.0f° > %.0f° : reprise à 0°" % (ecart_angle(lacet, ancien),
                                                                             self.reg.saut_az))
                    self._reprendre(envoyer=False)
                elif self.etat in ("recherche", "perdu"):
                    self._envoyer_zoom(self._zoom_recherche())   # r a pu changer
                self.tick()
            self._envoyer()          # toujours les deux axes
            return self.cible_tangage, self.zoom_envoye if self.zoom_envoye else zoom_radar

    # -- fil principal : une image analysée -------------------------------------------------------------------- #
    def image(self, drones, larg, haut, t_appel=None):
        """drones : détections de drones [(nom, conf, x1, y1, x2, y2)] en pixels ; t_appel : début de l'analyse.
        Renvoie la détection suivie (ou None)."""
        with self.verrou:
            self._synchroniser()
            self.derniere_cible = None
            if self.reg.mode != "yolo" or self.r is None or self.etat is None:
                return None
            now = self.horloge()
            t_img = (now if t_appel is None else t_appel) - (0.3 if self.reg.latence is None else self.reg.latence)
            self.echantillonner(now)
            pose = self._pose(t_img)
            det = self._choisir(drones, now)
            if det is not None:
                self.hits.append(now)
                self.t_vu = now
            self.derniere_cible = det
            if self.etat == "suivi":
                if det is not None:
                    self._suivre(now, t_img, pose, det, larg, haut)
                else:
                    self.tick(now)
            else:
                self._chercher(now, t_img, pose, det, larg, haut)
            return det

    def tick(self, now=None):
        """Délais sans image (appelée aussi à chaque message radar) : perte du drone, palier sans image."""
        with self.verrou:
            if self.reg.mode != "yolo" or self.etat is None:
                return
            now = self.horloge() if now is None else now
            if self.etat == "suivi":
                if self.t_vu is not None and now - self.t_vu > self.reg.perdu_apres:
                    self._passer_perdu(now)
            elif now - self.t_ordre > self.reg.attente_max:
                self._palier_suivant()

    def _choisir(self, drones, now):
        if not drones:
            return None
        if self.pixel is not None and now - self.t_pixel < 1.0 and self.etat == "suivi" and self._garde:
            def dist(d):
                return math.hypot((d[2] + d[4]) / 2 - self.pixel[0], (d[3] + d[5]) / 2 - self.pixel[1])
            proche = min(drones, key=dist)
            if dist(proche) <= self._garde:
                return proche
            if now - (self.t_vu or -1e9) < 0.5:
                return None          # saut trop grand juste après l'avoir vu : probablement un autre objet
        return max(drones, key=lambda d: d[1])

    _garde = 0.0

    # -- recherche ---------------------------------------------------------------------------------------------- #
    def _chercher(self, now, t_img, pose, det, larg, haut):
        recents = [t for t in self.hits if now - t <= 1.0]
        if det is not None and len(recents) >= self.reg.vote:
            self._entrer_suivi(now)
            self._suivre(now, t_img, pose, det, larg, haut)
            return
        if det is not None:
            self.n_neg = 0           # un seul coup : on reste pour confirmer
        elif self._stable(t_img, pose):
            self.n_neg += 1
        if self.n_neg >= 2 or now - self.t_ordre > self.reg.attente_max:
            self._palier_suivant()

    def _palier_suivant(self):
        pas = self.reg.palier * self._vfov()
        lo, hi, pmin, pmax = self._bornes()
        if self.phase in ("montee", "aller-retour"):
            self.scan.lo, self.scan.hi = lo, hi
        p = self.scan.suivant(pas)
        if self.phase == "autour" and self.scan.reflexions >= self.reg.perte_reflexions:
            self._log("rien autour de %.1f° : recherche élargie à [%.0f°, %.0f°]" % (self.derniere_derive or 0, lo, hi))
            self.phase, self.etat = "large", "recherche"
            c = max(lo, min(hi, self.cible_tangage))
            self.scan = Balayage(lo, hi, c, 1 if c < (lo + hi) / 2 else -1)
            p = self.scan.suivant(pas)
        elif self.phase == "montee" and self.scan.reflexions >= 1:
            self.phase = "aller-retour"
        self._ordre_tangage(p)

    def _entrer_suivi(self, now):
        self._log("drone vu (tangage %.1f°) : suivi" % (self.cible_tangage or 0))
        self.etat, self.phase, self.scan = "suivi", "suivi", None
        self.t_vu = now
        self.hits.clear()
        self.pixel, self.monde, self.t_decentre = None, None, None

    def _passer_perdu(self, now):
        pmin, pmax = self.client.limites_tangage()
        last = self.cible_tangage if self.cible_tangage is not None else self.client.state["pitch"]
        a = self.reg.autour
        self.derniere_derive = last
        self._log("drone perdu (dernier tangage %.1f°) : zoom de recherche, recherche autour" % last)
        self.etat, self.phase = "perdu", "autour"
        self.scan = Balayage(max(pmin, last - a), min(pmax, last + a), last, 1)
        self.hits.clear()
        self.pixel, self.monde, self.t_decentre = None, None, None
        self._envoyer_zoom(self._zoom_recherche())
        self._ordre_tangage(last)

    # -- suivi -------------------------------------------------------------------------------------------------- #
    def _suivre(self, now, t_img, pose, det, larg, haut):
        _, pitch_img, zoom_img = pose
        vfov = self._vfov(zoom_img)
        x1, y1, x2, y2 = det[2:6]
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        self.pixel, self.t_pixel = (cx, cy), now
        self._garde = 0.25 * math.hypot(larg, haut)
        # écart vertical au centre (projection exacte ; + = bas) ; tangage + = haut
        ay = math.degrees(math.atan((cy - haut / 2) / (haut / 2) * math.tan(math.radians(vfov / 2))))
        pmin, pmax = self.client.limites_tangage()
        # filtre alpha-beta sur l'élévation du drone (comme Suiveur.piloter) : position et vitesse, puis visée
        # là où il sera quand l'ordre sera exécuté (retard de l'image + anticipation)
        mesure = pitch_img - ay
        dt = t_img - self.t_monde
        if self.monde is None or dt > 1.0 or dt <= 0.0:
            self.monde, self.vit = mesure, 0.0
        else:
            dt = max(dt, 0.02)
            pred = self.monde + self.vit * dt
            res = mesure - pred
            self.monde = pred + 0.6 * res
            self.vit = max(-60.0, min(60.0, self.vit + 0.15 * res / dt))
        self.t_monde = t_img
        avance = 0.0 if self.reg.anticipation <= 0.0 else max(0.0, now - t_img) + self.reg.anticipation   # 0 = sans extrapolation
        but = max(pmin, min(pmax, self.monde + self.vit * avance))
        if self.cible_tangage is None or abs(but - self.cible_tangage) > max(0.1, self.reg.zone_morte * vfov):
            self._ordre_tangage(but)
            self.pixel = None        # le repère image bouge : plus de porte d'association pour la prochaine
        # le drone reste loin du centre malgré les corrections (trop vite pour ce zoom) : on élargit
        marge_v = min(y1 / haut, 1.0 - y2 / haut)
        mauvais = abs(ay) > self.reg.decentre * vfov or marge_v < self.reg.marge
        if mauvais or (self.t_decentre is not None and abs(ay) > 0.2 * vfov):   # hystérésis de sortie
            if self.t_decentre is None:
                self.t_decentre = now
            elif (now - self.t_decentre > 1.0 and now - self.t_zoom > 1.0
                  and pose[2] > self.reg.zoom_min + 0.05):
                self._envoyer_zoom(pose[2] / self.reg.pas_zoom)
                self.t_decentre = None
        else:
            self.t_decentre = None
        self._decider_zoom(now, t_img, pose, (x1, y1, x2, y2), larg, haut, ay, vfov)

    def _decider_zoom(self, now, t_img, pose, boite, larg, haut, ay, vfov):
        r = self.reg
        if now - self.t_zoom < 1.0 or not self._stable(t_img, pose, avec_tangage=False):
            return
        x1, y1, x2, y2 = boite
        marge_h = min(x1 / larg, 1.0 - x2 / larg)       # azimut radar imprécis : les côtés comptent aussi
        marge_v = min(y1 / haut, 1.0 - y2 / haut)
        hf = (y2 - y1) / haut
        z = pose[2]
        # une marge sous le seuil : on dézoome. Les marges verticales ne comptent qu'une fois le tangage arrivé
        # (sinon les images périmées pendant le recentrage déclencheraient de faux dézooms)
        trop_pres = (marge_h < r.marge or hf > 1.0 - 2.0 * r.marge
                     or (marge_v < r.marge and self._stable(t_img, pose)))
        if trop_pres and z > r.zoom_min + 0.05:
            self._envoyer_zoom(z / r.pas_zoom)
            return
        if abs(ay) > 0.15 * vfov or hf <= 0:             # pas encore centré en hauteur : on attend
            return
        c = larg / 2
        f = [r.pas_zoom, r.hauteur_max / hf, (1.0 - 2.0 * r.marge_zoom) / hf, self._zmax() / z]
        if x1 < c:
            f.append((c - r.marge_zoom * larg) / (c - x1))   # projection autour du centre : c + (bord - c) * f
        if x2 > c:
            f.append((larg * (1.0 - r.marge_zoom) - c) / (x2 - c))
        cv = haut / 2
        if y1 < cv:                                          # idem en vertical (boîte pas encore centrée)
            f.append((cv - r.marge_zoom * haut) / (cv - y1))
        if y2 > cv:
            f.append((haut * (1.0 - r.marge_zoom) - cv) / (y2 - cv))
        f = min(f)
        if f >= 1.15:
            self._envoyer_zoom(z * f)

    # -- état --------------------------------------------------------------------------------------------------- #
    def etat_json(self):
        s = self.client.state

        def arrondi(v):
            return None if v is None else round(float(v), 1)
        mode = self.reg.mode
        etat = "radar" if mode == "radar" else "fixe" if mode == "fixe" else (self.etat or "recherche")
        e = {"mode": mode, "etat": etat, "tangage": arrondi(s.get("pitch")), "zoom": arrondi(s.get("zoom")),
             "azimut": arrondi(s.get("yaw"))}
        if mode == "fixe" and self.lacet is None and not self._attitude_connue():
            e["attente"] = ATTENTE_ATTITUDE      # sans radar, le mode fixe ne peut pas s'appliquer
        return e

    def texte_etat(self):
        """Texte ASCII pour le bandeau de l'image (cv2.putText ne sait pas les accents)."""
        if self.reg.mode == "fixe":
            return "ELEV fixe %.1f deg" % (self.cible_tangage if self.cible_tangage is not None else self.reg.elevation_fixe)
        return "ELEV yolo %s%s -> %.1f deg zoom %s" % (
            self.etat or "attente", "/" + self.phase if self.phase and self.phase != self.etat else "",
            self.cible_tangage if self.cible_tangage is not None else 0.0,
            "%.1fx" % self.zoom_envoye if self.zoom_envoye else "-")


# --- pilote : réglages + contrôleur + commandes HTTP --------------------------------------------------------- #
class Pilote:
    """Point d'entrée du serveur HTTP : existe dès le lancement, le contrôleur n'apparaît qu'avec la caméra."""

    def __init__(self, reglages=None):
        self.reglages = reglages or Reglages()
        self.controleur = None

    def commande(self, corps):
        """Corps JSON (str/bytes/dict) -> (code HTTP, dict). Ne touche pas au réseau : testable seul."""
        try:
            d = corps if isinstance(corps, dict) else json.loads(corps)
            if not isinstance(d, dict):
                raise ValueError("le corps doit être un objet JSON")
            d = dict(d)
            ignores = self.reglages.appliquer(d)
        except (ValueError, KeyError, TypeError) as e:
            return 400, {"erreur": str(e)}
        if self.controleur is not None:
            try:
                self.controleur.appliquer()
            except Exception as e:
                return 500, {"erreur": "application impossible : %s" % e}
        rep = self.etat()
        if ignores:
            rep["ignores"] = ignores
        return 200, rep

    def etat(self):
        if self.controleur is not None:
            e = self.controleur.etat_json()
        else:
            m = self.reglages.mode
            e = {"mode": m, "etat": "radar" if m == "radar" else "fixe" if m == "fixe" else "recherche",
                 "tangage": None, "zoom": None, "azimut": None}
            if m == "fixe":
                e["attente"] = ATTENTE_ATTITUDE
        e["reglages"] = self.reglages.dict()
        return e


# --- arguments de zr30_video.py ------------------------------------------------------------------------------ #
OPTIONS = [("--elevation-mode", "mode"), ("--elevation-fixe", "elevation_fixe"), ("--elev-max", "elev_max"),
           ("--saut-az", "saut_az"), ("--elev-palier", "palier"), ("--elev-marge", "marge"),
           ("--elev-hauteur", "hauteur_max"), ("--elev-pas-zoom", "pas_zoom"), ("--elev-perdu", "perdu_apres"),
           ("--elev-autour", "autour")]


def ajouter_arguments(ap):
    """Ajoute les options d'élévation (consommées ici : detection.py ne les verra pas)."""
    g = ap.add_argument_group("élévation par YOLO (azimut = radar)")
    for opt, nom in OPTIONS:
        if nom == "mode":
            g.add_argument(opt, choices=MODES, default=None,
                           help="radar (défaut, comportement actuel) | yolo | fixe ; modifiable par POST /commande")
        else:
            d = CHAMPS[nom]
            g.add_argument(opt, type=float, default=None, metavar="X", help="%s (défaut %s)" % (d[4], d[3]))


def reglages_depuis_args(args):
    """Reglages initiaux depuis les options. --elevation-fixe seul implique le mode fixe."""
    d = {}
    for opt, nom in OPTIONS:
        v = getattr(args, opt[2:].replace("-", "_"), None)
        if v is not None:
            d[nom] = v
    if "elevation_fixe" in d and "mode" not in d:
        d["mode"] = "fixe"
    reg = Reglages()
    reg.appliquer(d)
    return reg


# --- branchement sur detection.py (paquet inchangé) ----------------------------------------------------------- #
def installer(detection, pilote):
    """Remplace, dans le module detection (avant detection.main()), AsservissementRadar, DetecteurYOLOv5.detecter
    et annoter. En mode radar, les trois se comportent exactement comme les originaux."""
    for nom in ("AsservissementRadar", "DetecteurYOLOv5", "annoter", "P", "deg"):
        if not hasattr(detection, nom):
            raise RuntimeError("detection.%s introuvable : paquet ZR30 différent de celui analysé" % nom)
    if not hasattr(detection.DetecteurYOLOv5, "est_drone") or not hasattr(detection.DetecteurYOLOv5, "detecter"):
        raise RuntimeError("DetecteurYOLOv5.detecter / est_drone introuvables")
    if getattr(detection, "_elevation_installee", False):
        return
    P = detection.P
    Orig = detection.AsservissementRadar
    reg = pilote.reglages

    class AsservissementElevation(Orig):
        def __init__(self, client, args):
            super().__init__(client, args)
            if reg.latence is None:
                reg.latence = float(args.latence)
            if reg.zoom_recherche is None and getattr(args, "zoom_recherche", None):
                reg.zoom_recherche = float(args.zoom_recherche)
            hfov, frac = args.hfov, args.fraction_recherche
            self.elev = ControleurElevation(
                client, reg, fov=lambda z: P.champ_de_vision(z, hfov),
                zoom_rech=lambda r, taille, zmax: P.zoom_recherche_pour(r, taille, frac, zmax, hfov),
                taille=args.taille, journal=P.journal)
            self.elev.demarrer_historique()
            self._etait_elev = False
            pilote.controleur = self.elev
            if not self._consigne_attente():     # attitude pas encore lue : réessayer plus tard, sans rien envoyer
                threading.Thread(target=self._attendre_attitude, daemon=True).start()

        def _consigne_attente(self):
            """Crée la consigne d'attente (vidéo sans radar) si l'attitude est lue et qu'aucune consigne n'existe.
            Renvoie True quand il n'y a plus rien à faire. Le premier message radar la remplace (viser)."""
            with self._lock:
                if self.consigne is not None:
                    return True
                k = consigne_attente(self.c.state)
                if k is None:
                    return False
                self.consigne = k
            self.nouvelle.set()
            return True

        def _attendre_attitude(self):
            while not self._consigne_attente():
                time.sleep(ATTENTE_PERIODE)

        def viser(self, r, theta, phi, taille=None):
            e = self.elev
            if reg.mode == "radar":
                if self._etait_elev:            # retour au comportement du paquet : tout renvoyer
                    self._etait_elev = False
                    self.zoom_envoye = None
                    e._synchroniser()
                return super().viser(r, theta, phi, taille)
            self._etait_elev = True
            a = self.a
            k = P.calculer_consigne(self.c, r, theta, phi, taille or a.taille, self.degres, a.fraction,
                                    a.incertitude, a.hfov, a.zoom_recherche, a.fraction_recherche)
            if phi is None:
                if self.lacet_sans_phi is None:
                    self.lacet_sans_phi = k["lacet"]       # comme le paquet : direction figée sans φ
                k["lacet"] = self.lacet_sans_phi
            else:
                self.lacet_sans_phi = None
            tang, zoom = e.sur_radar(r, k["lacet"], phi is not None, k["zoom"], taille or a.taille)
            demande = reg.elevation_fixe if reg.mode == "fixe" else tang
            pmin, pmax = self.c.limites_tangage()
            k.update(tangage=round(tang, 2), zoom=zoom, tangage_demande=round(demande, 2),
                     hors_portee=not pmin <= demande <= pmax, limites_tangage=[pmin, pmax])
            self.zoom_envoye = e.zoom_envoye
            k.update(r=r, theta_deg=detection.deg(theta, self.degres), phi_deg=detection.deg(phi, self.degres),
                     t=time.time())
            with self._lock:
                self.nb += 1
                k["num"] = self.nb
                self.consigne = k
            self.nouvelle.set()
            self._journal(k)
            return k

    detection.AsservissementRadar = AsservissementElevation

    orig_detecter = detection.DetecteurYOLOv5.detecter

    def detecter(self, img, conf):
        t0 = time.time()
        dets = orig_detecter(self, img, conf)
        c = pilote.controleur
        if c is not None and reg.mode == "yolo":
            try:
                h, w = img.shape[:2]
                c.image([d for d in dets if self.est_drone(d[0])], w, h, t_appel=t0)
            except Exception as e:     # jamais casser la détection
                P.journal("ELEV erreur (ignorée) : %r" % (e,))
        return dets

    detection.DetecteurYOLOv5.detecter = detecter

    orig_annoter = detection.annoter

    def annoter(img, dets, confirme, bandeau, cible=None):
        c = pilote.controleur
        if c is not None and reg.mode != "radar":
            try:
                bandeau = bandeau + " | " + c.texte_etat()
                if cible is None and reg.mode == "yolo":
                    cible = c.derniere_cible
            except Exception:
                pass
        return orig_annoter(img, dets, confirme, bandeau, cible)

    detection.annoter = annoter
    detection._elevation_installee = True
