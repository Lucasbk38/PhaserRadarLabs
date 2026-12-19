"""
tdd_reset.py - put the Pluto back in normal (non-TDD) streaming mode.

Why: the chirp-synchronised labs (*_ChirpSync.py, Range_Doppler_Plot.py) arm the
Pluto TDD engine and do not fully undo it on exit. Even with TDD disabled, two
TDD outputs keep gating the Pluto DMAs:
  - channel 1 polarity = 0 -> RX blocked: rx() never returns (Errno 110, or a lab
    window that opens and then hangs, because those labs use an infinite timeout)
  - channel 2 polarity = 0 -> TX blocked: the Pluto sends zeros, no 100 kHz beat,
    empty FMCW spectrum
ADI's own exit sequence (ch1=1, ch2=0) only reopens RX. This sets both to 1.

Use: call reset_tdd() at the top of every lab that does NOT use TDD, or run
    python radar/sources/tdd_reset.py
"""
from typing import Any

import adi

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # radar/ : utils.py
from utils import sdr_ip  # noqa: E402


def reset_tdd(uri: str = sdr_ip, verbose: bool = True) -> bool:
    """Disable TDD and open the RX and TX DMA gates. Returns True if it ran."""
    try:
        tdd: Any = adi.tddn(uri)
        pins: Any = adi.one_bit_adc_dac(uri)  # GPIO attributes are created at runtime
        tdd.enable = False
        pins.gpio_phaser_enable = False
        tdd.sync_external = False
        tdd.channel[1].polarity = True  # RX DMA gate open
        tdd.channel[2].polarity = True  # TX DMA gate open
        tdd.enable = True  # one enable pulse latches the idle levels
        tdd.enable = False
    except Exception as e:  # e.g. Pluto firmware without the TDD core
        if verbose:
            print(f"[tdd_reset] skipped ({type(e).__name__}: {e})")
        return False
    if verbose:
        print("[tdd_reset] Pluto in normal mode (TDD off, RX/TX gates open)")
    return True


if __name__ == "__main__":
    reset_tdd()
