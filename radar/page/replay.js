// Barre de rejeu (server.py --rejeu) : elle pilote le moteur. Menu des séquences du terrain, position dans la
// séquence choisie, lecture/pause, clic ou glissé pour se déplacer ; arrêt sur la dernière image en fin de
// séquence. Les réglages de la mesure (figés par l'enregistrement) sont grisés dans le panneau.
// Invisible hors rejeu (/api/replay renvoie {}).
(() => {
  const $ = (id) => document.getElementById(id);
  const bar = $('replayBar'), btn = $('rpPlay'), sl = $('rpSlider'), ticks = $('rpTicks');
  const info = $('rpInfo'), markTxt = $('rpMark'), seqSel = $('rpSeq');
  let st = null, dragging = false, drawnFor = null, fixedDone = false;

  const post = (body) => fetch('/api/replay', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                                 body: JSON.stringify(body) }).then(poll);
  const when = (t) => new Date(t * 1000).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'medium' });

  // réglage de la page (id) <- clé du serveur ; boutons sans objet en rejeu
  const FIXED_IDS = { scan_start: ['sStart'], scan_stop: ['sStop'], scan_step: ['sStep'], settle_reads: ['sSettle'],
    n_samples: ['sNSamples'], avg_reads: ['avgReads'], bw_mhz: ['bw', 'btnBw'], rx_gain: ['gRx'], tx_gain: ['gTx'],
    elem_gain: ['gEl'], auto_gain: ['gAuto'], scan_mode: ['sScanMode', 'sCoarse', 'sAimWidth', 'sAimPersist'],
    stare: ['spStare'], stare_angle: ['spStareAng'], taper: ['sTaper'] };
  const NO_REPLAY = ['btnAutocal', 'btnSettle', 'btnPause'];

  function lockFixed(fixed) {
    const lock = (el, why) => {
      if (!el) return;
      el.disabled = true; el.classList.add('fige'); el.title = why;
      const lab = el.closest('label'); if (lab) { lab.classList.add('fige'); lab.title = why; }
    };
    for (const [k, ids] of Object.entries(FIXED_IDS)) {
      if (!(k in fixed)) continue;
      for (const id of ids) lock($(id), 'Réglé pendant la mesure : ' + k + ' = ' + fixed[k] + ' (ne change pas en rejeu)');
    }
    for (const id of NO_REPLAY) lock($(id), 'Sans objet en rejeu (agit sur le matériel) : utiliser la barre de rejeu');
    // updateCoarseEnabled() (app.js) réactive ces champs selon le mode : on garde la main
    if ('scan_mode' in fixed) new MutationObserver(() => {
      for (const id of FIXED_IDS.scan_mode) if (!$(id).disabled) $(id).disabled = true;
    }).observe($('sCoarse'), { attributes: true, attributeFilter: ['disabled'] });
    const note = $('rpNote');
    note.innerHTML = '<b>REJEU</b> &mdash; grisé = réglé pendant la mesure, ne peut pas changer '
      + '(balayage, tampons, bande, gains, pondération). Le reste (portée, correction de distance, CFAR, MTI, '
      + 'fin de balayage, fond, affichage) se règle et s\'applique aux données enregistrées.';
    note.hidden = false;
  }

  // Fond fixe en rejeu : moyenne d'une séquence enregistrée (champ vide), soustraite comme un fond du bouton
  function addBgFromSeq() {
    const fs = $('bgRec').closest('fieldset');
    const row = document.createElement('div'); row.className = 'row';
    const sel = document.createElement('select'); sel.id = 'rpBgSeq';
    sel.title = 'Séquence enregistrée utilisée comme fond (de préférence un champ vide, proche dans le temps)';
    for (const q of st.seqs) {
      const o = document.createElement('option'); o.value = q.name; o.textContent = q.name + ' — ' + q.text; sel.appendChild(o);
    }
    const vides = st.seqs.filter((q) => /^vide/.test(q.text));   // défaut : dernier « vide » avant la séquence rejouée
    const before = vides.filter((q) => q.lo <= st.lo);
    const def = before.length ? before[before.length - 1] : vides[0];
    if (def) sel.value = def.name;
    const b = document.createElement('button'); b.textContent = 'Fond = cette séquence';
    b.title = 'Moyenne de tous les balayages de la séquence, angle par angle, soustraite à chaque balayage';
    b.onclick = async () => {
      b.disabled = true; b.textContent = 'calcul du fond...';
      const r = await fetch('/api/replay', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                             body: JSON.stringify({ action: 'fond', k: sel.value }) });
      const j = await r.json().catch(() => ({}));
      b.disabled = false; b.textContent = 'Fond = cette séquence';
      if (j.ok === false && typeof showMsg === 'function') showMsg('Erreur : ' + (j.error || 'refusé'), true);
    };
    row.appendChild(sel); row.appendChild(b);
    fs.insertBefore(row, $('bgState'));
  }

  function fillSeqs() {
    seqSel.innerHTML = '';
    const all = document.createElement('option'); all.value = ''; all.textContent = 'toute la session';
    seqSel.appendChild(all);
    for (const q of st.seqs) {
      const o = document.createElement('option'); o.value = q.name; o.textContent = q.name + ' — ' + q.text;
      seqSel.appendChild(o);
    }
  }

  function drawMarks() {   // repères qui tombent dans la séquence affichée (toute la session : débuts de séquence)
    ticks.innerHTML = '';
    const span = Math.max(1, st.hi - 1 - st.lo);
    for (const m of st.marks) {
      if (m.k < st.lo || m.k >= st.hi || /^\S+ (fin|annul)/.test(m.text)) continue;
      const d = document.createElement('div');
      d.className = 'rpTick';
      d.style.left = (100 * (m.k - st.lo) / span) + '%';
      d.title = m.text + ' (' + when(m.t) + ')';
      d.textContent = m.text.split(' ')[0];
      d.onclick = () => post({ action: 'seek', k: m.k });
      ticks.appendChild(d);
    }
    drawnFor = st.lo + ':' + st.hi;
  }

  function show() {
    bar.hidden = false;
    if (seqSel.options.length !== st.seqs.length + 1) fillSeqs();
    if (document.activeElement !== seqSel) seqSel.value = st.seq;
    if (document.activeElement !== spSel) spSel.value = String(st.vitesse);
    sl.min = st.lo; sl.max = st.hi - 1;
    if (!dragging) sl.value = st.k;
    btn.textContent = st.playing ? '❚❚' : '▶';
    btn.title = st.playing ? 'Pause' : (st.ended ? 'Rejouer depuis le début' : 'Lecture');
    const n = st.hi - st.lo, i = st.k - st.lo + 1;
    info.textContent = `${when(st.t)}  ·  balayage ${i}/${n}` + (st.ended ? '  ·  FIN (▶ pour rejouer)' : st.playing ? '' : '  ·  pause');
    const q = st.seqs.find((x) => x.name === st.seq);
    if (q) markTxt.textContent = q.name + ' : ' + q.text + (q.notes.length ? '  ·  note : ' + q.notes.join(' ; ') : '');
    else { let cur = null; for (const m of st.marks) if (m.k <= st.k) cur = m; markTxt.textContent = cur ? 'repère : ' + cur.text : ''; }
    markTxt.title = markTxt.textContent;
    if (drawnFor !== st.lo + ':' + st.hi) drawMarks();
    if (!fixedDone && st.fixed) { lockFixed(st.fixed); addBgFromSeq(); fixedDone = true; }
  }

  async function poll() {
    try {
      const s = await (await fetch('/api/replay', { cache: 'no-store' })).json();
      if (!s || s.n === undefined) { bar.hidden = true; return false; }
      st = s; show(); return true;
    } catch (e) { return true; }
  }

  btn.onclick = () => post({ action: st && st.playing ? 'pause' : 'play' });
  sl.oninput = () => { dragging = true; if (st) info.textContent = `balayage ${+sl.value - st.lo + 1}/${st.hi - st.lo}`; };
  sl.onchange = () => { dragging = false; post({ action: 'seek', k: +sl.value }); };
  const spSel = $('rpSpeed');
  spSel.onchange = () => { spSel.blur(); post({ action: 'vitesse', k: +spSel.value }); };
  seqSel.onchange = () => { seqSel.blur(); post({ action: 'sequence', k: seqSel.value }); };

  poll().then((on) => { if (on) setInterval(poll, 400); });
})();
