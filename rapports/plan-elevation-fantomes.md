# Plan : élévation caméra par YOLO + fin de balayage (fantômes, angle fin) — 2026-12-13

Specs : `rapports/camera-elevation-spec.md`, `rapports/fin-balayage-spec.md`. Analyses : `rapports/zr30-elevation-analyse.md`, `rapports/fin-balayage-analyse.md`.

## Réponses de Lucas (2026-12-13)
- Zoom de départ de la recherche : **adapté à r** (`zoom_recherche_pour(r)`, drone ≈ 2 % de la hauteur), jamais sous 1×, réglable.
- Plage de recherche : **0° → max réglable** (défaut 60°, borné par `client.limites_tangage()`), puis aller-retour 0↔max en continu.
- Perte du drone suivi (~1,5 s sans détection) : **dézoomer au zoom de recherche, chercher haut/bas autour de la dernière élévation, puis élargir à toute la plage**.
- Fin de balayage avec une pondération non uniforme : **fenêtres et bornes calculées depuis le diagramme théorique de la pondération active** (uniforme = table de la spec), avertissement dans la page si ce n'est pas Uniforme.
- Fin de balayage = **option (case à cocher)** avec ses paramètres modifiables dans la page. Mode caméra YOLO = option aussi, + élévation constante envoyée à la main depuis la page.
- Règle « même cible » (lecture de la demande) : si l'azimut radar change peu (100° → 101°), on continue la recherche/suivi en élévation ; s'il saute de plus que `saut_az` (défaut 20°, ex. 100° → −80°), on reprend à 0° avec le zoom de recherche.

## Contrat d'interface

### Réglages serveur (server.py, DEFAULTS + validation + défauts au chargement d'une ancienne config ; PAS dans GRID_KEYS)
| clé | défaut | bornes | sens |
|---|---|---|---|
| fin_balayage | false | bool | active l'étape de fin de balayage |
| fb_rtol | 0.3 | 0.1–1.0 m | tolérance de regroupement en distance (0,5 pour drone rapide) |
| fb_win | 0.07 | 0.02–0.2 | demi-largeur des fenêtres de lobes, en sin θ |
| fb_bound | 4.0 | 0–10 dB | marge ajoutée au niveau théorique du lobe (borne) |
| fb_margin | 3.0 | 0–10 dB | marge de marquage |
| fb_top | 6.0 | 2–12 dB | faisceaux gardés pour la parabole (à moins de X dB du plus fort) |
| fb_method | "1.67" | "1.67" / "1.5" | médiane+parabole pondérée / moyenne+parabole simple (forcé 1.5 si avg_reads = 1) |
| fb_gate_m | 1.0 | 0.2–5 m | porte de piste en distance |
| fb_gate_deg | 10.0 | 1–45° | porte de piste en angle |
| fb_keep_db | 6.0 | 0–20 dB | une autre source doit être plus forte de X dB pour quitter la piste |

### Événement SSE « cibles » (à chaque marqueur sweep hors stare, si fin_balayage ; rejoué aux nouvelles pages via Hub)
```
{"taper": "Uniforme", "methode": "1.67", "pas": 2.0, "n_angles": 61,
 "sources":  [{"r": m, "a_fin": deg, "a_faisceau": deg, "db": dB, "snr": dB, "fiable": bool, "n_pts": int, "fantomes": int}],
 "fantomes": [{"r": m, "a": deg, "db": dB, "source_idx": int, "zone": "flanc"|"lobe1"|"lobe2"|"lobe3"}],
 "choix": int|null, "piste": bool, "avert": str|null}
```
(angles en degrés, > 0 = gauche ; db = énergie de la case du groupe dans le faisceau, la même grandeur pour A et L.)
Mode visée + fin_balayage : la bande se recentre sur la source choisie (calculée après _drain dans _aim_update).

### Caméra (zr30_video.py, port 8090 du PC ; relayé par le Pi)
- `POST /commande` (Pi : `POST /video/commande`, relais) corps JSON `{"mode": "radar"|"yolo"|"fixe", "elevation": deg?, ...réglages facultatifs}` → répond l'état.
- `GET /etat` ajoute `"elevation": {"mode", "etat": "radar"|"recherche"|"suivi"|"perdu"|"fixe", "tangage", "zoom", "azimut"}`.
- Options de lancement (via `--cam-args`) : `--elevation-mode radar|yolo|fixe` (défaut radar = comportement actuel), `--elevation-fixe DEG`, `--elev-max 60`, `--saut-az 20`.
- Mode radar = comportement actuel inchangé (règle du paquet : YOLO ne recentre pas, sauf option).

## Qui écrit quoi
- Agent A (sonnet) : `web_scan/zr30_elevation.py` (nouveau), `web_scan/zr30_video.py`, `windows/README.md`. Rapport `rapports/camera-elevation-impl.md`.
- Agent B (sonnet) : `web_scan/server.py` (étape de fin + réglages + SSE cibles + relais POST /video/commande), `web_scan/configs.example.json` (« drone uniforme »). Rapport `rapports/fin-balayage-impl.md`.
- Ensuite agent C : `web_scan/static/app.js`, `index.html` (case + paramètres fin de balayage, dessin sources/fantômes, panneau caméra mode/élévation), `web_scan/zr30_bridge.py` (branche « cibles », renvoi à 5 Hz de la dernière cible, repli sur Tracker si pas de cibles récentes).
- Claude du PC : vérification en lecture seule des noms accrochés dans le vrai paquet (pas de caméra, pas d'édition du clone).
- Moi : relecture, tests synthétiques, doc CLAUDE.md, journal, commits.
