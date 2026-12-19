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

Angles: trigonometric, seen from above, angle > 0 = LEFT, < 0 = right (sources.phaser.Radar.phase_diff).

Pipeline: one thread (Scanner.run) owns the hardware: it points the beam, captures the raw
buffers, queues them (bounded, PIPE_DEPTH items) and points the NEXT angle immediately. A second
thread (Scanner._proc_loop) does everything else: FFT, background, CFAR, detections, SSE
publish. Nothing that waits for the FFT sits between two beam changes, so the PC and the Pi
can be different machines. Every item carries the grid generation (Scanner.gen) it was captured
under; an item whose generation is no longer current (grid, buffer size, background changed) is
dropped by the processing thread.

Scan modes: "full" (every angle, one direction), "adaptive" (coarse pass every k-th angle, then
a fine pass around the coarse angles that had a detection) or "aim" (full search until a target is
found, then only a band of aim_width degrees around it, re-centred after every band sweep; back to
the full search after aim_persist band sweeps without any detection). The ADAR1000 sequencer only steps
forward, so jumps use the static RAM load (see RamSteer.goto).

Run from anywhere: modules are imported from radar/, the calibration from
radar/calibration/.
    python3 radar/server.py [--sim] [--steer ram-seq|ram-static|spi] [--port 8080]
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
from types import SimpleNamespace
from typing import Any, Callable

import numpy as np

HERE = Path(__file__).resolve().parent  # radar/ : every module of the radar block is imported from here
sys.path.insert(0, str(HERE))

from sources import phaser as core  # noqa: E402  radar/sources/phaser.py: Pluto + Phaser acquisition
import diag  # noqa: E402  radar/diag.py: log file + watchdog
from traitements import rd as rdmod  # noqa: E402  radar/traitements/rd.py: software chirp sync + range-Doppler + MTI
from traitements import coherent as cohmod  # noqa: E402  radar/traitements/coherent.py: chirps + complex background

# ============================================================================ settings
TAPERS = {
    "Blackman": list(core.BLACKMAN_TAPER),
    "Hamming": [10, 32, 82, 121, 121, 82, 32, 10],
    "Uniforme": [127] * 8,
}
DEFAULTS: dict[str, Any] = {
    "scan_start": -60.0, "scan_stop": 60.0, "scan_step": 2.0,
    "max_range": 6.0, "min_range": 0.8,   # below ~0.9 m: near field and TX -> RX leakage (0.55-0.7 m)
    "bscan_lo": -75.0, "bscan_hi": -25.0,  # B-scan colour scale (dB) of the page, saved with the configurations
    "range_corr": 0.0,   # m subtracted from every range on top of core.cable_length (horn 2026-12-18: ~0.7)
    "settle_reads": 1, "taper": "Blackman", "bw_mhz": 500.0,
    "cfar_bias": 12.0, "cfar_guard": 26, "cfar_ref": 33, "cfar_smallest": False,  # outdoor trial 2026-12-12
    "paused": False, "show_all": False,
    "rx_gain": 41, "tx_gain": int(core.tx_gain_db), "elem_gain": 127,
    "stare": False, "stare_angle": 0.0,
    "auto_gain": True,   # RX gain follows the ADC peak (target AUTO_TARGET_DBFS)
    "avg_reads": 1,      # buffers averaged (power) per angle: less noise variance, 6.8 ms each
    "cfar_smooth": 5,    # boxcar over this many bins before the CFAR (0/1 = off); ~7 = one comb spacing
    "n_samples": 4096,   # samples per RX buffer / FFT size: 4096, 8192 or 16384 (6.8 / 13.7 / 27.3 ms)
    "scan_mode": "full", # "full" (every angle) or "adaptive" (coarse pass, then fine pass near detections)
    "coarse_step": 8.0,  # adaptive: angular step of the coarse pass (deg)
    "aim_width": 20.0,   # aim: width of the band swept around the target (deg), the "précision"
    "aim_persist": 3,    # aim: band sweeps without detection before the full search resumes, the "persistance"
    # end of sweep (rapports/fin-balayage-spec.md): ghosts of sidelobes, fine angle, one chosen target (SSE "cibles")
    "fin_balayage": False,  # run the end-of-sweep step
    "fb_rtol": 0.3,      # range tolerance to group detections (m); 0.5 for a fast drone
    "fb_win": 0.07,      # half-width of the sidelobe windows, in sin(theta)
    "fb_bound": 4.0,     # dB added to the theoretical level of a lobe (upper bound)
    "fb_margin": 3.0,    # dB: marking margin
    "fb_top": 6.0,       # fine angle: beams within this many dB of the strongest are fitted
    "fb_method": "1.67", # "1.67" median + weighted parabola, "1.5" mean + simple parabola (forced when avg_reads = 1)
    "fb_gate_m": 1.0,    # track gate in range (m)
    "fb_gate_deg": 10.0, # track gate in angle (deg)
    "fb_keep_db": 6.0,   # another source must be this much stronger (dB) to leave the track
    "fb_guard": 1.0,     # fine angle kept only within this many scan steps of the strongest beam (spec: 1)
    # moving targets only (radar/traitements/rd.py): ramps found on the leakage, range-Doppler per capture, the static
    # part (leakage, ground, trees) removed. A drone that hovers perfectly still is removed too.
    "mti": False,
    "mti_notch": 0.5,    # m/s: slower radial speeds discarded after the MTI (leaves, grass in the wind)
    "mti_bg_db": 3.0,    # MTI background: a cell must exceed the recorded level (moving leaves) by this much
    # coherent (radar/traitements/coherent.py, rapports/dev/humain-coherent.md): ramps cut on the leakage, complex profile,
    # complex background of several empty sweeps with its fluctuation; the profile shown is the change against that
    # background in units of its fluctuation (0 dB = normal empty field). Takes precedence over mti.
    "coherent": False,
}
N_SAMPLES_CHOICES = (4096, 8192, 16384, 32768, 65536)
SCAN_MODES = ("full", "adaptive", "aim")
BASE_SAMPLES = 4096    # cfar_guard / cfar_ref / cfar_smooth are in bins of a 4096-sample FFT: scaled by n_samples / 4096
PIPE_DEPTH = 4         # raw captures waiting for the processing thread (bounded: no growing lag)
PROFILE_MAX_POINTS = 1000  # the SSE profile / thr / ranges are decimated (max of each group) above this
GAIN_LIMITS = {"rx_gain": (-3, 70), "tx_gain": (-88, 0), "elem_gain": (0, 127),
               "avg_reads": (1, 8), "cfar_smooth": (0, 31), "mti_notch": (0, 3), "mti_bg_db": (0, 15)}
AUTO_TARGET_DBFS = -9.0      # auto gain aims the sweep's ADC peak here
AUTO_WINDOW_DBFS = (-3.0, -18.0)  # and only acts outside this window (hysteresis)
AUTO_STARE_STEPS = 20        # in stare mode, decide every this many captures
CONFIG_FILE = HERE.parent / "configs.json"  # on the Pi: ~/aeris_scan/configs.json, outside the copied radar/
# --rejeu: settings of the measurement itself, taken from the recording and frozen (the data cannot change)
REPLAY_ACQ_KEYS = {"scan_start", "scan_stop", "scan_step", "n_samples", "avg_reads", "bw_mhz", "rx_gain", "tx_gain",
                   "elem_gain", "auto_gain", "settle_reads", "scan_mode", "stare", "stare_angle", "taper"}
CONFIG_SKIP = {"paused", "show_all"}         # not saved in named configurations
CONFIG_EXAMPLE = HERE / "configs.example.json"  # copied to the configs file on first run ("drone" = default)
GRID_KEYS = {"scan_start", "scan_stop", "scan_step", "max_range", "taper", "bw_mhz", "elem_gain", "n_samples",
             "range_corr"}
CYCLE_KEYS = {"scan_mode", "coarse_step", "aim_width", "aim_persist", "fin_balayage"}  # restart the scan cycle (no new grid)
SETTLE_BAND_M = (0.4, 1.5)  # settle test: the TX -> RX leakage is searched in this range window
SETTLE_GAP_DB = 6.0         # settle test: beams A and B must differ by more than this to conclude
SETTLE_SAME_DB = 1.0        # ... and two buffers closer than this are "the same level"
BG_READS = 4           # captures averaged per angle for the background sweep
COH_BG_SWEEPS = 6      # coherent background: sweeps recorded (x BG_READS captures per angle), to measure the fluctuation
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
        self.armed = False  # sequencer enabled and in step with 'expected'
        self.expected: int | None = None  # next state the sequencer loads (None: unknown / not armed)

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
            self.armed, self.expected = False, None

    def start_sweep(self) -> None:
        """Re-arm the sequencer: the next pulse loads state 0. Done every sweep, so a lost
        or doubled pulse can only shift one sweep."""
        if self.sequencer:
            self._dev_attr("sequencer_enable", 0)
            self._dev_attr("sequencer_enable", 1)
            self.armed, self.expected = True, 0

    def goto(self, i: int) -> None:
        """Load beam i. In ram-seq mode the next state of an armed sequencer costs one GPIO
        pulse. Any other angle is a jump (stare, adaptive scan, settle test): the sequencer
        only steps forward from its start, so reaching state i by pulses would cost up to i+1
        pulses. A jump therefore switches the sequencer off (once) and loads the state by index
        (static_rx_beam_pos_load + rx_load_spi, 4 attribute writes for the two chips), exactly
        what ram-static mode does (measured: same profiles as SPI steering). The sequencer index
        is then unknown (expected = None): the next start_sweep() re-arms it at state 0.
        Re-arming with sequence_start = i was not used: it costs 8 writes and moves the wrap
        target of the sequence."""
        if self.sequencer and self.armed and i == self.expected:
            self.rx_load.value = "1"                                   # rising edge: next state
            self.devs["adar1000_0"].attrs["gen_clk_cycles"].value = "1"  # 8 SCLK: fetch it (both chips)
            self.rx_load.value = "0"
            self.expected = (i + 1) % self.n
            return
        if self.sequencer and self.armed:
            self._dev_attr("sequencer_enable", 0)
            self.armed, self.expected = False, None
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
        self.info: dict[int, dict] = {}  # id(queue) -> {ip, t0, dropped} (diagnostics)

    def publish(self, event: str, data: dict) -> None:
        msg = f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"
        with self.lock:
            if event in ("config", "status", "cibles", "acprog"):
                self.last[event] = msg
            if event == "config":
                self.steps.clear()
                self.last.pop("cibles", None)  # targets of the old grid
            elif event == "step":
                self.steps[data["i"]] = msg
            for q in self.clients:
                try:
                    q.put_nowait(msg)
                except queue.Full:
                    inf = self.info.get(id(q))
                    if inf is not None:
                        inf["dropped"] += 1  # this browser reads too slowly: its oldest event is lost
                    try:
                        q.get_nowait()
                        q.put_nowait(msg)
                    except (queue.Empty, queue.Full):
                        pass

    def subscribe(self, ip: str = "?") -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=4000)
        with self.lock:
            for ev in ("config", "status"):
                if ev in self.last:
                    q.put_nowait(self.last[ev])
            for k in sorted(self.steps):
                q.put_nowait(self.steps[k])
            if "cibles" in self.last:  # end-of-sweep targets: after the steps, the page draws them over the angles
                q.put_nowait(self.last["cibles"])
            if "acprog" in self.last:  # autocal progress / last autocal log
                q.put_nowait(self.last["acprog"])
            self.clients.append(q)
            self.info[id(q)] = {"ip": ip, "t0": time.monotonic(), "dropped": 0}
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self.lock:
            if q in self.clients:
                self.clients.remove(q)
            self.info.pop(id(q), None)


# ============================================================================ scanner
class Recorder:
    """--record DIR: raw IQ of every step (ADC counts, int16), for offline replay and tuning (radar/outils/banc.py).
    One .npz per sweep: t (wall clock, s), i (beam index), angle (deg), iq (steps, reads, 2 channels, n, I/Q),
    rx_gain / tx_gain per step, meta (JSON: settings, chirp, tone). Markers (POST /api/mark) go to marks.jsonl.
    Written by a thread of its own: the radar never waits for the SD card (a sweep is dropped if it lags)."""

    def __init__(self, folder: str, radar: core.Radar, max_mb: float):
        self.dir = Path(folder).expanduser() / time.strftime("%Y%m%d-%H%M%S")
        self.dir.mkdir(parents=True, exist_ok=True)
        self.radar, self.max_bytes = radar, max_mb * 1e6
        self.bytes, self.k, self.on = 0, 0, True
        self.buf: list = []
        self.meta: dict = {}
        self.q: queue.Queue = queue.Queue(maxsize=8)
        threading.Thread(target=self._writer, daemon=True, name="record").start()
        print(f"enregistrement des IQ bruts dans {self.dir} (max {max_mb:g} Mo)", flush=True)

    def add(self, i: int, angle: float, raw: list, s: dict) -> None:
        if not self.on:
            return
        iq = np.asarray([[np.asarray(x[0]), np.asarray(x[1])] for x in raw])  # reads, 2, n (complex)
        a = np.empty(iq.shape + (2,), np.int16)
        a[..., 0], a[..., 1] = np.rint(iq.real), np.rint(iq.imag)
        r = self.radar
        self.meta = {"settings": dict(s), "bw": r.bw, "ramp_time_s": r.ramp_time_s, "tone_freq": r.tone_freq,
                     "range_offset": r.range_offset, "sample_rate": core.sample_rate,
                     "output_freq": core.output_freq, "center_freq": core.center_freq}
        if self.buf and self.buf[-1][3].shape != a.shape:
            self.flush()  # other buffer size / number of reads: new file
        self.buf.append((time.time(), i, angle, a, int(s["rx_gain"]), int(s["tx_gain"])))
        if len(self.buf) >= 128:  # stare mode has no sweeps
            self.flush()

    def flush(self) -> None:
        if not self.buf:
            return
        buf, self.buf = self.buf, []
        try:
            self.q.put_nowait((buf, self.meta))
        except queue.Full:
            print("enregistrement : écriture trop lente, un balayage perdu", flush=True)

    def mark(self, text: str) -> None:
        with open(self.dir / "marks.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.time(), "text": text}, ensure_ascii=False) + "\n")

    def _writer(self) -> None:
        while True:
            buf, meta = self.q.get()
            path = self.dir / f"sweep_{self.k:05d}.npz"
            self.k += 1
            try:
                np.savez(path, t=np.array([b[0] for b in buf]), i=np.array([b[1] for b in buf]),
                         angle=np.array([b[2] for b in buf]), iq=np.stack([b[3] for b in buf]),
                         rx_gain=np.array([b[4] for b in buf]), tx_gain=np.array([b[5] for b in buf]),
                         meta=np.array(json.dumps(meta)))
                self.bytes += path.stat().st_size
            except Exception as e:  # noqa: BLE001  never stop the radar for the recording
                print(f"enregistrement : échec d'écriture ({e!r}), arrêt de l'enregistrement", flush=True)
                self.on = False
            if self.on and self.bytes > self.max_bytes:
                self.on = False
                print(f"enregistrement : limite de {self.max_bytes / 1e6:g} Mo atteinte, arrêt", flush=True)


def read_raw(radar: core.Radar, reads: int = 1) -> list:
    """Raw RX buffers (hardware thread: nothing is computed here)."""
    return [radar.sdr.rx() for _ in range(reads)]


def mag_reads(raw: list) -> tuple[list, np.ndarray, float]:
    """Magnitude spectrum of each raw buffer (one FFT per buffer, as always), their mean (amplitude), and the
    ADC peak (dBFS, 0 = full scale) over both channels, I and Q. The per-read spectra feed the end-of-sweep step
    (median of the reads); the mean is what _process has always used."""
    mag, peak, each = 0.0, 0.0, []
    for data in raw:
        m = core.spectrum_magnitude(data)
        each.append(m)
        mag = mag + m
        for x in data[:2]:
            x = np.asarray(x)
            peak = max(peak, float(np.max(np.abs(np.real(x)))), float(np.max(np.abs(np.imag(x)))))
    return each, np.asarray(mag) / len(raw), float(20 * np.log10(max(peak, 1e-3) / 2**11))


def mti_reads(raw: list, radar: core.Radar, grid: Any, notch: float) -> tuple[list, np.ndarray, float]:
    """MTI range profile of each raw buffer (radar/traitements/rd.py), put on the bins of the usual spectrum (same
    to_range axis) so CFAR, targets, display and end of sweep run unchanged. Returns (per-read amplitudes,
    mean amplitude, sync quality). The level is not the same scale as the plain spectrum: only ratios matter."""
    n = len(raw[0][0])
    n_ramps = max(2, int(n / (radar.ramp_time_s * core.sample_rate)))
    p = rdmod.RDParams(fs=core.sample_rate, tone=radar.tone_freq, ramp_s=radar.ramp_time_s, slope=radar.slope,
                       range_offset=radar.range_offset, nfft_d=max(32, 1 << int(np.ceil(np.log2(n_ramps)))),
                       notch_mps=notch, lam=core.C / (core.output_freq + radar.bw / 2 - core.center_freq))
    each, qs = [], []
    rng = grid.bin_range
    for data in raw:
        prof, rr, info = rdmod.mti_profile(np.asarray(data[0]) + np.asarray(data[1]), p)
        floor = float(np.median(prof))
        each.append(np.sqrt(np.interp(rng, rr, prof, left=floor, right=floor)))
        qs.append(info["q"])
    return each, np.mean(each, axis=0), float(np.mean(qs))


def proc_mode(s: dict) -> str:
    """Processing of the captures: "coherent" (takes precedence), "mti" or "spectre" (the long FFT)."""
    return "coherent" if s.get("coherent") else ("mti" if s.get("mti") else "spectre")


def coh_params(radar: core.Radar) -> cohmod.Params:
    return cohmod.Params(fs=core.sample_rate, tone=radar.tone_freq, ramp_s=radar.ramp_time_s, slope=radar.slope,
                         range_offset=radar.range_offset)


def coherent_reads(raw: list, radar: core.Radar, grid: Any, fond: Any = None,
                   i: int = 0) -> tuple[list, np.ndarray, float, list]:
    """Coherent profile of each raw buffer (radar/traitements/coherent.py), put on the bins of the usual spectrum
    like mti_reads. With a coherent background (fond): change against it, in units of its fluctuation (power 1 =
    normal empty field); without: |profile|^2. Returns (per-read amplitudes, mean amplitude, worst ramp-cut error
    in samples, complex profiles for a background being recorded). A capture that cannot be cut gives a flat 1."""
    p = coh_params(radar)
    each, profs, err = [], [], 0.0
    for data in raw:
        try:
            prof, e = cohmod.profil(np.asarray(data[0]) + np.asarray(data[1]), p)
        except ValueError:
            each.append(np.ones(len(grid.bin_range)))
            err = float("inf")
            continue
        profs.append(prof)
        err = max(err, e)
        val = fond.changement(prof, i) if fond is not None else np.abs(prof) ** 2
        each.append(np.sqrt(np.maximum(cohmod.sur_grille(val, p, grid.bin_range), 0.0)))
    return each, np.mean(each, axis=0), err, profs


def mag_and_peak(raw: list) -> tuple[np.ndarray, float]:
    """Mean magnitude spectrum of the raw buffers, and the ADC peak (dBFS, 0 = full scale)
    over both channels, I and Q."""
    _, mag, peak = mag_reads(raw)
    return mag, peak


def capture_mag(radar: core.Radar, reads: int = 1) -> tuple[np.ndarray, float]:
    """read_raw + mag_and_peak in one go (capture_scene.py, autocal, settle test)."""
    return mag_and_peak(read_raw(radar, reads))


class BgState:
    """Recorded background (magnitude per angle). A new object replaces it at every record /
    clear, so an in-flight item keeps writing to the object it was captured under."""

    def __init__(self, arr: np.ndarray | None = None, recording: bool = False, mti: bool = False,
                 kind: str | None = None, coh: Any = None) -> None:
        self.arr = arr
        self.done = np.zeros(len(arr), bool) if arr is not None else np.zeros(0, bool)
        self.recording = recording
        self.mti = mti  # recorded on the MTI profile (moving leaves) or on the plain spectrum: used only in that mode
        self.kind = kind or ("mti" if mti else "spectre")  # proc_mode it was recorded in: used only in that mode
        self.coh = coh  # coherent: cohmod.Fond (complex mean + fluctuation per angle)
        n = len(arr) if arr is not None else 0
        self.coh_acc: list = [[] for _ in range(n)]  # coherent recording: complex profiles per angle
        self.coh_cnt = np.zeros(n, int)               # ... and sweeps seen per angle

    def usable(self, s: dict) -> bool:
        """Recorded in the current processing mode, and complete."""
        if self.recording or self.kind != proc_mode(s):
            return False
        return self.coh is not None if self.kind == "coherent" else self.arr is not None


def apply_bg(power: np.ndarray, bg_mag: np.ndarray, s: dict) -> np.ndarray:
    """Background subtraction in power, plus the background's median level: without that floor most bins
    are 0 and the CFAR, whose noise estimate is then ~0, fires everywhere. In MTI mode the background is the
    mean level of the moving leaves of each cell, raised by mti_bg_db: a cell only stands out above it."""
    p_bg = bg_mag**2 * (10 ** (float(s.get("mti_bg_db", 3.0)) / 10) if s.get("mti") else 1.0)
    return np.maximum(power - p_bg, 0.0) + float(np.median(p_bg))


# ============================================================================ auto calibration
AUTOCAL_SWEEPS = 3                      # independent sweeps: the setting must hold on each
AUTOCAL_SMOOTH = (0, 5, 9)              # cfar_smooth candidates (bins)
AUTOCAL_BIAS = np.arange(3.0, 40.01, 0.5)  # cfar_bias candidates (dB)
AUTOCAL_TARGET = (2, 5)                 # wanted number of objects
AUTOCAL_ELEM = (127, 96, 64, 40)        # ADAR1000 gain codes tried (max of the taper)
AUTOCAL_TOP_CELLS = 5                   # contrast = mean of the 5 best cells (dB over the CFAR noise)
AUTOCAL_ELEM_TOL_DB = 1.0               # within this of the best contrast: take the highest code
AUTOCAL_TOL_R = 0.6                     # known points: default range tolerance (m)
AUTOCAL_TOL_A = 20.0                    # known points: default angle tolerance (deg; rapport 02: seen 7-15 deg off)
AUTOCAL_MISS = 1000                     # known points: one missed point weighs more than any number of false objects
AUTOCAL_MAX_POINTS = 20
AUTOCAL_TOP_MARGIN_DB = 3.0             # known points: run open at the top -> its start + this
AC_T_READ0 = 0.015                      # progress: first guess of one rx() (s), replaced by the measured mean
AC_SETTLE_SWEEPS0 = 2.0                 # progress: first guess of the gain-settling sweeps per gain trial
AC_COMPUTE0 = 1.0                       # progress: first guess of the bias / smoothing search (s)
AC_PUB_S = 0.5                          # progress: at most one "acprog" event per this many seconds
AC_BIAS_SHOW = (3, 6, 9, 12, 15, 20, 25, 30, 40)  # debug log: biases shown in the objects-vs-bias curves
OBJ_CELL_M = 0.3                        # objects: detections grouped on a 0.3 m x 1 angle grid


try:  # much faster than the pure-python fallback below (matters on the Pi)
    from scipy.ndimage import label as _ndlabel
except ImportError:  # pragma: no cover
    _ndlabel = None


def label_objects(grid: np.ndarray) -> tuple[np.ndarray, int]:
    """Connected groups (8-neighbours) of True cells in an angle x range-cell grid: labels
    (0 = empty, 1..n) and n. One object seen over several angles (beam width, sidelobe arcs)
    or several comb lines is one group."""
    if _ndlabel is not None:
        lab, n_lab = _ndlabel(grid, structure=np.ones((3, 3), bool))  # type: ignore[misc]
        return lab, int(n_lab)
    lab = np.zeros(grid.shape, int)
    n = 0
    for a0, c0 in zip(*np.nonzero(grid)):
        if lab[a0, c0]:
            continue
        n += 1
        stack = [(a0, c0)]
        lab[a0, c0] = n
        while stack:
            a, c = stack.pop()
            for da in (-1, 0, 1):
                for dc in (-1, 0, 1):
                    x, y = a + da, c + dc
                    if 0 <= x < grid.shape[0] and 0 <= y < grid.shape[1] and grid[x, y] and not lab[x, y]:
                        lab[x, y] = n
                        stack.append((x, y))
    return lab, n


def count_objects(grid: np.ndarray) -> int:
    """Number of connected groups of True cells (see label_objects)."""
    return label_objects(grid)[1]


# ============================================================================ end of sweep: ghosts and fine angle
# Spec: rapports/fin-balayage-spec.md. Everything below the Scanner glue is pure numpy (no hardware): the
# processing thread keeps, for every angle of the cycle, the per-read power of the useful band (cumulative sum)
# and the detections; at the sweep marker fb_compute groups the detections by range, marks the ghosts (sidelobes
# and flank of a stronger source at the same range), refines the angle of each source and picks one target.
FB_KEYS = ("fin_balayage", "fb_rtol", "fb_win", "fb_bound", "fb_margin", "fb_top", "fb_method", "fb_gate_m",
           "fb_gate_deg", "fb_keep_db", "fb_guard")
FB_BOUNDS = {"fb_rtol": (0.1, 1.0), "fb_win": (0.02, 0.2), "fb_bound": (0.0, 10.0), "fb_margin": (0.0, 10.0),
             "fb_top": (2.0, 12.0), "fb_gate_m": (0.2, 5.0), "fb_gate_deg": (1.0, 45.0), "fb_keep_db": (0.0, 20.0),
             "fb_guard": (0.5, 3.0)}
FB_METHODS = ("1.67", "1.5")
FB_BAND_HZ = 1000.0           # case energy = power summed over +-1 kHz around the group (the comb lines)
FB_SIGMA_FLOOR_DB = 0.3       # floor of the read dispersion (dB): no division by zero, no infinite weight
FB_TRACK_TTL_S = 10.0         # a track not confirmed for this long is forgotten
FB_GUARD_STEPS = 1.0          # default of the "fb_guard" setting (spec: 1; 2 gives a mean error of 0.32 deg instead of 1.07 in simulation, see rapport)
FB_MAX_READS = GAIN_LIMITS["avg_reads"][1]
FB_MAX_SOURCES = 32
FB_MAX_GHOSTS = 400
FB_AVERT = ("Pondération « {t} » : la méthode (fenêtres de lobes, bornes) suit le diagramme théorique de cette "
            "pondération, mais elle n'est validée qu'en Uniforme (lobes structurels à -13 dB). Avec une pondération "
            "plus basse, les lobes dus aux erreurs de calibration (vers -25 dB) dominent et des fantômes passeront.")
_FB_PATTERNS: dict = {}


def array_response(du: Any, weights: Any, d_over_lambda: float) -> np.ndarray:
    """Complex array factor (peak = 1 at du = 0) of a line of elements weighted in amplitude, as a function of
    du = sin(theta_s) - sin(theta_t) (the phase step between elements is 2 pi (d / lambda) du)."""
    w = np.asarray(weights, float)
    w = w / w.sum()
    pos = np.arange(len(w)) - (len(w) - 1) / 2
    du = np.atleast_1d(np.asarray(du, float))
    return np.exp(2j * np.pi * d_over_lambda * np.outer(du, pos)) @ w


def fb_pattern(weights: Any, d_over_lambda: float, umax: float = 1.8, step: float = 2e-4) -> SimpleNamespace:
    """Theoretical pattern of a weighting, searched numerically for du in [0, umax]: zeros, first zero
    (edge of the main-lobe flank) and sidelobe peaks (du, level in dB below the main lobe)."""
    key = (tuple(float(x) for x in weights), round(float(d_over_lambda), 5), round(float(umax), 3))
    hit = _FB_PATTERNS.get(key)
    if hit is not None:
        return hit
    u = np.arange(0.0, umax + step / 2, step)
    af = array_response(u, weights, d_over_lambda)
    w = np.asarray(weights, float)
    sym = bool(np.allclose(w, w[::-1]))
    f = af.real if sym else np.abs(af)   # symmetric weights: the factor is real, its zeros are sign changes
    if sym:
        k = np.flatnonzero(f[:-1] * f[1:] < 0)
        zeros = u[k] - f[k] * step / (f[k + 1] - f[k])
    else:
        k = np.flatnonzero((f[1:-1] <= f[:-2]) & (f[1:-1] < f[2:])) + 1
        zeros = u[k]
    zero1 = float(zeros[0]) if len(zeros) else float(umax)
    edges = np.concatenate([zeros, [umax]])
    lobes_u, lobes_db = [], []
    for a, b in zip(edges[:-1], edges[1:]):
        seg = np.flatnonzero((u >= a) & (u <= b))
        if len(seg) < 3:
            continue
        m = int(seg[np.argmax(np.abs(f[seg]))])
        if m == seg[-1] and b >= umax:   # still rising at the end of the range: not a peak
            continue
        lobes_u.append(float(u[m]))
        lobes_db.append(float(20 * np.log10(max(abs(f[m]), 1e-9))))
    pat = SimpleNamespace(zero1=zero1, zeros=zeros, lobes_u=np.array(lobes_u), lobes_db=np.array(lobes_db),
                          umax=float(umax))
    _FB_PATTERNS[key] = pat
    return pat


def fb_zone(pat: SimpleNamespace, du: float, win: float) -> tuple[str | None, float]:
    """Zone of |du| and the theoretical level (dB) of that zone's peak: "flanc" (main-lobe flank, peak = the main lobe,
    0 dB: the model is only an upper bound near the null), "lobeK" (peak +- win, level of the peak) or (None, 0)."""
    du = abs(float(du))
    if du < pat.zero1:
        return "flanc", 0.0
    if len(pat.lobes_u):
        k = int(np.argmin(np.abs(pat.lobes_u - du)))
        if abs(float(pat.lobes_u[k]) - du) <= win:
            return f"lobe{k + 1}", float(pat.lobes_db[k])
    return None, 0.0


def fb_fine_angle(ang: np.ndarray, y: np.ndarray, sigma: np.ndarray | None, pmax: int, half_u: float,
                  top: float, step: float, allowed: np.ndarray | None = None,
                  guard: float = FB_GUARD_STEPS) -> tuple[float, bool, int]:
    """Fine angle of a source (spec 5). ang: angles (deg) of the visited beams, y: their level (dB, median of
    the reads or dB of the mean), sigma: dispersion of the reads (dB) or None (simple parabola), pmax: index of
    the strongest beam; allowed: beams that may be fitted (None = all). Weighted least-squares parabola y = a u^2 + b u + c in u = sin(theta) on the beams within
    top dB of the maximum (detected or not) and inside the main-lobe flank. Guard rails: a >= 0 (no vertex), fewer
    than 3 points, vertex further than FB_GUARD_STEPS steps from the strongest beam: the strongest beam's angle is
    kept and the angle is flagged unreliable; so is a vertex without points on both sides (the fitted beams reach
    the first or last visited angle: edge of the scan or of the band, the lobe is cut).
    Returns (angle, reliable, number of points)."""
    a_beam = float(ang[pmax])
    u = np.sin(np.radians(ang))
    ok_sel = (np.abs(u - u[pmax]) < half_u) & (y >= y[pmax] - top)
    if allowed is not None:
        ok_sel &= allowed
        ok_sel[pmax] = True
    sel = np.flatnonzero(ok_sel)
    n = len(sel)
    if n < 3:
        return a_beam, False, n
    x = u[sel] - u[pmax]
    wts = np.ones(n) if sigma is None else 1.0 / np.maximum(sigma[sel], FB_SIGMA_FLOOR_DB)
    sw = np.sqrt(wts)
    design = np.stack([x * x, x, np.ones(n)], axis=1)
    coef = np.linalg.lstsq(design * sw[:, None], y[sel] * sw, rcond=None)[0]
    a, b = float(coef[0]), float(coef[1])
    if not (np.isfinite(a) and np.isfinite(b)) or a > -1e-3:   # a is in dB per u^2: a real beam has a ~ -500
        return a_beam, False, n
    us = float(u[pmax]) - b / (2 * a)
    if abs(us) >= 1.0:
        return a_beam, False, n
    th = float(np.degrees(np.arcsin(us)))
    if abs(th - a_beam) > step * guard:
        return a_beam, False, n
    xs = us - float(u[pmax])
    inside = bool(x.min() < xs < x.max()) and sel[0] > 0 and sel[-1] < len(ang) - 1
    return th, inside, n


def fb_make_record(mags: Any, p_bg: np.ndarray | None, grid: Any, targets: list, noise: np.ndarray,
                   floor: float) -> dict:
    """What the processing thread keeps for one angle: the power of EACH read on the useful band, as a cumulative
    sum (the energy of a case is then a difference of two values), and the detections.

    Power = |X|^2 minus the background power with the same subtraction as _process (clipped at 0), WITHOUT the
    median(bg^2) floor that _process adds to every bin for the CFAR: summed over ~14 bins it would add 14 floors.
    noise: CFAR noise estimate per FFT bin (power per bin, smoothed spectrum, floor included when a background
    is used: it is removed here, limited to 90 %). floor: median(bg^2), 0 without background."""
    b = grid.bins
    pr = np.asarray([m[b] for m in mags]) ** 2
    if p_bg is not None:
        pr = np.maximum(pr - p_bg[b], 0.0)
    cs = np.zeros((pr.shape[0], len(b) + 1))
    np.cumsum(pr, axis=1, out=cs[:, 1:])
    bin_hz = float(grid.freq[1] - grid.freq[0])
    f0 = float(grid.freq[b[0]])
    med_noise = float(np.nanmedian(noise[b])) if np.any(np.isfinite(noise[b])) else 1e-30
    dets = []
    for t in targets:
        j = int(np.clip(round((t.freq - f0) / bin_hz), 0, len(b) - 1))
        nz = float(noise[b[j]])
        if not np.isfinite(nz):
            nz = med_noise
        dets.append((float(t.range_m), float(t.level_db), j, max(nz - floor, 0.1 * nz, 1e-30)))
    return {"cs": cs, "dets": dets}


def fb_compute(angles: np.ndarray, vis: np.ndarray, dets: list, cs: np.ndarray, hw: int, p: dict,
               pat: SimpleNamespace, track: dict | None = None, now: float = 0.0,
               method: str | None = None) -> tuple[dict, dict | None]:
    """Spec 3 to 7 for one cycle. angles: all angles of the grid (deg); vis: angles visited in this cycle;
    dets[i]: [(r, level_db, bin, noise)] of angle i; cs[i]: reads x (bins + 1) cumulative power (NaN padded);
    hw: half-width of a case in bins; p: settings (fb_*, scan_step, taper); pat: pattern of the active weighting;
    track: previous track {r, a, t} or None. Returns (the "cibles" event, the new track)."""
    angles = np.asarray(angles, float)
    idx = np.flatnonzero(vis)
    nv = len(idx)
    step = float(p.get("scan_step", 2.0))
    ev: dict[str, Any] = {"taper": p.get("taper"), "methode": None, "pas": step, "n_angles": int(nv),
                          "sources": [], "fantomes": [], "choix": None, "piste": False,
                          "avert": FB_AVERT.format(t=p.get("taper")) if p.get("taper") != "Uniforme" else None}
    if nv == 0:
        ev["methode"] = str(p.get("fb_method", "1.67"))
        return ev, track
    ang_v = angles[idx]
    u_v = np.sin(np.radians(ang_v))
    nb = cs.shape[2] - 1
    rtol, win = float(p["fb_rtol"]), float(p["fb_win"])
    bound, margin, top = float(p["fb_bound"]), float(p["fb_margin"]), float(p["fb_top"])
    n_reads = np.sum(np.isfinite(cs[idx, :, 1]), axis=1)
    method = str(method or p.get("fb_method", "1.67"))
    if method == "1.67" and (n_reads.min() < 2):
        method = "1.5"   # one read per beam: no median, no dispersion
    ev["methode"] = method
    # --- detections of the visited beams, strongest first, grouped by range (greedy: the strongest ungrouped
    # detection opens a group, every ungrouped detection within rtol of its range joins it)
    rows = [(int(np.searchsorted(idx, i)), r, db, j, nz) for i in idx for (r, db, j, nz) in dets[i]]
    srcs: list[dict] = []
    ghosts: list[dict] = []
    if rows:
        pos_d, r_d, db_d, j_d, nz_d = (np.array(c) for c in zip(*rows))
        pos_d = pos_d.astype(int)
        j_d = j_d.astype(int)
        free = np.ones(len(rows), bool)
        for k in np.argsort(-db_d, kind="stable"):
            if not free[k]:
                continue
            grp = free & (np.abs(r_d - r_d[k]) <= rtol)
            free &= ~grp
            m = np.flatnonzero(grp)
            lo, hi = max(int(j_d[k]) - hw, 0), min(int(j_d[k]) + hw, nb - 1)
            ek = cs[idx, :, hi + 1] - cs[idx, :, lo]   # visited beams x reads: energy of the case, per read
            with np.errstate(invalid="ignore"):
                e_db = 10 * np.log10(np.maximum(np.nanmean(ek, axis=1), 1e-30))
                v_db = 10 * np.log10(np.maximum(ek, 1e-30))
            if method == "1.67":
                y = np.nanmedian(v_db, axis=1)
                dev = v_db - np.nanmean(v_db, axis=1)[:, None]
                sig = np.sqrt(np.nansum(dev * dev, axis=1) / np.maximum(n_reads - 1, 1))
            else:
                y, sig = e_db, None
            # one candidate per beam: its strongest detection of the group
            best: dict[int, int] = {}
            for q in m:
                c = int(pos_d[q])
                if c not in best or db_d[q] > db_d[best[c]]:
                    best[c] = int(q)
            cand = sorted(best, key=lambda c: -e_db[c])
            done: set[int] = set()
            blocked = np.zeros(nv, bool)   # beams already explained: flank of a source of this group, or a ghost
            for c in cand:
                if c in done:
                    continue
                # source = the strongest unmarked candidate; its reference beam is the strongest unexplained beam of
                # the flank around it (detected or not, median level), never a beam of another source or a ghost
                reg_m = (np.abs(u_v - u_v[c]) < pat.zero1) & ~blocked
                reg_m[c] = True
                reg = np.flatnonzero(reg_m)
                pm = int(reg[np.argmax(y[reg])])
                a_fin, ok, npts = fb_fine_angle(ang_v, y, sig, pm, pat.zero1, top, step, allowed=~blocked,
                                                        guard=float(p.get("fb_guard", FB_GUARD_STEPS)))
                done.add(pm)   # the candidate itself, if it is not the strongest beam, is marked below (flank)
                A = float(e_db[pm])
                q = best.get(pm, best[c])
                noise_box = float(nz_d[q]) * (hi - lo + 1)
                srcs.append({"r": float(r_d[q]), "a_fin": a_fin, "a_faisceau": float(ang_v[pm]), "db": A,
                             "snr": A - 10 * float(np.log10(max(noise_box, 1e-30))), "fiable": bool(ok),
                             "n_pts": int(npts), "fantomes": 0})
                s_id = len(srcs) - 1
                u_t = float(np.sin(np.radians(a_fin)))
                blocked |= np.abs(u_v - u_t) < pat.zero1
                blocked[pm] = True
                for c2 in cand:
                    if c2 in done:
                        continue
                    zone, lvl = fb_zone(pat, u_v[c2] - u_t, win)
                    if zone is not None and e_db[c2] <= A + lvl + bound + margin:
                        done.add(c2)   # a ghost never opens windows of its own
                        blocked[c2] = True
                        q2 = best[c2]
                        ghosts.append({"r": float(r_d[q2]), "a": float(ang_v[c2]), "db": float(e_db[c2]),
                                       "source_idx": s_id, "zone": zone})
                        srcs[s_id]["fantomes"] += 1
    # --- sources sorted by level, ghosts re-indexed
    order = sorted(range(len(srcs)), key=lambda s: -srcs[s]["db"])[:FB_MAX_SOURCES]
    remap = {old: new for new, old in enumerate(order)}
    sources = [srcs[o] for o in order]
    gh = [{**g, "source_idx": remap[g["source_idx"]]} for g in ghosts if g["source_idx"] in remap][:FB_MAX_GHOSTS]
    # --- choice with the track gate
    choix, piste = None, False
    if sources:
        choix = 0
        if track is not None and now - track.get("t", -1e9) <= FB_TRACK_TTL_S:
            inside = [k for k, s in enumerate(sources)
                      if abs(s["r"] - track["r"]) <= float(p["fb_gate_m"])
                      and abs(s["a_fin"] - track["a"]) <= float(p["fb_gate_deg"])]
            if inside:
                kin = max(inside, key=lambda k: sources[k]["db"])
                if sources[0]["db"] - sources[kin]["db"] <= float(p["fb_keep_db"]):
                    choix, piste = kin, True
        track = {"r": sources[choix]["r"], "a": sources[choix]["a_fin"], "t": now}
    ev["sources"] = [{"r": round(s["r"], 3), "a_fin": round(s["a_fin"], 2), "a_faisceau": round(s["a_faisceau"], 2),
                      "db": round(s["db"], 1), "snr": round(s["snr"], 1), "fiable": s["fiable"],
                      "n_pts": s["n_pts"], "fantomes": s["fantomes"]} for s in sources]
    ev["fantomes"] = [{"r": round(g["r"], 3), "a": round(g["a"], 2), "db": round(g["db"], 1),
                       "source_idx": g["source_idx"], "zone": g["zone"]} for g in gh]
    ev["choix"], ev["piste"] = choix, piste
    return ev, track


def fb_pattern_for(s: dict, angles: np.ndarray) -> SimpleNamespace:
    """Pattern of the active weighting (amplitude = code / 127, 8 elements, d = 14 mm, wavelength at the RF
    centre sources/phaser.py uses for pointing), searched over the range of du this scan can produce."""
    rf_center = core.output_freq + float(s["bw_mhz"]) * 1e6 / 2 - core.center_freq
    d_over_lambda = core.ELEMENT_SPACING * rf_center / core.C
    sn = np.sin(np.radians(np.asarray(angles, float)))
    umax = min(2.0, float(sn.max() - sn.min()) + 0.1) if len(sn) else 1.8
    return fb_pattern([c / 127.0 for c in TAPERS[s["taper"]]], d_over_lambda, max(umax, 0.5))


def point_windows(angles: np.ndarray, cell_r: np.ndarray, points: list, tol_r: float, tol_a: float) -> np.ndarray:
    """points x angles x range cells: True where a cell is within the tolerance of a known point
    (points: [(r_m, angle_deg)], same angle convention as the scan, > 0 = left)."""
    A = np.asarray(angles, float)[:, None]
    R = np.asarray(cell_r, float)[None, :]
    return np.array([(np.abs(A - a) <= tol_a) & (np.abs(R - r) <= tol_r) for r, a in points], bool).reshape(
        len(points), len(A), R.shape[1])


def match_points(det: np.ndarray, wins: np.ndarray) -> tuple[np.ndarray, int]:
    """Known points against one detection grid (angles x cells). Returns (found per point, number
    of false objects).

    A group matches when at least half of its cells lie inside the points' windows: at a very low
    bias everything merges into one huge blob that touches every window, and that blob must not
    count as "all points found, nothing false" (rapport 02, trial 1). A group that matches no
    point is a false object."""
    lab, n = label_objects(det)
    if n == 0:
        return np.zeros(len(wins), bool), 0
    size = np.bincount(lab.ravel(), minlength=n + 1)
    union = wins.any(axis=0) if len(wins) else np.zeros(det.shape, bool)
    inside = np.bincount(lab[union], minlength=n + 1)
    compact = inside * 2 >= size
    touched = np.zeros(n + 1, bool)
    found = np.zeros(len(wins), bool)
    for j, w in enumerate(wins):
        ls = np.unique(lab[w])
        ls = ls[(ls > 0) & compact[ls]]
        touched[ls] = True
        found[j] = len(ls) > 0
    false = int(np.count_nonzero(~touched[1:]))
    return found, false


def point_diag(cm: np.ndarray, wins: np.ndarray, j: int, w2: np.ndarray, cell_r: np.ndarray,
               angles: np.ndarray, biases: np.ndarray) -> str:
    """Why known point j is (not) found on one sweep, for the autocal log: its best peak in its window,
    the group that peak belongs to just under its level (match_points wants half the group inside the
    windows), the highest bias at which it counts, and a stronger peak within twice the tolerance."""
    w = wins[j]
    zone = np.where(w, cm, 0.0)
    v = float(zone.max())
    if v <= 0:
        txt = "aucun pic dans la zone"
    else:
        ai, ci = np.unravel_index(int(np.argmax(zone)), zone.shape)
        txt = f"pic dans la zone {10 * np.log10(v):.1f} dB à {cell_r[ci]:.2f} m {float(angles[ai]):+g}°"
        lab2, _ = label_objects(cm > v * 10 ** (-0.05))  # 0.5 dB under the peak: the group it sits in
        g = lab2[ai, ci]
        size = int(np.count_nonzero(lab2 == g))
        inside = int(np.count_nonzero((lab2 == g) & wins.any(axis=0)))
        txt += (f" ; juste sous ce niveau son groupe fait {size} case(s) dont {inside} dans les zones"
                + (" (compté)" if inside * 2 >= size else " (pas compté : il en faut la moitié)"))
    ok = [float(b) for b in biases if match_points(cm > 10 ** (b / 10), wins)[0][j]]
    txt += f" ; compté de {min(ok):g} à {max(ok):g} dB de biais" if ok else " ; compté à aucun biais"
    near = np.where(w2 & ~w, cm, 0.0)
    vn = float(near.max())
    if vn > v:
        ai, ci = np.unravel_index(int(np.argmax(near)), near.shape)
        txt += f" ; plus fort hors zone (à 2× la tolérance) : {10 * np.log10(vn):.1f} dB à {cell_r[ci]:.2f} m {float(angles[ai]):+g}°"
    return txt


def point_errors(cell_max: np.ndarray, wins: np.ndarray, biases: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """For each CFAR bias, one sweep: error = missed points * AUTOCAL_MISS + false objects,
    and the found mask (biases x points)."""
    err = np.zeros(len(biases))
    found = np.zeros((len(biases), len(wins)), bool)
    for k, b in enumerate(biases):
        f, false = match_points(cell_max > 10 ** (b / 10), wins)
        found[k] = f
        err[k] = (len(wins) - int(f.sum())) * AUTOCAL_MISS + false
    return err, found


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
    return choose_bias_err(err, counts, biases)[:3]


def choose_bias_err(err: np.ndarray, counts: np.ndarray, biases: np.ndarray) -> tuple[float, float, float, int, int]:
    """err, counts: sweeps x biases. The worst sweep decides; the middle of the longest run of
    biases with the smallest worst error wins. Returns (bias, run width in dB, error, run start
    index, run end index)."""
    err = np.array(err, float)
    # below the bias where a sweep shows the most objects, detections start to merge into a
    # few huge blobs (at a very low bias everything is one object): never go there
    # (a sweep with no object at all has no blob: it sets no floor, else its max 0 would sit at the top bias)
    floor = max([int(np.flatnonzero(c == c.max())[-1]) for c in counts if c.max() > 0] or [0])
    err[:, :floor] = 10**9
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
    return float(biases[(a + b) // 2]), float(biases[b] - biases[a] + step), float(best), a, b


def _same(a: Any, b: Any) -> bool:
    """Same setting value (12 == 12.0)."""
    try:
        return abs(float(a) - float(b)) < 1e-9
    except (TypeError, ValueError):
        return a == b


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
        self.autocal_cmd: tuple[int, int, Any] | None = None
        self.settle_cmd = False
        self.lock = threading.Lock()
        self.stop_flag = threading.Event()
        self.msg = "démarrage"
        self.ac: dict[str, Any] | None = None  # autocal in progress: progress / debug log (SSE "acprog")
        self.sg_sweeps = 0  # sweeps taken by the last _settle_gain
        self.active_steer = steer
        self.loaded = -1  # beam index currently in the ADAR1000s (-1: unknown)
        self.t_steer = 0.0  # ms taken by the last beam change (reported with the step it points for)
        # --- pipeline: hardware thread (this one) -> bounded queue -> processing thread
        self.q: queue.Queue = queue.Queue(maxsize=PIPE_DEPTH)
        self.proc = threading.Thread(target=self._proc_loop, daemon=True, name="processing")
        self.pub_lock = threading.Lock()  # generation check + publish (processing) vs generation bump (hardware)
        self.gen = 0       # grid / buffer size / background generation: older items are dropped
        self.gain_gen = 0  # RX/TX gain epoch: ADC peaks of older epochs are ignored
        self.adc_lock = threading.Lock()
        self.adc_max, self.adc_n = -200.0, 0  # ADC peak seen by the processing thread since the last auto gain decision
        self.bgs = BgState()
        # --- scan cycle (hardware thread only, except hits)
        self.plan: list[tuple[int, str]] | None = None  # (angle index, pass) still to do in this cycle
        self.pos = 0
        self.phase = "full"          # "full" | "coarse" | "fine"
        self.cycle_mode = "full"     # mode of the current cycle ("adaptive" falls back to "full" while a background records)
        self.coarse: list[int] = []
        self.k_fine = 1
        self.n_coarse = self.n_fine = 0
        self.hits: dict[int, bool] = {}  # coarse angle index -> detection in [min_range, max_range] (processing thread)
        self.hits_lock = threading.Lock()
        # aim mode: followed target ({center, r, db, miss}) or None (full search); best detection of each
        # step of the current cycle (cycle id, score, angle, r, db), filled by the processing thread
        self.aim: dict[str, float] | None = None
        self.aim_cycle = 0
        self.aim_hits: list[tuple[int, float, float, float, float]] = []
        # --- end of sweep: per-angle data of the current cycle (filled by the processing thread), track
        self.fb_lock = threading.Lock()
        self.fb: dict[str, Any] | None = None   # {gen, cyc, grid, cs, vis, dets, hw}; reset at every marker / gen / cycle change
        self.fb_track: dict | None = None        # {r, a, t} of the chosen source
        self.fb_cycle = 0                        # id of the scan cycle being planned (hardware thread)
        self.fb_epoch = 0                        # bumped when fin_balayage is switched off: queued results are dropped
        self.config_file = CONFIG_FILE
        self.recorder: Recorder | None = None  # --record: raw IQ of every step
        self.fixed: dict[str, Any] = {}  # --rejeu: settings frozen by the recording (REPLAY_ACQ_KEYS), key -> value
        self.config_lock = threading.Lock()
        self.force_config = False  # publish a config event after the next pending changes (a loaded config)
        # --- diagnostics (read by diag.Watchdog)
        self.hw_where: tuple[str, float] = ("démarrage", time.monotonic())  # what the hardware thread is doing, since when
        self.proc_t = time.monotonic()  # last item finished by the processing thread
        self.sweep_end_t = time.monotonic()  # last sweep finished
        self.diag_stats: dict[str, Any] = {"n": 0, "rx_sum": 0.0, "rx_max": 0.0, "sweeps": 0, "sweep_s": None}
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
                # configurations saved before n_samples / scan_mode / coarse_step / aim_* / fin_balayage + fb_* existed: defaults
                err = self.update({**{k: DEFAULTS[k] for k in ("n_samples", "scan_mode", "coarse_step", "aim_width",
                                                               "aim_persist", "range_corr") + FB_KEYS},
                                   **{k: v for k, v in cfg.items() if k in DEFAULTS and k not in CONFIG_SKIP}},
                                  keep_fixed=True)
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
    def update(self, changes: dict, keep_fixed: bool = False) -> str | None:
        """Queue setting changes. --rejeu: a setting of the measurement (self.fixed) cannot change; the same value
        passes, another one is refused (keep_fixed: dropped silently, for a loaded configuration)."""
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
                elif k == "fb_method":
                    if str(v) not in FB_METHODS:
                        return f"méthode d'angle fin inconnue : {v} (1.67 ou 1.5)"
                    clean[k] = str(v)
                elif k == "scan_mode":
                    if v not in SCAN_MODES:
                        return f"mode de balayage inconnu : {v}"
                    clean[k] = v
                elif isinstance(DEFAULTS[k], int):
                    clean[k] = int(v)
                else:
                    clean[k] = float(v)
            except (TypeError, ValueError):
                return f"valeur invalide pour {k} : {v!r}"
        fixed = getattr(self, "fixed", {})  # (tests build a bare Scanner)
        moved = [k for k in clean if k in fixed and not _same(clean[k], fixed[k])]
        if moved and not keep_fixed:
            return ("figé par l'enregistrement (rejeu) : " + ", ".join(f"{k} = {fixed[k]}" for k in moved))
        for k in moved:
            del clean[k]
        if "bw_mhz" in clean and not 100 <= clean["bw_mhz"] <= 500:
            return "bande hors de 100..500 MHz"
        for k in ("bscan_lo", "bscan_hi"):
            if k in clean and not -150 <= clean[k] <= 100:
                return f"{k} hors de -150..100 dB"
        if "range_corr" in clean and not -3 <= clean["range_corr"] <= 5:
            return "correction de distance hors de -3..5 m"
        if "scan_step" in clean and clean["scan_step"] <= 0:
            return "pas nul"
        if "n_samples" in clean and clean["n_samples"] not in N_SAMPLES_CHOICES:
            return f"n_samples doit valoir {', '.join(map(str, N_SAMPLES_CHOICES))}"
        if "coarse_step" in clean and not 0 < clean["coarse_step"] <= 60:
            return "coarse_step hors de 0..60 degrés"
        if "aim_width" in clean and not 2 <= clean["aim_width"] <= 120:
            return "précision (aim_width) hors de 2..120 degrés"
        if "aim_persist" in clean and not 1 <= clean["aim_persist"] <= 50:
            return "persistance (aim_persist) hors de 1..50 balayages"
        for k, (lo, hi) in GAIN_LIMITS.items():
            if k in clean and not lo <= clean[k] <= hi:
                return f"{k} hors de {lo}..{hi}"
        for k, (lo, hi) in FB_BOUNDS.items():
            if k in clean and not lo <= clean[k] <= hi:
                return f"{k} hors de {lo:g}..{hi:g}"
        with self.lock:
            self.pending.update(clean)
        return None

    def background_from(self, seq: Any) -> str | None:
        """--rejeu: background = mean spectrum, angle by angle, of every sweep of a recorded sequence (an empty
        field, e.g. « a vide »), instead of one sweep recorded with the button. Same use as a recorded background
        (apply_bg); MTI on: MTI profiles, as a background recorded in MTI mode."""
        sdr = self.radar.sdr
        if not hasattr(sdr, "iter_sweeps"):
            return "fond d'une séquence : seulement en rejeu"
        s, grid = dict(self.settings), self.grid
        if proc_mode(s) == "coherent":
            return self._coherent_background_from(seq, s, grid)
        mti = bool(s.get("mti"))
        acc = np.zeros((len(grid.angles), grid.n_samples))
        cnt = np.zeros(len(grid.angles))
        n_sw = 0
        try:
            for ang, iq in sdr.iter_sweeps(str(seq or "")):
                n_sw += 1
                for i, a in enumerate(grid.angles):
                    j = int(np.argmin(np.abs(ang - a)))
                    if abs(float(ang[j]) - float(a)) > 1e-6:
                        continue  # incomplete sweep (start / end of a background capture)
                    for x in iq[j]:
                        x = x.astype(np.float64)
                        raw = [[x[0, :, 0] + 1j * x[0, :, 1], x[1, :, 0] + 1j * x[1, :, 1]]]
                        if mti:
                            _, mag, _ = mti_reads(raw, self.radar, grid, float(s.get("mti_notch", 0.5)))
                        else:
                            _, mag, _ = mag_reads(raw)
                        acc[i] += mag
                        cnt[i] += 1
        except ValueError as e:
            return str(e)
        if not n_sw or (cnt == 0).any():
            return f"séquence {seq} : pas de balayage complet pour le fond"
        with self.pub_lock:
            self.bgs = BgState(acc / cnt[:, None], mti=mti)
            self.gen += 1
        self._status(f"fond : moyenne de la séquence {seq} ({n_sw} balayages{', MTI' if mti else ''})")
        sdr.refresh()
        return None

    def _coherent_background_from(self, seq: Any, s: dict, grid: Any) -> str | None:
        """Coherent background from every sweep of a recorded sequence: complex mean + fluctuation per angle."""
        sdr = self.radar.sdr
        p = coh_params(self.radar)
        acc: list = [[] for _ in grid.angles]
        n_sw = 0
        try:
            for ang, iq in sdr.iter_sweeps(str(seq or "")):
                n_sw += 1
                for i, a in enumerate(grid.angles):
                    j = int(np.argmin(np.abs(ang - a)))
                    if abs(float(ang[j]) - float(a)) > 1e-6:
                        continue
                    for x in iq[j]:
                        x = x.astype(np.float64)
                        try:
                            acc[i].append(cohmod.profil(x[0, :, 0] + 1j * x[0, :, 1] + x[1, :, 0] + 1j * x[1, :, 1], p)[0])
                        except ValueError:
                            pass
        except ValueError as e:
            return str(e)
        if not n_sw or any(len(v) < 2 for v in acc):
            return f"séquence {seq} : pas assez de balayages complets pour le fond cohérent"
        fond = cohmod.Fond(acc, p, float(s["max_range"]))
        with self.pub_lock:
            self.bgs = BgState(kind="coherent", coh=fond)
            self.gen += 1
        self._status(f"fond cohérent : séquence {seq} ({n_sw} balayages)")
        sdr.refresh()
        return None

    def background(self, action: str) -> str | None:
        if action not in ("record", "clear"):
            return "action inconnue"
        with self.lock:
            self.bg_cmd = action
        return None

    def settle_test(self) -> str | None:
        """Ask the hardware thread for the "is the first buffer after a beam change fresh?" test."""
        with self.lock:
            self.settle_cmd = True
        return None

    def autocal(self, lo: Any = None, hi: Any = None, points: Any = None, tol_r: Any = None,
                tol_a: Any = None) -> str | None:
        """points = None: lo..hi objects per sweep (old mode). points = [{r, a}, ...]: known
        targets (m, deg, > 0 = left) that must be seen, with as few other objects as possible
        (an empty list = empty scene: no object at all)."""
        try:
            lo = AUTOCAL_TARGET[0] if lo is None else int(lo)
            hi = AUTOCAL_TARGET[1] if hi is None else int(hi)
        except (TypeError, ValueError):
            return "nombre d'objets invalide"
        if not 0 <= lo <= hi:
            return "il faut 0 <= min <= max"
        pts = None
        if points is None and self.settings.get("mti"):
            points = []  # MTI: the scene is calibrated empty (moving leaves only): no detection at all
        if points is not None:
            try:
                pts = [(float(p["r"]), float(p["a"])) for p in points]
                tr = AUTOCAL_TOL_R if tol_r is None else float(tol_r)
                ta = AUTOCAL_TOL_A if tol_a is None else float(tol_a)
            except (TypeError, ValueError, KeyError):
                return "points invalides : il faut [{r: distance en m, a: angle en degrés}, ...]"
            if len(pts) > AUTOCAL_MAX_POINTS:
                return f"au plus {AUTOCAL_MAX_POINTS} points"
            if not (0.2 <= tr <= 5 and 1 <= ta <= 60):
                return "tolérances hors limites (r : 0,2 à 5 m, θ : 1 à 60°)"
            s = self.settings
            a_lo, a_hi = sorted((float(s["scan_start"]), float(s["scan_stop"])))
            for k, (r, a) in enumerate(pts, 1):
                if not float(s["min_range"]) <= r <= float(s["max_range"]):
                    return f"point {k} : {r:g} m hors de la portée {s['min_range']:g}–{s['max_range']:g} m"
                if not a_lo - ta <= a <= a_hi + ta:
                    return f"point {k} : {a:g}° hors du balayage {a_lo:g}…{a_hi:g}°"
            pts = (pts, tr, ta)
        with self.lock:
            self.autocal_cmd = (lo, hi, pts)
        return None

    # ---------------------------------------------------------------- radar thread
    def _status(self, msg: str | None = None) -> None:
        if msg is not None:
            self.msg = msg
            print(msg, flush=True)
        self.hub.publish("status", {
            "msg": self.msg, "background": self.bgs.arr is not None and not self.bgs.recording,
            "recording_bg": self.bgs.recording, "paused": bool(self.settings["paused"]),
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
        if self.bgs.arr is not None:
            self._drop_bg()
        return True

    def _settle_gain(self, max_iter: int = 5) -> float:
        """Sweeps (1 read per angle) until the ADC peak sits in AUTO_WINDOW_DBFS. A clipped
        peak reads too low, hence the loop. Returns the last peak."""
        peak = 0.0
        for it in range(max_iter):
            self.sg_sweeps = it + 1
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
        with self.adc_lock:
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
        with self.adc_lock:  # new gain epoch: the peaks of captures taken before it are meaningless
            self.gain_gen += 1
            self.adc_max, self.adc_n = -200.0, 0

    def _stare_index(self) -> int:
        return int(np.argmin(np.abs(self.angles - float(self.settings["stare_angle"]))))

    def _goto(self, i: int, seq: bool | None = None) -> None:
        """Load beam i (hardware thread). seq: the beams are visited in order, so a sequencer may
        be re-armed at beam 0 (full scan, autocal sweeps); default: yes in a full scan cycle,
        no in stare / adaptive / settle test (RamSteer then jumps by index)."""
        st = self.active_steer
        t0 = time.perf_counter()
        if seq is None:
            seq = not self.settings["stare"] and (self.cycle_mode == "full"
                                                  or (self.cycle_mode == "aim" and self.phase == "full"))
        if seq and i == 0:
            st.start_sweep()
        st.goto(i)
        self.loaded = i
        self.t_steer = (time.perf_counter() - t0) * 1e3

    def _cfar_bins(self, s: dict, n_samples: int) -> tuple[int, int, int]:
        """cfar_guard, cfar_ref, cfar_smooth are set in bins of a 4096-sample FFT: a longer buffer
        has proportionally narrower bins, so the same width in Hz is more bins."""
        k = n_samples / BASE_SAMPLES
        return int(round(int(s["cfar_guard"]) * k)), int(round(int(s["cfar_ref"]) * k)), int(round(int(s["cfar_smooth"]) * k))

    def _config(self) -> dict:
        g = self.grid
        return {
            "angles": [round(float(a), 3) for a in self.angles],
            "ranges": [round(float(r), 4) for r in g.ranges_disp],
            "decim": int(g.decim),  # bins per displayed point (profile / thr: max of each group)
            "n_samples": int(g.n_samples),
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

    def _bump_gen(self) -> None:
        """Invalidate every in-flight capture (grid, buffer size or background changed)."""
        with self.pub_lock:
            self.gen += 1

    def _drop_bg(self) -> None:
        """Forget the background (new gain, new grid...)."""
        with self.pub_lock:
            self.bgs = BgState()
            self.gen += 1

    def _drain(self) -> None:
        """Wait until the processing thread has finished everything queued so far."""
        while self.q.unfinished_tasks and not self.stop_flag.is_set() and self.proc.is_alive():
            time.sleep(0.001)

    def _submit(self, item: dict) -> None:
        """Queue an item for the processing thread. Blocks while the queue is full (that is the
        back-pressure: the radar never runs more than PIPE_DEPTH captures ahead)."""
        while not self.stop_flag.is_set():
            try:
                self.q.put(item, timeout=0.1)
                return
            except queue.Full:
                if not self.proc.is_alive():
                    raise RuntimeError("processing thread is dead")

    def _build_grid(self) -> None:
        s, r = self.settings, self.radar
        self._bump_gen()  # drop the in-flight captures of the old grid at once
        r.range_corr = float(s["range_corr"])
        if abs(r.bw / 1e6 - s["bw_mhz"]) > 1e-6:
            r.set_bw(s["bw_mhz"] * 1e6)
        n_samples = int(s["n_samples"])
        if r.n_samples != n_samples:
            r.set_n_samples(n_samples)
        if s["max_range"] > self._range_limit():
            s["max_range"] = self._range_limit()
            self._status(f"portée max ramenée à {s['max_range']} m (limite d'échantillonnage)")
        lo, hi = sorted((s["scan_start"], s["scan_stop"]))
        angles = np.arange(lo, hi + s["scan_step"] / 2, s["scan_step"])
        f_max = r.tone_freq + 2 * (s["max_range"] + r.range_offset) * r.slope / core.C
        f_search = r.tone_freq + 2 * (s["max_range"] + EDGE_MARGIN_M + r.range_offset) * r.slope / core.C
        freq = np.fft.fftshift(np.fft.fftfreq(n_samples, 1 / core.sample_rate))
        rng = r.to_range(freq)
        bins = np.flatnonzero((freq > r.tone_freq) & (freq <= f_max) & (rng >= 0))
        ranges = rng[bins]
        # SSE display: at most PROFILE_MAX_POINTS points, each the max of decim consecutive bins
        decim = max(1, -(-len(bins) // PROFILE_MAX_POINTS))
        starts = np.arange(0, len(bins), decim)
        sizes = np.diff(np.append(starts, len(bins)))
        self.grid = SimpleNamespace(
            angles=angles, n_samples=n_samples, freq=freq, bins=bins, ranges=ranges, bin_range=rng,
            f_search=f_search, decim=decim, starts=starts, ranges_disp=np.add.reduceat(ranges, starts) / sizes)
        self.angles, self.freq, self.bins, self.ranges, self.bin_range, self.f_search = angles, freq, bins, ranges, rng, f_search
        with self.pub_lock:
            self.bgs = BgState()
        self.plan = None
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
        with self.pub_lock:
            self.gen += 1
            self.hub.publish("config", self._config())
        self._status(note)

    def _apply_pending(self) -> None:
        with self.lock:
            changes, self.pending = self.pending, {}
            bg_cmd, self.bg_cmd = self.bg_cmd, None
            force, self.force_config = self.force_config, False
            settle, self.settle_cmd = self.settle_cmd, False
        if changes:
            grid = any(k in GRID_KEYS and changes[k] != self.settings[k] for k in changes)
            gains = any(k in ("rx_gain", "tx_gain") and changes[k] != self.settings[k] for k in changes)
            stare_changed = any(k in ("stare", "stare_angle") and changes[k] != self.settings[k] for k in changes)
            cycle = any(k in CYCLE_KEYS and changes[k] != self.settings[k] for k in changes)
            fb_off = bool(self.settings["fin_balayage"]) and not changes.get("fin_balayage", True)
            self.settings.update(changes)
            if fb_off:
                self._fin_off()
            if gains:
                self._apply_gains()
                if self.bgs.arr is not None and not grid:
                    self._drop_bg()
                    self._status("fond effacé : le gain a changé, il ne correspond plus")
            if (stare_changed and not self.settings["stare"]) or cycle:
                self.plan = None  # back to a fresh cycle from the first angle (re-arms the sequencer)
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
            self._at("autocal")
            try:
                self._run_autocal(*autocal)
            except Exception as e:  # noqa: BLE001  keep the radar running
                self._status(f"calibration auto en échec : {e!r}")
                self._ac_end(False, f"ERREUR : {e!r}")
            finally:
                if self.ac is not None and self.ac["running"]:
                    self._ac_end(False, "arrêtée sans résultat")
        if settle:
            self._at("test de fraîcheur")
            try:
                self._run_settle_test()
            except Exception as e:  # noqa: BLE001  keep the radar running
                self._status(f"test de fraîcheur en échec : {e!r}")
        if bg_cmd == "record" and self.settings["stare"]:
            self._status("fond : impossible en faisceau fixe (il faut un balayage)")
        elif bg_cmd == "record":
            with self.pub_lock:
                mode = proc_mode(self.settings)
                self.bgs = BgState(np.zeros((len(self.angles), self.radar.n_samples)), recording=True,
                                   mti=mode == "mti", kind=mode)
                self.gen += 1
            self.plan = None  # a background needs every angle: full cycle whatever scan_mode says
            if mode == "coherent":
                self._status(f"enregistrement du fond cohérent : {COH_BG_SWEEPS} balayages, scène vide")
            else:
                self._status("enregistrement du fond" + (" MTI (feuillage)" if mode == "mti" else "")
                             + " : un balayage, scène vide")
        elif bg_cmd == "clear":
            self._drop_bg()
            self._status("fond effacé")

    def _capture_sweep(self, reads: int) -> tuple[np.ndarray, float]:
        """One full sweep, power spectra (background subtracted if one is set) and ADC peak.
        Synchronous, in the hardware thread (autocal): no pipeline."""
        r, n = self.radar, len(self.angles)
        out = np.empty((n, r.n_samples))
        adc = -200.0
        bgs = self.bgs
        ac = self.ac
        nr = int(self.settings["settle_reads"]) + reads
        for i in range(n):
            t = time.monotonic()
            self._goto(i, seq=True)
            for _ in range(int(self.settings["settle_reads"])):
                r.sdr.rx()
            raw = read_raw(r, reads)
            mag, a = mag_and_peak(raw)
            mode = proc_mode(self.settings)
            if mode == "coherent":
                _, mag, _, _ = coherent_reads(raw, r, self.grid, bgs.coh if bgs.usable(self.settings) else None, i)
            elif mode == "mti":
                _, mag, _ = mti_reads(raw, r, self.grid, float(self.settings.get("mti_notch", 0.5)))
            adc = max(adc, a)
            if ac is not None and ac["running"]:
                ac["cap_s"] += time.monotonic() - t
                ac["cap_reads"] += nr
                ac["done_reads"] += nr
                self._ac_pub()
            if mode != "coherent" and bgs.usable(self.settings):
                out[i] = apply_bg(mag**2, bgs.arr[i], self.settings)
            else:
                out[i] = mag**2
        self.plan = None
        self.sweep_t0 = time.monotonic()
        return out, adc

    # ------------------------------------------------ autocal progress / debug log (SSE "acprog")
    def _ac_begin(self, lo: int, hi: int, pts: tuple | None) -> None:
        s = self.settings
        self.ac = {"running": True, "ok": None, "t0": time.monotonic(), "phase": "démarrage", "log": [],
                   "cap_s": 0.0, "cap_reads": 0, "done_reads": 0, "target_reads": 0, "sg": [],
                   "compute_s": AC_COMPUTE0, "t_pub": 0.0}
        n = len(self.angles)
        a0, a1 = (float(self.angles[0]), float(self.angles[-1])) if n else (0.0, 0.0)
        what = (f"{len(pts[0])} point(s) connu(s) ±{pts[1]:g} m ±{pts[2]:g}°" if pts is not None
                else f"viser {lo} à {hi} objets")
        self._ac_log(f"début : {what} ; {n} angles ({a0:+g}…{a1:+g}°), {int(s['settle_reads'])} lecture(s) jetée(s) "
                     f"+ {int(s['avg_reads'])} moyennée(s) par angle, tampon {self.radar.n_samples}")
        self._ac_log(f"avant : éléments {s['elem_gain']}, RX {s['rx_gain']} dB, TX {s['tx_gain']} dB, "
                     f"biais {s['cfar_bias']:g} dB, lissage {s['cfar_smooth']}, fond {'oui' if self.bgs.arr is not None else 'non'}")
        self._ac_mark(len(AUTOCAL_ELEM), False, AUTOCAL_SWEEPS)

    def _ac_mark(self, trials: int, mid_trial: bool, sweeps: int, final_settle: bool = True) -> None:
        """Re-estimate the rx() reads still to do. trials: gain trials not finished (mid_trial: the
        first of them has already settled its gains, only its measuring sweep is left)."""
        ac = self.ac
        if ac is None:
            return
        n, st = len(self.angles), int(self.settings["settle_reads"])
        r1, ra = n * (st + 1), n * (st + int(self.settings["avg_reads"]))
        sg = float(np.mean(ac["sg"])) if ac["sg"] else AC_SETTLE_SWEEPS0
        rem = trials * (sg * r1 + ra) - (sg * r1 if mid_trial and trials else 0)
        rem += (min(sg, 2.0) * r1 if final_settle else 0) + sweeps * ra
        ac["target_reads"] = ac["done_reads"] + rem
        self._ac_pub(True)

    def _ac_eta(self) -> float:
        ac = self.ac
        assert ac is not None
        t_read = ac["cap_s"] / ac["cap_reads"] if ac["cap_reads"] else AC_T_READ0
        return max(ac["target_reads"] - ac["done_reads"], 0) * t_read + ac["compute_s"]

    def _ac_pub(self, force: bool = False) -> None:
        ac = self.ac
        if ac is None:
            return
        now = time.monotonic()
        if not force and now - ac["t_pub"] < AC_PUB_S:
            return
        ac["t_pub"] = now
        el = now - ac["t0"]
        eta = self._ac_eta() if ac["running"] else 0.0
        self.hub.publish("acprog", {"running": ac["running"], "ok": ac["ok"], "phase": ac["phase"],
                                    "elapsed": round(el, 1), "eta": round(eta, 1),
                                    "frac": round(el / (el + eta), 3) if el + eta > 0 else 1.0, "log": ac["log"]})

    def _ac_log(self, line: str) -> None:
        ac = self.ac
        if ac is None:
            return
        ac["log"].append(f"{time.monotonic() - ac['t0']:5.1f} s  {line}")
        print("autocal |", line, flush=True)
        self._ac_pub(True)

    def _ac_phase(self, text: str) -> None:
        if self.ac is not None:
            self.ac["phase"] = text
        self._status(f"calibration auto : {text}")
        self._ac_pub(True)

    def _ac_end(self, ok: bool, line: str) -> None:
        ac = self.ac
        if ac is None or not ac["running"]:
            return
        ac["running"], ac["ok"] = False, ok
        ac["phase"] = "terminée" if ok else "en échec"
        self._ac_log(line)

    @staticmethod
    def _ac_curve(values: Any) -> str:
        """'3:41 6:20 …' for the biases of AC_BIAS_SHOW (values: one per AUTOCAL_BIAS)."""
        out = []
        for b in AC_BIAS_SHOW:
            k = int(np.argmin(np.abs(AUTOCAL_BIAS - b)))
            out.append(f"{b}:{values[k]}")
        return " ".join(out)

    def _run_autocal(self, lo: int, hi: int, pts: tuple | None = None) -> None:
        """Gain, then CFAR bias and smoothing so that every sweep shows lo..hi objects, or, with
        known points (pts = ([(r, angle)], tol_r, tol_a)), so that every point is seen on every
        sweep with as few other objects as possible."""
        s = self.settings
        t0 = time.monotonic()
        before = {k: s[k] for k in ("elem_gain", "rx_gain", "tx_gain", "cfar_bias", "cfar_smooth")}
        self._ac_begin(lo, hi, pts)
        self._drain()  # synchronous: nothing from the pipeline may still be in flight
        if s["stare"]:
            s["stare"] = False
        guard, ref, _ = self._cfar_bins(s, self.radar.n_samples)  # cfar_* are in 4096-sample bins
        scale = self.radar.n_samples / BASE_SAMPLES
        keep = self.ranges >= s["min_range"]
        bins = self.bins[keep]
        cells = ((self.ranges[keep] - s["min_range"]) / OBJ_CELL_M).astype(int)
        n_cells = int(cells.max()) + 1 if len(cells) else 1
        wins = None
        if pts is not None:
            points, tol_r, tol_a = pts
            cell_r = s["min_range"] + (np.arange(n_cells) + 0.5) * OBJ_CELL_M
            wins = point_windows(self.angles, cell_r, points, tol_r, tol_a)
            empty = [k + 1 for k, w in enumerate(wins) if not w.any()]
            if empty:
                self._status(f"calibration sur points : point(s) {empty} hors de la grille angle × distance")
                self._ac_end(False, f"point(s) {empty} hors de la grille angle × distance : rien changé")
                return
        # 1. hardware gains. For each ADAR1000 code: RX/TX so the ADC peak sits near
        #    AUTO_TARGET_DBFS, then the contrast of the best cells over the CFAR noise. The
        #    highest code within AUTOCAL_ELEM_TOL_DB of the best contrast wins (more gain early
        #    in the chain = lower noise figure; ties go to it).
        trials = []
        mti = bool(s.get("mti"))  # MTI: gains kept (a gain change would erase the recorded background)
        for ti, g in enumerate(() if mti else AUTOCAL_ELEM):
            self._ac_phase(f"gain éléments {g} ({ti + 1}/{len(AUTOCAL_ELEM)}) : réglage RX/TX")
            self._ac_mark(len(AUTOCAL_ELEM) - ti, False, AUTOCAL_SWEEPS)
            if s["elem_gain"] != g:
                s["elem_gain"] = g
                self._build_grid()
            s["tx_gain"] = GAIN_LIMITS["tx_gain"][1]  # start from full TX: lowered only if RX can't absorb it
            self._apply_gains()
            peak = self._settle_gain()
            assert self.ac is not None
            self.ac["sg"].append(self.sg_sweeps)
            self._ac_phase(f"gain éléments {g} ({ti + 1}/{len(AUTOCAL_ELEM)}) : mesure du contraste")
            self._ac_mark(len(AUTOCAL_ELEM) - ti, True, AUTOCAL_SWEEPS)
            p, _ = self._capture_sweep(int(s["avg_reads"]))
            ratio = cell_ratios(p, bins, cells, n_cells, 0, guard, ref, bool(s["cfar_smallest"]))
            if wins is not None and len(wins):  # the weakest known point decides
                per = [10 * np.log10(max(float(ratio[w].max()), 1e-12)) for w in wins]
                contrast = float(min(per))
                detail = "par point " + ", ".join(f"{k + 1}: {c:.1f}" for k, c in enumerate(per))
            else:
                top = np.sort(ratio.ravel())[-AUTOCAL_TOP_CELLS:]
                contrast = float(10 * np.log10(np.mean(np.maximum(top, 1e-12))))
                detail = f"{AUTOCAL_TOP_CELLS} meilleures cases"
            self._ac_log(f"éléments {g} : {self.sg_sweeps} balayage(s) de réglage, crête ADC {peak:.1f} dBFS, "
                         f"RX {s['rx_gain']} dB, TX {s['tx_gain']} dB -> contraste {contrast:.1f} dB ({detail})")
            trials.append((g, contrast, int(s["rx_gain"]), int(s["tx_gain"]), peak))
            print("autocal gains", {"elem": g, "contrast_db": round(contrast, 1), "rx": s["rx_gain"],
                                    "tx": s["tx_gain"], "adc_dbfs": round(peak, 1)}, flush=True)
        if mti:
            gains_txt = f"MTI : gains inchangés (éléments {s['elem_gain']}, RX {s['rx_gain']} dB, TX {s['tx_gain']} dB)"
            self._ac_log(gains_txt)
        else:
            best_c = max(t[1] for t in trials)
            g, contrast, rx, tx, _ = next(t for t in trials if t[1] >= best_c - AUTOCAL_ELEM_TOL_DB)
            if s["elem_gain"] != g:
                s["elem_gain"] = g
                self._build_grid()
            s["rx_gain"], s["tx_gain"] = rx, tx
            self._ac_log(f"gains retenus : éléments {g} (le plus haut à {AUTOCAL_ELEM_TOL_DB:g} dB du meilleur contraste "
                         f"{best_c:.1f} dB), RX {rx} dB, TX {tx} dB")
            self._ac_phase("réglage final RX/TX")
            self._ac_mark(0, False, AUTOCAL_SWEEPS)
            self._apply_gains()
            self._settle_gain(2)
            gains_txt = (f"éléments {g} (contraste {contrast:.1f} dB ; "
                         + ", ".join(f"{t[0]}: {t[1]:.1f}" for t in trials) + f"), RX {s['rx_gain']} dB, TX {s['tx_gain']} dB")
        # 2. a few sweeps of the scene, as the scan sees it
        sweeps = []
        for k in range(AUTOCAL_SWEEPS):
            self._ac_phase(f"balayage {k + 1}/{AUTOCAL_SWEEPS}")
            self._ac_mark(0, False, AUTOCAL_SWEEPS - k, final_settle=False)
            t_sw = time.monotonic()
            p, adc = self._capture_sweep(int(s["avg_reads"]))
            sweeps.append(p)
            self._ac_log(f"balayage {k + 1}/{AUTOCAL_SWEEPS} : {time.monotonic() - t_sw:.1f} s, crête ADC {adc:.1f} dBFS")
        # 3. objects vs bias for each smoothing; keep the widest valid bias run
        self._ac_phase("calcul du biais et du lissage")
        self._ac_mark(0, False, 0, final_settle=False)
        t_calc = time.monotonic()
        best = None
        for sm in AUTOCAL_SMOOTH:
            cms = [cell_ratios(p, bins, cells, n_cells, int(round(sm * scale)), guard, ref, bool(s["cfar_smallest"]))
                   for p in sweeps]
            counts = np.array([[count_objects(cm > 10 ** (b / 10)) for b in AUTOCAL_BIAS] for cm in cms])
            extra, miss_tot = None, None
            if wins is None:
                bias, width, err = choose_bias(counts, AUTOCAL_BIAS, lo, hi)
            else:
                pe = [point_errors(cm, wins, AUTOCAL_BIAS) for cm in cms]
                errs = np.array([e for e, _ in pe])
                miss_tot = (len(wins) * len(cms) - np.array([f.sum(axis=1) for _, f in pe]).sum(axis=0)).tolist()
                # misses add up over the sweeps (seen 2/3 beats seen 0/3), false objects: worst sweep
                miss = np.array([len(wins) - f.sum(axis=1) for _, f in pe])
                agg = miss.sum(axis=0) * AUTOCAL_MISS + (errs - miss * AUTOCAL_MISS).max(axis=0)
                bias, width, err, ka, kb = choose_bias_err(agg[None, :], counts, AUTOCAL_BIAS)
                if kb == len(AUTOCAL_BIAS) - 1:
                    # the valid run goes up to the top of the search (empty scene, or points far
                    # above the noise): its middle would be needlessly deaf, take its start + margin
                    bias = float(min(AUTOCAL_BIAS[ka] + AUTOCAL_TOP_MARGIN_DB, AUTOCAL_BIAS[-1]))
                k = int(np.argmin(np.abs(AUTOCAL_BIAS - bias)))
                extra = (cms, [f[k] for _, f in pe], errs[:, k])
            k = int(np.argmin(np.abs(AUTOCAL_BIAS - bias)))
            cand = (err, -width, sm, bias, counts[:, k].tolist(), extra)
            print("autocal", {"smooth": sm, "bias": bias, "width_db": width, "err": err,
                              "objects": counts[:, k].tolist()}, flush=True)
            line = (f"lissage {sm} : biais {bias:g} dB, plage valable {width:g} dB, erreur {err:g}, "
                    f"objets par balayage {counts[:, k].tolist()} ; objets (pire balayage) selon le biais : "
                    + self._ac_curve(counts.max(axis=0).tolist()))
            if miss_tot is not None:
                line += " ; points manqués (total des balayages) selon le biais : " + self._ac_curve(miss_tot)
            self._ac_log(line)
            if best is None or cand[:3] < best[:3]:
                best = cand
        assert best is not None
        err, neg_w, sm, bias, objs, extra = best
        if self.ac is not None:
            self._ac_log(f"choix : lissage {sm}, biais {bias:g} dB (erreur la plus faible, puis plage la plus large) ; "
                         f"calcul {time.monotonic() - t_calc:.1f} s")
        if pts is not None and extra is not None and wins is not None and len(wins) \
                and not any(f.any() for f in extra[1]):
            # no known point seen at all: the bias would only fight clutter and end up deaf
            if s["elem_gain"] != before["elem_gain"]:
                s["elem_gain"] = before["elem_gain"]
                self._build_grid()
            s["rx_gain"], s["tx_gain"] = before["rx_gain"], before["tx_gain"]
            self._apply_gains()
            self.plan = None
            self.hub.publish("config", self._config())
            self._autocal_points_report(pts, wins, extra, bias, sm, -neg_w, gains_txt, t0, kept=True)
            self._ac_end(False, f"aucun point vu sur aucun balayage : gains remis comme avant, CFAR inchangé "
                                f"({time.monotonic() - t0:.0f} s)")
            return
        s["cfar_bias"], s["cfar_smooth"] = float(bias), int(sm)
        self.plan = None
        self.hub.publish("config", self._config())
        if wins is not None:
            assert pts is not None and extra is not None
            self._autocal_points_report(pts, wins, extra, bias, sm, -neg_w, gains_txt, t0)
            self._ac_end(True, f"fin en {time.monotonic() - t0:.0f} s : {self.msg}")
            return
        verdict = "OK" if err == 0 else f"cible {lo}-{hi} pas atteinte partout"
        self._status(f"calibration auto {verdict} en {time.monotonic() - t0:.0f} s : {gains_txt} ; "
                     f"biais {bias:g} dB (plage valable {-neg_w:g} dB), lissage {sm}, objets par balayage {objs}")
        self._ac_end(True, f"fin en {time.monotonic() - t0:.0f} s : {verdict} ; biais {bias:g} dB, lissage {sm}, "
                           f"objets par balayage {objs}")

    def _autocal_points_report(self, pts: tuple, wins: np.ndarray, extra: tuple, bias: float, sm: int,
                               width: float, gains_txt: str, t0: float, kept: bool = False) -> None:
        """Status line + "autocal" SSE event: for each known point, how often it was seen and where
        (cell centres: +-0.15 m, the angle step), so the angle offset is measured too."""
        points, tol_r, tol_a = pts
        cms, founds, errs = extra
        thr = 10 ** (bias / 10)
        cell_r = self.settings["min_range"] + (np.arange(cms[0].shape[1]) + 0.5) * OBJ_CELL_M
        out, parts = [], []
        for j, (r, a) in enumerate(points):
            meas = []
            for cm, f in zip(cms, founds):
                if not f[j]:
                    continue
                m = np.where(wins[j] & (cm > thr), cm, 0.0)
                ai, ci = np.unravel_index(int(np.argmax(m)), m.shape)
                meas.append((float(cell_r[ci]), float(self.angles[ai])))
            seen = len(meas)
            r_m = round(float(np.mean([x[0] for x in meas])), 2) if meas else None
            a_m = round(float(np.mean([x[1] for x in meas])), 1) if meas else None
            out.append({"r": r, "a": a, "seen": seen, "n": len(cms), "r_mes": r_m, "a_mes": a_m})
            txt = f"point {j + 1} ({r:g} m, {a:+g}°) vu {seen}/{len(cms)}"
            if meas:
                txt += f", mesuré {r_m:g} m {a_m:+g}° (Δr {r_m - r:+.2f} m, Δθ {a_m - a:+.1f}°)"
            else:  # hint: strongest detection within twice the tolerance (an angle offset, say)
                w2 = point_windows(self.angles, cell_r, [(r, a)], 2 * tol_r, 2 * tol_a)[0]
                cand = [(float(cm[w2 & (cm > thr)].max()), cm) for cm in cms if (w2 & (cm > thr)).any()]
                if cand:
                    _, cm = max(cand, key=lambda t: t[0])
                    m = np.where(w2 & (cm > thr), cm, 0.0)
                    ai, ci = np.unravel_index(int(np.argmax(m)), m.shape)
                    txt += f", plus fort à proximité : {cell_r[ci]:.2f} m {float(self.angles[ai]):+g}° (élargir la tolérance ?)"
            parts.append(txt)
            if self.ac is not None:  # why, sweep by sweep (debug log of the page)
                w2 = point_windows(self.angles, cell_r, [(r, a)], 2 * tol_r, 2 * tol_a)[0]
                for k, cm in enumerate(cms):
                    self._ac_log(f"point {j + 1} ({r:g} m, {a:+g}°), balayage {k + 1} (lissage {sm}) : "
                                 + point_diag(cm, wins, j, w2, cell_r, self.angles, AUTOCAL_BIAS))
        false = [int(e) % AUTOCAL_MISS for e in errs]
        missed = any(p["seen"] < p["n"] for p in out)
        verdict = "OK" if not missed and not any(false) else ("points manqués" if missed else "objets en trop")
        if kept:
            verdict = "en échec : aucun point vu, gains et CFAR inchangés"
        print("autocal points", {"bias": bias, "smooth": sm, "points": out, "false": false}, flush=True)
        self.hub.publish("autocal", {"points": out, "bias": bias, "smooth": sm, "tol_r": tol_r, "tol_a": tol_a,
                                     "false": false})
        self._status(f"calibration sur {len(points)} point(s) {verdict} en {time.monotonic() - t0:.0f} s : "
                     f"{gains_txt} ; biais {bias:g} dB (plage valable {width:g} dB), lissage {sm} ; "
                     + " ; ".join(parts) + f" ; objets en trop par balayage {false}")

    def run(self) -> None:
        self.proc.start()
        try:
            replay = getattr(self.radar.sdr, "begin_sweep", None) and self.radar.sdr  # --rejeu (sources/rejeu.py)
            while not self.stop_flag.is_set():
                self._at("réglages")
                changed = bool(self.pending)
                self._apply_pending()
                if changed and replay:
                    replay.refresh()  # paused replay: show the same sweep with the new settings
                if self.settings["paused"]:
                    self._at("pause")
                    time.sleep(0.05)
                    continue
                if replay and (self.settings["stare"] or self.plan is None or (self.pos == 0 and self.phase != "fine")):
                    # start of a sweep: the replay bar decides (next recorded sweep, pause, end, seek)
                    if not replay.begin_sweep():
                        self._at("pause")
                        time.sleep(0.02)
                        continue
                self._step()
        except Exception as e:  # noqa: BLE001  report, then let main() clean up
            import traceback

            traceback.print_exc()
            hint = ""
            if isinstance(e, OSError) or "Errno" in repr(e) or "timed out" in repr(e).lower():
                hint = " (Pluto déconnectée, iiod tombé, ou TDD qui bloque le DMA ? voir [USB]/[PLUTO]/[NOYAU])"
            diag.log("MATERIEL", f"ERREUR FATALE dans « {self.hw_where[0]} » : {e!r}{hint}")
            self._status(f"ERREUR radar : {e!r}")
            raise

    def _at(self, what: str) -> None:
        """Diagnostics: the hardware thread enters a call that may block."""
        self.hw_where = (what, time.monotonic())

    # ---------------------------------------------------------------- scan cycle (hardware thread)
    def _new_cycle(self) -> None:
        """Plan the next cycle. full: every angle. adaptive: coarse pass now, fine pass planned by
        _start_fine once the coarse detections are known. A background needs every angle, so it
        forces a full cycle."""
        s = self.settings
        n = len(self.angles)
        self.fb_cycle += 1  # the per-angle data of the end-of-sweep step belongs to one cycle
        self.cycle_mode = s["scan_mode"] if s["scan_mode"] in ("adaptive", "aim") and not self.bgs.recording else "full"
        if self.cycle_mode != "aim":
            self.aim = None  # leaving the aim mode (or a background sweep): the next aim starts with a search
        if self.cycle_mode == "aim":
            self.aim_cycle += 1  # detections of an interrupted cycle still in flight carry the old id
            if self.aim is None:  # full search
                self.coarse, self.phase = list(range(n)), "full"
                self.plan = [(c, "full") for c in range(n)]
            else:  # band of aim_width degrees around the followed target
                half = float(s["aim_width"]) / 2
                band = [j for j in range(n) if abs(float(self.angles[j]) - self.aim["center"]) <= half + 1e-9]
                if not band:
                    band = [int(np.argmin(np.abs(self.angles - self.aim["center"])))]
                self.coarse, self.phase = band, "aim"
                self.plan = [(c, "aim") for c in band]
        elif self.cycle_mode == "adaptive":
            k = max(1, int(round(float(s["coarse_step"]) / float(s["scan_step"]))))
            coarse = list(range(0, n, k))
            if coarse[-1] != n - 1:
                coarse.append(n - 1)  # both ends of the grid are always measured
            self.k_fine, self.coarse, self.phase = k, coarse, "coarse"
            self.plan = [(c, "coarse") for c in coarse]
        else:
            self.coarse, self.phase = list(range(n)), "full"
            self.plan = [(c, "full") for c in range(n)]
        self.pos = 0
        self.n_coarse, self.n_fine = len(self.plan), 0
        with self.hits_lock:
            self.hits = {}

    def _start_fine(self) -> None:
        """End of the coarse pass: wait for its detections (the one synchronisation point of the
        adaptive mode), then plan the fine pass: the indices within +/- k of every coarse index
        that had a detection, minus the ones already measured in this cycle."""
        self._drain()
        n, k = len(self.angles), self.k_fine
        with self.hits_lock:
            hit = [c for c in self.coarse if self.hits.get(c)]
        measured = set(self.coarse)
        fine = sorted({j for c in hit for j in range(max(0, c - k), min(n - 1, c + k) + 1)} - measured)
        self.plan = [(j, "fine") for j in fine]
        self.pos, self.phase, self.n_fine = 0, "fine", len(fine)

    def _step(self) -> None:
        """One angle, hardware side only: point (already done for the previous step's successor),
        settle, capture raw buffers, point the NEXT angle at once, then hand the capture to the
        processing thread."""
        s, r = self.settings, self.radar
        stare = bool(s["stare"])
        if stare:
            i, pas = self._stare_index(), "full"
        else:
            if self.plan is None:
                self._new_cycle()
            assert self.plan is not None
            if self.pos >= len(self.plan) and self.phase == "coarse":
                self._start_fine()
            if self.pos >= len(self.plan):  # adaptive cycle without any fine angle
                self._finish_cycle(len(self.coarse) + self.n_fine, self.cycle_mode, self.n_coarse, self.n_fine,
                                   cyc=self.fb_cycle)
                return
            i, pas = self.plan[self.pos]
        cyc = self.fb_cycle  # cycle this step belongs to (a new cycle may be planned below, after the last step)
        moved = True
        if stare:
            moved = i != self.loaded
            self.t_steer = 0.0
        if self.loaded != i:
            self._at("pointage (Phaser)")
            self._goto(i)  # the beam was not pre-pointed (first step, stare, after a change of settings)
        t_steer = self.t_steer
        t1 = time.perf_counter()
        self._at("sdr.rx (lecture Pluto)")
        for _ in range(int(s["settle_reads"]) if moved else 0):
            r.sdr.rx()  # this buffer may have started before the new beam was loaded
        bgs = self.bgs
        rec = bgs.recording and bgs.arr is not None
        raw = read_raw(r, BG_READS if rec else int(s["avg_reads"]))
        t2 = time.perf_counter()
        if self.recorder is not None:
            self.recorder.add(i, float(self.grid.angles[i]), raw, s)
        t_rx = (t2 - t1) * 1e3
        ds = self.diag_stats
        ds["n"] += 1
        ds["rx_sum"] += t_rx
        ds["rx_max"] = max(ds["rx_max"], t_rx)
        if t_rx > 1000:
            diag.log("PLUTO", f"lecture lente : {t_rx:.0f} ms pour l'angle {i} (normal : < 100 ms)")
        item = {"kind": "step", "gen": self.gen, "gain_gen": self.gain_gen, "grid": self.grid, "s": dict(s),
                "bg": bgs, "rec": rec, "i": i, "pass": pas, "stare": stare, "raw": raw,
                "aim_cyc": self.aim_cycle if not stare and self.cycle_mode == "aim" else None,
                "cyc": None if stare else cyc, "t_steer": t_steer, "t_rx": (t2 - t1) * 1e3}
        end = None
        if not stare:
            self.pos += 1
            nxt = None
            if self.pos < len(self.plan):
                nxt = self.plan[self.pos][0]
            elif self.phase != "coarse" and self.cycle_mode != "aim":  # last angle: the next cycle starts at once
                # (aim: the next cycle depends on this one's detections, planned after they are processed)
                end = (len(self.plan) if self.phase == "full" else self.n_coarse + self.n_fine,
                       self.cycle_mode, self.n_coarse, self.n_fine)
                self._new_cycle()
                nxt = self.plan[0][0]
            if nxt is not None:
                self._at("pointage (Phaser)")
                self._goto(nxt)  # point the next angle immediately: the FFT is not waited for
        self._at("file de traitement pleine")
        self._submit(item)
        if end is not None:
            self._finish_cycle(*end, new_cycle=False, cyc=cyc)
        elif stare:
            with self.adc_lock:
                n_adc = self.adc_n
            if n_adc >= AUTO_STARE_STEPS:
                self._auto_gain()

    def _aim_update(self, cyc: int = 0, fb: dict | None = None) -> dict:
        """End of an aim cycle (all its steps queued): wait until they are processed, then follow the
        best detection of the cycle (level corrected for range, + 40 log10 r: the strongest echo for
        its distance), or count a miss; after aim_persist misses in a row, back to the full search.
        Returns the state after this cycle (sweep event)."""
        self._drain()
        with self.hits_lock:
            hits = [h for h in self.aim_hits if h[0] == self.aim_cycle]
            self.aim_hits = []
        cib = None
        if fb is not None:  # end-of-sweep step, computed once here (the marker publishes this result)
            try:
                cib = fb["cibles"] = self._fin_cycle(fb["s"], cyc, self.gen)
            except Exception as e:  # noqa: BLE001  never kill the hardware thread: back to the strongest detection
                import traceback

                traceback.print_exc()
                self._status(f"ERREUR fin de balayage : {e!r}")
        if cib is not None:  # follow the chosen source (ghosts excluded, fine angle) instead of the strongest detection
            ch = cib["choix"]
            src = cib["sources"][ch] if ch is not None else None
            hits = [(cyc, src["db"] + 40 * float(np.log10(max(src["r"], 0.1))), src["a_fin"], src["r"], src["db"])] if src else []
        s, was = self.settings, self.aim
        if hits:
            _, score, a, r, db = max(hits, key=lambda h: h[1])
            self.aim = {"center": a, "r": r, "db": db, "miss": 0}
            if was is None:
                self._status(f"visée : cible à {r:.2f} m, {a:+g}° ({db:.1f} dB, {score:.1f} dB ramené à 1 m"
                             f"{', fin de balayage' if cib is not None else ''})")
        elif was is not None:
            was["miss"] += 1
            if was["miss"] >= int(s["aim_persist"]):
                self.aim = None
                self._status(f"visée : plus rien dans la bande depuis {int(was['miss'])} balayages, recherche globale")
        st = self.aim
        return {"state": "track" if st else "search", "center": round(st["center"], 3) if st else None,
                "width": float(s["aim_width"]), "r": round(st["r"], 3) if st else None,
                "miss": int(st["miss"]) if st else 0, "persist": int(s["aim_persist"])}

    def _finish_cycle(self, n_angles: int, mode: str, n_coarse: int, n_fine: int, new_cycle: bool = True,
                      cyc: int | None = None) -> None:
        """The cycle's last step is queued: queue the sweep marker (the processing thread emits the
        sweep event after the steps), then the auto gain, and restart the sweep clock."""
        data = {"sweep_s": round(time.monotonic() - self.sweep_t0, 3), "n_angles": int(n_angles), "dir": 1,
                "mode": mode, "n_coarse": int(n_coarse), "n_fine": int(n_fine)}
        cyc = self.fb_cycle if cyc is None else cyc
        fb = ({"s": dict(self.settings), "cyc": cyc, "cibles": None, "epoch": self.fb_epoch}
              if self.settings["fin_balayage"] else None)
        if mode == "aim":
            data["aim"] = self._aim_update(cyc, fb)
        now = time.monotonic()
        self._submit({"kind": "sweep", "gen": self.gen, "data": data, "fb": fb})
        if self.recorder is not None:
            self.recorder.flush()
        if new_cycle:
            self.plan = None
        self.diag_stats["sweeps"] += 1
        self.diag_stats["sweep_s"] = round(now - self.sweep_t0, 2)
        self._auto_gain()
        self.sweep_t0 = now
        self.sweep_end_t = now

    # ---------------------------------------------------------------- processing thread
    def _proc_loop(self) -> None:
        while True:
            try:
                item = self.q.get(timeout=0.1)
            except queue.Empty:
                if self.stop_flag.is_set():
                    return
                continue
            try:
                if item["kind"] == "sweep":
                    with self.pub_lock:
                        ok = item["gen"] == self.gen
                        if ok:
                            self.hub.publish("sweep", item["data"])
                    fb = item.get("fb")
                    if ok and fb is not None and fb["epoch"] == self.fb_epoch:  # all the steps of the cycle are processed (FIFO)
                        cib = fb["cibles"] if fb["cibles"] is not None else self._fin_cycle(fb["s"], fb["cyc"], item["gen"])
                        with self.pub_lock:
                            if item["gen"] == self.gen and fb["epoch"] == self.fb_epoch:  # not switched off meanwhile
                                self.hub.publish("cibles", cib)
                else:
                    self._process(item)
            except Exception as e:  # noqa: BLE001  keep processing the next captures
                import traceback

                traceback.print_exc()
                self._status(f"ERREUR traitement : {e!r}")
            finally:
                self.proc_t = time.monotonic()
                self.q.task_done()

    def _process(self, it: dict) -> None:
        """FFT, background, CFAR, detections, publish. Works on the item only (its grid, its settings
        snapshot, its background object), never on the live state, which the hardware thread may be
        changing; the generation is checked under pub_lock, right before publishing."""
        s, grid, i = it["s"], it["grid"], it["i"]
        r = self.radar
        t2 = time.perf_counter()
        each, mag, adc = mag_reads(it["raw"])
        mti_q = coh_err = None
        mode = proc_mode(s)
        bgs: BgState = it["bg"]
        recorded = False
        if mode == "coherent":
            each, mag, coh_err, profs = coherent_reads(it["raw"], r, grid, bgs.coh if bgs.usable(s) else None, i)
            if it["rec"] and bgs.recording and bgs.kind == "coherent" and bgs.arr is not None:
                bgs.coh_acc[i].extend(profs)
                bgs.coh_cnt[i] += 1
                bgs.done[i] = bgs.coh_cnt[i] >= COH_BG_SWEEPS
                if bgs.done.all():
                    bgs.coh = cohmod.Fond(bgs.coh_acc, coh_params(r), float(s["max_range"]))
                    bgs.coh_acc = []
                    bgs.recording = False
                    recorded = True
        elif mode == "mti":
            each, mag, mti_q = mti_reads(it["raw"], r, grid, float(s.get("mti_notch", 0.5)))
        use_bg = mode != "coherent" and bgs.usable(s)
        if mode != "coherent" and it["rec"] and bgs.recording and bgs.arr is not None:
            bgs.arr[i], bgs.done[i] = mag, True
            if bgs.done.all():
                bgs.recording = False
                recorded = True
            use_bg = False
        if use_bg:
            power = apply_bg(mag**2, bgs.arr[i], s)
        else:
            power = mag**2
        guard, ref, n_smooth = self._cfar_bins(s, grid.n_samples)
        if n_smooth > 1:  # integrate the comb lines of one target (1 kHz apart, ~7 bins at 4096 samples)
            power = np.convolve(power, np.ones(n_smooth) / n_smooth, mode="same")
        thr = core.ca_cfar(power, guard, ref, float(s["cfar_bias"]), smallest=bool(s["cfar_smallest"]))
        targets = core.find_targets(grid.freq, power, thr, (r.tone_freq, grid.f_search),
                                    1 / r.ramp_time_s, r.to_range, limit=64)
        targets = [t for t in targets if s["min_range"] <= t.range_m <= s["max_range"]]
        nearest = min(targets, key=lambda t: t.range_m) if targets else None
        b = grid.bins
        prof_db = 10 * np.log10(np.maximum(power[b], 1e-12))
        thr_db = 10 * np.log10(np.maximum(thr[b], 1e-30))
        if grid.decim > 1:  # display decimation: max of each group (fmax ignores the NaN edges)
            prof_db = np.maximum.reduceat(prof_db, grid.starts)
            thr_db = np.fmax.reduceat(thr_db, grid.starts)
        prof = np.round(prof_db, 1)
        thr_out = [None if not np.isfinite(v) else round(float(v), 1) for v in thr_db]
        # raw CFAR peaks: every local maximum above the threshold, no cluster merging (full resolution)
        db_b = 10 * np.log10(np.maximum(power[b], 1e-30))
        with np.errstate(invalid="ignore"):
            above = power[b] > thr[b]
        left = 10 * np.log10(np.maximum(power[np.maximum(b - 1, 0)], 1e-30))
        right = 10 * np.log10(np.maximum(power[np.minimum(b + 1, len(power) - 1)], 1e-30))
        keep = above & (db_b >= left) & (db_b > right) & (grid.ranges >= s["min_range"])
        raw = np.flatnonzero(keep)
        raw = raw[np.argsort(db_b[raw])[::-1][:200]]
        peaks = [[round(float(grid.ranges[k]), 3), round(float(db_b[k]), 1)] for k in raw]
        rec = None
        if s["fin_balayage"] and not it["stare"] and not it["rec"] and it.get("cyc") is not None:
            # per-read power on the useful band, same background subtraction as above but without the median floor
            p_bg = bgs.arr[i] ** 2 if use_bg else None
            floor = float(np.median(p_bg)) if p_bg is not None else 0.0
            try:  # the end-of-sweep step must never stop the display of the steps
                rec = fb_make_record(each, p_bg, grid, targets, thr / 10 ** (float(s["cfar_bias"]) / 10), floor)
            except Exception as e:  # noqa: BLE001
                print(f"fin de balayage : enregistrement de l'angle {i} impossible : {e!r}", flush=True)
        t3 = time.perf_counter()
        step = {
            "i": i, "angle": round(float(grid.angles[i]), 3), "profile": prof.tolist(),
            "detections": [{"r": round(t.range_m, 3), "db": round(t.level_db, 1)} for t in targets],
            "peaks": peaks, "thr": thr_out, "adc_dbfs": round(adc, 1), "stare": it["stare"], "pass": it["pass"],
            "closest": {"r": round(nearest.range_m, 3), "db": round(nearest.level_db, 1)} if nearest else None,
            "t_steer_ms": round(it["t_steer"], 2), "t_rx_ms": round(it["t_rx"], 2),
            "t_proc_ms": round((t3 - t2) * 1e3, 2),
        }
        if mti_q is not None:
            step["mti_q"] = round(mti_q, 2)  # quality of the ramp sync on the leakage (0..1)
        if coh_err is not None:
            step["coh_err"] = round(coh_err, 2) if np.isfinite(coh_err) else None  # ramp cut error (samples)
            step["coh_bg"] = bgs.usable(s)  # profile = change against a coherent background
        with self.pub_lock:
            if it["gen"] != self.gen:
                return  # the grid, the buffer size or the background changed since the capture
            if it["pass"] == "coarse":
                with self.hits_lock:
                    self.hits[i] = bool(targets)
            if it.get("aim_cyc") is not None and targets:
                best = max(targets, key=lambda t: t.level_db + 40 * np.log10(max(t.range_m, 0.1)))
                with self.hits_lock:
                    self.aim_hits.append((it["aim_cyc"], best.level_db + 40 * float(np.log10(max(best.range_m, 0.1))),
                                          float(grid.angles[i]), float(best.range_m), float(best.level_db)))
            with self.adc_lock:
                if it["gain_gen"] == self.gain_gen:
                    self.adc_max, self.adc_n = max(self.adc_max, adc), self.adc_n + 1
            if rec is not None:
                try:
                    self._fin_store(it, rec)
                except Exception as e:  # noqa: BLE001
                    print(f"fin de balayage : stockage de l'angle {i} impossible : {e!r}", flush=True)
            self.hub.publish("step", step)
            if recorded:
                self._status("fond enregistré")

    # ---------------------------------------------------------------- end of sweep (data, compute, off)
    def _fin_store(self, it: dict, rec: dict) -> None:
        """Keep the record of one angle (processing thread, after the generation check). A new buffer starts when
        the generation or the cycle changes: only the angles visited in the current cycle are kept."""
        grid, i = it["grid"], it["i"]
        with self.fb_lock:
            b = self.fb
            if b is None or b["gen"] != it["gen"] or b["cyc"] != it["cyc"] or b["grid"] is not grid:
                na, nb = len(grid.angles), len(grid.bins)
                k = min(rec["cs"].shape[0], FB_MAX_READS)
                hw = max(1, int(round(FB_BAND_HZ / (core.sample_rate / grid.n_samples))))
                self.fb = b = {"gen": it["gen"], "cyc": it["cyc"], "grid": grid, "angles": grid.angles, "hw": hw,
                               "cs": np.empty((na, k, nb + 1)), "vis": np.zeros(na, bool),
                               "dets": [[] for _ in range(na)]}
            cs = b["cs"]
            k = min(rec["cs"].shape[0], cs.shape[1])
            cs[i] = np.nan
            cs[i, :k] = rec["cs"][:k]
            b["vis"][i] = True
            b["dets"][i] = rec["dets"]

    def _fin_take(self, cyc: int, gen: int) -> dict | None:
        """Take (and clear) the per-angle buffer if it is the one of this cycle and generation."""
        with self.fb_lock:
            b, self.fb = self.fb, None
        return b if b is not None and b["gen"] == gen and b["cyc"] == cyc else None

    def _fin_cycle(self, s: dict, cyc: int, gen: int) -> dict:
        """The "cibles" event of one cycle (spec 3 to 7). Called at the sweep marker by the processing thread, or
        by _aim_update (hardware thread, processing idle) which hands the result to the marker. s: settings
        snapshot taken with the marker."""
        b = self._fin_take(cyc, gen)
        with self.fb_lock:
            track = self.fb_track
        if b is None:
            ev, track = fb_compute(np.zeros(0), np.zeros(0, bool), [], np.zeros((0, 1, 1)), 1, s, None, track,
                                   time.monotonic())
        else:
            pat = fb_pattern_for(s, b["angles"])
            ev, track = fb_compute(b["angles"], b["vis"], b["dets"], b["cs"], b["hw"], s, pat, track,
                                   time.monotonic())
        with self.fb_lock:
            self.fb_track = track
        return ev

    def _fin_off(self) -> None:
        """fin_balayage switched off: forget the buffer and the track, and replace the replayed "cibles"."""
        with self.fb_lock:
            self.fb, self.fb_track = None, None
            self.fb_epoch += 1
        ev, _ = fb_compute(np.zeros(0), np.zeros(0, bool), [], np.zeros((0, 1, 1)), 1, self.settings, None)
        with self.pub_lock:
            self.hub.publish("cibles", ev)

    # ---------------------------------------------------------------- settle test (hardware thread)
    def _leak_db(self, data: list) -> float:
        """Level (dB) of the TX -> RX leakage in one buffer: the strongest bin between 0.4 and
        1.5 m, or the strongest bin of the positive side if that window is empty."""
        g = self.grid
        mag = core.spectrum_magnitude(data)
        band = (g.bin_range >= SETTLE_BAND_M[0]) & (g.bin_range <= SETTLE_BAND_M[1]) & (g.freq > self.radar.tone_freq)
        if not band.any():
            band = g.freq > self.radar.tone_freq
        return float(20 * np.log10(max(float(np.max(mag[band])), 1e-12)))

    def _run_settle_test(self) -> None:
        """Is the first buffer read after a beam change fresh? With one kernel buffer, rx() may
        still return a capture that started before the new beam was loaded.

        Between the two ends of the grid (A and B: the TX -> RX leakage depends strongly on the
        angle) read 3 buffers at A, change to B, read b1 b2 b3 with NO discarded buffer, and the
        other way round, N_REP times. Per trial and direction (old level = mean of the last two
        buffers at the old beam, a1 may itself be stale):
          - old and new levels within SETTLE_GAP_DB: no vote (the test cannot tell);
          - |b1 - b2| < SETTLE_SAME_DB: b1 is already the new level: fresh;
          - otherwise (b1 near the old level, or in between): stale.
        Verdict by majority of the votes (a tie counts as stale); fewer than 3 votes: null."""
        t_begin = time.perf_counter()
        self._drain()
        n = len(self.angles)
        if n < 2:
            self._finish_settle(None, "test de fraîcheur impossible : il faut au moins 2 angles dans la grille", {})
            return
        self._status("test de fraîcheur du premier tampon : balayage en pause")
        ia, ib = 0, n - 1
        trials: list[dict] = []
        for rep in range(5):
            for old, new in ((ia, ib), (ib, ia)):
                self._goto(old, seq=False)
                lo = [self._leak_db(self.radar.sdr.rx()) for _ in range(3)]
                self._goto(new, seq=False)
                ln = [self._leak_db(self.radar.sdr.rx()) for _ in range(3)]
                old_db = (lo[1] + lo[2]) / 2
                gap = ln[2] - old_db
                if abs(gap) < SETTLE_GAP_DB:
                    vote = None
                else:
                    vote = abs(ln[0] - ln[1]) < SETTLE_SAME_DB
                trials.append({"old": old, "new": new, "old_db": old_db, "b": ln, "gap_db": gap, "fresh": vote})
            if time.perf_counter() - t_begin > 4.0:
                break
        votes = [t["fresh"] for t in trials if t["fresh"] is not None]
        n_fresh = sum(1 for v in votes if v)
        n_stale = len(votes) - n_fresh
        med = lambda xs: float(np.median(xs))  # noqa: E731
        a_db = med([t["old_db"] for t in trials if t["old"] == ia] or [float("nan")])
        b_db = med([t["old_db"] for t in trials if t["old"] == ib] or [float("nan")])
        details = {
            "angle_a": float(self.angles[ia]), "angle_b": float(self.angles[ib]), "trials": len(trials),
            "level_a_db": round(a_db, 1), "level_b_db": round(b_db, 1), "gap_db": round(abs(a_db - b_db), 1),
            "votes_fresh": n_fresh, "votes_stale": n_stale, "votes_undecided": len(trials) - len(votes),
            "b1_minus_b2_db": round(med([abs(t["b"][0] - t["b"][1]) for t in trials]), 2),  # median |b1 - b2|
            "duration_s": round(time.perf_counter() - t_begin, 2),
        }
        lvl = f"fuite {a_db:.1f} dB en A ({details['angle_a']:g}°), {b_db:.1f} dB en B ({details['angle_b']:g}°)"
        if len(votes) < 3:
            self._finish_settle(None, f"test de fraîcheur indécidable : A et B ne diffèrent pas assez ({lvl}, écart "
                                      f"{details['gap_db']} dB, il faut plus de {SETTLE_GAP_DB:g} dB). Garder settle_reads 1.", details)
        elif n_fresh > n_stale:
            self._finish_settle(True, f"premier tampon FRAIS ({n_fresh}/{len(votes)} essais, b1 ≈ b2 à {SETTLE_SAME_DB:g} dB ; {lvl}) : "
                                      "settle_reads = 0 est sûr.", details)
        else:
            self._finish_settle(False, f"premier tampon PÉRIMÉ ({n_stale}/{len(votes)} essais, b1 ≠ b2 ; {lvl}) : "
                                       "garder settle_reads 1.", details)

    def _finish_settle(self, fresh: bool | None, text: str, details: dict) -> None:
        self.plan = None  # the beam moved: restart the cycle from its first angle
        self.loaded = -1
        self.sweep_t0 = time.monotonic()
        self.hub.publish("settle_test", {"fresh": fresh, "text": text, "details": details})
        self._status(text)


# ============================================================================ HTTP
STATIC = {"/": "index.html", "/index.html": "index.html", "/app.js": "app.js", "/style.css": "style.css",
          "/replay.js": "replay.js"}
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
                f = HERE / "page" / STATIC[path]
                self._send(200, f.read_bytes(), MIME[f.suffix])
            elif path == "/api/replay":  # --rejeu: position, marks (radar/sources/rejeu.py); {} otherwise
                sdr = scanner.radar.sdr
                self._json({**sdr.state(), "fixed": scanner.fixed} if hasattr(sdr, "state") else {})
            elif path == "/api/config":
                self._json(scanner._config())
            elif path == "/api/configs":
                self._json(scanner.configs())
            elif path == "/api/stream":
                self._stream()
            elif path == "/api/log":  # tail of the log file, readable from the Mac: http://phaser.local:8080/api/log
                self._send(200, diag.tail().encode(), "text/plain; charset=utf-8")
            else:
                self._send(404, b"not found", "text/plain")

        def _stream(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            ip = self.client_address[0]
            q = hub.subscribe(ip)
            t0 = time.monotonic()
            why = "fermée par la page"
            diag.log("CLIENT", f"page connectée : {ip} ({len(hub.clients)} au total)")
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
                    tw = time.monotonic()
                    self.wfile.write("".join(chunk).encode())
                    self.wfile.flush()
                    dt = time.monotonic() - tw
                    if dt > 1.0:  # the TCP send buffer was full: the network to this browser stalls
                        diag.log("CLIENT", f"envoi vers {ip} bloqué {dt:.1f} s (Wi-Fi lent ou coupé entre le Pi et la page)")
            except (BrokenPipeError, ConnectionResetError, OSError) as e:
                why = type(e).__name__
            finally:
                inf = hub.info.get(id(q), {})
                hub.unsubscribe(q)
                diag.log("CLIENT", f"page déconnectée : {ip} après {time.monotonic() - t0:.0f} s ({why}), "
                         f"{inf.get('dropped', 0)} événements perdus")

        def do_POST(self) -> None:  # noqa: N802
            try:
                n = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(n) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json({"ok": False, "error": "JSON invalide"}, 400)
                return
            if self.path == "/api/settings":
                err = scanner.update(body)
            elif self.path == "/api/replay":  # {action: play|pause|seek|sequence|fond, k}
                sdr = scanner.radar.sdr
                if body.get("action") == "fond":  # background = mean of a recorded sequence
                    err = scanner.background_from(body.get("k"))
                else:
                    err = sdr.control(str(body.get("action")), body.get("k")) if hasattr(sdr, "control") else "pas de rejeu"
            elif self.path == "/api/background":
                err = scanner.background(str(body.get("action")))
            elif self.path == "/api/mark":  # field note, saved with the recording (--record)
                text = str(body.get("text", ""))[:500]
                diag.log("REPERE", text)
                if scanner.recorder is not None:
                    scanner.recorder.mark(text)
                err = None
            elif self.path == "/api/settle_test":
                err = scanner.settle_test()
            elif self.path == "/api/clientlog":  # problems seen by the browser (app.js)
                for ev in list(body.get("events") or [])[:200]:
                    t = time.strftime("%H:%M:%S", time.localtime(float(ev.get("t", 0)) / 1000))
                    diag.log("PAGE", f"{self.client_address[0]} à {t} : {str(ev.get('msg'))[:300]}")
                err = None
            elif self.path == "/api/autocal":
                err = scanner.autocal(body.get("min"), body.get("max"), body.get("points"), body.get("tol_r"),
                                      body.get("tol_a"))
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


def scene_path(name: str) -> Path:
    """--scene: a path, or a scenario name of radar/scenarios ("clairiere_stationnaire")."""
    for p in (Path(name), HERE / name, HERE / "scenarios" / name, HERE / "scenarios" / f"{name}.json"):
        if p.is_file():
            return p
    raise SystemExit(f"scénario introuvable : {name} (voir radar/scenarios/)")


def main() -> None:
    from utils import rpi_ip, sdr_ip

    ap = argparse.ArgumentParser(description="Web radar lidar (Phaser + Pluto)")
    ap.add_argument("--sim", action="store_true", help="no hardware: simulated targets")
    ap.add_argument("--scene", default=None,
                    help="no hardware: realistic simulator on this scenario (radar/scenarios/*.json, or a name), real time")
    ap.add_argument("--rejeu", "--replay", default=None,
                    help="no hardware: replay a --record session (folder, or a name under donnees/), real time, same page")
    ap.add_argument("--config", default=None, help="named configuration to load at start-up (instead of the default one)")
    ap.add_argument("--sequence", default=None, help="with --rejeu: only this marked sequence (e.g. g = drone 30 m)")
    ap.add_argument("--sim-stale", action="store_true", help="with --sim: the first buffer after a beam change is stale")
    ap.add_argument("--steer", choices=["ram-seq", "ram-static", "spi"], default="ram-seq")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--sdr", default=sdr_ip, help=f"Pluto URI (default {sdr_ip})")
    ap.add_argument("--record", default=None, help="enregistre les IQ bruts de chaque angle dans ce dossier (rejeu : radar/outils/banc.py)")
    ap.add_argument("--record-max-mb", type=float, default=3000, help="arrête l'enregistrement au-delà (Mo)")
    ap.add_argument("--run-for", type=float, default=0, help="stop by itself after this many seconds (tests)")
    ap.add_argument("--configs", default=str(CONFIG_FILE), help="named configurations file (JSON)")
    ap.add_argument("--phaser", default=None, help=f"Phaser URI (default ip:localhost on the Pi, else {rpi_ip})")
    ap.add_argument("--logs", default=None, help="log directory (default: logs/ next to the configs file)")
    args = ap.parse_args()
    log_file = diag.tee_logs(Path(args.logs) if args.logs else Path(args.configs).resolve().parent / "logs")
    print(f"journal : {log_file}  (aussi sur http://<pi>:{args.port}/api/log)", flush=True)

    hub = Hub()
    fallback = None
    if args.scene:  # realistic simulator (radar/sources/simu), in real time: the page shows what the bench measures
        from sources.simu.radar import SimClock, make_radar as make_scene_radar
        from sources.simu.scene import Scene

        args.sim = True
        sc_path = scene_path(args.scene)
        radar = make_scene_radar(Scene.load(sc_path), SimClock(), realtime=True)
        steer: Any = SpiSteer(radar.phaser)
        steer.name = "scene"
    elif args.rejeu:  # replay of a recording (radar/sources/rejeu.py): fake radar under the same engine and page
        from sources.rejeu import make_replay_radar

        args.sim = True
        radar, rec_settings, rec_label = make_replay_radar(args.rejeu, args.sequence)
        steer: Any = SpiSteer(radar.phaser)
        steer.name = "rejeu"
    elif args.sim:
        from sources.sim import make_sim_radar  # radar/sources/sim.py

        radar = make_sim_radar(stale=args.sim_stale)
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
    if args.record:
        scanner.recorder = Recorder(args.record, radar, args.record_max_mb)
    if not scanner.config_file.exists() and CONFIG_EXAMPLE.exists():
        shutil.copyfile(CONFIG_EXAMPLE, scanner.config_file)
        print(f"{scanner.config_file} créé à partir de {CONFIG_EXAMPLE.name}", flush=True)
    if args.config:
        err = scanner.config_action("load", args.config)
        if err:
            raise SystemExit(f"--config : {err} (configurations : {', '.join(scanner.configs()['configs'])})")
        print(f"configuration « {args.config} » : chargée", flush=True)
    else:
        scanner.load_default_config()
    if args.rejeu:
        # without --config: every setting of the recording (as on the field); with --config: its processing
        # settings, but the acquisition stays the recording's (the data cannot change)
        keys = REPLAY_ACQ_KEYS if args.config else set(DEFAULTS) - CONFIG_SKIP
        err = scanner.update({k: v for k, v in rec_settings.items() if k in keys and k in DEFAULTS}, keep_fixed=True)
        scanner.fixed = {k: v for k, v in rec_settings.items() if k in REPLAY_ACQ_KEYS and k in DEFAULTS}
        what = "acquisition" if args.config else "tous les réglages"
        print(f"rejeu : {what} de l'enregistrement appliqués{' (' + err + ')' if err else ''}", flush=True)
        scanner._status(f"REJEU : {rec_label}")
    server = ThreadingHTTPServer(("0.0.0.0", args.port), make_handler(scanner, hub))
    server.daemon_threads = True

    def shutdown(signum: Any = None, *_: Any) -> None:
        names = {signal.SIGINT: "SIGINT (Ctrl-C)", signal.SIGTERM: "SIGTERM (kill / deploy.sh relancé)",
                 getattr(signal, "SIGHUP", -1): "SIGHUP : la session ssh de deploy.sh est COUPÉE (Wi-Fi ?) : le serveur s'arrête"}
        diag.log("ARRET", names.get(signum, "fin de --run-for") if signum is not None else "fin de --run-for")
        scanner.stop_flag.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)
    if hasattr(signal, "SIGHUP"):  # absent on Windows (--sim on the processing PC)
        signal.signal(signal.SIGHUP, shutdown)  # ssh connection lost: still switch the beam RAM off
    scanner.start()
    diag.Watchdog(scanner, hub, args.sdr, real_hw=not args.sim).start()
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
        if scanner.proc.is_alive():
            scanner.proc.join(timeout=3)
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
