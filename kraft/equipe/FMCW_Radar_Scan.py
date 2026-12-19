#!/usr/bin/env python3
"""Beam-scanning FMCW radar: a "radar lidar" with the Phaser (CN0566) and a PlutoSDR.

Same radar as FMCW_Radar_CFAR.py (continuous triangular chirp, no TDD), but the
receive beam sweeps back and forth over an angle range. At each angle:
  1. steer the beam, drop the stale Pluto buffer(s), take one capture;
  2. beat spectrum -> CFAR along range -> targets;
  3. keep the closest target: one point r(theta).
The top view shows these points like a 2D lidar (x = -r sin(theta), y = r cos(theta)): angle > 0 is drawn on the left.
The B-scan below shows the whole range profile against the steering angle.

Limits, see the README / chat explanation:
  - the beam is wide (about 13 deg with a uniform taper, about 22 deg with Blackman),
    so one reflector is seen over several angles;
  - a strong reflector also shows up in the sidelobes of every other steering angle,
    at the same range. CFAR works along range only and cannot tell these ghosts from
    real targets: they draw arcs of constant range on the top view.
  - the capture phase is not coherent from one angle to the next (no TDD sync),
    so only power can be combined across angles.

The sign of the angle depends on how the board faces the scene: check it with one
reflector placed to one side, and tick "Mirror left / right" if it shows on the wrong side.

Speed: the Raspberry Pi is reached over the network and pyadi-iio sends one request per
element phase plus one latch per ADAR1000 (10 round trips per angle). Over Wi-Fi that is most
of the time per angle. ParallelSteer sends the 8 phases at once over 8 connections (about
2 round trips); a cable between the Mac and the Pi helps far more.

Run it from this folder (the calibration .pkl files are read from the current directory):
    python FMCW_Radar_Scan.py
"""

import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

import numpy as np
import pyqtgraph as pg
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QCloseEvent, QFontDatabase, QTransform
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "radar"))  # ex fmcw_core.py
from sources.phaser import (  # noqa: E402
    BLACKMAN_TAPER,
    C,
    Radar,
    ca_cfar,
    default_chirp_bw,
    fft_size,
    find_targets,
    sample_rate,
    setup_hardware,
    spectrum_magnitude,
)
from utils import rpi_ip

# ============================================================================ settings
# Scan
scan_start_deg = -60
scan_stop_deg = 60
scan_step_deg = 2          # the beam is ~13 deg wide (uniform taper): 2 deg oversamples it
settle_reads = 1           # captures dropped after each steering change
max_range_m = 6.0          # 50 kHz of beat at 500 MHz is ~6.4 m
min_range_dm = 8           # closest range kept, in decimetres. On our bench the TX -> RX leakage
                           # shows at 0.55-0.7 m at every angle; below ~0.9 m we are in the near
                           # field of the array anyway, where the beam pattern does not hold

# Receive taper (ADAR1000 gain codes 0..127, applied with the gain calibration)
TAPERS = {
    "Blackman (low sidelobes, wide beam)": BLACKMAN_TAPER,
    "Hamming": [10, 32, 82, 121, 121, 82, 32, 10],
    "Uniform (narrow beam, -13 dB sidelobes)": [127] * 8,
}

# CFAR along range
cfar_guard_bins = 14
cfar_ref_bins = 16
cfar_bias_db = 15

bg_reads = 4               # captures averaged per angle for the background sweep
edge_margin_m = 1.0        # targets are searched up to max range + this, then cut at max range:
                           # otherwise the skirt of a reflector just beyond max range gives
                           # false "targets" at the edge


# ============================================================================ hardware helpers
def set_taper(radar: Radar, gains: list[int]) -> None:
    for ch, gain in enumerate(gains):
        radar.phaser.set_chan_gain(ch, gain, apply_cal=True)


def capture_power(radar: Radar, reads: int = 1) -> np.ndarray:
    """Mean magnitude spectrum of reads captures (linear, fftshifted)."""
    mag = spectrum_magnitude(radar.sdr.rx())
    for _ in range(reads - 1):
        mag = mag + spectrum_magnitude(radar.sdr.rx())
    return mag / reads


class ParallelSteer:
    """Writes the 8 element phases at the same time, one iiod connection per element.

    Same values as CN0566.set_beam_phase_diff (quantized phase step + phase calibration),
    but the 8 network requests and the 2 latches overlap instead of running one after
    the other: about 2 round trips to the Pi instead of 10.
    """

    def __init__(self, phaser: Any, uri: str):
        import iio  # pylibiio, already a pyadi-iio dependency

        self.step = float(phaser.phase_step_size)
        self.pcal = [float(p) for p in phaser.pcal]
        self.contexts: list[Any] = []  # keep them alive
        self.phase_attrs: list[Any] = []
        latches: dict[str, Any] = {}
        for ch in range(8):
            element = phaser.elements.get(ch + 1)
            dev_name = element.adar1000_parent._ctrl.name
            ctx = iio.Context(uri)
            dev: Any = ctx.find_device(dev_name)
            chan = dev.find_channel(f"voltage{element.adar1000_channel}", False)
            self.contexts.append(ctx)
            self.phase_attrs.append(chan.attrs["phase"])
            latches.setdefault(dev_name, dev.attrs["rx_load_spi"])
        self.latches = list(latches.values())
        self.pool = ThreadPoolExecutor(max_workers=8)

    def __call__(self, phase_diff: float) -> None:
        values = [(np.rint(phase_diff * ch / self.step) * self.step + self.pcal[ch]) % 360.0 for ch in range(8)]
        list(self.pool.map(_write_attr, self.phase_attrs, values))
        list(self.pool.map(_write_attr, self.latches, [1] * len(self.latches)))


def _write_attr(attr: Any, value: Any) -> None:
    attr.value = str(value)


def make_parallel_steer(radar: Radar) -> Callable[[float], None] | None:
    """ParallelSteer if it writes the same phases as pyadi-iio, else None (pyadi-iio is used).

    Also prints the time per steering change with both methods.
    """
    phaser = radar.phaser
    try:
        fast = ParallelSteer(phaser, rpi_ip)
    except Exception as ex:  # noqa: BLE001 (any failure -> keep the slow, known-good path)
        print(f"ParallelSteer unavailable ({ex}): using pyadi-iio steering")
        return None

    def readback() -> list[float]:
        return [round(float(phaser.elements.get(ch + 1).rx_phase), 2) for ch in range(8)]

    test = radar.phase_diff(23.0)
    t0 = time.perf_counter()
    for _ in range(3):
        phaser.set_beam_phase_diff(test)
    t_slow = (time.perf_counter() - t0) / 3
    expected = readback()
    phaser.set_beam_phase_diff(0.0)
    t0 = time.perf_counter()
    for _ in range(3):
        fast(test)
    t_fast = (time.perf_counter() - t0) / 3
    got = readback()
    radar.steer(0.0)
    if got != expected:
        print(f"ParallelSteer wrote {got}, pyadi-iio {expected}: using pyadi-iio steering")
        return None
    print(f"Steering change: pyadi-iio {t_slow * 1e3:.0f} ms, parallel {t_fast * 1e3:.0f} ms (using parallel)")
    return fast


# ============================================================================ GUI
class ScanWindow(QMainWindow):
    def __init__(self, radar: Radar, write_phase: Callable[[float], None] | None = None):
        super().__init__()
        self.radar = radar
        # writes one phase step to the array (parallel version if available)
        self.write_phase = write_phase or radar.phaser.set_beam_phase_diff
        self.freq = np.fft.fftshift(np.fft.fftfreq(fft_size, 1 / sample_rate))
        self.cmap: Any = pg.colormap.get("viridis")
        self.lut = self.cmap.getLookupTable(nPts=256)  # RGB rows, for the point colours
        self.paused = False

        self.setWindowTitle("Phaser FMCW beam scan (radar lidar)")
        self._build_ui()
        self.change_taper()
        self.apply_scan()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.step)
        self.timer.start(0)

    # ------------------------------------------------------------------ layout helpers
    def _slider(self, form: QFormLayout, name: str, lo: int, hi: int, value: int,
                fmt: str, on_change: Callable[[int], None] | None = None) -> QSlider:
        slider = QSlider(Qt.Horizontal)
        slider.setRange(lo, hi)
        slider.setValue(value)
        readout = QLabel(fmt.format(value))
        readout.setMinimumWidth(60)
        slider.valueChanged.connect(lambda v: readout.setText(fmt.format(v)))
        if on_change:
            slider.valueChanged.connect(on_change)
        row = QHBoxLayout()
        row.addWidget(slider)
        row.addWidget(readout)
        form.addRow(name, row)
        return slider

    def _group(self, panel: QVBoxLayout, title: str) -> QFormLayout:
        box = QGroupBox(title)
        form = QFormLayout(box)
        panel.addWidget(box)
        return form

    def _build_ui(self) -> None:
        panel = QVBoxLayout()

        form = self._group(panel, "Scan")
        self.start_slider = self._slider(form, "From", -80, 0, scan_start_deg, "{} deg")
        self.stop_slider = self._slider(form, "To", 0, 80, scan_stop_deg, "{} deg")
        self.step_slider = self._slider(form, "Step", 1, 10, scan_step_deg, "{} deg")
        self.range_slider = self._slider(form, "Max range", 1, 10, int(max_range_m), "{} m")
        # On the bench, TX -> RX leakage shows at ~0.6 m at every angle: raise this or record a background
        self.min_slider = self._slider(form, "Min range", 0, 30, int(min_range_dm), "{} dm")
        self.settle_slider = self._slider(form, "Dropped reads", 0, 3, settle_reads, "{}")
        apply = QPushButton("Apply scan settings")
        apply.clicked.connect(self.apply_scan)
        form.addRow(apply)
        self.taper_box = QComboBox()
        self.taper_box.addItems(list(TAPERS))
        self.taper_box.currentIndexChanged.connect(self.change_taper)
        form.addRow("Taper", self.taper_box)
        self.pause_button = QPushButton("Pause")
        self.pause_button.clicked.connect(self.toggle_pause)
        form.addRow(self.pause_button)

        form = self._group(panel, "Chirp")
        self.bw_slider = self._slider(form, "Bandwidth", 100, 500, int(default_chirp_bw / 1e6), "{} MHz")
        set_bw = QPushButton("Set chirp bandwidth")
        set_bw.clicked.connect(self.set_bandwidth)
        form.addRow(set_bw)

        form = self._group(panel, "CFAR (along range)")
        self.bias_slider = self._slider(form, "Bias", 0, 40, cfar_bias_db, "{} dB")
        self.guard_slider = self._slider(form, "Guard cells", 1, 40, cfar_guard_bins, "{}")
        self.ref_slider = self._slider(form, "Reference cells", 2, 60, cfar_ref_bins, "{}")
        self.so_check = QCheckBox("Smallest-of (close targets)")
        form.addRow(self.so_check)

        form = self._group(panel, "Background")
        self.bg_button = QPushButton("Record background sweep")
        self.bg_button.setToolTip("Empty the scene, then record: one averaged spectrum per angle")
        self.bg_button.clicked.connect(self.start_background)
        clear = QPushButton("Clear")
        clear.clicked.connect(self.clear_background)
        row = QHBoxLayout()
        row.addWidget(self.bg_button)
        row.addWidget(clear)
        form.addRow(row)

        form = self._group(panel, "Display")
        self.mirror_check = QCheckBox("Mirror left / right")
        self.mirror_check.stateChanged.connect(self._redraw_points)
        self.all_check = QCheckBox("Show every CFAR detection (grey)")
        self.all_check.stateChanged.connect(self._redraw_points)
        self.prev_check = QCheckBox("Keep previous sweep (faded)")
        self.prev_check.setChecked(True)
        self.prev_check.stateChanged.connect(self._redraw_points)
        for w in (self.mirror_check, self.all_check, self.prev_check):
            form.addRow(w)
        self.low_slider = self._slider(form, "B-scan low", -100, 0, -60, "{} dB")
        self.high_slider = self._slider(form, "B-scan high", -100, 0, -25, "{} dB")

        self.info_label = QLabel()
        self.info_label.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        panel.addWidget(self.info_label)
        panel.addStretch()
        quit_button = QPushButton("Quit")
        quit_button.clicked.connect(self.close)
        panel.addWidget(quit_button)

        # Top view
        self.top = pg.PlotWidget()
        self.top.setAspectLocked(True)
        self.top.showGrid(x=False, y=False)
        self.top.setLabel("bottom", "Cross range", units="m")
        self.top.setLabel("left", "Down range", units="m")
        self.top.setTitle("Top view: closest target at each angle (+ = left)")
        self.grid_items: list[Any] = []
        self.beam_line = self.top.plot(pen=pg.mkPen((255, 80, 80), width=2))
        self.all_pts = pg.ScatterPlotItem(size=5, pen=None, brush=pg.mkBrush(150, 150, 150, 160))
        self.prev_pts = pg.ScatterPlotItem(size=8, pen=None)
        self.cur_pts = pg.ScatterPlotItem(size=11, pen=pg.mkPen("w", width=1))
        for item in (self.all_pts, self.prev_pts, self.cur_pts):
            self.top.addItem(item)

        # B-scan: range profile against angle
        self.bscan = pg.PlotWidget()
        self.bscan.getViewBox().invertX(True)  # angle > 0 on the left, as in the top view
        self.bscan.setLabel("bottom", "Steering angle (+ = left)", units="deg")
        self.bscan.setLabel("left", "Range", units="m")
        self.bscan.setTitle("B-scan (range profile at each angle) and closest points")
        self.image = pg.ImageItem()
        self.image.setColorMap(self.cmap)
        self.bscan.addItem(self.image)
        self.bscan_pts = pg.ScatterPlotItem(size=7, pen=pg.mkPen("w"), brush=pg.mkBrush(255, 80, 80))
        self.bscan.addItem(self.bscan_pts)
        self.bscan_cursor = pg.InfiniteLine(angle=90, pen=pg.mkPen((255, 80, 80), width=1))
        self.bscan.addItem(self.bscan_cursor)

        plots = QHBoxLayout()
        plots.addWidget(self.top, 3)
        plots.addWidget(self.bscan, 2)
        root = QHBoxLayout()
        side = QWidget()
        side.setLayout(panel)
        side.setMaximumWidth(380)
        root.addWidget(side)
        root.addLayout(plots, 1)
        central = QWidget()
        central.setLayout(root)
        self.setCentralWidget(central)

    # ------------------------------------------------------------------ scan state
    def apply_scan(self) -> None:
        """(Re)build the angle grid and range axis. Clears the data and the background."""
        start, stop = self.start_slider.value(), self.stop_slider.value()
        step = self.step_slider.value()
        self.angles = np.arange(start, stop + step / 2, step, dtype=float)
        self.max_range = float(self.range_slider.value())

        r = self.radar
        f_max = r.tone_freq + 2 * (self.max_range + r.range_offset) * r.slope / C
        self.f_search = r.tone_freq + 2 * (self.max_range + edge_margin_m + r.range_offset) * r.slope / C
        self.bins = np.flatnonzero((self.freq > r.tone_freq) & (self.freq <= f_max))
        self.ranges = r.to_range(self.freq[self.bins])

        n = len(self.angles)
        self.profile_db = np.full((n, len(self.bins)), -120.0)
        self.closest = np.full(n, np.nan)
        self.closest_db = np.full(n, np.nan)
        self.prev = np.full(n, np.nan)
        self.prev_db = np.full(n, np.nan)
        self.all_dets: list[list[float]] = [[] for _ in range(n)]
        self.idx, self.direction = 0, 1
        self.sweep_t0 = time.monotonic()
        self.sweep_time = float("nan")
        self.clear_background()
        self._draw_grid()

        tr = QTransform()
        dr = float(self.ranges[1] - self.ranges[0]) if len(self.ranges) > 1 else 1.0
        tr.translate(self.angles[0] - step / 2, float(self.ranges[0]) - dr / 2)
        tr.scale(step, dr)
        self.image.setTransform(tr)
        self.bscan.getViewBox().setRange(xRange=(self.angles[0] - step / 2, self.angles[-1] + step / 2),
                                         yRange=(0, self.max_range), padding=0)

    def _draw_grid(self) -> None:
        """Range rings every metre and spokes every 30 deg over the scanned sector."""
        for item in self.grid_items:
            self.top.removeItem(item)
        self.grid_items = []
        pen = pg.mkPen((90, 90, 90), width=1, style=Qt.DashLine)
        lo, hi = np.radians(self.angles[0]), np.radians(self.angles[-1])
        th = np.linspace(lo, hi, 200)
        for rr in range(1, int(self.max_range) + 1):
            self.grid_items.append(self.top.plot(-rr * np.sin(th), rr * np.cos(th), pen=pen))
            label = pg.TextItem(f"{rr} m", color=(150, 150, 150), anchor=(0.5, 1))
            label.setPos(0, rr)
            self.top.addItem(label)
            self.grid_items.append(label)
        for a in np.arange(-90, 91, 30):
            if np.radians(a) < lo - 1e-9 or np.radians(a) > hi + 1e-9:
                continue
            s, c = np.sin(np.radians(a)), np.cos(np.radians(a))
            self.grid_items.append(self.top.plot([0, -self.max_range * s], [0, self.max_range * c], pen=pen))
        half = self.max_range * max(abs(np.sin(lo)), abs(np.sin(hi)), 0.3)
        self.top.getViewBox().setRange(xRange=(-half, half), yRange=(0, self.max_range * 1.05), padding=0.02)

    # ------------------------------------------------------------------ actions
    def change_taper(self) -> None:
        set_taper(self.radar, TAPERS[self.taper_box.currentText()])

    def set_bandwidth(self) -> None:
        self.radar.set_bw(self.bw_slider.value() * 1e6)
        self.apply_scan()  # the range axis depends on the slope

    def toggle_pause(self) -> None:
        self.paused = not self.paused
        self.pause_button.setText("Resume" if self.paused else "Pause")

    def start_background(self) -> None:
        self.bg = np.zeros((len(self.angles), fft_size))
        self.bg_done = np.zeros(len(self.angles), bool)
        self.bg_recording = True
        self.bg_button.setText("Recording (one sweep)...")

    def clear_background(self) -> None:
        self.bg: np.ndarray | None = None
        self.bg_done = np.zeros(len(self.angles), bool)
        self.bg_recording = False
        if hasattr(self, "bg_button"):
            self.bg_button.setText("Record background sweep")

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 (Qt name)
        self.timer.stop()
        self.radar.stop()
        event.accept()

    # ------------------------------------------------------------------ main loop
    def step(self) -> None:
        """Measure one angle, then move the beam to the next one (back and forth)."""
        if self.paused:
            return
        i = self.idx
        t0 = time.perf_counter()
        self.write_phase(self.radar.phase_diff(float(self.angles[i])))
        t_steer = time.perf_counter() - t0
        for _ in range(self.settle_slider.value()):
            self.radar.sdr.rx()  # this buffer may have started before the new phases were set

        if self.bg_recording and self.bg is not None:
            mag = capture_power(self.radar, bg_reads)
            self.bg[i] = mag
            self.bg_done[i] = True
            if self.bg_done.all():
                self.bg_recording = False
                self.bg_button.setText("Background recorded")
        else:
            mag = capture_power(self.radar)
        t_rx = time.perf_counter() - t0 - t_steer
        if self.bg is not None and not self.bg_recording:
            mag = np.maximum(mag - self.bg[i], 0.0)
        power = mag**2

        thr = ca_cfar(power, self.guard_slider.value(), self.ref_slider.value(), self.bias_slider.value(),
                      smallest=self.so_check.isChecked())
        band = (self.radar.tone_freq, self.f_search)
        targets = find_targets(self.freq, power, thr, band, 1 / self.radar.ramp_time_s, self.radar.to_range,
                               limit=20)
        r_min = self.min_slider.value() / 10
        targets = [t for t in targets if r_min <= t.range_m <= self.max_range]

        self.profile_db[i] = 10 * np.log10(np.maximum(power[self.bins], 1e-12))
        self.all_dets[i] = [t.range_m for t in targets]
        nearest = min(targets, key=lambda t: t.range_m) if targets else None
        self.closest[i] = nearest.range_m if nearest else np.nan
        self.closest_db[i] = nearest.level_db if nearest else np.nan
        self.t_steer, self.t_rx = t_steer, t_rx

        self._redraw_points()
        self.image.setImage(self.profile_db, autoLevels=False,
                            levels=(self.low_slider.value(), max(self.high_slider.value(), self.low_slider.value() + 1)))
        self.bscan_cursor.setValue(self.angles[i])

        # next angle; at either end, the sweep is complete
        nxt = i + self.direction
        if nxt < 0 or nxt >= len(self.angles):
            self.direction = -self.direction
            nxt = i + self.direction if len(self.angles) > 1 else i
            self.prev, self.prev_db = self.closest.copy(), self.closest_db.copy()
            now = time.monotonic()
            self.sweep_time, self.sweep_t0 = now - self.sweep_t0, now
        self.idx = nxt

    def _xy(self, angles: np.ndarray, ranges: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        # angle > 0 is on the left of the top view (x < 0); "Mirror" flips it
        sgn = 1 if self.mirror_check.isChecked() else -1
        th = np.radians(angles)
        return sgn * ranges * np.sin(th), ranges * np.cos(th)

    def _brushes(self, level_db: np.ndarray, alpha: int) -> list:
        lo, hi = self.low_slider.value(), max(self.high_slider.value(), self.low_slider.value() + 1)
        k = (np.clip((level_db - lo) / (hi - lo), 0, 1) * 255).astype(int)
        return [pg.mkBrush(*self.lut[j][:3], alpha) for j in k]

    def _redraw_points(self) -> None:
        if not hasattr(self, "closest"):
            return
        ok = ~np.isnan(self.closest)
        x, y = self._xy(self.angles[ok], self.closest[ok])
        self.cur_pts.setData(x, y, brush=self._brushes(self.closest_db[ok], 255))
        self.bscan_pts.setData(self.angles[ok], self.closest[ok])

        okp = ~np.isnan(self.prev) & self.prev_check.isChecked()
        x, y = self._xy(self.angles[okp], self.prev[okp])
        self.prev_pts.setData(x, y, brush=self._brushes(self.prev_db[okp], 90))

        if self.all_check.isChecked():
            a = np.array([self.angles[k] for k, d in enumerate(self.all_dets) for _ in d])
            r = np.array([v for d in self.all_dets for v in d])
            x, y = self._xy(a, r) if len(r) else ([], [])
            self.all_pts.setData(x, y)
        else:
            self.all_pts.setData([], [])

        sgn = 1 if self.mirror_check.isChecked() else -1
        th = np.radians(self.angles[self.idx])
        self.beam_line.setData([0, sgn * self.max_range * np.sin(th)], [0, self.max_range * np.cos(th)])
        n_pts = int(ok.sum())
        self.info_label.setText(
            f"angles     {len(self.angles)}\n"
            f"points     {n_pts}\n"
            f"sweep      {self.sweep_time:.1f} s\n"
            f"per angle  steer {getattr(self, 't_steer', 0) * 1e3:.0f} ms, rx {getattr(self, 't_rx', 0) * 1e3:.0f} ms\n"
            f"background {'on' if self.bg is not None and not self.bg_recording else 'off'}")


def main() -> None:
    radar = setup_hardware()
    # One kernel buffer: each rx() then starts capturing when it is called, so a capture
    # cannot date from before the last steering change. Must be set before the first rx().
    rxadc = getattr(radar.sdr, "_rxadc", None)
    if rxadc is not None:
        rxadc.set_kernel_buffers_count(1)
    app = QApplication(sys.argv)
    win = ScanWindow(radar, make_parallel_steer(radar))
    win.showMaximized()
    code = app.exec_()
    os._exit(code)  # skip libiio's segfault at interpreter shutdown


if __name__ == "__main__":
    main()
