
import json, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
JPEG = b"\xff\xd8" + b"\x00\x11" * 3000 + b"\xff\xd9"
state = {"conn": 0, "t0": time.time()}
lock = threading.Lock()
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        p = self.path.split("?")[0]
        if p == "/video/etat":
            n = int((time.time() - state["t0"]) * 10) + 1
            b = json.dumps({"images": n, "age_s": 0.05, "fenetre": False}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
        elif p == "/video.mjpg":
            with lock:
                state["conn"] += 1; k = state["conn"]
            print("conn", k, round(time.time() - state["t0"], 2), flush=True)
            self.send_response(200); self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame"); self.end_headers()
            try:
                i = 0
                while True:
                    if k == 1 and i >= 10:      # stalls with the socket open (frozen picture, no error)
                        time.sleep(60); return
                    if k == 2 and i >= 10:      # closes the stream
                        return
                    part = b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(JPEG)).encode() + b"\r\n\r\n" + JPEG + b"\r\n"
                    # split writes to exercise the parser across chunk boundaries
                    self.wfile.write(part[:37]); self.wfile.flush(); self.wfile.write(part[37:]); self.wfile.flush()
                    i += 1; time.sleep(0.1)
            except OSError:
                pass
        else:
            self.send_response(404); self.end_headers()
ThreadingHTTPServer.daemon_threads = True
srv = ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H)
srv.serve_forever()
