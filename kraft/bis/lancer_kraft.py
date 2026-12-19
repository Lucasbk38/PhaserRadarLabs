"""Lance le script de Jon Kraft TEL QUEL (kraft/origine/Range_Doppler_Processing.py) sur ses données publiées.

    python kraft/bis/lancer_kraft.py            # fenêtre matplotlib, boucle sur les 77 trames (Ctrl-C pour arrêter)

Son script lit "amp_4MSPS_500M_300u_256_m3dB_slow.npy" (+ "_config.npy") dans le dossier courant ; le fichier publié
(zip « amp_radar_data ») s'appelle "phaser_amp_4MSPS_500M_300u_256_m3dB.npy". Ce lanceur crée, dans
donnees/kraft-partie7/, des liens physiques aux noms attendus (aucune copie, aucun octet modifié), se place dans ce
dossier et exécute son script avec runpy : son code n'est ni copié ni modifié.
"""

from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[2]
DONNEES = RACINE / "donnees" / "kraft-partie7"
SCRIPT = RACINE / "kraft" / "origine" / "Range_Doppler_Processing.py"
LIENS = {
    "amp_4MSPS_500M_300u_256_m3dB_slow.npy": "phaser_amp_4MSPS_500M_300u_256_m3dB.npy",
    "amp_4MSPS_500M_300u_256_m3dB_slow_config.npy": "phaser_amp_4MSPS_500M_300u_256_m3dB_config.npy",
}


def main() -> None:
    for nom, source in LIENS.items():
        src, dst = DONNEES / source, DONNEES / nom
        if not src.exists():
            sys.exit(f"données absentes : {src} (voir kraft/CLAUDE.md, « Partie 7 »)")
        if not dst.exists():
            os.link(src, dst)
            print(f"lien : {dst.name} -> {src.name}")
    os.chdir(DONNEES)
    sys.argv = [str(SCRIPT)]
    runpy.run_path(str(SCRIPT), run_name="__main__")


if __name__ == "__main__":
    main()
