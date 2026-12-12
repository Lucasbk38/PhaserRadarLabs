#!/usr/bin/env python3
"""Time one beam change with each steering mode (spi, ram-static, ram-seq).

Run it where server.py would run (on the Pi: python3 web_scan/bench_steer.py). It only
needs the Phaser, not the Pluto. It leaves the board in plain SPI steering, Blackman
taper, beam at 0 deg.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import adi  # noqa: E402
import numpy as np  # noqa: E402

import server as S  # noqa: E402  (moves to the folder with the .pkl files)
from utils import rpi_ip  # noqa: E402

uri = sys.argv[1] if len(sys.argv) > 1 else ("ip:localhost" if S.on_pi() else rpi_ip)
ph = adi.CN0566(uri=uri)
ph.configure(device_mode="rx")
ph.load_gain_cal()
ph.load_phase_cal()
angles = np.arange(-60, 61, 2)
# angle > 0 = left, same sign as fmcw_core.Radar.phase_diff
diffs = [-360 * 0.014 * np.sin(np.radians(a)) * 10.15e9 / 3e8 for a in angles]
taper = S.TAPERS["Blackman"]
N = 3 * len(angles)
for name, steer in (("spi", S.SpiSteer(ph)), ("ram-static", S.RamSteer(ph, uri, False)), ("ram-seq", S.RamSteer(ph, uri, True))):
    t0 = time.perf_counter()
    steer.load_table(diffs, taper)
    t_table = time.perf_counter() - t0
    dt = []
    for k in range(N):
        i = k % len(angles)
        t0 = time.perf_counter()
        if i == 0:
            steer.start_sweep()
        steer.goto(i)
        dt.append(time.perf_counter() - t0)
    dt_ms = np.array(dt) * 1e3
    print(f"{name:10s} table {t_table:5.2f} s | per angle median {np.median(dt_ms):6.2f} ms, "
          f"p95 {np.percentile(dt_ms, 95):6.2f} ms, max {dt_ms.max():6.2f} ms", flush=True)
    steer.close()
for ch, g in enumerate(taper):
    ph.set_chan_gain(ch, g, apply_cal=True)
ph.set_beam_phase_diff(0)
print("restored: SPI steering, Blackman, 0 deg")
