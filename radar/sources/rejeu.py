"""Rejeu Aeris : un faux radar qui relit un enregistrement de server.py --record, sous le même serveur et la même page.

Le moteur pointe le faisceau comme d'habitude (faux Phaser de sources/sim.py) ; chaque rx() rend les IQ
enregistrés à l'angle enregistré le plus proche du pointage demandé, dans le balayage enregistré qui correspond
au temps écoulé (lecture en temps réel, en boucle). Les réglages de l'enregistrement (balayage, taille des
tampons, bande, gains) sont appliqués au démarrage : changer la bande ou la taille des tampons dans la page n'a
pas de sens en rejeu (les données ne changent pas).

    python radar/server.py --rejeu donnees/terrain-2026-12-18/20261218-151424 --sequence g
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np

from sources import phaser as m
from sources.sim import FakePhaser


def find_session(path: str) -> Path:
    """Dossier d'une session (sweep_*.npz), ou dossier qui n'en contient qu'une (donnees/terrain-2026-12-18)."""
    p = Path(path)
    if not p.is_dir():
        root = Path(__file__).resolve().parents[2] / "donnees" / path  # nom court : donnees/<nom>
        if root.is_dir():
            p = root
        else:
            raise SystemExit(f"rejeu : dossier introuvable : {path}")
    if any(p.glob("sweep_*.npz")):
        return p
    subs = sorted(d for d in p.iterdir() if d.is_dir() and any(d.glob("sweep_*.npz")))
    with_marks = [d for d in subs if (d / "marks.jsonl").exists()]
    if len(subs) == 1 or (with_marks and len(with_marks) == 1):
        return (with_marks or subs)[0]
    raise SystemExit(f"rejeu : plusieurs sessions dans {p}, en choisir une : " + ", ".join(d.name for d in subs))


def read_marks(folder: Path) -> list[dict]:
    f = folder / "marks.jsonl"
    if not f.exists():
        return []
    return [json.loads(line) for line in f.read_text(encoding="utf-8").splitlines() if line.strip()]


def sequence_window(marks: list[dict], seq: str) -> tuple[float, float, str]:
    """Repères « <seq> texte » ... « <seq> fin » : début, fin, texte. Le dernier début non annulé gagne."""
    start, text, end = None, "", None
    for k in marks:
        words = k["text"].split(maxsplit=1)
        if not words or words[0] != seq:
            continue
        rest = words[1] if len(words) > 1 else ""
        if rest.startswith("fin"):
            if start is not None:
                end = k["t"]
        elif rest.startswith("annul"):
            start = None
        else:
            start, text, end = k["t"], rest, None
    if start is None:
        names = sorted({k["text"].split()[0] for k in marks if k["text"].split()})
        raise SystemExit(f"rejeu : séquence « {seq} » absente des repères (séquences : {' '.join(names)})")
    return start, end if end is not None else float("inf"), text


class ReplaySDR:
    """Fausse Pluto : rend les IQ enregistrés (comptes ADC) à l'angle demandé."""

    def __init__(self, radar: m.Radar, files: list[Path], label: str) -> None:
        self.r, self.files, self.label = radar, files, label
        self.k = -1
        self.t0_wall = time.monotonic()
        self.t0_rec = 0.0
        self.z: dict = {}
        self.reads_used: dict[int, int] = {}
        self._load(0)
        self.rx_buffer_size = int(self.z["iq"].shape[3])
        self.rx_hardwaregain_chan0 = self.rx_hardwaregain_chan1 = int(self.z["rx_gain"][0])
        self.tx_hardwaregain_chan1 = int(self.z["tx_gain"][0])

    def _load(self, k: int) -> None:
        if k >= len(self.files):  # fin : on reboucle
            k = 0
            self.t0_wall = time.monotonic()
        with np.load(self.files[k]) as z:
            self.z = {key: z[key] for key in ("t", "angle", "iq", "rx_gain", "tx_gain")}
        if k == 0:
            self.t0_rec = float(self.z["t"][0])
        self.k = k
        self.reads_used = {}
        if k == 0 or k % 20 == 0:
            print(f"rejeu {self.label} : balayage {k + 1}/{len(self.files)} ({self.files[k].name})", flush=True)

    def _sync(self) -> None:
        """Passe au balayage enregistré qui correspond au temps écoulé depuis le début du rejeu."""
        elapsed = time.monotonic() - self.t0_wall
        while True:
            nxt = self.k + 1
            if nxt >= len(self.files):
                if elapsed > float(self.z["t"][-1]) - self.t0_rec + 1.0:
                    self._load(0)
                return
            # le balayage suivant commence environ un balayage après le début de celui-ci
            span = float(self.z["t"][-1] - self.z["t"][0]) + 0.2
            if elapsed < float(self.z["t"][0]) - self.t0_rec + span:
                return
            self._load(nxt)

    def rx(self) -> list:
        t_start = time.perf_counter()
        self._sync()
        ang = self.z["angle"]
        want = self.r.phaser.phase
        j = int(np.argmin([abs(self.r.phase_diff(float(a)) - want) for a in ang]))
        iq = self.z["iq"][j]  # reads, 2 voies, n, I/Q
        r = self.reads_used.get(j, 0)
        self.reads_used[j] = r + 1
        x = iq[r % iq.shape[0]].astype(np.float64)
        out = [x[0, :, 0] + 1j * x[0, :, 1], x[1, :, 0] + 1j * x[1, :, 1]]
        time.sleep(max(0.0, iq.shape[2] / m.sample_rate - (time.perf_counter() - t_start)))
        return out

    def rx_destroy_buffer(self) -> None:
        pass

    def tx_destroy_buffer(self) -> None:
        pass


def _t_end(f: Path) -> float:
    with np.load(f) as z:
        return float(z["t"][-1])


def _first_after(files: list[Path], t: float) -> int:
    """Index du premier balayage qui finit après t (les fichiers sont dans l'ordre du temps)."""
    lo, hi = 0, len(files)
    while lo < hi:
        mid = (lo + hi) // 2
        if _t_end(files[mid]) < t:
            lo = mid + 1
        else:
            hi = mid
    return lo


def make_replay_radar(path: str, sequence: str | None = None) -> tuple[m.Radar, dict, str]:
    """Faux radar + réglages enregistrés (à appliquer au Scanner) + libellé."""
    folder = find_session(path)
    files = sorted(folder.glob("sweep_*.npz"))
    label = folder.name
    if sequence:
        t0, t1, text = sequence_window(read_marks(folder), sequence)
        keep = files[_first_after(files, t0):_first_after(files, t1)]  # files are in time order: bisection
        if not keep:
            raise SystemExit(f"rejeu : aucun balayage entre les repères de la séquence « {sequence} »")
        files, label = keep, f"{folder.name} séquence {sequence} ({text})"
    with np.load(files[0]) as z:
        meta = json.loads(str(z["meta"]))
    radar = m.Radar(None, FakePhaser(), meta["tone_freq"], meta["ramp_time_s"], meta["bw"])
    radar.sdr = ReplaySDR(radar, files, label)
    print(f"rejeu : {label}, {len(files)} balayages", flush=True)
    return radar, dict(meta.get("settings", {})), label
