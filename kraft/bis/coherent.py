"""Façade hors ligne sur radar/traitements/coherent.py (le MÊME code que le serveur, en rejeu et sur le terrain).

Profileur(meta) prend les métadonnées d'un sweep_*.npz ; .profil(iq_angle) -> profil complexe ; .dist + .off
-> distances (dist - off = distance affichée par le serveur).
"""

from __future__ import annotations

import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "radar"))
from traitements import coherent as co  # noqa: E402
from traitements.coherent import aligner  # noqa: E402,F401

from decoupeur import voie_somme  # noqa: E402


class Profileur:
    def __init__(self, meta: dict, nfft: int = co.NFFT):
        # range_offset des métadonnées contient déjà range_corr (sources.phaser.Radar.range_offset)
        self.p = co.Params(fs=meta["sample_rate"], tone=meta["tone_freq"], ramp_s=meta["ramp_time_s"],
                           slope=meta["bw"] / meta["ramp_time_s"], range_offset=meta["range_offset"], nfft=nfft)
        self.off = self.p.range_offset
        self.dist = self.p.ranges() + self.off

    def profil(self, iq_angle: np.ndarray) -> np.ndarray:
        return co.profil(voie_somme(iq_angle), self.p)[0]
