"""Diagnostics of the web radar (standard library only, python 3.9).

- tee_logs(): everything printed (and the tracebacks) also goes to a timestamped log file,
  ~/aeris_scan/logs/server-<date>.log on the Pi (kept by deploy.sh, outside web_scan/).
- log(tag, msg): one diagnostic line, e.g. "[PLUTO] injoignable ...".
- Watchdog: a thread that checks every second what can break and says it in plain words, once
  when it breaks and once when it comes back (with the duration):
    MATERIEL  hardware thread stuck in a call (Pluto rx, beam pointing...) or dead
    TRAITEMENT processing thread stuck or dead
    PLUTO     iiod of the Pluto not answering (TCP), its USB network interface gone
    USB       Analog Devices USB devices appearing / disappearing
    ALIM      Pi under-voltage / throttling (vcgencmd get_throttled), temperature
    WIFI      wlan0 down, weak signal, change of access point (roaming)
    NOYAU     new kernel messages about usb / network / voltage (if dmesg is readable)
    CLIENT    browsers connecting / leaving, slow ones losing events, writes blocked (network)
    PAGE      what the browser itself reports (POST /api/clientlog)
    ETAT      a summary line every 30 s
"""
from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

_lock = threading.Lock()
LOG_FILE: Path | None = None


class _Tee:
    """sys.stdout / sys.stderr replacement: the console as before, plus the log file with the
    date and time at the start of every line."""

    def __init__(self, orig: Any, fh: Any) -> None:
        self.orig, self.fh, self.buf = orig, fh, ""

    def write(self, s: str) -> int:
        try:
            self.orig.write(s)
        except Exception:  # noqa: BLE001  ssh gone (SIGHUP): keep logging to the file
            pass
        with _lock:
            self.buf += s
            while "\n" in self.buf:
                line, self.buf = self.buf.split("\n", 1)
                t = time.time()
                stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)) + f".{int(t * 1000) % 1000:03d}"
                self.fh.write(f"{stamp} {line}\n")
            self.fh.flush()
        return len(s)

    def flush(self) -> None:
        try:
            self.orig.flush()
        except Exception:  # noqa: BLE001
            pass

    def isatty(self) -> bool:
        return False


def tee_logs(log_dir: Path, keep: int = 30) -> Path:
    """Start copying stdout and stderr to log_dir/server-<date>.log; keep the last 'keep' files."""
    global LOG_FILE
    log_dir.mkdir(parents=True, exist_ok=True)
    old = sorted(log_dir.glob("server-*.log"))
    for f in old[: max(0, len(old) - keep + 1)]:
        try:
            f.unlink()
        except OSError:
            pass
    LOG_FILE = log_dir / time.strftime("server-%Y%m%d-%H%M%S.log")
    fh = open(LOG_FILE, "a", encoding="utf-8", buffering=1)  # noqa: SIM115  lives as long as the process
    sys.stdout = _Tee(sys.stdout, fh)  # type: ignore[assignment]
    sys.stderr = _Tee(sys.stderr, fh)  # type: ignore[assignment]
    return LOG_FILE


def log(tag: str, msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} [{tag}] {msg}", flush=True)


def tail(n: int = 400) -> str:
    if LOG_FILE is None:
        return "pas de fichier de log (serveur lancé sans tee_logs)\n"
    try:
        with open(LOG_FILE, encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[-n:])
    except OSError as e:
        return f"log illisible : {e}\n"


# ------------------------------------------------------------------ system probes (Pi side)
def _read(path: str) -> str | None:
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def _run(cmd: list[str], timeout: float = 2.0) -> str | None:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def net_ifaces() -> dict[str, str]:
    """Network interfaces and their state (up / down / ...), loopback left out."""
    out = {}
    for d in Path("/sys/class/net").glob("*"):
        if d.name != "lo":
            out[d.name] = _read(str(d / "operstate")) or "?"
    return out


def adi_usb() -> set[str]:
    """Analog Devices USB devices (vendor 0456: the Pluto) currently enumerated."""
    out = set()
    for d in Path("/sys/bus/usb/devices").glob("*"):
        if _read(str(d / "idVendor")) == "0456":
            out.add(f"{d.name} {_read(str(d / 'product')) or '?'}")
    return out


THROTTLE_BITS = {0: "sous-tension MAINTENANT", 1: "fréquence CPU bridée maintenant", 2: "ralenti maintenant",
                 3: "limite de température maintenant", 16: "sous-tension depuis le démarrage",
                 17: "bridage depuis le démarrage", 18: "ralentissement depuis le démarrage",
                 19: "limite de température depuis le démarrage"}


def throttled() -> int | None:
    out = _run(["vcgencmd", "get_throttled"])
    m = re.search(r"0x([0-9a-fA-F]+)", out or "")
    return int(m.group(1), 16) if m else None


def throttle_text(v: int) -> str:
    bits = [t for b, t in THROTTLE_BITS.items() if v & (1 << b)]
    return f"0x{v:x} " + (", ".join(bits) if bits else "rien")


def temp_c() -> float | None:
    v = _read("/sys/class/thermal/thermal_zone0/temp")
    return int(v) / 1000 if v and v.isdigit() else None


def wifi() -> dict[str, Any]:
    """wlan0: state, signal (dBm), SSID, access point (iw dev wlan0 link, no root needed)."""
    w: dict[str, Any] = {"state": _read("/sys/class/net/wlan0/operstate")}
    txt = _read("/proc/net/wireless") or ""
    for line in txt.splitlines():
        if line.strip().startswith("wlan0:"):
            f = line.split()
            try:
                w["dbm"] = float(f[3].rstrip("."))
            except (IndexError, ValueError):
                pass
    link = _run(["iw", "dev", "wlan0", "link"]) or _run(["/sbin/iw", "dev", "wlan0", "link"]) or ""
    m = re.search(r"Connected to ([0-9a-f:]{17})", link)
    w["ap"] = m.group(1) if m else None
    m = re.search(r"SSID: (.*)", link)
    w["ssid"] = m.group(1).strip() if m else None
    m = re.search(r"tx bitrate: ([\d.]+ \S+)", link)
    w["rate"] = m.group(1) if m else None
    return w


def tcp_ok(host: str, port: int, timeout: float = 1.0) -> str | None:
    """None if a TCP connection opens, else the error."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return None
    except OSError as e:
        return str(e) or type(e).__name__


def meminfo_mb() -> float | None:
    for line in (_read("/proc/meminfo") or "").splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) / 1024
    return None


# ------------------------------------------------------------------ watchdog
class Problem:
    """A condition that is logged once when it starts and once when it ends."""

    def __init__(self, tag: str) -> None:
        self.tag, self.t0, self.msg = tag, None, ""

    def set(self, bad: bool, msg: str = "", ok_msg: str = "rétabli") -> None:
        now = time.monotonic()
        if bad and self.t0 is None:
            self.t0, self.msg = now, msg
            log(self.tag, msg)
        elif not bad and self.t0 is not None:
            log(self.tag, f"{ok_msg} après {now - self.t0:.1f} s ({self.msg})")
            self.t0 = None


class Watchdog(threading.Thread):
    STUCK_S = 4.0          # hardware thread in the same call for this long: stuck
    STUCK_SLOW_S = 120.0   # same, in a call that is long by nature (autocal, settle test)
    SUMMARY_S = 30.0

    def __init__(self, scanner: Any, hub: Any, sdr_uri: str, real_hw: bool) -> None:
        super().__init__(daemon=True, name="watchdog")
        self.sc, self.hub, self.real_hw = scanner, hub, real_hw
        m = re.match(r"ip:([^:]+)", sdr_uri or "")
        self.pluto_host = m.group(1) if m else None
        self.p_hw = Problem("MATERIEL")
        self.p_hw_dead = Problem("MATERIEL")
        self.p_proc = Problem("TRAITEMENT")
        self.p_pluto = Problem("PLUTO")
        self.p_wifi_down = Problem("WIFI")
        self.p_wifi_weak = Problem("WIFI")
        self.p_temp = Problem("ALIM")
        self.p_sweep = Problem("MATERIEL")
        self.ifaces: dict[str, str] = {}
        self.usb: set[str] = set()
        self.thr: int | None = None
        self.ap: str | None = None
        self.dmesg_last: str | None = None
        self.dmesg_ok = True

    def run(self) -> None:
        self._startup()
        k = 0
        t_sum = time.monotonic()
        while True:
            time.sleep(1.0)
            k += 1
            try:
                self.hub.publish("ping", {"t": round(time.time(), 1)})  # heartbeat: the page sees a stalled link even when paused
                self._threads()
                if self.real_hw:
                    self._hardware(k)
                if time.monotonic() - t_sum >= self.SUMMARY_S:
                    t_sum = time.monotonic()
                    self._summary()
            except Exception as e:  # noqa: BLE001  the watchdog must never kill anything
                log("DIAG", f"erreur du chien de garde : {e!r}")

    def _startup(self) -> None:
        log("DIAG", f"journal : {LOG_FILE}")
        if not self.real_hw:
            return
        self.ifaces, self.usb = net_ifaces(), adi_usb()
        log("DIAG", "interfaces : " + ", ".join(f"{k}={v}" for k, v in sorted(self.ifaces.items())))
        log("USB", "Analog Devices : " + (", ".join(sorted(self.usb)) or "AUCUN (Pluto pas sur l'USB du Pi ?)"))
        self.thr = throttled()
        log("ALIM", "vcgencmd absent : pas de surveillance de la tension" if self.thr is None
            else f"état : {throttle_text(self.thr)}")
        w = wifi()
        self.ap = w.get("ap")
        log("WIFI", f"wlan0 {w.get('state')}, SSID {w.get('ssid')}, AP {w.get('ap')}, {w.get('dbm')} dBm, {w.get('rate')}")
        ps = _run(["iw", "dev", "wlan0", "get", "power_save"]) or _run(["/sbin/iw", "dev", "wlan0", "get", "power_save"])
        if ps and w.get("state") == "up":  # power saving only matters if the Wi-Fi carries the link
            on = "on" in ps.lower()
            log("WIFI", "économie d'énergie Wi-Fi ACTIVÉE : latence en dents de scie possible" if on
                else "économie d'énergie Wi-Fi désactivée")
        d = _run(["dmesg"])
        if d is None:
            self.dmesg_ok = False
            log("NOYAU", "dmesg illisible sans sudo : les resets USB du noyau ne seront pas journalisés")
        else:
            lines = d.strip().splitlines()
            self.dmesg_last = lines[-1] if lines else None

    def _threads(self) -> None:
        sc, now = self.sc, time.monotonic()
        alive = sc.is_alive()
        self.p_hw_dead.set(not alive and not sc.stop_flag.is_set(),
                           "FIL MATÉRIEL MORT : le radar ne capture plus rien (voir l'ERREUR juste avant). "
                           "La page reste ouverte mais figée : relancer deploy.sh")
        where, since = sc.hw_where
        limit = self.STUCK_SLOW_S if where.startswith(("autocal", "test")) else self.STUCK_S
        stuck = alive and where != "pause" and now - since > limit
        self.p_hw.set(stuck, f"BLOQUÉ depuis {now - since:.1f} s dans « {where} »"
                      + (" : la Pluto ne rend plus de données (USB / iiod / TDD ?)" if "rx" in where else
                         " : le Phaser (Pi, SPI) ne répond plus ?" if "point" in where else
                         " : le traitement ne suit plus" if "file" in where else ""), "débloqué")
        p_alive = sc.proc.is_alive()
        busy = sc.q.unfinished_tasks > 0 and now - sc.proc_t > self.STUCK_S
        self.p_proc.set((not p_alive and not sc.stop_flag.is_set()) or busy,
                        "FIL DE TRAITEMENT MORT" if not p_alive else
                        f"traitement bloqué : rien de traité depuis {now - sc.proc_t:.1f} s, {sc.q.unfinished_tasks} captures en attente")
        # a sweep should end every few seconds while scanning
        scanning = alive and not sc.settings["paused"] and not sc.settings["stare"] and where != "pause"
        idle = now - sc.sweep_end_t
        self.p_sweep.set(scanning and idle > 20 and not where.startswith(("autocal", "test")),
                         f"aucun balayage terminé depuis {idle:.0f} s", "balayages repris")

    def _hardware(self, k: int) -> None:
        ifs = net_ifaces()
        if ifs != self.ifaces:
            for name in sorted(set(ifs) | set(self.ifaces)):
                a, b = self.ifaces.get(name, "absente"), ifs.get(name, "absente")
                if a != b:
                    hint = ""
                    if name.startswith(("eth1", "usb")):
                        hint = " (lien USB de la Pluto : débranchée, reset USB ou alimentation ?)"
                    elif name == "wlan0":
                        hint = " (Wi-Fi du Pi)"
                    log("RESEAU", f"interface {name} : {a} -> {b}{hint}")
            self.ifaces = ifs
        # wlan0 down is only an alarm when no Ethernet cable reaches the Pi (eth0 = cable to the PC)
        w_state = ifs.get("wlan0")
        cable = ifs.get("eth0") == "up"
        self.p_wifi_down.set(w_state is not None and w_state != "up" and not cable,
                             f"wlan0 {w_state} et pas de câble sur eth0 : plus aucun PC ne peut joindre le Pi "
                             "(page figée, ssh coupé)", "Pi de nouveau joignable (wlan0 ou eth0 up)")
        if k % 2 == 0:
            usb = adi_usb()
            if usb != self.usb:
                for u in sorted(self.usb - usb):
                    log("USB", f"DISPARU : {u}  -> Pluto débranchée ou reset (câble, alimentation ?)")
                for u in sorted(usb - self.usb):
                    log("USB", f"apparu : {u}")
                self.usb = usb
            if self.pluto_host:
                err = tcp_ok(self.pluto_host, 30431)
                self.p_pluto.set(err is not None, f"Pluto injoignable sur {self.pluto_host}:30431 ({err})", "Pluto de nouveau joignable")
        if k % 5 == 0:
            w = wifi()
            dbm = w.get("dbm")
            self.p_wifi_weak.set(dbm is not None and dbm < -75, f"signal Wi-Fi faible : {dbm} dBm (SSID {w.get('ssid')})",
                                 "signal Wi-Fi correct")
            if w.get("ap") != self.ap:
                log("WIFI", f"point d'accès changé : {self.ap} -> {w.get('ap')} (SSID {w.get('ssid')}, {dbm} dBm) : "
                    "itinérance, quelques secondes de coupure possibles")
                self.ap = w.get("ap")
            v = throttled()
            if v is not None and v != self.thr:
                log("ALIM", f"changement : {throttle_text(v)}"
                    + ("  -> ALIMENTATION DU PI INSUFFISANTE (la Pluto sur l'USB peut décrocher)" if v & 1 else ""))
                self.thr = v
            t = temp_c()
            self.p_temp.set(t is not None and t > 80, f"Pi chaud : {t:.0f} °C (ralentissement)", "température redescendue")
            if self.dmesg_ok:
                self._dmesg()

    def _dmesg(self) -> None:
        d = _run(["dmesg"])
        if d is None:
            return
        lines = d.strip().splitlines()
        new = lines
        if self.dmesg_last in lines:
            new = lines[len(lines) - lines[::-1].index(self.dmesg_last):]
        self.dmesg_last = lines[-1] if lines else None
        pat = re.compile(r"usb|eth|rndis|cdc|brcm|wlan|volt|throttl|reset|disconnect|error|fail|iio|spi", re.I)
        for line in new:
            if pat.search(line):
                log("NOYAU", line.strip())

    def _summary(self) -> None:
        sc = self.sc
        st = sc.diag_stats
        sc.diag_stats = {"n": 0, "rx_sum": 0.0, "rx_max": 0.0, "sweeps": 0, "sweep_s": None}
        n = st["n"]
        parts = [f"captures {n}/30s", f"rx moy {st['rx_sum'] / n:.0f} ms max {st['rx_max']:.0f} ms" if n else "rx --",
                 f"balayages {st['sweeps']} (dernier {st['sweep_s']} s)", f"file {sc.q.qsize()}",
                 f"fil matériel {'vivant' if sc.is_alive() else 'MORT'} ({sc.hw_where[0]})",
                 f"traitement {'vivant' if sc.proc.is_alive() else 'MORT'}"]
        with self.hub.lock:
            cl = [f"{c['ip']} perdus {c['dropped']}" for c in self.hub.info.values()]
        parts.append(f"pages {len(cl)}" + (f" [{'; '.join(cl)}]" if cl else ""))
        if self.real_hw:
            w = wifi()
            parts.append(f"wifi {w.get('dbm')} dBm {w.get('ssid')}")
            t = temp_c()
            parts.append(f"{t:.0f} °C" if t is not None else "temp ?")
            if self.thr is not None:
                parts.append(f"alim 0x{self.thr:x}")
            try:
                parts.append(f"charge {os.getloadavg()[0]:.1f}")
            except OSError:
                pass
            m = meminfo_mb()
            if m is not None:
                parts.append(f"RAM libre {m:.0f} Mo")
        log("ETAT", ", ".join(parts))
