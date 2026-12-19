"""Rejeu Aeris : un faux radar qui relit un enregistrement de server.py --record, sous le même serveur et la même page.

Le moteur pointe le faisceau comme d'habitude (faux Phaser de sources/sim.py) ; chaque rx() rend les IQ
enregistrés à l'angle enregistré le plus proche du pointage demandé, dans le balayage enregistré choisi par la
barre de rejeu de la page (elle pilote le moteur, voir ReplaySDR). Les réglages de la mesure (balayage, tampons,
bande, gains, pondération) sont ceux de l'enregistrement et restent figés (server.py REPLAY_ACQ_KEYS) ; les
réglages de traitement (CFAR, portée, correction de distance, fin de balayage, MTI) se changent dans la page.

    python radar/server.py --rejeu donnees/terrain-2026-12-18/20261218-151424 --sequence g
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Optional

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


def sequence_window(marks: list[dict], seq: str, strict: bool = True) -> Optional[tuple[float, float, str]]:
    """Repères « <seq> texte » ... « <seq> fin » : début, fin, texte. Un nouveau début avant la fin remplace
    l'ancien ; « <seq> annule » efface ; un repère « <seq> ... » après la fin est une note (sequence_notes).
    Sans « fin », la séquence s'arrête au repère suivant."""
    start, text, end, nxt = None, "", None, float("inf")
    for idx, k in enumerate(marks):
        words = k["text"].split(maxsplit=1)
        if not words or words[0] != seq:
            continue
        rest = words[1] if len(words) > 1 else ""
        if rest.startswith("fin"):
            if start is not None and end is None:
                end = k["t"]
        elif rest.startswith("annul"):
            start, end = None, None
        elif start is None or end is None:
            start, text, end = k["t"], rest, None
            nxt = marks[idx + 1]["t"] if idx + 1 < len(marks) else float("inf")
    if start is None:
        if not strict:
            return None
        names = " ".join(sequence_names(marks))
        raise SystemExit(f"rejeu : séquence « {seq} » absente des repères (séquences : {names})")
    return start, end if end is not None else nxt, text


def sequence_notes(marks: list[dict], seq: str) -> list[str]:
    """Repères « <seq> ... » posés après « <seq> fin » (ex. « m2 correction : vitesse reelle ~1 m/s »)."""
    out, ended = [], False
    for k in marks:
        words = k["text"].split(maxsplit=1)
        if not words or words[0] != seq:
            continue
        rest = words[1] if len(words) > 1 else ""
        if rest.startswith("fin"):
            ended = True
        elif rest.startswith("annul"):
            ended, out = False, []
        elif ended:
            out.append(rest)
    return out


def sequence_names(marks: list[dict]) -> list[str]:
    """Séquences valides (non annulées), dans l'ordre du terrain."""
    names: list[str] = []
    for k in marks:
        w = k["text"].split()
        if w and w[0] not in names:
            names.append(w[0])
    return [n for n in names if sequence_window(marks, n, strict=False) is not None]


class ReplaySDR:
    """Fausse Pluto : rend les IQ enregistrés (comptes ADC) à l'angle demandé.

    C'est la barre de rejeu de la page qui pilote : le moteur (Scanner) demande begin_sweep() avant chaque
    balayage ; la réponse dit s'il peut balayer, et sur quel balayage enregistré. En lecture, les balayages
    s'enchaînent au rythme du terrain (les trous sont sautés) ; en pause ou à la fin de la séquence, le moteur
    s'arrête et la page garde la dernière image ; un déplacement (seek) rejoue un balayage, même en pause.
    Un balayage du moteur = un balayage enregistré : on ne mélange jamais deux balayages."""

    def __init__(self, radar: m.Radar, files: list[Path], label: str, lo: int = 0, hi: int | None = None) -> None:
        self.r, self.files, self.label = radar, files, label
        self.lo, self.hi = lo, len(files) if hi is None else hi
        self.lock = threading.Lock()
        self._t0_cache: dict[int, float] = {}
        self.z: dict = {}
        self.reads_used: dict[int, int] = {}
        self.k = -1
        self._load(self.lo)
        self.want: int | None = None  # balayage demandé (seek), chargé au début du prochain balayage du moteur
        self.show = True              # un balayage à faire même en pause (premier, seek, réglage changé)
        self.playing = True
        self.ended = False
        self.t_begin = 0.0            # temps réel du début du balayage en cours (rythme du terrain)
        self.vitesse = 1.0            # 1 = rythme du terrain, 2 = deux fois plus vite, 0 = au plus vite
        self.rx_buffer_size = int(self.z["iq"].shape[3])
        self.rx_hardwaregain_chan0 = self.rx_hardwaregain_chan1 = int(self.z["rx_gain"][0])
        self.tx_hardwaregain_chan1 = int(self.z["tx_gain"][0])
        self.marks: list[dict] = []   # [{t, text, k}] (make_replay_radar)
        self.seqs: list[dict] = []    # [{name, text, lo, hi, notes}] (make_replay_radar)
        self.seq = ""                 # séquence affichée ("" : toute la session)

    def _load(self, k: int) -> None:
        if k != self.k:
            with np.load(self.files[k]) as z:
                self.z = {key: z[key] for key in ("t", "angle", "iq", "rx_gain", "tx_gain")}
            self.k = k
        self.reads_used = {}

    def _t0_of(self, k: int) -> float:
        if k == self.k:
            return float(self.z["t"][0])
        if k not in self._t0_cache:
            with np.load(self.files[k]) as z:
                self._t0_cache[k] = float(z["t"][0])
        return self._t0_cache[k]

    # ---------------------------------------------------------------- appelé par le moteur
    def begin_sweep(self) -> bool:
        """Le moteur va commencer un balayage : True = il peut (sur self.k), False = il attend."""
        with self.lock:
            if self.want is not None:
                self._load(self.want)
                self.want = None
            elif self.show:
                self._load(self.k)
            elif not self.playing:
                return False
            else:
                nxt = self.k + 1
                if nxt >= self.hi:  # fin de la séquence : arrêt sur la dernière image
                    self.playing, self.ended = False, True
                    print(f"rejeu {self.label} : fin", flush=True)
                    return False
                span = float(self.z["t"][-1] - self.z["t"][0]) + 0.2
                dt = min(self._t0_of(nxt) - self._t0_of(self.k), span + 0.5)  # trou du terrain : sauté
                if self.vitesse > 0 and time.monotonic() - self.t_begin < dt / self.vitesse:
                    return False
                self._load(nxt)
            self.show = False
            self.t_begin = time.monotonic()
            return True

    def refresh(self) -> None:
        """Un réglage a changé : refaire le balayage affiché (utile en pause ou à la fin)."""
        with self.lock:
            if not self.playing:
                self.show = True

    # ---------------------------------------------------------------- commandes de la page
    def control(self, action: str, k: Any = None) -> str | None:
        with self.lock:
            if action == "pause":
                self.playing = False
            elif action == "play":
                if self.ended or self.k >= self.hi - 1:  # rejouer depuis le début
                    self.want, self.ended = self.lo, False
                self.playing, self.t_begin = True, 0.0
            elif action == "seek":
                try:
                    k = int(k)
                except (TypeError, ValueError):
                    return "seek : index de balayage attendu"
                self.want, self.ended = max(self.lo, min(self.hi - 1, k)), False
            elif action == "vitesse":
                try:
                    self.vitesse = max(0.0, float(k))
                except (TypeError, ValueError):
                    return "vitesse : nombre attendu (1, 2, 4, 0 = au plus vite)"
            elif action == "sequence":
                name = str(k or "")
                if name:
                    sq = next((q for q in self.seqs if q["name"] == name), None)
                    if sq is None:
                        return f"séquence inconnue : {name}"
                    self.lo, self.hi = sq["lo"], sq["hi"]
                else:
                    self.lo, self.hi = 0, len(self.files)
                self.seq, self.want, self.ended, self.playing = name, self.lo, False, True
                print(f"rejeu : séquence {name or 'toute la session'}, balayages {self.lo + 1}–{self.hi}", flush=True)
            else:
                return f"action inconnue : {action}"
        return None

    def state(self) -> dict:
        with self.lock:
            k = self.k if self.want is None else self.want
            return {"label": self.label, "k": k, "n": len(self.files), "lo": self.lo, "hi": self.hi,
                    "t": self._t0_of(k), "playing": self.playing, "ended": self.ended, "seq": self.seq, "vitesse": self.vitesse,
                    "seqs": self.seqs, "marks": self.marks}

    def iter_sweeps(self, name: str):
        """Balayages enregistrés d'une séquence (fond fixe) : (angles, iq) par balayage, iq en comptes ADC
        (angle, lecture, voie, n, I/Q). ValueError si la séquence est inconnue."""
        sq = next((q for q in self.seqs if q["name"] == name), None)
        if sq is None:
            raise ValueError(f"séquence inconnue : {name}")
        for k in range(sq["lo"], sq["hi"]):
            with np.load(self.files[k]) as z:
                yield z["angle"], z["iq"]

    # ---------------------------------------------------------------- interface Pluto
    def rx(self) -> list:
        t_start = time.perf_counter()
        with self.lock:
            z = self.z
            ang = z["angle"]
            want = self.r.phaser.phase
            j = int(np.argmin([abs(self.r.phase_diff(float(a)) - want) for a in ang]))
            iq = z["iq"][j]  # reads, 2 voies, n, I/Q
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
    """Faux radar + réglages enregistrés (à appliquer au Scanner) + libellé.
    Toute la session est chargée ; la barre ne montre que la séquence choisie (--sequence, ou le menu de la barre)."""
    folder = find_session(path)
    files = sorted(folder.glob("sweep_*.npz"))
    marks = read_marks(folder)
    seqs = []
    for name in sequence_names(marks):
        t0, t1, text = sequence_window(marks, name)
        lo, hi = _first_after(files, t0), _first_after(files, t1)
        if hi > lo:
            seqs.append({"name": name, "text": text, "lo": lo, "hi": hi, "notes": sequence_notes(marks, name)})
    label, lo, hi = folder.name, 0, len(files)
    if sequence:
        sq = next((q for q in seqs if q["name"] == sequence), None)
        if sq is None:
            sequence_window(marks, sequence)  # message d'erreur avec la liste des séquences
            raise SystemExit(f"rejeu : aucun balayage entre les repères de la séquence « {sequence} »")
        lo, hi = sq["lo"], sq["hi"]
    with np.load(files[lo]) as z:
        meta = json.loads(str(z["meta"]))
    radar = m.Radar(None, FakePhaser(), meta["tone_freq"], meta["ramp_time_s"], meta["bw"])
    sdr = ReplaySDR(radar, files, label, lo, hi)
    sdr.seqs, sdr.seq = seqs, sequence or ""
    sdr.marks = [{"t": k["t"], "text": k["text"], "k": min(_first_after(files, k["t"]), len(files) - 1)} for k in marks]
    radar.sdr = sdr
    print(f"rejeu : {label}{' séquence ' + sequence if sequence else ''}, balayages {lo + 1}–{hi} sur {len(files)}",
          flush=True)
    return radar, dict(meta.get("settings", {})), label
