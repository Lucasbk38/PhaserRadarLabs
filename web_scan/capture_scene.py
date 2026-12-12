"""Capture one scene for offline tuning (CFAR, tapers, averaging): every angle, several
buffers, several tapers. Saves magnitude spectra to an .npz. Run on the Pi with the web
server stopped (one hardware process at a time):

    python3 web_scan/capture_scene.py scene.npz
"""

from __future__ import annotations

import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import fmcw_core as core  # noqa: E402
import server as S  # noqa: E402
from utils import sdr_ip  # noqa: E402

N_BUF = 8
ANGLES = np.arange(-60, 61, 2.0)


def main() -> None:
    out = sys.argv[1] if len(sys.argv) > 1 else "scene.npz"
    radar = core.setup_hardware(sdr_ip, "ip:localhost")
    radar.sdr._rxadc.set_kernel_buffers_count(1)
    steer = S.SpiSteer(radar.phaser)
    tapers = list(S.TAPERS)
    mag = np.zeros((len(tapers), len(ANGLES), N_BUF, core.fft_size), np.float32)
    adc = np.zeros((len(tapers), len(ANGLES), N_BUF), np.float32)
    t0 = time.time()
    try:
        for ti, name in enumerate(tapers):
            steer.load_table([radar.phase_diff(float(a)) for a in ANGLES], S.TAPERS[name])
            for ai in range(len(ANGLES)):
                steer.goto(ai)
                radar.sdr.rx()  # settle
                for b in range(N_BUF):
                    m, p = S.capture_mag(radar)
                    mag[ti, ai, b], adc[ti, ai, b] = m, p
            print(f"{name}: done ({time.time() - t0:.1f} s)", flush=True)
        freq = np.fft.fftshift(np.fft.fftfreq(core.fft_size, 1 / core.sample_rate))
        np.savez(out, mag=mag, adc=adc, angles=ANGLES, tapers=np.array(tapers), freq=freq,
                 tone=radar.tone_freq, ramp=radar.ramp_time_s, bw=radar.bw, offset=radar.range_offset)
        print("saved", out, flush=True)
    finally:
        for ch, g in enumerate(core.BLACKMAN_TAPER):
            radar.phaser.set_chan_gain(ch, g, apply_cal=True)
        radar.phaser.set_beam_phase_diff(0)
        radar.stop()
        os._exit(0)


if __name__ == "__main__":
    main()
