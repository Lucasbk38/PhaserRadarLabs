#!/usr/bin/env python3
"""FMCW radar core for the Phaser (CN0566) + PlutoSDR: settings, hardware setup,
processing (spectrum, CA/SO-CFAR, target ranges). No Qt import, so it also runs on
the Phaser's Raspberry Pi (python 3.9) for radar/server.py (ex fmcw_core.py).

Used by radar/server.py and the team's Qt apps (kraft/equipe/FMCW_Radar_CFAR.py, FMCW_Radar_Scan.py).
"""

from __future__ import annotations  # "int | None" annotations on python 3.9 (the Pi)

from dataclasses import dataclass
from typing import Any, Callable

import adi
import numpy as np

if not hasattr(np, "_core"):
    # numpy 1.x (the Pi) cannot unpickle the calibration .pkl files written by numpy 2 (the Mac):
    # they refer to numpy._core, which numpy 1.x calls numpy.core
    import sys

    import numpy.core.multiarray as _multiarray

    sys.modules.setdefault("numpy._core", np.core)
    sys.modules.setdefault("numpy._core.multiarray", _multiarray)

import sys
from pathlib import Path

RADAR = Path(__file__).resolve().parent.parent  # radar/ : utils.py, sources/, calibration/
if str(RADAR) not in sys.path:
    sys.path.insert(0, str(RADAR))
CAL_DIR = RADAR / "calibration"  # gain_cal_val.pkl, phase_cal_val.pkl of OUR board

from sources.tdd_reset import reset_tdd
from utils import rpi_ip, sdr_ip

# ============================================================================ settings
C = 3e8

# Pluto
sample_rate = 600e3      # Hz
center_freq = 2.1e9      # Pluto RX/TX LO = the IF, Hz
signal_freq = 100e3      # offset of the transmitted tone from the Pluto LO, Hz
fft_size = 4096          # samples per buffer = FFT size (146 Hz per bin)
rx_gain_db = 30          # -3 .. 70
tx_gain_db = 0           # -88 .. 0 (TX channel 2, the one wired to the Phaser)

# Phaser chirp (ADF4159). The LO sweeps output_freq .. output_freq + chirp bandwidth.
# This board's PLL unlocks above ~12.55 GHz (see CLAUDE.md), so the top of the chirp
# must stay below that. RF = LO - center_freq, i.e. 9.9 .. 10.4 GHz here.
# The original lab used output_freq = 12.145e9, which put the top 100 MHz of the chirp unlocked.
output_freq = 12.0e9     # Hz
default_chirp_bw = 500e6 # Hz (the slider goes from 100 to 500 MHz)
ramp_time_us = 500       # one ramp (up or down) of the triangle
num_steps = 500          # frequency steps per ramp

# The RF cable is crossed once and the air path twice, so the cable adds
# L / (2 * VF) of apparent range
cable_length = 1.5       # m
cable_vf = 0.69          # velocity factor (RG316)


# CFAR
cfar_guard_bins = 14     # one bin is 146 Hz. A target's peak spreads over +/-2 kHz (1 / ramp time)
cfar_ref_bins = 16
cfar_bias_db = 15
min_range_m = 0.2        # closer detections are TX -> RX leakage
max_targets = 5

BLACKMAN_TAPER = [8, 34, 84, 127, 127, 84, 34, 8]
ELEMENT_SPACING = 0.014  # m


# ============================================================================ hardware
@dataclass
class Radar:
    sdr: Any
    phaser: Any
    tone_freq: float     # the actual transmitted tone (signal_freq rounded to an FFT bin)
    ramp_time_s: float   # what the ADF4159 really programmed
    bw: float            # current chirp bandwidth
    n_samples: int = fft_size  # samples per RX buffer (= FFT size); 4096, 8192 or 16384 in the web scan
    range_corr: float = 0.0    # extra apparent range (m) on top of the cable, e.g. the horn's own cable and feed

    @property
    def slope(self) -> float:
        return self.bw / self.ramp_time_s

    @property
    def range_offset(self) -> float:
        return cable_length / (2 * cable_vf) + self.range_corr

    def to_range(self, freq: Any) -> Any:
        """Beat frequency (Hz, up-ramp side) to target range (m)."""
        return (freq - self.tone_freq) * C / (2 * self.slope) - self.range_offset

    def set_bw(self, bw: float) -> None:
        self.bw = bw
        self.phaser.freq_dev_range = int(bw / 4)  # the ADF4159 runs at LO / 4
        self.phaser.enable = 0                     # latch the registers

    def set_n_samples(self, n: int) -> None:
        """Change the RX buffer size. The libiio RX buffer is created with the size in force at
        its first rx(), so it must be destroyed for the new size to apply."""
        self.sdr.rx_buffer_size = int(n)
        self.sdr.rx_destroy_buffer()
        self.n_samples = int(n)

    def phase_diff(self, angle_deg: float) -> float:
        """Phase step between adjacent elements (deg) that points the beam at angle_deg.

        ANGLE CONVENTION of the whole repository (radar/server.py, simulators, page): trigonometric, seen
        from above. 0 = straight ahead, angle > 0 = to the LEFT of the array, angle < 0 = to
        the right. (Measured on the bench: a person on the left used to come out at a negative
        angle with the opposite sign, hence the minus sign here.)"""
        rf_center = output_freq + self.bw / 2 - center_freq
        return -360 * ELEMENT_SPACING * np.sin(np.radians(angle_deg)) * rf_center / C

    def steer(self, angle_deg: float) -> None:
        self.phaser.set_beam_phase_diff(self.phase_diff(angle_deg))

    def stop(self) -> None:
        self.sdr.tx_destroy_buffer()


def setup_hardware(sdr_uri: str = sdr_ip, phaser_uri: str = rpi_ip) -> Radar:
    """Configure the Pluto and the Phaser. The URIs default to utils.py (Mac side);
    on the Raspberry Pi itself use phaser_uri="ip:localhost"."""
    reset_tdd(sdr_uri)  # undo the TDD state the ChirpSync / Range_Doppler labs leave behind

    sdr: Any = adi.ad9361(uri=sdr_uri)  # pyright: ignore[reportAbstractUsage]  (pyadi-iio typing false positive)
    phaser: Any = adi.CN0566(uri=phaser_uri, sdr=sdr)
    # A radar/server.py that died without cleaning up leaves the ADAR1000s on their beam
    # RAM: the SPI gains and phases written below would then be silently ignored.
    for dev in phaser.devices.values():
        for attr in ("sequencer_enable", "beam_mem_enable"):
            dev._ctrl.attrs[attr].value = "0"
    # pyadi-iio creates the GPIO attributes at runtime (older versions call them "gpios")
    gpios: Any = getattr(phaser, "_gpios", None) or getattr(phaser, "gpios")

    # Receive array: calibrated, Blackman taper, beam at 0 deg
    phaser.configure(device_mode="rx")
    phaser.load_gain_cal(str(CAL_DIR / "gain_cal_val.pkl"))
    phaser.load_phase_cal(str(CAL_DIR / "phase_cal_val.pkl"))
    for ch, gain in enumerate(BLACKMAN_TAPER):
        phaser.set_chan_phase(ch, 0)
        phaser.set_chan_gain(ch, gain, apply_cal=True)

    gpios.gpio_tx_sw = 0    # 0 = TX_OUT_2, 1 = TX_OUT_1
    gpios.gpio_vctrl_1 = 1  # use the onboard PLL/LO
    gpios.gpio_vctrl_2 = 1  # send the LO to the TX circuitry

    # Pluto RX
    sdr.sample_rate = int(sample_rate)
    sdr.rx_lo = int(center_freq)
    sdr.rx_enabled_channels = [0, 1]
    sdr.rx_buffer_size = fft_size
    sdr.gain_control_mode_chan0 = "manual"
    sdr.gain_control_mode_chan1 = "manual"
    sdr.rx_hardwaregain_chan0 = rx_gain_db
    sdr.rx_hardwaregain_chan1 = rx_gain_db
    # Pluto TX
    sdr.tx_lo = int(center_freq)
    sdr.tx_enabled_channels = [0, 1]
    sdr.tx_cyclic_buffer = True
    sdr.tx_hardwaregain_chan0 = -88
    sdr.tx_hardwaregain_chan1 = tx_gain_db

    # Chirp: continuous triangle
    phaser.frequency = int(output_freq / 4)
    phaser.freq_dev_range = int(default_chirp_bw / 4)
    phaser.freq_dev_step = int(default_chirp_bw / 4 / num_steps)
    phaser.freq_dev_time = int(ramp_time_us)
    phaser.delay_word = 4095
    phaser.delay_clk = "PFD"
    phaser.delay_start_en = 0
    phaser.ramp_delay_en = 0
    phaser.trig_delay_en = 0
    phaser.ramp_mode = "continuous_triangular"
    phaser.sing_ful_tri = 0
    phaser.tx_trig_en = 0
    phaser.enable = 0  # write last: latches all the registers
    ramp_time_s = phaser.freq_dev_time / 1e6

    # TX tone. It sits exactly on an FFT bin, so the cyclic buffer loops without a phase jump
    bin_hz = sample_rate / fft_size
    tone_freq = int(signal_freq / bin_hz) * bin_hz
    n = np.arange(fft_size)
    iq = 2**14 * np.exp(2j * np.pi * tone_freq * n / sample_rate)
    sdr._ctx.set_timeout(0)
    sdr.tx([iq * 0.5, iq])  # only channel 2 matters

    radar = Radar(sdr, phaser, tone_freq, ramp_time_s, default_chirp_bw)
    print(
        f"FMCW: LO {output_freq / 1e9:.3f} -> {(output_freq + default_chirp_bw) / 1e9:.3f} GHz, "
        f"ramp {ramp_time_s * 1e6:.0f} us, fs {sample_rate / 1e3:.0f} kHz, "
        f"FFT {fft_size} ({bin_hz:.0f} Hz/bin = {radar.to_range(tone_freq + bin_hz) - radar.to_range(tone_freq):.3f} m/bin), "
        f"tone {tone_freq / 1e3:.2f} kHz"
    )
    return radar


# ============================================================================ processing
def spectrum_magnitude(rx: list) -> np.ndarray:
    """Magnitude spectrum of the sum channel (Rx1 + Rx2), fftshifted, full scale = 1."""
    data = rx[0] + rx[1]
    window = np.blackman(len(data))
    return np.abs(np.fft.fftshift(np.fft.fft(data * window))) / np.sum(window) / 2**11


def ca_cfar(power: np.ndarray, guard: int, ref: int, bias_db: float, smallest: bool = False) -> np.ndarray:
    """CFAR threshold, in linear power.

    For each cell, the noise is the mean power of ref cells on each side, skipping
    guard cells next to the cell under test. The threshold is that noise times the
    bias.
      - Cell averaging (default): the mean of both sides. Best in uniform noise.
      - smallest=True (SO-CFAR): the quieter side only. A strong target in one side's
        reference cells no longer hides a weaker one next to it ("masking"), at the
        cost of more false alarms.
    The average is taken in linear power, not in dB: the background subtraction
    leaves cells at exactly 0, which would wreck a mean of dB values.
    Cells where the window does not fit (the edges) get NaN, which means no detection.
    """
    left = np.concatenate([np.ones(ref), np.zeros(2 * guard + 1 + ref)]) / ref
    noise_left = np.correlate(power, left, mode="same")         # ref cells before the cell under test
    noise_right = np.correlate(power, left[::-1], mode="same")  # ref cells after it
    noise = np.minimum(noise_left, noise_right) if smallest else (noise_left + noise_right) / 2
    threshold = noise * 10 ** (bias_db / 10)
    edge = guard + ref
    threshold[:edge] = np.nan
    threshold[-edge:] = np.nan
    return threshold


@dataclass
class Target:
    range_m: float
    level_db: float
    freq: float


def find_targets(
    freq: np.ndarray,
    power: np.ndarray,
    threshold: np.ndarray,
    band: tuple[float, float],
    merge_hz: float,
    to_range: Callable[[float], float],
    limit: int | None = None,
) -> list[Target]:
    """Local maxima above the CFAR threshold inside band, strongest first.

    Peaks closer than merge_hz to a stronger target are dropped. With the triangular
    chirp, one target is a cluster of lines spread over about 1 / ramp time, which is
    also the range resolution.
    The target frequency is the power-weighted centroid of the cluster (+/- merge_hz / 2
    around its strongest line). It lands on the centre of the cluster instead of on one
    of its lines, which are 1 kHz (about 15 cm) apart.
    At most limit targets are returned (default: max_targets).
    """
    limit = max_targets if limit is None else limit
    db = 10 * np.log10(np.maximum(power, 1e-30))
    with np.errstate(invalid="ignore"):
        above = power > threshold  # NaN threshold -> False
    peak = np.zeros_like(above)
    peak[1:-1] = (db[1:-1] >= db[:-2]) & (db[1:-1] > db[2:])
    inside = (freq > band[0]) & (freq < band[1])
    candidates = np.flatnonzero(above & peak & inside)
    candidates = candidates[np.argsort(db[candidates])[::-1]]

    bin_hz = freq[1] - freq[0]
    half = max(1, int(merge_hz / 2 / bin_hz))
    targets: list[Target] = []
    for k in candidates:
        cluster = slice(max(k - half, 0), k + half + 1)
        f = float(np.sum(freq[cluster] * power[cluster]) / np.sum(power[cluster]))
        r = float(to_range(f))
        if r < min_range_m:
            continue
        if any(abs(f - t.freq) < merge_hz for t in targets):
            continue
        targets.append(Target(r, float(db[k]), f))
        if len(targets) == limit:
            break
    return targets
