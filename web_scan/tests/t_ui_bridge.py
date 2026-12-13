import os
import sys, json, argparse, io, contextlib
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import zr30_bridge as zb

NOK = 0
def check(c, msg):
    global NOK
    if not c:
        print("ECHEC:", msg); NOK += 1
    else:
        print("ok:", msg)

class FakeSock:
    def __init__(self): self.sent = []
    def sendto(self, b, dest): self.sent.append((json.loads(b.decode()), dest))

def args(**kw):
    ns = argparse.Namespace(pc="x", port=5005, axis="azimuth", sign=1.0, offset=0.0, elevation=0.0, taille=None, rate=5.0,
                            gate_m=1.0, gate_deg=10.0, keep_db=6.0, cibles_age=3.0, cibles_miss=2, dry_run=False)
    for k, v in kw.items(): setattr(ns, k, v)
    return ns

def mk(**kw):
    a = args(**kw); sock = FakeSock(); logs = []
    s = zb.Sender(a, sock, ("1.2.3.4", 5005), log=logs.append)
    r = zb.Router(a, s, log=logs.append)
    return r, sock, logs

def cfg(fin): return {"settings": {"fin_balayage": fin}}
def step(i, ang, dets, stare=False): return {"i": i, "angle": ang, "detections": [{"r": r, "db": d} for r, d in dets], "stare": stare}
def cibles(srcs, choix, avert=None): return {"sources": srcs, "fantomes": [], "choix": choix, "piste": False, "avert": avert}
SRC = {"r": 8.0, "a_fin": 21.37, "snr": 25.0, "fiable": True}

# 1) old behaviour: fin_balayage false -> Tracker; cibles ignored
r, sock, logs = mk()
r.handle("config", cfg(False), 0.0)
check(r.fin is False and any("Tracker" in l for l in logs), "config false -> voie Tracker, une ligne de journal")
r.handle("cibles", cibles([SRC], 0), 0.1)
check(not sock.sent, "cibles ignore en voie Tracker")
t = 1.0
for i, (ang, db) in enumerate([(10, -50), (12, -40), (14, -52)]):
    r.handle("step", step(i, ang, [(5.0, db)]), t); t += 0.05
check(len(sock.sent) == 1, "Tracker : 1 message (debit limite a 5 Hz)")
m = sock.sent[0][0]
check(m["r"] == 5.0 and m["theta"] == 90.0 and "phi" in m and sock.sent[0][1] == ("1.2.3.4", 5005), "Tracker : r, theta=90, phi present, destination")
# reference: identical Tracker result computed by the original class
tr = zb.Tracker(1.0, 10.0, 6.0, 30.0)
tr.add(0, step(0, 10, [(5.0, -50)]), 61)  # only the first step was seen when the message left
best = tr.best(); ref = zb.to_message(best[0], best[1], args())
check(abs(ref["phi"] - m["phi"]) < 1e-9 and ref["r"] == m["r"], "Tracker : message = ancien chemin (best + to_message)")

# 2) fin_balayage true, with choix
r, sock, logs = mk(sign=-1.0, offset=3.0, elevation=10.0, taille=0.4)
r.handle("config", cfg(True), 0.0)
check(r.fin is True and any("cibles" in l for l in logs), "config true -> voie cibles, journal")
r.handle("step", step(0, 10, [(5.0, -30)]), 0.05)
check(not sock.sent, "voie cibles : un pas ne declenche rien")
r.handle("cibles", cibles([{"r": 3.0, "a_fin": -40.0, "snr": 5, "fiable": False}, SRC], 1), 1.0)
check(len(sock.sent) == 1, "cibles avec choix -> 1 message immediat")
m = sock.sent[0][0]
ref = zb.to_message(8.0, 21.37, args(sign=-1.0, offset=3.0, elevation=10.0, taille=0.4))
check(m["r"] == 8.0 and m["phi"] == ref["phi"] == round(3.0 - 21.37, 2) and m["theta"] == ref["theta"] == 80.0 and m["taille"] == 0.4,
      "conversion identique (sign -1, offset 3, elevation 10, taille) : %s" % m)
# 3) resend between sweeps at 5 Hz, any event ticks
n0 = len(sock.sent)
for k in range(1, 41):  # 2 s of steps every 0.05 s
    r.handle("step", step(k, 0, []), 1.0 + 0.05 * k)
n = len(sock.sent) - n0
check(7 <= n <= 10, "renvoi a 5 Hz entre deux balayages : %d messages en 2 s" % n)
check(all(abs(x[0]["phi"] - m["phi"]) < 1e-9 for x in sock.sent), "renvoi = meme cible")
# 4) older than 3 s -> stop
n1 = len(sock.sent)
r.handle("ping", {}, 1.0 + 3.2); r.handle("step", step(1, 0, []), 1.0 + 3.5)
check(len(sock.sent) == n1 + 0 or len(sock.sent) == n1 + 0, "cible > 3 s : plus de renvoi")
check(r.last_cible is None and any("vieille" in l for l in logs), "cible > 3 s : oubliee + journal")

# 5) choix null: nothing sent, no Tracker fallback; after 2 sweeps without choix -> stop
r, sock, logs = mk()
r.handle("config", cfg(True), 0.0)
r.handle("cibles", cibles([], None), 0.5)
r.handle("step", step(0, 5, [(4.0, -20)]), 0.6); r.handle("step", step(1, 7, [(4.0, -10)]), 1.0)
check(not sock.sent, "choix null : rien envoye, pas de repli Tracker")
r.handle("cibles", cibles([SRC], 0), 2.0); n = len(sock.sent)
check(n == 1, "choix puis envoi")
r.handle("cibles", cibles([SRC], None), 2.5)   # first sweep without choix: still re-sent
r.handle("step", step(2, 0, []), 2.8)
check(len(sock.sent) >= n + 1 and r.last_cible is not None, "1 balayage sans choix : renvoi continue (age < 3 s)")
n = len(sock.sent)
r.handle("cibles", cibles([SRC], None), 2.9)   # second sweep without choix -> stop
r.handle("step", step(3, 0, []), 3.2)
check(len(sock.sent) == n and r.last_cible is None and any("aucune cible" in l for l in logs), "2 balayages sans choix : envoi arrete + journal")
# choix as index of a source with a_fin; bool/out of range rejected
r.handle("cibles", cibles([SRC], 5), 4.0); check(len(sock.sent) == n, "choix hors liste : rien")
r.handle("cibles", cibles([SRC], True), 4.5); check(len(sock.sent) == n, "choix booleen : rien")

# 6) out of camera range: nothing sent (same as the old path)
r, sock, logs = mk(axis="elevation")
r.handle("config", cfg(True), 0.0)
r.handle("cibles", cibles([{"r": 5.0, "a_fin": -40.0, "snr": 5}], 0), 1.0)   # theta = 130 > 115
check(not sock.sent and any("hors du champ" in l for l in logs), "axe elevation, hors plage theta : non envoye")
r.handle("cibles", cibles([{"r": 5.0, "a_fin": 20.0, "snr": 5}], 0), 2.0)
check(len(sock.sent) == 1 and sock.sent[0][0]["theta"] == 70.0 and "phi" not in sock.sent[0][0], "axe elevation : theta=70, pas de phi")

# 7) route changes: log one line per change; config true -> false -> Tracker again
r, sock, logs = mk()
r.handle("config", cfg(True), 0.0); r.handle("config", cfg(True), 0.1); r.handle("config", cfg(False), 0.2)
check(len([l for l in logs if l.startswith("voie")]) == 2, "journal : une ligne par changement de voie (%s)" % [l[:12] for l in logs])
# pending_fin from the polling thread
r.pending_fin = True; r.handle("ping", {}, 1.0)
check(r.fin is True and len([l for l in logs if l.startswith("voie")]) == 3, "pending_fin (scrutation /api/config) change la voie")
# old server without key -> Tracker
r, sock, logs = mk(); r.handle("config", {"settings": {}}, 0.0); check(r.fin is False, "config sans fin_balayage -> Tracker")
r, sock, logs = mk(); r.handle("config", {}, 0.0); check(r.fin is False, "config sans settings -> Tracker")

# 8) a switch to Tracker clears the last target; Tracker needs fresh steps
r, sock, logs = mk()
r.handle("config", cfg(True), 0.0); r.handle("cibles", cibles([SRC], 0), 1.0); n = len(sock.sent)
r.handle("config", cfg(False), 1.1); r.handle("step", step(0, 0, []), 1.5)
check(len(sock.sent) == n, "retour Tracker : plus de renvoi de la cible cibles")

# 9) avert logged
r, sock, logs = mk(); r.handle("config", cfg(True), 0.0)
r.handle("cibles", cibles([], None, "pondération Blackman"), 0.5)
check(any("Blackman" in l for l in logs), "avert journalise")

# 10) UDP real send to a local socket + dry-run
import socket
srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); srv.bind(("127.0.0.1", 0)); srv.settimeout(1)
a = args(); s = zb.Sender(a, socket.socket(socket.AF_INET, socket.SOCK_DGRAM), srv.getsockname(), log=lambda x: None)
rt = zb.Router(a, s, log=lambda x: None); rt.handle("config", cfg(True), 0.0); rt.handle("cibles", cibles([SRC], 0), 1.0)
d = json.loads(srv.recv(2000)); check(d["r"] == 8.0 and d["unite"] == "deg", "datagramme UDP reel recu : %s" % d)
a = args(dry_run=True); sock = FakeSock(); s = zb.Sender(a, sock, ("", 5005), log=lambda x: None)
rt = zb.Router(a, s, log=lambda x: None); rt.handle("config", cfg(True), 0.0); rt.handle("cibles", cibles([SRC], 0), 1.0)
check(not sock.sent and s.n_sent == 1, "dry-run : rien envoye")

print("TOTAL echecs:", NOK); sys.exit(1 if NOK else 0)
