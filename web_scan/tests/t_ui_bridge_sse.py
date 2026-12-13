import os
import sys, json, threading, time, http.server, argparse
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import zr30_bridge as zb
exec(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "t_ui_bridge.py")).read().split("# 1) old behaviour")[0].replace("import zr30_bridge as zb",""))  # helpers (FakeSock, args, mk...)

def ev(name, d): return f"event: {name}\ndata: {json.dumps(d)}\n\n"
FIN = {"v": True}
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        if self.path == "/api/config":
            b = json.dumps({"settings": {"fin_balayage": FIN["v"]}}).encode()
            self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
        self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
        w = self.wfile.write
        w(ev("config", {"settings": {"fin_balayage": True}}).encode())
        w(ev("step", step(0, 10, [(5.0, -30)])).encode())
        w(ev("sweep", {"n_angles": 61}).encode())
        w(ev("cibles", cibles([SRC], 0)).encode())
        w(b": keepalive comment\n\n")
        w(b"event: cibles\ndata: {pas du json\n\n")   # malformed: skipped
        w(ev("cibles", cibles([], None)).encode())
        w(ev("config", {"settings": {"fin_balayage": False}}).encode())
        w(ev("step", step(1, 12, [(6.0, -20)])).encode())
        time.sleep(0.5)
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
base = "http://127.0.0.1:%d" % srv.server_port
r, sock, logs = mk(rate=1e9)
for e, d in zb.sse_events(base + "/api/stream", time.monotonic() + 1.2):
    r.handle(e, d, time.monotonic())
    if r.fin is False and e == "step": break
rs = [(m["r"], m["phi"]) for m, _ in sock.sent]
check(rs[0] == (8.0, 21.37), "SSE : cibles -> (8.0, 21.37) : %s" % rs)
check(rs[-1] == (6.0, 12.0), "SSE : apres config false, Tracker : %s" % rs)
check(sum(1 for l in logs if l.startswith("voie")) == 2, "SSE : 2 changements de voie journalises")
# polling thread
r2, _, logs2 = mk(); stop = threading.Event()
th = threading.Thread(target=zb.poll_fin, args=(base, r2, 0.1, stop), daemon=True); th.start()
time.sleep(0.4); r2.handle("ping", {}, 1.0); check(r2.fin is True, "poll_fin : /api/config fin_balayage true -> voie cibles")
FIN["v"] = False; time.sleep(0.4); r2.handle("ping", {}, 2.0); check(r2.fin is False, "poll_fin : fin_balayage false -> Tracker")
stop.set()
print("TOTAL echecs:", NOK); sys.exit(1 if NOK else 0)
