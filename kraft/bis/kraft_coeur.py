"""Le cœur du traitement de Jon Kraft, pris tel quel dans kraft/origine/Range_Doppler_Processing.py.

Son script fait tout au niveau du module (charge un fichier au nom fixe, ouvre une fenêtre matplotlib, boucle sans
fin) : on ne peut pas l'importer. On lit donc son fichier, on en extrait les deux fonctions de traitement
(pulse_canceller : MTI 2 et 3 impulsions avec réalignement de phase ; freq_process : FFT 2D distance-Doppler,
log10, écrêtage) et on les exécute **telles quelles** (même texte source, même compilation) dans un espace de noms
qui fournit les variables globales qu'elles lisent : num_chirps, num_samples, min_scale, max_scale, np.

Les calculs d'axes (distance, vitesse) sont recopiés de son script (section « Calculate and print summary of ramp
parameters ») dans axes(), à l'identique ; test_axes_identiques() vérifie qu'ils donnent les mêmes valeurs que
son code exécuté.

    from kraft_coeur import Kraft
    k = Kraft.depuis_fichier("donnees/kraft-partie7/phaser_amp_4MSPS_500M_300u_256_m3dB.npy")
    rd = k.trame(0)            # son image distance-Doppler (log10, écrêtée), MTI 2 impulsions comme lui
"""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np

ORIGINE = Path(__file__).resolve().parents[1] / "origine" / "Range_Doppler_Processing.py"
SES_FONCTIONS = ("pulse_canceller", "freq_process")
# ses réglages d'affichage (en tête de son script) : MTI_filter = '2pulse', max_range = 120, min_scale = 4, max_scale = 6
SES_REGLAGES = {"MTI_filter": "2pulse", "max_range": 120, "min_scale": 4, "max_scale": 6}


def charger_fonctions(namespace: dict) -> dict:
    """Compile pulse_canceller et freq_process depuis son fichier, sans rien y changer, dans namespace."""
    src = ORIGINE.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(ORIGINE))
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in SES_FONCTIONS]
    if sorted(n.name for n in nodes) != sorted(SES_FONCTIONS):
        raise RuntimeError(f"fonctions introuvables dans {ORIGINE}")
    mod = ast.Module(body=nodes, type_ignores=[])
    exec(compile(mod, str(ORIGINE), "exec"), namespace)  # noqa: S102  (son code, lu dans le dépôt)
    return namespace


def axes(config: Any, num_samples: int) -> SimpleNamespace:
    """Ses axes et résolutions, recopiés de son script (mêmes formules, mêmes noms)."""
    sample_rate = config[0]
    signal_freq = config[1]
    output_freq = config[2]
    num_chirps = int(config[3])
    chirp_BW = config[4]
    ramp_time_s = config[5]
    frame_length_ms = config[6]
    PRI = frame_length_ms / 1e3
    PRF = 1 / PRI
    N_frame = int(PRI * float(sample_rate))
    c = 3e8
    wavelength = c / output_freq
    slope = chirp_BW / ramp_time_s
    freq = np.linspace(-sample_rate / 2, sample_rate / 2, N_frame)
    dist = (freq - signal_freq) * c / (2 * slope)
    R_res = c / (2 * chirp_BW)
    v_res = wavelength / (2 * num_chirps * PRI)
    max_doppler_freq = PRF / 2
    max_doppler_vel = max_doppler_freq * wavelength / 2
    return SimpleNamespace(sample_rate=sample_rate, signal_freq=signal_freq, output_freq=output_freq,
                           num_chirps=num_chirps, chirp_BW=chirp_BW, ramp_time_s=ramp_time_s,
                           frame_length_ms=frame_length_ms, PRI=PRI, PRF=PRF, N_frame=N_frame, wavelength=wavelength,
                           slope=slope, freq=freq, dist=dist, R_res=R_res, v_res=v_res,
                           max_doppler_vel=max_doppler_vel, num_samples=num_samples,
                           # son imshow : extent = [-max_doppler_vel, max_doppler_vel, dist.min(), dist.max()]
                           extent=[-max_doppler_vel, max_doppler_vel, float(dist.min()), float(dist.max())])


class Kraft:
    """Ses données (trames x chirps x points) + son traitement. min_scale / max_scale : son écrêtage (log10)."""

    def __init__(self, all_data: np.ndarray, config: Any, reglages: dict | None = None) -> None:
        self.all_data, self.config = all_data, np.asarray(config, float)
        self.reglages = {**SES_REGLAGES, **(reglages or {})}
        self.ax = axes(self.config, len(all_data[0][0]))
        self.ns: dict = {"np": np, "num_chirps": self.ax.num_chirps, "num_samples": self.ax.num_samples,
                         "min_scale": self.reglages["min_scale"], "max_scale": self.reglages["max_scale"]}
        charger_fonctions(self.ns)

    @classmethod
    def depuis_fichier(cls, f: str | Path, reglages: dict | None = None) -> "Kraft":
        """Son format : f (.npy, trames) et f[:-4] + "_config.npy", comme dans son script."""
        f = str(f)
        return cls(np.load(f, mmap_mode="r"), np.load(f[:-4] + "_config.npy"), reglages)

    def trame(self, i: int, mti: str | None = None) -> np.ndarray:
        """Son image distance-Doppler de la trame i (lignes : distance sur ax.dist ; colonnes : vitesse), exactement
        comme sa boucle d'affichage : pulse_canceller puis freq_process (MTI_filter = '2pulse' par défaut)."""
        mti = self.reglages["MTI_filter"] if mti is None else mti
        data = np.asarray(self.all_data[i])
        if mti != "none":
            Chirp2P, Chirp3P = self.ns["pulse_canceller"](data)
            # Sa fonction crée ses matrices avec np.empty et ne remplit pas la dernière ligne (2 impulsions) ni les
            # deux dernières (3 impulsions) : mémoire non initialisée, parfois des NaN qui envahissent toute la FFT
            # (vu sur nos données). On les met à zéro entre ses deux fonctions, sans toucher à son code.
            Chirp2P[-1:, :] = 0
            Chirp3P[-2:, :] = 0
            return self.ns["freq_process"](Chirp3P if mti == "3pulse" else Chirp2P)
        return self.ns["freq_process"](data)

    def brut(self, i: int, mti: str = "2pulse") -> np.ndarray:
        """Même chose sans l'écrêtage de freq_process (min_scale/max_scale très larges) : pour mesurer des niveaux."""
        lo, hi = self.ns["min_scale"], self.ns["max_scale"]
        self.ns["min_scale"], self.ns["max_scale"] = -1e9, 1e9
        try:
            return self.trame(i, mti)
        finally:
            self.ns["min_scale"], self.ns["max_scale"] = lo, hi


def test_axes_identiques() -> None:
    """axes() == les lignes de son script exécutées (section des paramètres de rampe), sur sa config."""
    src = ORIGINE.read_text(encoding="utf-8")
    start = src.index("sample_rate = config[0]")
    end = src.index("print(\"sample_rate = \"")
    cfg = np.array([4e6, 1e5, 9.9e9, 256, 5e8, 3e-4, 0.5])
    ns: dict = {"np": np, "config": cfg, "all_data": np.zeros((1, 256, 1079), complex)}
    exec(src[start:end], ns)  # noqa: S102
    a = axes(cfg, 1079)
    for k in ("N_frame", "slope", "R_res", "v_res", "max_doppler_vel", "wavelength"):
        assert np.isclose(ns[k], getattr(a, k)), k
    assert np.allclose(ns["dist"], a.dist)


if __name__ == "__main__":
    test_axes_identiques()
    print("axes identiques à son script : OK")
