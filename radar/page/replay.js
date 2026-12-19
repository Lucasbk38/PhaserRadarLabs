// Barre de rejeu (server.py --rejeu) : position dans l'enregistrement, date et heure, repères du terrain,
// lecture/pause, clic ou glissé pour se déplacer. Invisible hors rejeu (/api/replay renvoie {}).
(() => {
  const bar = document.getElementById('replayBar');
  const btn = document.getElementById('rpPlay');
  const sl = document.getElementById('rpSlider');
  const ticks = document.getElementById('rpTicks');
  const info = document.getElementById('rpInfo');
  const markTxt = document.getElementById('rpMark');
  let st = null, dragging = false, marksDrawn = false;

  const post = (body) => fetch('/api/replay', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                                 body: JSON.stringify(body) }).then(poll);
  const hhmmss = (t) => new Date(t * 1000).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'medium' });

  function drawMarks() {
    ticks.innerHTML = '';
    const n = Math.max(1, st.n - 1);
    for (const m of st.marks) {
      if (/^\S+ (fin|annul)/.test(m.text)) continue;   // seulement les débuts de séquence
      const d = document.createElement('div');
      d.className = 'rpTick';
      d.style.left = (100 * m.k / n) + '%';
      d.title = m.text + ' (' + hhmmss(m.t) + ')';
      d.textContent = m.text.split(' ')[0];
      d.onclick = () => post({ action: 'seek', k: m.k });
      ticks.appendChild(d);
    }
    marksDrawn = true;
  }

  function show() {
    bar.hidden = false;
    sl.max = st.n - 1;
    if (!dragging) sl.value = st.k;
    btn.textContent = st.playing ? '❚❚' : '▶';
    const seq = st.lo > 0 || st.hi < st.n ? `  ·  boucle ${st.lo + 1}–${st.hi}` : '';
    info.textContent = `${hhmmss(st.t)}  ·  balayage ${st.k + 1}/${st.n}${seq}`;
    let cur = null;
    for (const m of st.marks) if (m.k <= st.k) cur = m;
    markTxt.textContent = cur ? 'repère : ' + cur.text : '';
    if (!marksDrawn) drawMarks();
  }

  async function poll() {
    try {
      const s = await (await fetch('/api/replay', { cache: 'no-store' })).json();
      if (!s || s.n === undefined) { bar.hidden = true; return false; }
      st = s; show(); return true;
    } catch (e) { return true; }
  }

  btn.onclick = () => post({ action: st && st.playing ? 'pause' : 'play' });
  sl.oninput = () => { dragging = true; if (st) info.textContent = `balayage ${+sl.value + 1}/${st.n}`; };
  sl.onchange = () => { dragging = false; post({ action: 'seek', k: +sl.value }); };
  document.getElementById('rpAll').onclick = () => post({ action: 'all' });

  poll().then((on) => { if (on) setInterval(poll, 500); });
})();
