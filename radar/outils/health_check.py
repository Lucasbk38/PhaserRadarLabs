#!/usr/bin/env python3
"""
health_check.py - one command that checks the whole Phaser (CN0566) + Pluto setup.

    python radar/outils/health_check.py            # all tests, ~20 s (the last one transmits)
    python radar/outils/health_check.py --no-rf    # skip the test that radiates through the TX antenna

Each test prints OK / WARN / FAIL with a short reason and a hint.
Exit code 0 = no FAIL. The Pluto is left in normal mode (TDD off, loopback off).
Tests that touch the same device run one after the other; independent ones run
in parallel (network, static files, Pluto-only tests vs Phaser-only tests).
"""
import argparse
import glob
import os
import pickle
import re
import socket
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

import numpy as np

RADAR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # radar/
REPO = os.path.dirname(RADAR)
os.chdir(os.path.join(RADAR, "calibration"))  # load_gain_cal()/load_phase_cal() read the .pkl from the current directory
sys.path.insert(0, RADAR)

import adi  # noqa: E402
import iio  # noqa: E402

from sources.tdd_reset import reset_tdd  # noqa: E402
from utils import rpi_ip, sdr_ip  # noqa: E402

LO_MAX_HZ = 12.55e9  # measured on our board: the ADF4159/VCO loses lock above this
FS = 600e3
N = 4096
IF_TONE = 100e3

# ---------------------------------------------------------------- reporting
_results: list[tuple[str, str, str]] = []
_COL = {"OK": "\033[32m", "WARN": "\033[33m", "FAIL": "\033[31m", "INFO": "\033[36m", "SKIP": "\033[90m"}
_tty = sys.stdout.isatty()


def report(status: str, name: str, detail: str = "") -> None:
    _results.append((status, name, detail))
    tag = f"[{status:^4}]"
    if _tty:
        tag = _COL[status] + tag + "\033[0m"
    print(f"{tag} {name}" + (f" - {detail}" if detail else ""), flush=True)


def guarded(name: str, fn: Callable[[], None]) -> None:
    """Run a test group; an unexpected exception becomes a FAIL instead of a crash."""
    try:
        fn()
    except Exception as e:
        report("FAIL", name, f"{type(e).__name__}: {e}")


def retry(fn: Callable[[], Any], tries: int = 3) -> Any:
    """IIO connections sometimes fail with 'Broken pipe' right after another script exits."""
    for i in range(tries):
        try:
            return fn()
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(2)


def host_port(uri: str) -> tuple[str, int]:
    h = uri.removeprefix("ip:")
    host, _, port = h.partition(":")
    return host, int(port or 30431)


# ---------------------------------------------------------------- stage 1: no hardware writes
def check_network(label: str, uri: str) -> bool:
    host, port = host_port(uri)
    t = time.time()
    try:
        with socket.create_connection((host, port), timeout=3):
            pass
        report("OK", f"{label} reachable", f"{host}:{port} ({(time.time() - t) * 1000:.0f} ms)")
        return True
    except OSError as e:
        hint = "check the USB cable / 192.168.2.x network" if "192.168" in host else "is the Pi booted? same network?"
        report("FAIL", f"{label} reachable", f"{host}:{port}: {e} ({hint})")
        return False


def check_cal_files() -> None:
    for fname, lo, hi in (("gain_cal_val.pkl", 0.0, 1.0), ("phase_cal_val.pkl", -360.0, 360.0)):
        if not os.path.exists(fname):
            report("WARN", f"calibration {fname}", "missing: labs will run uncalibrated (copy it here)")
            continue
        with open(fname, "rb") as f:
            vals = np.asarray(pickle.load(f), dtype=float)
        ok = vals.size == 8 and np.all(np.isfinite(vals)) and np.all((vals >= lo) & (vals <= hi))
        report("OK" if ok else "FAIL", f"calibration {fname}", np.array2string(vals, precision=2, separator=", "))


def check_lab_lo_ranges() -> None:
    """Static check: highest LO each lab programs (start + chirp BW) vs the lock limit."""
    num = r"([0-9.]+(?:e[0-9+-]+)?)"
    for full in sorted(glob.glob(os.path.join(REPO, "kraft", "*", "*.py"))):
        path = os.path.relpath(full, REPO).replace(os.sep, "/")
        src = open(full, encoding="utf-8", errors="replace").read()
        vals = {k: float(v) for k, v in re.findall(r"^(\w+)\s*=\s*" + num + r"\b", src, re.M)}
        if "output_freq" not in vals:
            continue
        if re.search(r"vco_freq\s*=\s*int\(output_freq \+ signal_freq \+ center_freq\)", src):
            lo0 = vals["output_freq"] + vals.get("signal_freq", 0) + vals.get("center_freq", 0)
        else:
            lo0 = vals["output_freq"]
        bw = next((vals[k] for k in ("BW", "chirp_BW", "default_chirp_bw") if k in vals), 0.0)
        top = lo0 + bw
        txt = f"LO {lo0 / 1e9:.3f} -> {top / 1e9:.3f} GHz"
        if top > LO_MAX_HZ:
            report("WARN", f"LO range {path}", f"{txt} > {LO_MAX_HZ / 1e9:.2f} GHz: top of the chirp unlocked (lower output_freq)")
        else:
            report("OK", f"LO range {path}", txt)


# ---------------------------------------------------------------- stage 2a: Pluto only
def tone(n: int = N) -> np.ndarray:
    fc = int(IF_TONE / (FS / n)) * (FS / n)
    t = np.arange(n) / FS
    return np.exp(2j * np.pi * fc * t) * 2**14


def pluto_tests() -> None:
    sdr: Any = retry(lambda: adi.ad9361(uri=sdr_ip))
    ctx = sdr._ctx
    fw = ctx.attrs.get("fw_version", "?")
    model = ctx.attrs.get("hw_model", "?")
    n_rx = len([c for c in sdr._rxadc.channels if not c.output])
    report("OK" if n_rx >= 4 else "FAIL", "Pluto firmware / mode",
           f"{fw}, {model}, {'2r2t' if n_rx >= 4 else '1r1t (needs 2r2t: fw_setenv mode 2r2t)'}")

    try:
        tdd: Any = adi.tddn(sdr_ip)
        pins: Any = adi.one_bit_adc_dac(sdr_ip)
        rx_gate, tx_gate = bool(tdd.channel[1].polarity), bool(tdd.channel[2].polarity)
        state = (f"enable={int(tdd.enable)} ext_sync={int(tdd.sync_external)} "
                 f"phaser_enable={int(pins.gpio_phaser_enable)} RX gate={'open' if rx_gate else 'CLOSED'} "
                 f"TX gate={'open' if tx_gate else 'CLOSED'}")
        clean = not tdd.enable and not tdd.sync_external and rx_gate and tx_gate
        report("OK" if clean else "WARN", "Pluto TDD state", state if clean else state + " -> resetting")
    except Exception as e:
        report("INFO", "Pluto TDD state", f"no TDD core ({e})")
    reset_tdd(sdr_ip, verbose=False)

    ctx.set_timeout(3000)
    sdr.sample_rate = int(FS)
    sdr.rx_enabled_channels = [0, 1]
    sdr.rx_buffer_size = N
    sdr.tx_enabled_channels = [0, 1]
    sdr.tx_cyclic_buffer = True
    sdr.tx_hardwaregain_chan0 = -88
    sdr.tx_hardwaregain_chan1 = -88  # nothing radiated during these tests
    try:
        t = time.time()
        sdr.rx()
        report("OK", "Pluto RX DMA", f"buffer received in {(time.time() - t) * 1000:.0f} ms")
    except Exception as e:
        report("FAIL", "Pluto RX DMA", f"{e} (TDD RX gate? replug the Pluto)")
        return
    try:
        sdr.loopback = 1  # digital TX -> RX inside the AD9361: tests the TX DMA path
        sdr.tx([tone() * 0.5, tone()])
        for _ in range(2):
            sdr.rx()
        d = sdr.rx()
        rms = float(np.std(d[0]))
        report("OK" if rms > 100 else "FAIL", "Pluto TX DMA (digital loopback)",
               f"rms {rms:.0f}" + ("" if rms > 100 else " = zeros sent (TDD TX gate closed? run radar/sources/tdd_reset.py)"))
    finally:
        sdr.loopback = 0  # a leftover loopback=1 stalls RX
        sdr.tx_destroy_buffer()
        sdr.rx_destroy_buffer()


# ---------------------------------------------------------------- stage 2b: Phaser only (Raspberry Pi side)
# AD7291 scale factors from adi/cn0566.py (resistor dividers on the board)
RAILS = [  # (channel, name, divider, low, high, unit)
    (0, "1.8 V rail", 2.0, 1.71, 1.89, "V"),
    (1, "3.0 V rail", 2.0, 2.85, 3.15, "V"),
    (2, "3.3 V rail", 2.0, 3.13, 3.47, "V"),
    (3, "4.5 V rail", 4.01, 4.25, 4.75, "V"),
    (4, "amplifier supply", 7.98, 12.0, 15.0, "V"),  # ~13.8 V on our board
    (5, "board input", 4.01, 4.75, 5.40, "V"),
    (6, "board current", 1.0, 0.6, 2.2, "A"),  # ~1.3 A on our board
]
VTUNE_DIV = 7.98


def phaser_tests() -> None:
    ctx = retry(lambda: iio.Context(rpi_ip))
    names = {d.name for d in ctx.devices}
    need = {"adar1000_0", "adar1000_1", "adf4159", "ad7291", "one-bit-adc-dac"}
    missing = need - names
    report("OK" if not missing else "FAIL", "Phaser IIO devices",
           "ADAR1000 x2, ADF4159, AD7291, GPIO" if not missing else f"missing {sorted(missing)}")
    mon = ctx.find_device("ad7291")
    # After a Pi boot VCTRL_1 = 0: PLL, VCO and the ~13.8 V amplifier rail are off, which would read
    # as "amplifier supply 4.9 V" and "LO unlocked". Turn them on as the labs and server.py do (no RF).
    gpio = ctx.find_device("one-bit-adc-dac")
    for c in gpio.channels if gpio else []:
        if c.output and "label" in c.attrs and c.attrs["label"].value.upper() == "VCTRL_1":
            if c.attrs["raw"].value.strip() != "1":
                c.attrs["raw"].value = "1"
                time.sleep(0.5)  # let the rail come up

    def volts(ch: int) -> float:
        c = mon.find_channel(f"voltage{ch}")
        return int(c.attrs["raw"].value) * float(c.attrs["scale"].value) / 1000.0

    for ch, name, div, lo, hi, unit in RAILS:
        v = volts(ch) * div
        report("OK" if lo <= v <= hi else "FAIL", f"Phaser {name}", f"{v:.2f} {unit} (expected {lo}-{hi})")
    tch = mon.find_channel("temp0")
    temp = int(tch.attrs["raw"].value) * float(tch.attrs["scale"].value) / 1000.0
    report("OK" if temp < 60 else "WARN", "Phaser board temperature", f"{temp:.1f} C")

    # PLL lock: the VCO tune voltage must follow the programmed frequency
    pll: Any = adi.adf4159(uri=rpi_ip)
    saved = (pll.frequency, pll.ramp_mode)
    try:
        def vtune_at(lo: float) -> float:
            pll.frequency = int(lo / 4)
            pll.ramp_mode = "disabled"
            pll.enable = 0
            time.sleep(0.25)
            return volts(7) * VTUNE_DIV

        pts = [(lo, vtune_at(lo)) for lo in (10.0e9, 11.0e9, 12.0e9, 12.5e9)]
        vsat = vtune_at(12.8e9)  # surely unlocked: tune voltage pinned at the rail
        mono = all(b[1] > a[1] + 0.2 for a, b in zip(pts, pts[1:]))
        locked = mono and pts[-1][1] < vsat - 0.3
        txt = ", ".join(f"{lo / 1e9:.1f}G:{v:.1f}V" for lo, v in pts) + f", rail {vsat:.1f}V"
        report("OK" if locked else "FAIL", "PLL/VCO lock (Vtune vs LO)",
               txt if locked else txt + " (Vtune does not track: LO unlocked)")
        lo_max = 12.5e9
        for lo in np.arange(12.5e9, 12.76e9, 0.05e9):
            if vtune_at(lo) < vsat - 0.1:
                lo_max = lo
            else:
                break
        report("INFO", "Highest locked LO", f"~{lo_max / 1e9:.2f} GHz (labs must stay below)")
    finally:
        pll.frequency, pll.ramp_mode = saved
        pll.enable = 0


# ---------------------------------------------------------------- stage 3: full chain (Pluto + Phaser together)
def spectrum_db(x: np.ndarray) -> np.ndarray:
    w = np.blackman(len(x))
    s = np.fft.fftshift(np.abs(np.fft.fft(x * w))) / np.sum(w)
    return 20 * np.log10(np.maximum(s, 1e-15) / 2**11)


def chain_tests(rf: bool) -> None:
    sdr: Any = retry(lambda: adi.ad9361(uri=sdr_ip))
    ph: Any = retry(lambda: adi.CN0566(uri=rpi_ip, sdr=sdr))
    gpios: Any = getattr(ph, "_gpios", None) or getattr(ph, "gpios")
    sdr._ctx.set_timeout(3000)
    freq = np.linspace(-FS / 2, FS / 2, N)
    try:
        ph.configure(device_mode="rx")
        if os.path.exists("gain_cal_val.pkl"):
            ph.load_gain_cal()
        if os.path.exists("phase_cal_val.pkl"):
            ph.load_phase_cal()

        def gains(v: int) -> None:
            for i in range(8):
                ph.set_chan_phase(i, 0)
                ph.set_chan_gain(i, v, apply_cal=True)

        gpios.gpio_vctrl_1 = 1
        gpios.gpio_vctrl_2 = 1
        gpios.gpio_tx_sw = 0  # TX_OUT_2
        sdr.sample_rate = int(FS)
        sdr.rx_lo = int(2.1e9)
        sdr.tx_lo = int(2.1e9)
        sdr.rx_enabled_channels = [0, 1]
        sdr.rx_buffer_size = N
        sdr.gain_control_mode_chan0 = "manual"
        sdr.gain_control_mode_chan1 = "manual"
        sdr.tx_enabled_channels = [0, 1]
        sdr.tx_cyclic_buffer = True
        sdr.tx_hardwaregain_chan0 = -88
        sdr.tx_hardwaregain_chan1 = -88
        ph.frequency = int(12.0e9 / 4)  # LO 12.0 GHz, CW
        ph.ramp_mode = "disabled"
        ph.enable = 0

        def grab() -> list:
            time.sleep(0.3)
            for _ in range(3):
                sdr.rx()
            return sdr.rx()

        # RX chain alive: with the Pluto at high gain, the Phaser LNA noise must dominate
        sdr.rx_hardwaregain_chan0 = 70
        sdr.rx_hardwaregain_chan1 = 70
        gains(127)
        d_on = grab()
        gains(0)
        d_off = grab()
        n_on = 20 * np.log10(np.std(d_on[0] + d_on[1]))
        n_off = 20 * np.log10(np.std(d_off[0] + d_off[1]))
        delta = n_on - n_off
        report("OK" if delta >= 6 else "FAIL", "Phaser RX chain (noise, element gain 127 vs 0)",
               f"+{delta:.1f} dB" + ("" if delta >= 6 else " (Pluto RX cables? ADAR1000 / LNA power?)"))
        r1, r2 = np.std(d_on[0]), np.std(d_on[1])
        imb = abs(20 * np.log10(r1 / r2))
        report("OK" if imb < 3 else "WARN", "RX1 / RX2 balance", f"{imb:.1f} dB")
        gains(127)

        if not rf:
            report("SKIP", "End-to-end TX -> RX", "--no-rf")
            return
        sdr.rx_hardwaregain_chan0 = 30
        sdr.rx_hardwaregain_chan1 = 30
        sdr.tx([tone() * 0.5, tone()])
        k = int(np.argmin(np.abs(freq - IF_TONE)))
        sdr.tx_hardwaregain_chan1 = 0
        d = grab()
        lvl = float(spectrum_db(d[0] + d[1])[k - 3:k + 4].max())
        sdr.tx_hardwaregain_chan1 = -88
        d = grab()
        ref = float(spectrum_db(d[0] + d[1])[k - 3:k + 4].max())
        status = "OK" if lvl > -40 and lvl - ref > 30 else ("WARN" if lvl > -60 else "FAIL")
        hint = {"OK": "", "WARN": " (weak: TX antenna on TX_OUT_2? cable Pluto TX2 -> Phaser?)",
                "FAIL": " (no beat: TX antenna/cable, or run radar/sources/tdd_reset.py)"}[status]
        report(status, "End-to-end TX -> RX beat at 100 kHz",
               f"{lvl:.1f} dBFS with TX, {ref:.1f} dBFS without{hint}")
    finally:
        try:
            sdr.tx_destroy_buffer()
        except Exception:
            pass
        reset_tdd(sdr_ip, verbose=False)


# ---------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-rf", action="store_true", help="skip the test that transmits")
    args = ap.parse_args()
    t0 = time.time()
    print(f"Phaser health check - Pluto {sdr_ip}, Raspberry Pi {rpi_ip}\n")

    print("-- connections & files")
    with ThreadPoolExecutor() as ex:
        f_pluto = ex.submit(check_network, "Pluto", sdr_ip)
        f_pi = ex.submit(check_network, "Raspberry Pi", rpi_ip)
        ex.submit(guarded, "calibration files", check_cal_files).result()
        ex.submit(guarded, "lab LO ranges", check_lab_lo_ranges).result()
        pluto_ok, pi_ok = f_pluto.result(), f_pi.result()

    print("\n-- Pluto and Phaser (in parallel)")
    with ThreadPoolExecutor() as ex:
        jobs = []
        if pluto_ok:
            jobs.append(ex.submit(guarded, "Pluto tests", pluto_tests))
        if pi_ok:
            jobs.append(ex.submit(guarded, "Phaser tests", phaser_tests))
        for j in jobs:
            j.result()

    print("\n-- full receive / transmit chain")
    if pluto_ok and pi_ok:
        guarded("chain tests", lambda: chain_tests(rf=not args.no_rf))
    else:
        report("SKIP", "chain tests", "needs both the Pluto and the Pi")

    counts = {s: sum(1 for r in _results if r[0] == s) for s in ("OK", "WARN", "FAIL")}
    print(f"\n{counts['OK']} OK, {counts['WARN']} WARN, {counts['FAIL']} FAIL in {time.time() - t0:.1f} s")
    for s, name, detail in _results:
        if s in ("FAIL", "WARN"):
            print(f"  {s}: {name} - {detail}")
    return 1 if counts["FAIL"] else 0


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    os._exit(code)  # skip libiio teardown, which segfaults on exit on macOS
