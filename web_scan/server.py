#!/usr/bin/env python3
"""Web "radar lidar": beam-scanning FMCW radar served to a browser.

Same radar and processing as FMCW_Radar_Scan.py (non-sync triangular FMCW, CFAR
along range, closest point per angle), without Qt. This script owns the
hardware, runs the scan in a thread and streams every angle to the browser with
Server-Sent Events; the page (static/) draws the top view and the B-scan.

Where to run it:
  - on the Phaser's Raspberry Pi (normal use, see deploy.sh): the ADAR1000 writes
    are local (no Wi-Fi in the control loop). The Pluto must be plugged into the
    Pi's USB, then open http://phaser.local:8080 on the Mac;
  - on the Mac (Pluto on the Mac's USB): same page on http://localhost:8080, the
    Phaser is driven over the network, slower;
  - anywhere with --sim (no hardware).

Beam steering modes (--steer):
  ram-seq     the beam states are written once into the ADAR1000 beam RAM; each
              angle is then one rising edge on the RX_LOAD GPIO (the ADAR1000
              sequencer moves to the next state) plus 8 SPI clocks (gen_clk_cycles)
              that make the chip fetch the state. Measured on our board: after
              arming, the first pulse loads "start", each pulse +1, wraps end ->
              start, rising edge only, one gen_clk for both chips;
  ram-static  same RAM table, but the state index is written (static_rx_beam_pos_load)
              and latched (rx_load_spi) on each chip: no index to keep in sync;
  spi         pyadi-iio set_beam_phase_diff: 8 phase writes + 2 latches per angle.
The RAM must be rewritten when the grid, the taper or the chirp bandwidth changes
(phase_diff depends on the bandwidth). On exit the RAM mode is switched off,
otherwise the other labs (which steer by SPI) would silently keep the RAM beam.

Run from anywhere: the script moves to the folder with fmcw_core.py and the
calibration .pkl files.
    python3 web_scan/server.py [--sim] [--steer ram-seq|ram-static|spi] [--port 8080]
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import shutil
import signal
import socket
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent  # fmcw_core.py, tdd_reset.py, utils.py and the calibration .pkl files
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

import fmcw_core as core  # noqa: E402

# ============================================================================ settings
TAPERS = {
    "Blackman": list(core.BLACKMAN_TAPER),
    "Hamming": [10, 32, 82, 121, 121, 82, 32, 10],
    "Uniforme": [127] * 8,
}
DEFAULTS: dict[str, Any] = {
    "scan_start": -60.0, "scan_stop": 60.0, "scan_step": 2.0,
    "max_range": 6.0, "min_range": 0.8,   # below ~0.9 m: near field and TX -> RX leakage (0.55-0.7 m)
    "settle_reads": 1, "taper": "Blackman", "bw_mhz": 500.0,
    "cfar_bias": 12.0, "cfar_guard": 26, "cfar_ref": 33, "cfar_smallest": False,  # outdoor trial 2026-12-12
    "paused": False, "show_all": False,
    "rx_gain": 41, "tx_gain": int(core.tx_gain_db), "elem_gain": 127,
    "stare": False, "stare_angle": 0.0,
    "auto_gain": True,   # RX gain follows the ADC peak (target AUTO_TARGET_DBFS)
    "avg_reads": 1,      # buffers averaged (power) per angle: less noise variance, 6.8 ms each
    "cfar_smooth": 5,    # boxcar over this many bins before the CFAR (0/1 = off); ~7 = one comb spacing
}
GAIN_LIMITS = {"rx_gain": (-3, 70), "tx_gain": (-88, 0), "elem_gain": (0, 127),
               "avg_reads": (1, 8), "cfar_smooth": (0, 31)}
AUTO_TARGET_DBFS = -9.0      # auto gain aims the sweep's ADC peak here
AUTO_WINDOW_DBFS = (-3.0, -18.0)  # and only acts outside this window (hysteresis)
AUTO_STARE_STEPS = 20        # in stare mode, decide every this many captures
CONFIG_FILE = HERE.parent / "configs.json"  # on the Pi: ~/aeris_scan/configs.json, outside the rsync'd web_scan/
CONFIG_SKIP = {"paused", "show_all"}         # not saved in named configurations
CONFIG_EXAMPLE = HERE / "configs.example.json"  # copied to the configs file on first run ("drone" = default)
GRID_KEYS = {"scan_start", "scan_stop", "scan_step", "max_range", "taper", "bw_mhz", "elem_gain"}
BG_READS = 4           # captures averaged per angle for the background sweep
EDGE_MARGIN_M = 1.0    # targets searched up to max range + this, then cut (no false edge targets)
RAM_SLOTS = 121        # ADAR1000 beam positions 0..120
PHASE_STEP = 2.8125    # ADAR1000 phase LSB (deg), same rounding as pyadi-iio


# ============================================================================ steering
def element_phases(phaser: Any, phase_diff: float) -> list[float]:
    """Same values CN0566.set_beam_phase_diff writes (rounded to the LSB, plus calibration)."""
    return [float((np.rint(phase_diff * ch / PHASE_STEP) * PHASE_STEP + phaser.pcal[ch]) % 360) for ch in range(8)]


def element_gains(phaser: Any, taper: list[int]) -> list[int]:
    """Same codes CN0566.set_chan_gain(apply_cal=True) writes."""
    return [int(taper[ch] * phaser.gcal[ch]) for ch in range(8)]


class SpiSteer:
    """pyadi-iio: 10 attribute writes per angle (also used by --sim)."""

    name = "spi"

    def __init__(self, phaser: Any):
        self.phaser = phaser
        self.diffs: list[float] = []

    def load_table(self, diffs: list[float], taper: list[int]) -> None:
        self.diffs = diffs
        for ch, g in enumerate(taper):
            self.phaser.set_chan_gain(ch, g, apply_cal=True)

    def start_sweep(self) -> None:
        pass

    def goto(self, i: int) -> None:
        self.phaser.set_beam_phase_diff(self.diffs[i])

    def close(self) -> None:
        pass


class RamSteer:
    """Beam states in the ADAR1000 RAM, selected by the sequencer (GPIO) or by index."""

    def __init__(self, phaser: Any, uri: str, sequencer: bool):
        import iio  # pylibiio, already a pyadi-iio dependency

        self.phaser = phaser
        self.sequencer = sequencer
        self.name = "ram-seq" if sequencer else "ram-static"
        self.ctx = iio.Context(uri)
        self.devs: dict[str, Any] = {n: self.ctx.find_device(n) for n in ("adar1000_0", "adar1000_1")}
        if None in self.devs.values():
            raise RuntimeError("ADAR1000 devices not found")
        gp: Any = self.ctx.find_device("one-bit-adc-dac")
        self.rx_load = gp.find_channel("voltage1", True).attrs["raw"]  # label RX_LOAD
        # element ch -> (device name, ADAR1000 channel), as pyadi maps them
        self.map = []
        for ch in range(8):
            el = phaser.elements.get(ch + 1)
            self.map.append((el.adar1000_parent._ctrl.name, el.adar1000_channel))
        # one context per element so the table is written in parallel (matters over the network)
        self.el_ctx = [iio.Context(uri) for _ in range(8)]
        self.pool = ThreadPoolExecutor(max_workers=8)
        self.n = 0
        self.expected = 0

    def _dev_attr(self, name: str, value: Any) -> None:
        for d in self.devs.values():
            d.attrs[name].value = str(value)

    def load_table(self, diffs: list[float], taper: list[int]) -> None:
        if len(diffs) > RAM_SLOTS:
            raise ValueError(f"{len(diffs)} angles > {RAM_SLOTS} RAM positions")
        gains = element_gains(self.phaser, taper)
        phases = [element_phases(self.phaser, d) for d in diffs]

        def write_element(ch: int) -> None:
            dev_name, chan = self.map[ch]
            dev: Any = self.el_ctx[ch].find_device(dev_name)
            attr = dev.find_channel(f"voltage{chan}", False).attrs["beam_pos_save"]
            g = gains[ch]
            atten = 1 if g > 0 else 0  # 1 = attenuator bypassed, like set_chan_gain does
            for k in range(len(diffs)):
                # the driver parses the phase as "%d.%d" (micro-degrees): always 6 decimals
                attr.value = f"{k}, {atten}, {g}, {phases[k][ch]:.6f}"

        list(self.pool.map(write_element, range(8)))
        self.n = len(diffs)
        self._dev_attr("beam_mem_enable", 1)
        if self.sequencer:
            self._dev_attr("sequencer_enable", 0)
            for d in self.devs.values():
                ch: Any = d.find_channel("voltage0", False)
                ch.attrs["sequence_start"].value = "0"
                ch.attrs["sequence_end"].value = str(self.n - 1)

    def start_sweep(self) -> None:
        """Re-arm the sequencer: the next pulse loads state 0. Done every sweep, so a lost
        or doubled pulse can only shift one sweep."""
        if self.sequencer:
            self._dev_attr("sequencer_enable", 0)
            self._dev_attr("sequencer_enable", 1)
            self.expected = 0

    def goto(self, i: int) -> None:
        if self.sequencer:
            if i != self.expected:
                raise RuntimeError(f"sequencer out of step: asked {i}, next is {self.expected}")
            self.rx_load.value = "1"                                   # rising edge: next state
            self.devs["adar1000_0"].attrs["gen_clk_cycles"].value = "1"  # 8 SCLK: fetch it (both chips)
            self.rx_load.value = "0"
            self.expected = (i + 1) % self.n
        else:
            self._dev_attr("static_rx_beam_pos_load", i)
            self._dev_attr("rx_load_spi", 1)

    def close(self) -> None:
        try:
            self._dev_attr("sequencer_enable", 0)
            self._dev_attr("beam_mem_enable", 0)
            self.rx_load.value = "0"
        finally:
            self.pool.shutdown(wait=False)


# ============================================================================ event hub
class Hub:
    """Fan-out of SSE events. Each browser has a bounded queue: a slow client loses old
    steps instead of slowing the radar."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.clients: list[queue.Queue] = []
        self.last: dict[str, str] = {}   # last config / status, replayed to a new client
        self.steps: dict[int, str] = {}  # last step of each angle, replayed too

    def publish(self, event: str, data: dict) -> None:
        msg = f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"
        with self.lock:
            if event in ("config", "status"):
                self.last[event] = msg
            if event == "config":
                self.steps.clear()
            elif event == "step":
                self.steps[data["i"]] = msg
            for q in self.clients:
                try:
                    q.put_nowait(msg)
                except queue.Full:
                    try:
                        q.get_nowait()
                        q.put_nowait(msg)
                    except (queue.Empty, queue.Full):
                        pass

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=4000)
        with self.lock:
            for ev in ("config", "status"):
                if ev in self.last:
                    q.put_nowait(self.last[ev])
            for k in sorted(self.steps):
                q.put_nowait(self.steps[k])
            self.clients.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self.lock:
            if q in self.clients:
                self.clients.remove(q)


# ============================================================================ scanner
def capture_mag(radar: core.Radar, reads: int = 1) -> tuple[np.ndarray, float]:
    """Mean magnitude spectrum of reads buffers, and the ADC peak (dBFS, 0 = full scale)
    over both channels, I and Q."""
    mag, peak = 0.0, 0.0
    for _ in range(reads):
        data = radar.sdr.rx()
        mag = mag + core.spectrum_magnitude(data)
        for x in data[:2]:
            x = np.asarray(x)
            peak = max(peak, float(np.max(np.abs(np.real(x)))), float(np.max(np.abs(np.imag(x)))))
    return np.asarray(mag) / reads, float(20 * np.log10(max(peak, 1e-3) / 2**11))


# ============================================================================ auto calibration
AUTOCAL_SWEEPS = 3                      # independent sweeps: the setting must hold on each
AUTOCAL_SMOOTH = (0, 5, 9)              # cfar_smooth candidates (bins)
AUTOCAL_BIAS = np.arange(3.0, 40.01, 0.5)  # cfar_bias candidates (dB)
AUTOCAL_TARGET = (2, 5)                 # wanted number of objects
AUTOCAL_ELEM = (127, 96, 64, 40)        # ADAR1000 gain codes tried (max of the taper)
AUTOCAL_TOP_CELLS = 5                   # contrast = mean of the 5 best cells (dB over the CFAR noise)
AUTOCAL_ELEM_TOL_DB = 1.0               # within this of the best contrast: take the highest code
OBJ_CELL_M = 0.3                        # objects: detections grouped on a 0.3 m x 1 angle grid


try:  # much faster than the pure-python fallback below (matters on the Pi)
    from scipy.ndimage import label as _ndlabel
except ImportError:  # pragma: no cover
    _ndlabel = None


def count_objects(grid: np.ndarray) -> int:
    """Connected groups (8-neighbours) of True cells in an angle x range-cell grid. One
    object seen over several angles (beam width, sidelobe arcs) or several comb lines
    counts once."""
    if _ndlabel is not None:
        _, n_lab = _ndlabel(grid, structure=np.ones((3, 3), bool))  # type: ignore[misc]
        return int(n_lab)
    seen = np.zeros_like(grid)
    n = 0
    for a0, c0 in zip(*np.nonzero(grid)):
        if seen[a0, c0]:
            continue
        n += 1
        stack = [(a0, c0)]
        seen[a0, c0] = True
        while stack:
            a, c = stack.pop()
            for da in (-1, 0, 1):
                for dc in (-1, 0, 1):
                    x, y = a + da, c + dc
                    if 0 <= x < grid.shape[0] and 0 <= y < grid.shape[1] and grid[x, y] and not seen[x, y]:
                        seen[x, y] = True
                        stack.append((x, y))
    return n


def object_counts(power: np.ndarray, bins: np.ndarray, cells: np.ndarray, n_cells: int, smooth: int,
                  guard: int, ref: int, smallest: bool, biases: np.ndarray) -> np.ndarray:
    """Number of objects for each CFAR bias, for one sweep (power: angles x FFT bins).

    The CFAR noise estimate does not depend on the bias, so it is computed once; then each
    range cell keeps its best peak-to-noise ratio and a bias is only a comparison."""
    cell_max = cell_ratios(power, bins, cells, n_cells, smooth, guard, ref, smallest)
    return np.array([count_objects(cell_max > 10 ** (b / 10)) for b in biases])


def cell_ratios(power: np.ndarray, bins: np.ndarray, cells: np.ndarray, n_cells: int, smooth: int,
                guard: int, ref: int, smallest: bool) -> np.ndarray:
    """angles x range cells: best peak-to-CFAR-noise power ratio in each cell (0 = no peak)."""
    if smooth > 1:
        k = np.ones(smooth) / smooth
        power = np.array([np.convolve(p, k, mode="same") for p in power])
    noise = np.array([core.ca_cfar(p, guard, ref, 0.0, smallest) for p in power])
    db = 10 * np.log10(np.maximum(power, 1e-30))
    peak = np.zeros(power.shape, bool)
    peak[:, 1:-1] = (db[:, 1:-1] >= db[:, :-2]) & (db[:, 1:-1] > db[:, 2:])
    with np.errstate(invalid="ignore", divide="ignore"):
        ratio = np.where(peak, power / noise, 0.0)[:, bins]
    ratio = np.nan_to_num(ratio, nan=0.0, posinf=0.0)
    cell_max = np.zeros((power.shape[0], n_cells))
    for c in range(n_cells):
        sel = cells == c
        if sel.any():
            cell_max[:, c] = ratio[:, sel].max(axis=1)
    return cell_max


def choose_bias(counts: np.ndarray, biases: np.ndarray, lo: int, hi: int) -> tuple[float, float, float]:
    """counts: sweeps x biases. Returns (bias, width of the valid bias run in dB, error).

    Valid = every sweep has lo..hi objects. The middle of the longest valid run is the
    most robust choice (furthest from both edges). Without any valid bias, the bias with
    the smallest worst-case miss (error = objects outside lo..hi) is taken."""
    err = np.maximum(lo - counts, 0) + np.maximum(counts - hi, 0)
    # below the bias where a sweep shows the most objects, detections start to merge into a
    # few huge blobs (at a very low bias everything is one object): never go there
    floor = max(int(np.flatnonzero(c == c.max())[-1]) for c in counts)
    err[:, :floor] = 10**6
    worst = err.max(axis=0)
    best = worst.min()
    ok = worst == best
    runs, start = [], None
    for k, v in enumerate(list(ok) + [False]):
        if v and start is None:
            start = k
        elif not v and start is not None:
            runs.append((start, k - 1))
            start = None
    a, b = max(runs, key=lambda r: r[1] - r[0])
    step = float(biases[1] - biases[0]) if len(biases) > 1 else 0.0
    return float(biases[(a + b) // 2]), float(biases[b] - biases[a] + step), float(best)


class Scanner(threading.Thread):
    """The only thread that touches the hardware. HTTP handlers queue changes; they are
    applied between two angles."""

    def __init__(self, radar: core.Radar, steer: Any, hub: Hub, fallback: Callable[[], Any] | None):
        super().__init__(daemon=True)
        self.radar, self.steer, self.hub, self.fallback = radar, steer, hub, fallback
        self.settings = dict(DEFAULTS)
        self.settings["bw_mhz"] = radar.bw / 1e6
        self.pending: dict[str, Any] = {}
        self.bg_cmd: str | None = None
        self.autocal_cmd: tuple[int, int] | None = None
        self.lock = threading.Lock()
        self.stop_flag = threading.Event()
        self.freq = np.fft.fftshift(np.fft.fftfreq(core.fft_size, 1 / core.sample_rate))
        self.msg = "démarrage"
        self.active_steer = steer
        self.loaded = -1  # beam index currently in the ADAR1000s (-1: unknown)
        self.adc_max, self.adc_n = -200.0, 0
        self.config_file = CONFIG_FILE
        self.config_lock = threading.Lock()
        self.force_config = False  # publish a config event after the next pending changes (a loaded config)
        self._apply_gains()
        self._build_grid()

    # ---------------------------------------------------------------- named configurations
    def _read_configs(self) -> dict:
        try:
            data = json.loads(self.config_file.read_text())
            if isinstance(data, dict) and isinstance(data.get("configs"), dict):
                return {"default": data.get("default"), "configs": data["configs"]}
        except (OSError, ValueError):
            pass
        return {"default": None, "configs": {}}

    def _write_configs(self, data: dict) -> None:
        tmp = self.config_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False, sort_keys=True))
        tmp.replace(self.config_file)

    def configs(self) -> dict:
        with self.config_lock:
            return self._read_configs()

    def load_default_config(self) -> None:
        """At start-up: queue the default named configuration, if there is one."""
        data = self.configs()
        name = data["default"]
        if name in data["configs"]:
            err = self.config_action("load", name)
            print(f"configuration par défaut « {name} » : {err or 'chargée'}", flush=True)

    def config_action(self, action: str, name: Any, make_default: bool = False) -> str | None:
        name = str(name or "").strip()
        if action != "default" and not name:
            return "nom de configuration vide"
        if len(name) > 40:
            return "nom trop long (40 caractères max)"
        with self.config_lock:
            data = self._read_configs()
            if action == "save":
                with self.lock:
                    cur = {**self.settings, **self.pending}
                data["configs"][name] = {k: v for k, v in cur.items() if k in DEFAULTS and k not in CONFIG_SKIP}
                if make_default:
                    data["default"] = name
            elif action == "load":
                cfg = data["configs"].get(name)
                if cfg is None:
                    return f"configuration inconnue : {name}"
                err = self.update({k: v for k, v in cfg.items() if k in DEFAULTS and k not in CONFIG_SKIP})
                if err:
                    return err
                with self.lock:
                    self.force_config = True
                return None
            elif action == "delete":
                if data["configs"].pop(name, None) is None:
                    return f"configuration inconnue : {name}"
                if data["default"] == name:
                    data["default"] = None
            elif action == "default":  # empty name: no default (built-in DEFAULTS)
                if name and name not in data["configs"]:
                    return f"configuration inconnue : {name}"
                data["default"] = name or None
            else:
                return "action inconnue"
            try:
                self._write_configs(data)
            except OSError as e:
                return f"écriture impossible : {e}"
        return None

    # ---------------------------------------------------------------- control (HTTP threads)
    def update(self, changes: dict) -> str | None:
        clean: dict[str, Any] = {}
        for k, v in changes.items():
            if k not in DEFAULTS:
                return f"réglage inconnu : {k}"
            try:
                if isinstance(DEFAULTS[k], bool):
                    clean[k] = bool(v)
                elif k == "taper":
                    if v not in TAPERS:
                        return f"pondération inconnue : {v}"
                    clean[k] = v
                elif isinstance(DEFAULTS[k], int):
                    clean[k] = int(v)
                else:
                    clean[k] = float(v)
            except (TypeError, ValueError):
                return f"valeur invalide pour {k} : {v!r}"
        if "bw_mhz" in clean and not 100 <= clean["bw_mhz"] <= 500:
            return "bande hors de 100..500 MHz"
        if "scan_step" in clean and clean["scan_step"] <= 0:
            return "pas nul"
        for k, (lo, hi) in GAIN_LIMITS.items():
            if k in clean and not lo <= clean[k] <= hi:
                return f"{k} hors de {lo}..{hi}"
        with self.lock:
            self.pending.update(clean)
        return None

    def background(self, action: str) -> str | None:
        if action not in ("record", "clear"):
            return "action inconnue"
        with self.lock:
            self.bg_cmd = action
        return None

    def autocal(self, lo: Any = None, hi: Any = None) -> str | None:
        try:
            lo = AUTOCAL_TARGET[0] if lo is None else int(lo)
            hi = AUTOCAL_TARGET[1] if hi is None else int(hi)
        except (TypeError, ValueError):
            return "nombre d'objets invalide"
        if not 0 <= lo <= hi:
            return "il faut 0 <= min <= max"
        with self.lock:
            self.autocal_cmd = (lo, hi)
        return None

    # ---------------------------------------------------------------- radar thread
    def _status(self, msg: str | None = None) -> None:
        if msg is not None:
            self.msg = msg
            print(msg, flush=True)
        self.hub.publish("status", {
            "msg": self.msg, "background": self.bg is not None and not self.bg_recording,
            "recording_bg": self.bg_recording, "paused": bool(self.settings["paused"]),
            "stare": bool(self.settings["stare"]), "rx_gain": int(self.settings["rx_gain"]),
            "auto_gain": bool(self.settings["auto_gain"]),
        })

    def _shift_gain(self, delta_db: float) -> bool:
        """Move the receive level by delta_db. Up: TX first (back to 0 dB, more signal over the
        thermal noise), then RX. Down: RX first (down to its minimum), then TX. Returns True
        if anything changed."""
        s = self.settings
        rx, tx = int(s["rx_gain"]), int(s["tx_gain"])
        (rx_lo, rx_hi), (tx_lo, tx_hi) = GAIN_LIMITS["rx_gain"], GAIN_LIMITS["tx_gain"]
        d = int(round(delta_db))
        if d > 0:
            up_tx = min(d, tx_hi - tx)
            tx, rx = tx + up_tx, min(rx + d - up_tx, rx_hi)
        elif d < 0:
            down_rx = max(d, rx_lo - rx)
            rx, tx = rx + down_rx, max(tx + d - down_rx, tx_lo)
        if (rx, tx) == (int(s["rx_gain"]), int(s["tx_gain"])):
            return False
        s["rx_gain"], s["tx_gain"] = rx, tx
        self._apply_gains()
        if self.bg is not None:
            self.bg, self.bg_recording = None, False
        return True

    def _settle_gain(self, max_iter: int = 5) -> float:
        """Sweeps (1 read per angle) until the ADC peak sits in AUTO_WINDOW_DBFS. A clipped
        peak reads too low, hence the loop. Returns the last peak."""
        peak = 0.0
        for it in range(max_iter):
            _, peak = self._capture_sweep(1)
            if AUTO_WINDOW_DBFS[1] <= peak <= AUTO_WINDOW_DBFS[0] and it > 0:
                break
            if not self._shift_gain(AUTO_TARGET_DBFS - peak):
                break
        return peak

    def _auto_gain(self) -> None:
        """Once per sweep: bring the ADC peak back near AUTO_TARGET_DBFS when it leaves the
        window. The peak is usually the TX -> RX leakage, not the scene, so it hardly moves
        between indoor and outdoor; going down is not limited, going up by 6 dB at most."""
        peak, self.adc_max, self.adc_n = self.adc_max, -200.0, 0
        s = self.settings
        if not s["auto_gain"] or AUTO_WINDOW_DBFS[1] <= peak <= AUTO_WINDOW_DBFS[0]:
            return
        old = (int(s["rx_gain"]), int(s["tx_gain"]))
        if self._shift_gain(min(AUTO_TARGET_DBFS - peak, 6)):
            self._status(f"gain auto : RX {old[0]} -> {s['rx_gain']} dB, TX {old[1]} -> {s['tx_gain']} dB "
                         f"(crête ADC {peak:.1f} dBFS)")

    def _apply_gains(self) -> None:
        """Pluto RX gain (both channels) and TX gain (channel 2, the one wired to the Phaser)."""
        sdr, s = self.radar.sdr, self.settings
        sdr.rx_hardwaregain_chan0 = int(s["rx_gain"])
        sdr.rx_hardwaregain_chan1 = int(s["rx_gain"])
        sdr.tx_hardwaregain_chan1 = int(s["tx_gain"])

    def _stare_index(self) -> int:
        return int(np.argmin(np.abs(self.angles - float(self.settings["stare_angle"]))))

    def _goto(self, i: int) -> None:
        """Load beam i. The sequencer only steps forward from its start: to jump, re-arm it
        and pulse up to i (stare mode only; at most one pulse per angle)."""
        st = self.active_steer
        if getattr(st, "sequencer", False) and getattr(st, "expected", 0) != i:
            st.start_sweep()
            for k in range(i):
                st.goto(k)
        st.goto(i)
        self.loaded = i

    def _config(self) -> dict:
        return {
            "angles": [round(float(a), 3) for a in self.angles],
            "ranges": [round(float(r), 4) for r in self.ranges],
            "max_range": self.settings["max_range"], "min_range": self.settings["min_range"],
            "settings": {**self.settings, "tapers": list(TAPERS)},
            "steer_mode": self.active_steer.name,
            "range_limit": self._range_limit(),
        }

    def _range_limit(self) -> float:
        """Largest max range the sampling allows: the beat frequency (plus the search margin)
        must stay below 95 % of Nyquist. 28 m at 500 MHz, 5x more at 100 MHz."""
        lim = float(self.radar.to_range(0.95 * core.sample_rate / 2)) - EDGE_MARGIN_M
        return float(np.floor(lim * 2) / 2)

    def _build_grid(self) -> None:
        s, r = self.settings, self.radar
        if abs(r.bw / 1e6 - s["bw_mhz"]) > 1e-6:
            r.set_bw(s["bw_mhz"] * 1e6)
        if s["max_range"] > self._range_limit():
            s["max_range"] = self._range_limit()
            self._status(f"portée max ramenée à {s['max_range']} m (limite d'échantillonnage)")
        lo, hi = sorted((s["scan_start"], s["scan_stop"]))
        self.angles = np.arange(lo, hi + s["scan_step"] / 2, s["scan_step"])
        f_max = r.tone_freq + 2 * (s["max_range"] + r.range_offset) * r.slope / core.C
        self.f_search = r.tone_freq + 2 * (s["max_range"] + EDGE_MARGIN_M + r.range_offset) * r.slope / core.C
        rng = r.to_range(self.freq)
        self.bins = np.flatnonzero((self.freq > r.tone_freq) & (self.freq <= f_max) & (rng >= 0))
        self.ranges = rng[self.bins]
        self.bin_range = rng  # range of every FFT bin (for the raw CFAR peaks)
        self.bg: np.ndarray | None = None
        self.bg_done = np.zeros(len(self.angles), bool)
        self.bg_recording = False
        self.idx = 0
        self.sweep_t0 = time.monotonic()

        diffs = [r.phase_diff(float(a)) for a in self.angles]
        taper = [round(g * int(s["elem_gain"]) / 127) for g in TAPERS[s["taper"]]]
        self.loaded = -1
        t0 = time.perf_counter()
        self.active_steer = self.steer
        try:
            self.steer.load_table(diffs, taper)
            note = f"table de {len(diffs)} faisceaux écrite en {time.perf_counter() - t0:.2f} s ({self.steer.name})"
        except Exception as e:  # noqa: BLE001  too many angles for the RAM, or a RAM write failed
            if self.fallback is None:
                raise
            self.steer.close() if hasattr(self.steer, "close") else None
            self.active_steer = self.fallback()
            self.active_steer.load_table(diffs, taper)
            note = f"RAM impossible ({e}) : pointage SPI"
        self.hub.publish("config", self._config())
        self._status(note)

    def _apply_pending(self) -> None:
        with self.lock:
            changes, self.pending = self.pending, {}
            bg_cmd, self.bg_cmd = self.bg_cmd, None
            force, self.force_config = self.force_config, False
        if changes:
            grid = any(k in GRID_KEYS and changes[k] != self.settings[k] for k in changes)
            gains = any(k in ("rx_gain", "tx_gain") and changes[k] != self.settings[k] for k in changes)
            stare_changed = any(k in ("stare", "stare_angle") and changes[k] != self.settings[k] for k in changes)
            self.settings.update(changes)
            if gains:
                self._apply_gains()
                if self.bg is not None and not grid:
                    self.bg, self.bg_recording = None, False
                    self._status("fond effacé : le gain a changé, il ne correspond plus")
            if stare_changed and not self.settings["stare"]:
                self.idx = 0  # back to sweeping from the first angle (re-arms the sequencer)
                self.sweep_t0 = time.monotonic()
            if grid:
                self._build_grid()
            else:
                # no config event for gains / stare: it would clear the B-scan in the browsers
                self.hub.publish("config", self._config()) if "min_range" in changes or force else None
                self._status()
        elif force:
            self.hub.publish("config", self._config())  # loaded config identical: still resync the browsers
        with self.lock:
            autocal, self.autocal_cmd = self.autocal_cmd, None
        if autocal is not None:
            try:
                self._run_autocal(*autocal)
            except Exception as e:  # noqa: BLE001  keep the radar running
                self._status(f"calibration auto en échec : {e!r}")
        if bg_cmd == "record" and self.settings["stare"]:
            self._status("fond : impossible en faisceau fixe (il faut un balayage)")
        elif bg_cmd == "record":
            self.bg = np.zeros((len(self.angles), core.fft_size))
            self.bg_done[:] = False
            self.bg_recording = True
            self._status("enregistrement du fond : un balayage, scène vide")
        elif bg_cmd == "clear":
            self.bg, self.bg_recording = None, False
            self._status("fond effacé")

    def _capture_sweep(self, reads: int) -> tuple[np.ndarray, float]:
        """One full sweep, power spectra (background subtracted if one is set) and ADC peak."""
        r, n = self.radar, len(self.angles)
        out = np.empty((n, core.fft_size))
        adc = -200.0
        for i in range(n):
            if i == 0:
                self.active_steer.start_sweep()
            self._goto(i)
            for _ in range(int(self.settings["settle_reads"])):
                r.sdr.rx()
            mag, a = capture_mag(r, reads)
            adc = max(adc, a)
            if self.bg is not None and not self.bg_recording:
                p_bg = self.bg[i] ** 2
                out[i] = np.maximum(mag**2 - p_bg, 0.0) + float(np.median(p_bg))
            else:
                out[i] = mag**2
        self.idx = 0
        self.sweep_t0 = time.monotonic()
        return out, adc

    def _run_autocal(self, lo: int, hi: int) -> None:
        """Gain, then CFAR bias and smoothing so that every sweep shows lo..hi objects."""
        s = self.settings
        t0 = time.monotonic()
        if s["stare"]:
            s["stare"] = False
        keep = self.ranges >= s["min_range"]
        bins = self.bins[keep]
        cells = ((self.ranges[keep] - s["min_range"]) / OBJ_CELL_M).astype(int)
        n_cells = int(cells.max()) + 1 if len(cells) else 1
        # 1. hardware gains. For each ADAR1000 code: RX/TX so the ADC peak sits near
        #    AUTO_TARGET_DBFS, then the contrast of the best cells over the CFAR noise. The
        #    highest code within AUTOCAL_ELEM_TOL_DB of the best contrast wins (more gain early
        #    in the chain = lower noise figure; ties go to it).
        trials = []
        for g in AUTOCAL_ELEM:
            self._status(f"calibration auto : gain éléments {g}")
            if s["elem_gain"] != g:
                s["elem_gain"] = g
                self._build_grid()
            s["tx_gain"] = GAIN_LIMITS["tx_gain"][1]  # start from full TX: lowered only if RX can't absorb it
            self._apply_gains()
            peak = self._settle_gain()
            p, _ = self._capture_sweep(int(s["avg_reads"]))
            ratio = cell_ratios(p, bins, cells, n_cells, 0, int(s["cfar_guard"]), int(s["cfar_ref"]),
                                bool(s["cfar_smallest"]))
            top = np.sort(ratio.ravel())[-AUTOCAL_TOP_CELLS:]
            contrast = float(10 * np.log10(np.mean(np.maximum(top, 1e-12))))
            trials.append((g, contrast, int(s["rx_gain"]), int(s["tx_gain"]), peak))
            print("autocal gains", {"elem": g, "contrast_db": round(contrast, 1), "rx": s["rx_gain"],
                                    "tx": s["tx_gain"], "adc_dbfs": round(peak, 1)}, flush=True)
        best_c = max(t[1] for t in trials)
        g, contrast, rx, tx, _ = next(t for t in trials if t[1] >= best_c - AUTOCAL_ELEM_TOL_DB)
        if s["elem_gain"] != g:
            s["elem_gain"] = g
            self._build_grid()
        s["rx_gain"], s["tx_gain"] = rx, tx
        self._apply_gains()
        self._settle_gain(2)
        gains_txt = (f"éléments {g} (contraste {contrast:.1f} dB ; "
                     + ", ".join(f"{t[0]}: {t[1]:.1f}" for t in trials) + f"), RX {s['rx_gain']} dB, TX {s['tx_gain']} dB")
        # 2. a few sweeps of the scene, as the scan sees it
        sweeps = []
        for k in range(AUTOCAL_SWEEPS):
            self._status(f"calibration auto : balayage {k + 1}/{AUTOCAL_SWEEPS}")
            sweeps.append(self._capture_sweep(int(s["avg_reads"]))[0])
        # 3. objects vs bias for each smoothing; keep the widest valid bias run
        self._status("calibration auto : calcul")
        best = None
        for sm in AUTOCAL_SMOOTH:
            counts = np.array([object_counts(p, bins, cells, n_cells, sm, int(s["cfar_guard"]),
                                             int(s["cfar_ref"]), bool(s["cfar_smallest"]), AUTOCAL_BIAS)
                               for p in sweeps])
            bias, width, err = choose_bias(counts, AUTOCAL_BIAS, lo, hi)
            k = int(np.argmin(np.abs(AUTOCAL_BIAS - bias)))
            cand = (err, -width, sm, bias, counts[:, k].tolist())
            print("autocal", {"smooth": sm, "bias": bias, "width_db": width, "err": err,
                              "objects": counts[:, k].tolist()}, flush=True)
            if best is None or cand[:3] < best[:3]:
                best = cand
        assert best is not None
        err, neg_w, sm, bias, objs = best
        s["cfar_bias"], s["cfar_smooth"] = float(bias), int(sm)
        self.hub.publish("config", self._config())
        verdict = "OK" if err == 0 else f"cible {lo}-{hi} pas atteinte partout"
        self._status(f"calibration auto {verdict} en {time.monotonic() - t0:.0f} s : {gains_txt} ; "
                     f"biais {bias:g} dB (plage valable {-neg_w:g} dB), lissage {sm}, objets par balayage {objs}")

    def run(self) -> None:
        try:
            while not self.stop_flag.is_set():
                self._apply_pending()
                if self.settings["paused"]:
                    time.sleep(0.05)
                    continue
                self._step()
        except Exception as e:  # noqa: BLE001  report, then let main() clean up
            self._status(f"ERREUR radar : {e!r}")
            raise

    def _step(self) -> None:
        s, r = self.settings, self.radar
        stare = bool(s["stare"])
        i = self._stare_index() if stare else self.idx
        t0 = time.perf_counter()
        moved = True
        if stare:
            moved = i != self.loaded
            if moved:
                self._goto(i)
        else:
            if i == 0:
                self.active_steer.start_sweep()
            self._goto(i)
        t1 = time.perf_counter()
        for _ in range(int(s["settle_reads"]) if moved else 0):
            r.sdr.rx()  # this buffer may have started before the new beam was loaded
        if self.bg_recording and self.bg is not None:
            mag, adc = capture_mag(r, BG_READS)
            self.bg[i], self.bg_done[i] = mag, True
            if self.bg_done.all():
                self.bg_recording = False
                self._status("fond enregistré")
        else:
            mag, adc = capture_mag(r, int(s["avg_reads"]))
        t2 = time.perf_counter()
        if self.bg is not None and not self.bg_recording:
            # power subtraction, plus the background's median level: without that floor most
            # bins are 0 and the CFAR, whose noise estimate is then ~0, fires everywhere
            p_bg = self.bg[i] ** 2
            power = np.maximum(mag**2 - p_bg, 0.0) + float(np.median(p_bg))
        else:
            power = mag**2
        n_smooth = int(s["cfar_smooth"])
        if n_smooth > 1:  # integrate the comb lines of one target (1 kHz apart, ~7 bins)
            power = np.convolve(power, np.ones(n_smooth) / n_smooth, mode="same")
        self.adc_max, self.adc_n = max(self.adc_max, adc), self.adc_n + 1
        thr = core.ca_cfar(power, int(s["cfar_guard"]), int(s["cfar_ref"]), float(s["cfar_bias"]),
                           smallest=bool(s["cfar_smallest"]))
        targets = core.find_targets(self.freq, power, thr, (r.tone_freq, self.f_search),
                                    1 / r.ramp_time_s, r.to_range, limit=64)
        targets = [t for t in targets if s["min_range"] <= t.range_m <= s["max_range"]]
        nearest = min(targets, key=lambda t: t.range_m) if targets else None
        prof = np.round(10 * np.log10(np.maximum(power[self.bins], 1e-12)), 1)
        thr_db = 10 * np.log10(np.maximum(thr[self.bins], 1e-30))
        thr_out = [None if not np.isfinite(v) else round(float(v), 1) for v in thr_db]
        # raw CFAR peaks: every local maximum above the threshold, no cluster merging
        b = self.bins
        db_b = 10 * np.log10(np.maximum(power[b], 1e-30))
        with np.errstate(invalid="ignore"):
            above = power[b] > thr[b]
        left = 10 * np.log10(np.maximum(power[np.maximum(b - 1, 0)], 1e-30))
        right = 10 * np.log10(np.maximum(power[np.minimum(b + 1, len(power) - 1)], 1e-30))
        keep = above & (db_b >= left) & (db_b > right) & (self.ranges >= s["min_range"])
        raw = np.flatnonzero(keep)
        raw = raw[np.argsort(db_b[raw])[::-1][:200]]
        peaks = [[round(float(self.ranges[k]), 3), round(float(db_b[k]), 1)] for k in raw]
        t3 = time.perf_counter()
        self.hub.publish("step", {
            "i": i, "angle": round(float(self.angles[i]), 3), "profile": prof.tolist(),
            "detections": [{"r": round(t.range_m, 3), "db": round(t.level_db, 1)} for t in targets],
            "peaks": peaks, "thr": thr_out, "adc_dbfs": round(adc, 1), "stare": stare,
            "closest": {"r": round(nearest.range_m, 3), "db": round(nearest.level_db, 1)} if nearest else None,
            "t_steer_ms": round((t1 - t0) * 1e3, 2), "t_rx_ms": round((t2 - t1) * 1e3, 2),
            "t_proc_ms": round((t3 - t2) * 1e3, 2),
        })
        if stare:
            if self.adc_n >= AUTO_STARE_STEPS:
                self._auto_gain()
            return
        self.idx = (i + 1) % len(self.angles)
        if self.idx == 0:  # one direction, then back to the first angle (the RAM sequencer wraps the same way)
            now = time.monotonic()
            self.hub.publish("sweep", {"sweep_s": round(now - self.sweep_t0, 3), "n_angles": len(self.angles), "dir": 1})
            self._auto_gain()
            self.sweep_t0 = now


# ============================================================================ HTTP
STATIC = {"/": "index.html", "/index.html": "index.html", "/app.js": "app.js", "/style.css": "style.css"}
MIME = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8"}


def make_handler(scanner: Scanner, hub: Hub) -> type:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002  keep the console for radar messages
            del format, args

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj: dict, code: int = 200) -> None:
            self._send(code, json.dumps(obj).encode(), "application/json")

        def do_GET(self) -> None:  # noqa: N802 (http.server name)
            path = self.path.split("?")[0]
            if path in STATIC:
                f = HERE / "static" / STATIC[path]
                self._send(200, f.read_bytes(), MIME[f.suffix])
            elif path == "/api/config":
                self._json(scanner._config())
            elif path == "/api/configs":
                self._json(scanner.configs())
            elif path == "/api/stream":
                self._stream()
            else:
                self._send(404, b"not found", "text/plain")

        def _stream(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            q = hub.subscribe()
            try:
                self.wfile.write(b"retry: 1000\n\n")
                while True:
                    try:
                        msg = q.get(timeout=10)
                    except queue.Empty:
                        msg = ": keepalive\n\n"
                    chunk = [msg]
                    while len(chunk) < 64:  # batch what is already queued: fewer syscalls
                        try:
                            chunk.append(q.get_nowait())
                        except queue.Empty:
                            break
                    self.wfile.write("".join(chunk).encode())
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                hub.unsubscribe(q)

        def do_POST(self) -> None:  # noqa: N802
            try:
                n = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(n) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"ok": False, "error": "JSON invalide"}, 400)
                return
            if self.path == "/api/settings":
                err = scanner.update(body)
            elif self.path == "/api/background":
                err = scanner.background(str(body.get("action")))
            elif self.path == "/api/autocal":
                err = scanner.autocal(body.get("min"), body.get("max"))
            elif self.path == "/api/configs":
                err = scanner.config_action(str(body.get("action")), body.get("name"), bool(body.get("default")))
            else:
                self._send(404, b"not found", "text/plain")
                return
            self._json({"ok": err is None, **({"error": err} if err else {})})

    return Handler


# ============================================================================ main
def on_pi() -> bool:
    try:
        return "Raspberry Pi" in Path("/proc/device-tree/model").read_text()
    except OSError:
        return False


def main() -> None:
    from utils import rpi_ip, sdr_ip

    ap = argparse.ArgumentParser(description="Web radar lidar (Phaser + Pluto)")
    ap.add_argument("--sim", action="store_true", help="no hardware: simulated targets")
    ap.add_argument("--steer", choices=["ram-seq", "ram-static", "spi"], default="ram-seq")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--sdr", default=sdr_ip, help=f"Pluto URI (default {sdr_ip})")
    ap.add_argument("--run-for", type=float, default=0, help="stop by itself after this many seconds (tests)")
    ap.add_argument("--configs", default=str(CONFIG_FILE), help="named configurations file (JSON)")
    ap.add_argument("--phaser", default=None, help=f"Phaser URI (default ip:localhost on the Pi, else {rpi_ip})")
    args = ap.parse_args()

    hub = Hub()
    fallback = None
    if args.sim:
        from sim import make_sim_radar  # web_scan/sim.py

        radar = make_sim_radar()
        steer: Any = SpiSteer(radar.phaser)
        steer.name = "sim"
    else:
        phaser_uri = args.phaser or ("ip:localhost" if on_pi() else rpi_ip)
        print(f"Pluto {args.sdr}, Phaser {phaser_uri}", flush=True)
        radar = core.setup_hardware(args.sdr, phaser_uri)
        radar.sdr._rxadc.set_kernel_buffers_count(1)  # each rx() is a fresh capture
        if args.steer == "spi":
            steer = SpiSteer(radar.phaser)
        else:
            steer = RamSteer(radar.phaser, phaser_uri, sequencer=args.steer == "ram-seq")
            fallback = lambda: SpiSteer(radar.phaser)  # noqa: E731

    scanner = Scanner(radar, steer, hub, fallback)
    scanner.config_file = Path(args.configs)
    if not scanner.config_file.exists() and CONFIG_EXAMPLE.exists():
        shutil.copyfile(CONFIG_EXAMPLE, scanner.config_file)
        print(f"{scanner.config_file} créé à partir de {CONFIG_EXAMPLE.name}", flush=True)
    scanner.load_default_config()
    server = ThreadingHTTPServer(("0.0.0.0", args.port), make_handler(scanner, hub))
    server.daemon_threads = True

    def shutdown(*_: Any) -> None:
        scanner.stop_flag.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGHUP, shutdown)  # ssh connection lost: still switch the beam RAM off
    scanner.start()
    if args.run_for > 0:
        threading.Timer(args.run_for, shutdown).start()
    host = socket.gethostname().removesuffix(".local") if hasattr(str, "removesuffix") else socket.gethostname()
    print(f"Page web : http://{host}.local:{args.port}  (ou http://localhost:{args.port})  Ctrl-C pour arrêter", flush=True)
    code = 0
    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        scanner.stop_flag.set()
        scanner.join(timeout=3)
        if not args.sim:
            try:
                scanner.active_steer.close()
                steer.close()
            except Exception as e:  # noqa: BLE001
                print("RAM off failed:", e, flush=True)
                code = 1
            # back to plain SPI steering, Blackman, beam at 0 deg, as the other labs expect
            for ch, g in enumerate(core.BLACKMAN_TAPER):
                radar.phaser.set_chan_gain(ch, g, apply_cal=True)
            radar.phaser.set_beam_phase_diff(0)
            radar.stop()
            print("RAM du beamformer désactivée, Phaser remis en pointage SPI.", flush=True)
        os._exit(code)  # skip the libiio teardown segfault


if __name__ == "__main__":
    main()
