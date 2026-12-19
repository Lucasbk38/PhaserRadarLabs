#!/usr/bin/env python3
"""Pilotage du radar en essai terrain, depuis le terminal du PC (bibliothèque standard seulement).
Tout passe par l'API du serveur radar/server.py (même effet que les boutons de la page).

  python radar/outils/terrain.py config            # pousse « cornet 90 m », gain auto coupé, l'enregistre sur le Pi
  python radar/outils/terrain.py mti on|off        # MTI coché / décoché
  python radar/outils/terrain.py fond              # enregistre le fond (champ vide) et attend la fin
  python radar/outils/terrain.py autocal 10 0      # point connu (distance m, angle °) : gains + seuil CFAR
  python radar/outils/terrain.py autocal           # sans point (MTI : scène vide, gains intacts)
  python radar/outils/terrain.py corr 0.7          # correction de distance (m)
  python radar/outils/terrain.py set mti_bg_db=6   # n'importe quel réglage
  python radar/outils/terrain.py repere "drone 60 m"
  python radar/outils/terrain.py voir 30           # 30 s de détections : distance, angle, niveau, vu sur combien de balayages
  python radar/outils/terrain.py etat              # réglages principaux et dernier message
Adresse : --url (défaut http://169.254.15.234:8080, l'eth0 du Pi par le câble), ou $env:RADAR.
"""
from __future__ import annotations
import argparse, json, os, sys, time, urllib.error, urllib.request
from collections import defaultdict

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # radar/
CONFIG = "cornet 90 m"
KEYS = ("bw_mhz", "max_range", "n_samples", "scan_step", "mti", "mti_notch", "mti_bg_db", "cfar_bias", "cfar_smooth",
        "rx_gain", "tx_gain", "auto_gain", "range_corr")


def req(url: str, path: str, body: dict | None = None, timeout: float = 15) -> dict:
    data = None if body is None else json.dumps(body).encode("utf-8")
    r = urllib.request.Request(url + path, data, {"Content-Type": "application/json; charset=utf-8"})
    for k in range(20):  # serveur qui démarre : on attend jusqu'à 20 s
        try:
            with urllib.request.urlopen(r, timeout=timeout) as f:
                out = json.loads(f.read().decode("utf-8") or "{}")
            break
        except urllib.error.URLError as e:
            if k == 19 or "refused" not in str(e) and "10061" not in str(e):
                sys.exit(f"serveur injoignable sur {url} : {e}")
            time.sleep(1)
    if isinstance(out, dict) and out.get("ok") is False:
        sys.exit(f"refusé par le serveur : {out.get('error') or out}")
    return out


def stream(url: str, seconds: float, names=("step", "status", "sweep")):
    """Événements SSE (nom, données) pendant `seconds` secondes."""
    t_end = time.time() + seconds
    with urllib.request.urlopen(url + "/api/stream", timeout=max(10, seconds + 10)) as f:
        name = None
        for line in f:
            line = line.decode("utf-8").rstrip("\r\n")
            if line.startswith("event:"):
                name = line[6:].strip()
            elif line.startswith("data:") and name in names:
                yield name, json.loads(line[5:])
            if time.time() > t_end:
                return


def wait_status(url: str, words: tuple, seconds: float, old: str | None = None) -> str | None:
    for name, d in stream(url, seconds, ("status",)):
        msg = d.get("msg", "")
        if old is not None and msg == old:
            continue  # message rejoué à la connexion : c'est celui d'avant la commande
        if any(w in msg for w in words) and not msg.startswith("calibration auto :"):  # pas les messages de progression
            return msg
    return None


def etat(url: str) -> None:
    s = req(url, "/api/config")["settings"]
    print("  " + "  ".join(f"{k}={s.get(k)}" for k in KEYS))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["config", "mti", "fond", "autocal", "corr", "set", "repere", "voir", "etat"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--url", default=os.environ.get("RADAR", "http://169.254.15.234:8080"))
    a = ap.parse_args()
    u = a.url.rstrip("/")
    if a.cmd == "config":
        cfg = json.load(open(os.path.join(HERE, "configs.example.json"), encoding="utf-8"))["configs"][CONFIG]
        req(u, "/api/settings", {**cfg, "auto_gain": False})
        time.sleep(1.5)
        req(u, "/api/configs", {"action": "save", "name": CONFIG})
        print(f"« {CONFIG} » chargée et enregistrée sur le Pi, gain auto coupé")
        etat(u)
    elif a.cmd == "mti":
        on = (a.args or ["on"])[0].lower() in ("on", "1", "oui", "true")
        req(u, "/api/settings", {"mti": on})
        print("MTI " + ("coché" if on else "décoché"))
    elif a.cmd == "fond":
        mti = req(u, "/api/config")["settings"].get("mti")
        req(u, "/api/background", {"action": "record"})
        print(f"enregistrement du fond {'MTI ' if mti else ''}: champ vide, personne ne bouge...")
        for name, d in stream(u, 60, ("status",)):
            if d.get("background") and not d.get("recording_bg"):
                print("fond enregistré")
                break
        else:
            print("pas de confirmation en 60 s : regarder la page")
    elif a.cmd == "autocal":
        if a.args:  # points connus : distance angle [distance angle ...], ex. « autocal 10 0 »
            v = [float(x) for x in a.args]
            body = {"points": [{"r": v[k], "a": v[k + 1]} for k in range(0, len(v) - 1, 2)], "tol_r": 1.5, "tol_a": 10}
        else:
            body = {}
        old = next((d.get("msg") for _, d in stream(u, 3, ("status",))), None)
        req(u, "/api/autocal", body)
        print("calibration auto en cours (MTI : ~10 s ; sans MTI, gains compris : 1 à 2 min)...")
        msg = wait_status(u, ("calibration",), 180, old)
        print(msg or "pas de fin en 180 s : regarder la page")
        etat(u)
    elif a.cmd == "corr":
        req(u, "/api/settings", {"range_corr": float(a.args[0])})
        print(f"correction de distance {float(a.args[0]):g} m")
    elif a.cmd == "set":
        body = {}
        for kv in a.args:
            k, v = kv.split("=", 1)
            try:
                body[k] = json.loads(v)
            except json.JSONDecodeError:
                body[k] = v
        req(u, "/api/settings", body)
        etat(u)
    elif a.cmd == "repere":
        req(u, "/api/mark", {"text": " ".join(a.args)})
        print("repère : " + " ".join(a.args))
    elif a.cmd == "voir":
        sec = float(a.args[0]) if a.args else 20
        print(f"écoute {sec:g} s...")
        hits = defaultdict(lambda: {"n": 0, "db": -999.0, "a": defaultdict(int), "sw": set()})
        sweeps, qs = 0, []
        for name, d in stream(u, sec):
            if name == "sweep":
                sweeps += 1
            elif name == "step":
                if "mti_q" in d:
                    qs.append(d["mti_q"])
                for t in d.get("detections", []):
                    h = hits[round(t["r"])]
                    h["n"] += 1; h["db"] = max(h["db"], t["db"]); h["a"][d["angle"]] += 1; h["sw"].add(sweeps)
        print(f"{sweeps} balayage(s)" + (f", qualité synchro MTI moyenne {sum(qs) / len(qs):.2f} (bon > 0,5)" if qs else ""))
        if not hits:
            print("aucune détection")
        for r in sorted(hits):
            h = hits[r]
            a_best = max(h["a"], key=h["a"].get)
            print(f"  {r:5.0f} m  angle {a_best:+6.1f}°  niveau max {h['db']:6.1f} dB  "
                  f"vu sur {len(h['sw'])}/{max(sweeps, 1)} balayages")
    elif a.cmd == "etat":
        etat(u)


if __name__ == "__main__":
    main()
