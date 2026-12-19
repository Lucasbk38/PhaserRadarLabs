#!/usr/bin/env python3
"""FMCW radar with the Phaser (CN0566) and a PlutoSDR, with CFAR target ranges.

Cleaned-up copy of FMCW_RADAR_Waterfall.py (Jon Kraft, Jan 2024). Same radar:
continuous triangular chirp, no TDD, one FFT per Pluto buffer. Additions:
  - CA-CFAR detection on the beat spectrum. The range of each target is listed in
    the side panel and marked on the spectrum;
  - the spectrum and the waterfall can both be shown in distance.

Run it from this folder, because the calibration .pkl files are read from the
current directory:
    python FMCW_Radar_CFAR.py
"""

import os
import sys
from typing import Callable

import numpy as np
import pyqtgraph as pg
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QCloseEvent, QFontDatabase, QTransform
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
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
    C,
    Radar,
    Target,
    ca_cfar,
    cfar_bias_db,
    cfar_guard_bins,
    cfar_ref_bins,
    default_chirp_bw,
    fft_size,
    find_targets,
    max_targets,
    sample_rate,
    setup_hardware,
    spectrum_magnitude,
)

# ============================================================================ settings
# Hardware, chirp and CFAR defaults live in radar/sources/phaser.py (shared with the web scan on the Pi).
# Display
plot_half_width = 50e3   # Hz shown on each side of the tone (both beat sides of the triangle)
num_slices = 600         # waterfall history, in frames
bg_frames = 30           # spectra averaged for the background reference

# ============================================================================ GUI
class RadarWindow(QMainWindow):
    def __init__(self, radar: Radar):
        super().__init__()
        self.radar = radar
        self.freq = np.fft.fftshift(np.fft.fftfreq(fft_size, 1 / sample_rate))
        self.waterfall = np.full((num_slices, fft_size), -100.0)
        self.bg_mag: np.ndarray | None = None  # clutter reference (linear magnitude)
        self.bg_acc: np.ndarray | None = None  # accumulator while recording
        self.bg_count = 0

        self.setWindowTitle("Phaser FMCW radar + CFAR")
        self._build_ui()
        self._apply_axes()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update_frame)
        self.timer.start(0)

    # ------------------------------------------------------------------ layout
    def _slider(self, form: QFormLayout, name: str, lo: int, hi: int, value: int,
                fmt: str, on_change: Callable[[int], None] | None = None) -> QSlider:
        slider = QSlider(Qt.Horizontal)
        slider.setRange(lo, hi)
        slider.setValue(value)
        readout = QLabel(fmt.format(value))
        readout.setMinimumWidth(70)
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

        form = self._group(panel, "Chirp")
        self.bw_slider = self._slider(form, "Bandwidth", 100, 500, int(default_chirp_bw / 1e6), "{} MHz",
                                      lambda v: self.res_label.setText(f"range resolution {C / (2 * v * 1e6):.2f} m"))
        self.res_label = QLabel(f"range resolution {C / (2 * default_chirp_bw):.2f} m")
        set_bw = QPushButton("Set chirp bandwidth")
        set_bw.clicked.connect(self.set_bandwidth)
        form.addRow(self.res_label)
        form.addRow(set_bw)

        form = self._group(panel, "Display")
        self.distance_check = QCheckBox("Distance axis")
        self.distance_check.stateChanged.connect(self._apply_axes)
        form.addRow(self.distance_check)
        self.low_slider = self._slider(form, "Waterfall low", -100, 0, -45, "{} dB")
        self.high_slider = self._slider(form, "Waterfall high", -100, 0, -25, "{} dB")
        self._slider(form, "RX steering", -80, 80, 0, "{} deg", self.radar.steer)

        form = self._group(panel, "Background subtraction")
        self.bg_button = QPushButton("Record background")
        self.bg_button.clicked.connect(self.start_background)
        clear = QPushButton("Clear")
        clear.clicked.connect(self.clear_background)
        form.addRow(self.bg_button, clear)

        form = self._group(panel, "CFAR")
        self.cfar_check = QCheckBox("Detect targets")
        self.cfar_check.setChecked(True)
        self.thr_check = QCheckBox("Show threshold")
        self.thr_check.setChecked(True)
        form.addRow(self.cfar_check, self.thr_check)
        self.so_check = QCheckBox("Smallest-of (close targets)")
        form.addRow(self.so_check)
        self.bias_slider = self._slider(form, "Bias", 0, 40, cfar_bias_db, "{} dB")
        self.guard_slider = self._slider(form, "Guard cells", 1, 40, cfar_guard_bins, "{}")
        self.ref_slider = self._slider(form, "Reference cells", 1, 64, cfar_ref_bins, "{}")

        box = QGroupBox("Targets")
        self.targets_label = QLabel("-")
        self.targets_label.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.targets_label.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.targets_label.setMinimumHeight(130)
        QVBoxLayout(box).addWidget(self.targets_label)
        panel.addWidget(box)

        panel.addStretch()
        quit_button = QPushButton("Quit")
        quit_button.clicked.connect(self.close)
        panel.addWidget(quit_button)

        # Spectrum
        label_style = {"color": "#FFF", "font-size": "13pt"}
        self.fft_plot = pg.PlotWidget(title="Received signal: beat spectrum")
        self.fft_plot.setLabel("left", "Magnitude", units="dBFS", **label_style)
        self.fft_plot.showGrid(x=True, y=True, alpha=0.2)
        self.fft_plot.setYRange(-100, 0)
        self.curve = self.fft_plot.plot(pen=pg.mkPen("y", width=2))
        self.thr_curve = self.fft_plot.plot(pen=pg.mkPen("r", width=1.5, style=Qt.DashLine))
        self.markers = pg.ScatterPlotItem(symbol="t", size=14, brush=pg.mkBrush("c"), pen=pg.mkPen("w"))
        self.fft_plot.addItem(self.markers)
        self.marker_labels = []
        for _ in range(max_targets):
            text = pg.TextItem(color="c", anchor=(0.5, 1.6))
            self.fft_plot.addItem(text)
            self.marker_labels.append(text)

        # Waterfall: x = frames (newest at 0), y = frequency or distance
        self.wf_plot = pg.PlotWidget(title="Waterfall")
        self.wf_plot.setLabel("bottom", "Frames ago", **label_style)
        self.image = pg.ImageItem()
        self.wf_plot.addItem(self.image)
        viridis = np.array([[68, 1, 84, 255], [59, 82, 139, 255], [33, 145, 140, 255],
                            [94, 201, 98, 255], [253, 231, 37, 255]], dtype=np.ubyte)
        self.image.setLookupTable(pg.ColorMap(np.linspace(0, 1, 5), viridis).getLookupTable(0.0, 1.0, 256))

        plots = QVBoxLayout()
        plots.addWidget(self.fft_plot, 1)
        plots.addWidget(self.wf_plot, 1)
        root = QHBoxLayout()
        side = QWidget()
        side.setLayout(panel)
        side.setMaximumWidth(380)
        root.addWidget(side)
        root.addLayout(plots, 1)
        central = QWidget()
        central.setLayout(root)
        self.setCentralWidget(central)

    # ------------------------------------------------------------------ axes
    def _distance_mode(self) -> bool:
        return self.distance_check.isChecked()

    def _x_axis(self) -> np.ndarray:
        return self.radar.to_range(self.freq) if self._distance_mode() else self.freq

    def _apply_axes(self) -> None:
        """Frequency or distance on the spectrum x axis and the waterfall y axis."""
        label_style = {"color": "#FFF", "font-size": "13pt"}
        tone, r = self.radar.tone_freq, self.radar.to_range
        bin_hz = self.freq[1] - self.freq[0]
        tr = QTransform()
        if self._distance_mode():
            lo, hi = 0.0, float(r(tone + plot_half_width))
            self.fft_plot.setLabel("bottom", "Distance", units="m", **label_style)
            self.wf_plot.setLabel("left", "Distance", units="m", **label_style)
            tr.translate(0, float(r(self.freq[0])))
            tr.scale(1, float(r(self.freq[0] + bin_hz) - r(self.freq[0])))
        else:
            lo, hi = tone - plot_half_width, tone + plot_half_width
            self.fft_plot.setLabel("bottom", "Frequency", units="Hz", **label_style)
            self.wf_plot.setLabel("left", "Frequency", units="Hz", **label_style)
            tr.translate(0, float(self.freq[0]))
            tr.scale(1, bin_hz)
        self.fft_plot.getViewBox().setRange(xRange=(lo, hi), padding=0)
        self.image.setTransform(tr)
        self.wf_plot.getViewBox().setRange(xRange=(0, num_slices), yRange=(lo, hi), padding=0)

    # ------------------------------------------------------------------ actions
    def set_bandwidth(self) -> None:
        self.radar.set_bw(self.bw_slider.value() * 1e6)
        self._apply_axes()  # the distance axis depends on the slope

    def start_background(self) -> None:
        """Average the next bg_frames spectra (with the scene empty) as the clutter reference."""
        self.bg_mag, self.bg_acc, self.bg_count = None, np.zeros(fft_size), 0
        self.bg_button.setText("Recording...")

    def clear_background(self) -> None:
        self.bg_mag, self.bg_acc, self.bg_count = None, None, 0
        self.bg_button.setText("Record background")

    def _subtract_background(self, mag: np.ndarray) -> np.ndarray:
        if self.bg_acc is not None:
            self.bg_acc += mag
            self.bg_count += 1
            if self.bg_count >= bg_frames:
                self.bg_mag, self.bg_acc = self.bg_acc / self.bg_count, None
                self.bg_button.setText("Background recorded")
        if self.bg_mag is not None:
            mag = np.maximum(mag - self.bg_mag, 0.0)
        return mag

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 (Qt name)
        self.timer.stop()
        self.radar.stop()
        event.accept()

    # ------------------------------------------------------------------ main loop
    def update_frame(self) -> None:
        power = self._subtract_background(spectrum_magnitude(self.radar.sdr.rx())) ** 2
        db = 10 * np.log10(np.maximum(power, 1e-12))
        x = self._x_axis()
        self.curve.setData(x, db)

        targets: list[Target] = []
        if self.cfar_check.isChecked():
            thr = ca_cfar(power, self.guard_slider.value(), self.ref_slider.value(), self.bias_slider.value(),
                          smallest=self.so_check.isChecked())
            band = (self.radar.tone_freq, self.radar.tone_freq + plot_half_width)
            targets = find_targets(self.freq, power, thr, band, 1 / self.radar.ramp_time_s, self.radar.to_range)
            if self.thr_check.isChecked():
                with np.errstate(invalid="ignore"):
                    self.thr_curve.setData(x, 10 * np.log10(np.maximum(thr, 1e-12)), connect="finite")
            else:
                self.thr_curve.setData([], [])
        else:
            self.thr_curve.setData([], [])
        self._show_targets(targets)

        self.waterfall = np.roll(self.waterfall, 1, axis=0)
        self.waterfall[0] = db
        self.image.setImage(self.waterfall, autoLevels=False,
                            levels=(self.low_slider.value(), max(self.high_slider.value(), self.low_slider.value() + 1)))

    def _show_targets(self, targets: list[Target]) -> None:
        xs = [t.range_m if self._distance_mode() else t.freq for t in targets]
        self.markers.setData(xs, [t.level_db for t in targets])
        for i, text in enumerate(self.marker_labels):
            if i < len(targets):
                text.setText(f"{targets[i].range_m:.2f} m")
                text.setPos(xs[i], targets[i].level_db)
                text.show()
            else:
                text.hide()
        if not self.cfar_check.isChecked():
            self.targets_label.setText("CFAR off")
        elif not targets:
            self.targets_label.setText("no target")
        else:
            lines = ["#  range     level"] + [
                f"{i + 1}  {t.range_m:5.2f} m  {t.level_db:6.1f} dB" for i, t in enumerate(targets)]
            self.targets_label.setText("\n".join(lines))


def main() -> None:
    radar = setup_hardware()
    app = QApplication(sys.argv)
    win = RadarWindow(radar)
    win.showMaximized()
    code = app.exec_()
    os._exit(code)  # skip libiio's segfault at interpreter shutdown


if __name__ == "__main__":
    main()
