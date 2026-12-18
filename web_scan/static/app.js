'use strict';
// Phaser CN0566 beam-scanning radar: browser front end (vanilla JS + canvas, no dependencies).

const $ = (id) => document.getElementById(id);

// ---------- colour maps ----------
const VIRIDIS = [[68,1,84],[72,36,117],[65,68,135],[53,95,141],[42,120,142],[33,144,141],
                 [34,168,132],[68,191,112],[122,209,81],[189,222,38],[253,231,37]];
function buildLut(kind) {
  const rgb = new Uint8ClampedArray(256 * 3), css = new Array(256);
  for (let k = 0; k < 256; k++) {
    let r, g, b;
    if (kind === 'grey') { r = g = b = k; }
    else {
      const x = k / 255 * (VIRIDIS.length - 1), j = Math.min(VIRIDIS.length - 2, Math.floor(x)), f = x - j;
      r = VIRIDIS[j][0] + (VIRIDIS[j + 1][0] - VIRIDIS[j][0]) * f;
      g = VIRIDIS[j][1] + (VIRIDIS[j + 1][1] - VIRIDIS[j][1]) * f;
      b = VIRIDIS[j][2] + (VIRIDIS[j + 1][2] - VIRIDIS[j][2]) * f;
    }
    rgb[k * 3] = r; rgb[k * 3 + 1] = g; rgb[k * 3 + 2] = b;
    css[k] = 'rgb(' + Math.round(r) + ',' + Math.round(g) + ',' + Math.round(b) + ')';
  }
  return { rgb, css };
}
const LUT_V = buildLut('viridis');   // top-view dots always use viridis
let lutB = LUT_V;                    // B-scan palette

// ---------- state ----------
let cfg = null, angles = [], ranges = [], NA = 0, NR = 0, maxRange = 5, minRange = 0, aStep = 1;
let settings = {};
let steerMode = '--';
let grid = new Float32Array(0);      // dB, NA x NR
let curRec = [], prevRec = [];       // per angle: {pass, c:{r,db}|null, d:[{r,db}]}
let passId = 0, lastAngle = null, sweepS = null, sweepInfo = null;   // sweepInfo: last 'sweep' event
let status = { msg: '', background: false, recording_bg: false, paused: false };
let uiMsg = '', uiMsgErr = false, uiMsgT = 0;
let ema = { steer: null, rx: null, proc: null };
let connState = 'wait';
let stepByAngle = [], lastStep = null, selAngle = null;   // spectrum window: last full step per angle
const opts = { mirror: false, points: 'raw', keepPrev: true, lo: -75, hi: -25 };

// offscreen B-scan image
const off = document.createElement('canvas');
let offCtx = off.getContext('2d'), img = null, imgDirty = true;

// ---------- canvases ----------
const cvTop = $('cvTop'), cvB = $('cvB');
const ctxT = cvTop.getContext('2d'), ctxB = cvB.getContext('2d');
let dpr = window.devicePixelRatio || 1;
const size = { top: { w: 300, h: 300 }, b: { w: 300, h: 200 } };
let topHits = [];                    // screen positions of current closest dots
let acRes = null, acPostedKey = null;   // known-points calibration: last result, key of the points it was asked for
let topGeom = null;                   // top view geometry for click -> angle
let cibles = null, ghostIdx = [];      // end-of-sweep "cibles" event; ghostIdx[i] = ghosts of the beam i
let bGeom = null;                    // B-scan plot geometry for hover

function fitCanvas(cv, wrap, key) {
  dpr = window.devicePixelRatio || 1;
  const w = Math.max(10, wrap.clientWidth), h = Math.max(10, wrap.clientHeight);
  cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr);
  size[key].w = w; size[key].h = h;
}
function resizeAll() {
  fitCanvas(cvTop, $('wrapTop'), 'top'); fitCanvas(cvB, $('wrapB'), 'b'); requestRedraw();
}
if (window.ResizeObserver) {
  const ro = new ResizeObserver(resizeAll); ro.observe($('wrapTop')); ro.observe($('wrapB'));
}
window.addEventListener('resize', resizeAll);

// ---------- redraw scheduling (at most once per frame) ----------
let rafPending = false;
function requestRedraw() {
  if (rafPending) return;
  rafPending = true;
  requestAnimationFrame(() => {
    rafPending = false;
    try { frame(); } catch (e) { console.error(e); }
  });
}
function frame() {
  if (imgDirty && img) { offCtx.putImageData(img, 0, 0); imgDirty = false; }
  drawTop(); drawB(); drawSpectrum();
}

// ---------- data handling ----------
function resetData(c) {
  cfg = c;
  angles = c.angles || []; ranges = c.ranges || [];
  NA = angles.length; NR = ranges.length;
  maxRange = c.max_range || (NR ? ranges[NR - 1] : 5);
  if (c.range_limit) {  // slider capped at 125 m (the sampling allows ~136 m at 100 MHz, the link budget far less)
    const lim = Math.min(c.range_limit, 125);
    $('sMaxR').max = lim; $('sMax').max = c.range_limit;
    $('sMaxLim').textContent = '(limite ' + c.range_limit + ' m)';
  }
  if (document.activeElement !== $('sMaxR')) { $('sMaxR').value = maxRange; $('sMaxRV').textContent = maxRange; }
  minRange = c.min_range || 0;
  aStep = NA > 1 ? (angles[NA - 1] - angles[0]) / (NA - 1) : 1;
  if (!(aStep > 0)) aStep = 1;
  steerMode = c.steer_mode || '--';
  grid = new Float32Array(NA * NR); grid.fill(NaN);
  curRec = new Array(NA).fill(null); prevRec = new Array(NA).fill(null);
  passId = 0; lastAngle = null; sweepS = null; sweepInfo = null; topHits = [];
  cibles = null; ghostIdx = [];   // the server forgets its "cibles" on a new grid too
  stepByAngle = new Array(NA).fill(null); lastStep = null; spHist = [];
  off.width = Math.max(1, NA); off.height = Math.max(1, NR);
  offCtx = off.getContext('2d');
  img = offCtx.createImageData(Math.max(1, NA), Math.max(1, NR));
  imgDirty = true;
  if (c.settings || c.n_samples != null) {
    const extra = {};
    if (c.n_samples != null) extra.n_samples = c.n_samples;
    applySettings(Object.assign(extra, c.settings || {}));
  }
  requestRedraw();
}

function pointsOf(rec) { return opts.points === 'raw' ? rec.p : opts.points === 'cfar' ? rec.d : []; }
function colorIndex(db) {
  const lo = opts.lo, hi = Math.max(opts.hi, lo + 0.1);
  const v = Math.round((db - lo) / (hi - lo) * 255);
  return v < 0 ? 0 : v > 255 ? 255 : v;
}
function paintPixel(a, k, db) {
  const o = (((NR - 1 - k) * NA) + a) * 4, d = img.data;
  if (db !== db) { d[o + 3] = 0; return; }
  const ci = colorIndex(db) * 3, rgb = lutB.rgb;
  d[o] = rgb[ci]; d[o + 1] = rgb[ci + 1]; d[o + 2] = rgb[ci + 2]; d[o + 3] = 255;
}
function rebuildImage() {
  if (!img) return;
  for (let a = 0; a < NA; a++) for (let k = 0; k < NR; k++) paintPixel(a, k, grid[a * NR + k]);
  imgDirty = true; requestRedraw();
}

function smooth(prev, v) { return (v == null || !isFinite(v)) ? prev : (prev == null ? v : prev * 0.9 + v * 0.1); }

function onStep(s) {
  if (!cfg) return;
  const i = s.i | 0;
  if (i < 0 || i >= NA) return;
  const rec = { pass: passId, kind: s.pass || null, c: s.closest || null, d: s.detections || [], p: (s.peaks || []).map(([r, db]) => ({ r, db })) };
  const old = curRec[i];
  if (old && old.pass !== passId) prevRec[i] = old;
  curRec[i] = rec;
  const p = s.profile || [], n = Math.min(p.length, NR), base = i * NR;
  for (let k = 0; k < n; k++) { const v = p[k]; grid[base + k] = v; paintPixel(i, k, v); }
  imgDirty = true;
  lastAngle = (s.angle != null) ? s.angle : angles[i];
  stepByAngle[i] = s; lastStep = s;
  if (spOpen && spShown() === s) spPushHist(s);
  ema.steer = smooth(ema.steer, s.t_steer_ms); ema.rx = smooth(ema.rx, s.t_rx_ms); ema.proc = smooth(ema.proc, s.t_proc_ms);
  requestRedraw();
}

// ---------- server-sent events ----------
let es = null, reconnectTimer = null;
function setConn(state, text) {
  connState = state;
  const b = $('conn'); b.className = 'badge ' + state; b.textContent = text;
  $('iConn').textContent = text;
}
function parse(ev) { try { return JSON.parse(ev.data); } catch (e) { return null; } }
function dispatch(type, d) {
  lastEvtT = performance.now();
  if (!d) return;
  if (type === 'config') resetData(d);
  else if (type === 'step') onStep(d);
  else if (type === 'sweep') { sweepS = d.sweep_s; sweepInfo = d; passId++; }
  else if (type === 'cibles') onCibles(d);
  else if (type === 'settle_test') onSettleTest(d);
  else if (type === 'autocal') onAutocal(d);
  else if (type === 'acprog') onAcProg(d);
  else if (type === 'status') {
    status = Object.assign(status, d); updatePause();
    // the auto gain moves rx_gain without a config event: follow it
    if (d.rx_gain != null && document.activeElement !== $('gRx')) { $('gRx').value = d.rx_gain; settings.rx_gain = d.rx_gain; syncOutputs(); }
    if (d.auto_gain != null) $('gAuto').checked = !!d.auto_gain;
  }
}
// ---------- client diagnostics: the page reports its own problems to the server log ----------
const clogQ = [];
let clogBusy = false;
function clog(msg) {
  console.warn('[diag]', msg);
  clogQ.push({ t: Date.now(), msg });
  if (clogQ.length > 200) clogQ.splice(0, clogQ.length - 200);
}
async function clogFlush() {
  if (clogBusy || !clogQ.length) return;
  clogBusy = true;
  const batch = clogQ.splice(0);
  try {
    const r = await fetch('/api/clientlog', { method: 'POST', keepalive: true, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ events: batch }) });
    if (!r.ok) throw new Error('HTTP ' + r.status);
  } catch (e) {
    // network down: put the events back in front (oldest dropped if over the cap)
    clogQ.unshift(...batch);
    if (clogQ.length > 200) clogQ.splice(0, clogQ.length - 200);
  }
  clogBusy = false;
}
setInterval(clogFlush, 2000);
window.addEventListener('pagehide', () => {
  if (!clogQ.length || !navigator.sendBeacon) return;
  try { navigator.sendBeacon('/api/clientlog', new Blob([JSON.stringify({ events: clogQ.splice(0) })], { type: 'application/json' })); } catch (e) {}
});
clog('page ouverte, ' + navigator.userAgent.slice(0, 80));
document.addEventListener('visibilitychange', () => {
  clog(document.hidden ? 'onglet caché' : 'onglet visible');
  // back on the tab after a while (Safari freezes hidden tabs): reopen the SSE stream if it went quiet
  if (!document.hidden && es && performance.now() - lastEvtT > 3000) { lastEvtT = performance.now(); connect(); }
});

// stream health: any SSE event refreshes lastEvtT (see dispatch)
let lastEvtT = performance.now(), streamStale = false, staleSince = 0, outageT = null, reconnects = 0;
setInterval(() => {
  const age = (performance.now() - lastEvtT) / 1000;
  const open = es && es.readyState === 1;
  if (age > 3 && (connState === 'on' || streamStale)) {
    staleSince = age;
    if (!streamStale) { streamStale = true; clog('plus aucune donnée du serveur depuis ' + age.toFixed(1) + ' s (réseau Wi-Fi ou serveur bloqué)'); }
    if (open) setConn('off', 'pas de données depuis ' + Math.round(age) + ' s');
    if (age > 8 && open) { clog('flux SSE figé depuis ' + age.toFixed(1) + ' s : reconnexion automatique'); lastEvtT = performance.now(); connect(); }
  } else if (age <= 3 && streamStale) {
    streamStale = false;
    clog('données revenues après ' + Math.round(staleSince) + ' s');
    if (open) setConn('on', 'connecté');
  }
}, 1000);

// long tasks (main thread blocked), at most one message per 10 s
try {
  if (window.PerformanceObserver && (PerformanceObserver.supportedEntryTypes || []).includes('longtask')) {
    let ltLast = 0, ltSkipped = 0;
    new PerformanceObserver((list) => {
      for (const e of list.getEntries()) {
        if (e.duration <= 300) continue;
        const now = performance.now();
        if (now - ltLast < 10000) { ltSkipped++; continue; }
        clog('page bloquée ' + Math.round(e.duration) + ' ms (rendu trop lourd ?)' + (ltSkipped ? ' [+' + ltSkipped + ' autres depuis le dernier message]' : ''));
        ltLast = now; ltSkipped = 0;
      }
    }).observe({ entryTypes: ['longtask'] });
  }
} catch (e) {}

// JS heap growth (leak hint): report only when it grew by more than 50 MB
if (performance.memory) {
  let memLast = performance.memory.usedJSHeapSize / 1048576;
  setInterval(() => {
    const mb = performance.memory.usedJSHeapSize / 1048576;
    if (mb - memLast > 50) { clog('mémoire JS ' + Math.round(mb) + ' Mo'); memLast = mb; }
  }, 30000);
}

function connect() {
  clearTimeout(reconnectTimer);
  if (es) { try { es.close(); } catch (e) {} }
  setConn('wait', 'connexion...');
  es = new EventSource('/api/stream');
  es.onopen = () => {
    lastEvtT = performance.now();
    setConn('on', 'connecté');
    if (outageT != null) { reconnects++; clog('flux SSE reconnecté après ' + ((performance.now() - outageT) / 1000).toFixed(1) + ' s (reconnexion n°' + reconnects + ')'); outageT = null; }
  };
  es.onerror = () => {
    if (outageT == null) { outageT = performance.now(); clog('flux SSE coupé (readyState=' + es.readyState + '), reconnexion'); }
    setConn('off', 'déconnecté, reconnexion...');
    if (es.readyState === 2) reconnectTimer = setTimeout(connect, 2000);  // CLOSED: retry by hand
  };
  ['config', 'step', 'sweep', 'status', 'cibles', 'settle_test', 'autocal', 'acprog', 'ping'].forEach((t) => es.addEventListener(t, (ev) => dispatch(t, parse(ev))));
  es.onmessage = (ev) => { const d = parse(ev); if (d && d.type) dispatch(d.type, d); };
}

// ---------- controls ----------
function showMsg(text, err) { uiMsg = text; uiMsgErr = !!err; uiMsgT = performance.now(); }
async function post(url, body) {
  try {
    const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const j = await r.json();
    if (!j.ok) showMsg('Erreur : ' + (j.error || 'refusé'), true);
    return j;
  } catch (e) { showMsg('Erreur réseau : ' + e, true); return { ok: false }; }
}
const MAP = [['sStart', 'scan_start'], ['sStop', 'scan_stop'], ['sStep', 'scan_step'], ['sMax', 'max_range'],
             ['sMin', 'min_range'], ['sCorr', 'range_corr'], ['sSettle', 'settle_reads'], ['bw', 'bw_mhz'],
             ['cBias', 'cfar_bias'], ['cGuard', 'cfar_guard'], ['cRef', 'cfar_ref'],
             ['gRx', 'rx_gain'], ['gTx', 'tx_gain'], ['gEl', 'elem_gain'], ['spStareAng', 'stare_angle'],
             ['cSmooth', 'cfar_smooth'], ['avgReads', 'avg_reads'],
             ['sNSamples', 'n_samples'], ['sScanMode', 'scan_mode'], ['sCoarse', 'coarse_step'],
             ['sAimWidth', 'aim_width'], ['sAimPersist', 'aim_persist'],
             ['fbRtol', 'fb_rtol'], ['fbWin', 'fb_win'], ['fbBound', 'fb_bound'], ['fbMargin', 'fb_margin'], ['fbTop', 'fb_top'],
             ['fbMethod', 'fb_method'], ['fbGateM', 'fb_gate_m'], ['fbGateDeg', 'fb_gate_deg'], ['fbKeepDb', 'fb_keep_db'],
             ['fbGuard', 'fb_guard']];
function updateCoarseEnabled() {
  const m = $('sScanMode').value;
  $('sCoarse').disabled = m !== 'adaptive';
  $('sAimWidth').disabled = $('sAimPersist').disabled = m !== 'aim';
}
function applySettings(s) {
  settings = Object.assign(settings, s);
  const act = document.activeElement;
  for (const [id, key] of MAP) {
    const el = $(id);
    if (s[key] != null && el !== act) el.value = s[key];
  }
  if (s.tapers) {
    const sel = $('sTaper');
    if (sel.options.length !== s.tapers.length || Array.from(sel.options).some((o, k) => o.value !== s.tapers[k])) {
      sel.innerHTML = '';
      for (const t of s.tapers) { const o = document.createElement('option'); o.value = o.textContent = t; sel.appendChild(o); }
    }
  }
  if (s.taper != null && $('sTaper') !== act) $('sTaper').value = s.taper;
  if (s.cfar_smallest != null) $('cSmall').checked = !!s.cfar_smallest;
  if (s.mti != null) $('cMti').checked = !!s.mti;
  if (s.stare != null) $('spStare').checked = !!s.stare;
  if (s.auto_gain != null) $('gAuto').checked = !!s.auto_gain;
  if (s.fin_balayage != null && $('fbOn') !== act) $('fbOn').checked = !!s.fin_balayage;
  if (s.paused != null) status.paused = !!s.paused;
  updateCoarseEnabled(); syncOutputs(); updatePause(); updateFbInfo();
}
function syncOutputs() {
  $('bwVal').textContent = $('bw').value; $('cBiasV').textContent = $('cBias').value;
  $('cGuardV').textContent = $('cGuard').value; $('cRefV').textContent = $('cRef').value;
  $('gRxV').textContent = $('gRx').value; $('gTxV').textContent = $('gTx').value; $('gElV').textContent = $('gEl').value;
  $('cSmoothV').textContent = $('cSmooth').value; $('avgReadsV').textContent = $('avgReads').value;
  $('bLoV').textContent = $('bLo').value; $('bHiV').textContent = $('bHi').value;
}
function updatePause() {
  const b = $('btnPause'); b.textContent = status.paused ? 'Reprendre' : 'Pause';
  b.classList.toggle('active', !!status.paused);
}
function num(id) { return parseFloat($(id).value); }

// ---------- end-of-sweep step: ghosts, sources, fine angle (SSE "cibles", settings fin_balayage + fb_*) ----------
// Event {taper, methode, pas, n_angles, sources: [{r, a_fin, a_faisceau, db, snr, fiable, n_pts, fantomes}],
// fantomes: [{r, a, db, source_idx, zone: flanc|lobeN}], choix: index|null, piste, avert}. Angles in degrees, > 0 = left.
// Nothing is drawn when fin_balayage is off or when the event is empty.
const FB_GHOST_DR = 0.05;                       // m: a detection is a ghost if r matches within this
const FB_PARAMS = [['fbRtol', 'fb_rtol', 0.1, 1], ['fbWin', 'fb_win', 0.02, 0.2], ['fbBound', 'fb_bound', 0, 10],
                   ['fbMargin', 'fb_margin', 0, 10], ['fbTop', 'fb_top', 2, 12], ['fbGateM', 'fb_gate_m', 0.2, 5],
                   ['fbGateDeg', 'fb_gate_deg', 1, 45], ['fbKeepDb', 'fb_keep_db', 0, 20], ['fbGuard', 'fb_guard', 0.5, 3]];
function fbOn() { return !!settings.fin_balayage; }
function fbActive() { return fbOn() && cibles != null; }
function onCibles(d) {
  cibles = (d && typeof d === 'object') ? d : null;
  ghostIdx = [];
  if (cibles && cfg && NA > 0) {
    for (const g of cibles.fantomes || []) {   // every listed ghost is one, whatever its zone (flanc, lobe1..lobeN)
      const i = Math.round((g.a - angles[0]) / aStep);
      if (i >= 0 && i < NA && Math.abs(angles[i] - g.a) <= aStep / 2 + 1e-6) (ghostIdx[i] || (ghostIdx[i] = [])).push(g);
    }
  }
  updateFbInfo(); requestRedraw();
}
// ghost matching the detection (beam index i, range r): same r within 5 cm and the same beam (angle to the nearest step)
function ghostOf(i, r) {
  const l = fbActive() ? ghostIdx[i] : null;
  if (l) for (const g of l) if (Math.abs(g.r - r) <= FB_GHOST_DR + 1e-9) return g;
  return null;
}
function updateFbInfo() {
  const n = $('fbInfo'); if (!n) return;
  if (!fbOn()) { n.textContent = ''; n.className = 'note'; return; }
  if (!cibles) { n.textContent = 'en attente du premier balayage...'; n.className = 'note'; return; }
  const s = cibles.sources || [], ch = (cibles.choix != null) ? s[cibles.choix] : null;
  let t = s.length + ' source' + (s.length > 1 ? 's' : '') + ', ' + (cibles.fantomes || []).length + ' fantôme(s)';
  t += ch ? '\nchoix : ' + ch.r.toFixed(2) + ' m, ' + signed(ch.a_fin, 1) + '°' + (cibles.piste ? ' (piste)' : '') + (ch.fiable === false ? ' [peu fiable]' : '')
           : (s.length ? '\naucune source choisie' : '');
  if (cibles.avert) t += '\n' + cibles.avert;
  n.textContent = t; n.style.whiteSpace = 'pre-line';
  n.className = 'note ' + (cibles.avert ? 'warn' : ch ? 'on' : '');
}
// sources: ring at (r, a_fin); the chosen one is bigger, yellow, labelled; unreliable ones are orange and dashed
function drawCibles(c, px, py, R, W, H) {
  const srcs = cibles.sources || [];
  c.save(); c.font = FONT;
  srcs.forEach((s, k) => {
    if (!(s.r <= R) || typeof s.a_fin !== 'number') return;
    const x = px(s.r, s.a_fin), y = py(s.r, s.a_fin), chosen = cibles.choix === k;
    c.setLineDash(s.fiable === false && !chosen ? [3, 3] : []);
    c.strokeStyle = chosen ? '#ffd93b' : (s.fiable === false ? '#e0a030' : '#5ee08a');
    c.lineWidth = chosen ? 2.5 : 1.5;
    c.beginPath(); c.arc(x, y, chosen ? 13 : 9, 0, 6.2832); c.stroke();
    if (chosen) {
      c.setLineDash([]); c.lineWidth = 1.5; c.beginPath(); c.arc(x, y, 4, 0, 6.2832); c.stroke();
      c.beginPath(); c.moveTo(x - 20, y); c.lineTo(x - 15, y); c.moveTo(x + 15, y); c.lineTo(x + 20, y);
      c.moveTo(x, y - 20); c.lineTo(x, y - 15); c.moveTo(x, y + 15); c.lineTo(x, y + 20); c.stroke();
      const t = s.r.toFixed(1) + ' m  ' + signed(s.a_fin, 1) + '°';
      c.textBaseline = 'bottom'; c.textAlign = x > W - 90 ? 'right' : 'left';
      c.fillStyle = 'rgba(8,10,13,0.75)'; const tw = c.measureText(t).width;
      c.fillRect(x > W - 90 ? x - 16 - tw - 2 : x + 16 - 2, y - 14 - 13, tw + 4, 14);
      c.fillStyle = '#ffd93b'; c.fillText(t, x > W - 90 ? x - 16 : x + 16, y - 14);
    }
    topHits.push({ x, y, src: s, k, chosen });
  });
  c.setLineDash([]);
  if (cibles.avert) {
    c.textAlign = 'left'; c.textBaseline = 'bottom'; c.fillStyle = '#e0a030';
    c.fillText('fin de balayage : ' + cibles.avert, 8, H - 6);
  }
  c.restore();
}
function srcTip(h) {
  const s = h.src, gs = (cibles.fantomes || []).filter((g) => g.source_idx === h.k), z = {};
  for (const g of gs) z[g.zone] = (z[g.zone] || 0) + 1;
  const zt = Object.keys(z).sort().map((k) => k + ' ' + z[k]).join(', ');
  return 'source ' + (h.k + 1) + (h.chosen ? ' (choisie)' : '') + (cibles.piste && h.chosen ? ' · piste' : '') +
    '\nr       ' + s.r.toFixed(2) + ' m\nangle fin ' + signed(s.a_fin, 1) + '°' + sideTxt(s.a_fin) +
    (s.a_faisceau != null ? '\nfaisceau ' + signed(s.a_faisceau, 1) + '°' : '') +
    (s.snr != null ? '\nsnr     ' + Number(s.snr).toFixed(1) + ' dB' : '') + (s.db != null ? '\nniveau  ' + Number(s.db).toFixed(1) + ' dB' : '') +
    '\nfiable  ' + (s.fiable ? 'oui' : 'non') + (s.n_pts != null ? ' (' + s.n_pts + ' pts)' : '') +
    '\nfantômes ' + (gs.length || s.fantomes || 0) + (zt ? ' (' + zt + ')' : '');
}
function postFb(body) {
  return post('/api/settings', body).then(async (j) => {
    // re-read the real state (the server may have refused or clamped a value); no config event for these settings
    try { const c = await (await fetch('/api/config', { cache: 'no-store' })).json(); if (c.settings) applySettings(c.settings); } catch (e) {}
    return j;
  });
}
function bindFb() {
  $('fbOn').onchange = () => {
    settings.fin_balayage = $('fbOn').checked;
    if (!settings.fin_balayage) { cibles = null; ghostIdx = []; }
    updateFbInfo(); requestRedraw();
    postFb({ fin_balayage: $('fbOn').checked });
  };
  for (const [id, key, lo, hi] of FB_PARAMS) {
    $(id).onchange = () => {
      const v = num(id);
      if (!isFinite(v) || v < lo || v > hi) { showMsg('Erreur : ' + key + ' doit être entre ' + lo + ' et ' + hi, true); if (settings[key] != null) $(id).value = settings[key]; return; }
      postFb({ [key]: v });
    };
  }
  $('fbMethod').onchange = () => postFb({ fb_method: $('fbMethod').value });
}

// ---------- known-points calibration (POST /api/autocal {points, tol_r, tol_a}) ----------
// Format of the "Points connus" field: points separated by ';' or a line break, r and theta separated by
// spaces/tabs ("3 0 ; 5 -20"). A ',' is also accepted between r and theta when the point has no space ("3,-20");
// as soon as a point contains a space, ',' is the French decimal comma ("3,5 -20" = r 3.5 m, theta -20 deg).
// Trailing 'm' and '°' signs are ignored. r in ]0, 100] m, theta in [-90, 90] deg (theta > 0 = left).
function parsePoints(txt) {
  const pts = [];
  const parts = String(txt).split(/[;\n\r]+/).map((s) => s.replace(/[m°]/g, ' ').trim()).filter((s) => s);
  for (let k = 0; k < parts.length; k++) {
    let tok = parts[k].split(/\s+/);
    if (tok.length === 1 && tok[0].includes(',')) tok = tok[0].split(',');
    const bad = (why) => ({ pts: [], err: 'point ' + (k + 1) + ' (« ' + parts[k] + ' ») : ' + why });
    if (tok.length !== 2) return bad('il faut « r θ » (deux nombres)');
    const r = Number(tok[0].replace(',', '.')), a = Number(tok[1].replace(',', '.'));
    if (!isFinite(r) || !isFinite(a)) return bad('nombre illisible');
    if (r <= 0 || r > 100) return bad('r doit être entre 0 et 100 m');
    if (Math.abs(a) > 90) return bad('θ doit être entre -90 et 90°');
    pts.push({ r, a });
  }
  return { pts, err: null };
}
function acKey(pts) { return pts.map((p) => p.r + ',' + p.a).join(';'); }
function acTol(id) {
  const el = $(id), v = parseFloat(el.value), lo = parseFloat(el.min), hi = parseFloat(el.max);
  return isFinite(v) ? Math.min(hi, Math.max(lo, v)) : parseFloat(el.defaultValue);
}
const AC_KEYS = [['acPoints', 'aeris.acPoints'], ['acTolR', 'aeris.acTolR'], ['acTolA', 'aeris.acTolA']];
function acChanged() {
  try { for (const [id, k] of AC_KEYS) localStorage.setItem(k, $(id).value); } catch (e) {}
  if (acRes) {
    const { pts, err } = parsePoints($('acPoints').value);
    if (err || acKey(pts) !== acPostedKey) acRes = null;   // the points changed: the old result no longer applies
  }
  requestRedraw();
}
function acInit() {
  try { for (const [id, k] of AC_KEYS) { const v = localStorage.getItem(k); if (v != null) $(id).value = v; } } catch (e) {}
  for (const [id] of AC_KEYS) $(id).addEventListener('input', acChanged);
}
// autocal progress + debug log (SSE "acprog", replayed to a page opened during or after a run)
function fmtS(s) { s = Math.max(0, Math.round(s)); return s < 60 ? s + ' s' : Math.floor(s / 60) + ' min ' + String(s % 60).padStart(2, '0') + ' s'; }
function onAcProg(d) {
  $('acProg').hidden = false;
  const bar = $('acBar'), btn = $('btnAutocal');
  bar.style.width = (100 * (d.running ? Math.min(0.99, d.frac || 0) : 1)).toFixed(1) + '%';
  bar.className = d.running ? '' : (d.ok ? 'ok' : 'bad');
  btn.disabled = !!d.running;
  btn.textContent = d.running ? 'Calibration en cours...' : 'Calibration auto';
  const ph = $('acPhase');
  ph.textContent = d.running
    ? d.phase + ' · ' + fmtS(d.elapsed) + ' écoulées · reste environ ' + fmtS(d.eta)
    : 'calibration ' + d.phase + ' en ' + fmtS(d.elapsed);
  ph.className = 'note' + (d.running ? '' : (d.ok ? ' on' : ' warn'));
  const pre = $('acLog'), atEnd = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 4;
  pre.textContent = (d.log || []).join('\n');
  if (atEnd) pre.scrollTop = pre.scrollHeight;
  if (d.running && !onAcProg.opened) { $('acDet').open = true; onAcProg.opened = true; }
  if (!d.running) onAcProg.opened = false;
}
function onAutocal(d) {
  // keep the result only if the field still holds the points it was asked for
  const cur = parsePoints($('acPoints').value);
  acRes = (d.points && d.points.length && !cur.err && acKey(cur.pts) === acPostedKey) ? d : null;
  requestRedraw();
}
// drawn over the top view: cross + tolerance zone (dashed) per point, then the measured positions
function drawAcPoints(c, px, py, R) {
  const { pts, err } = parsePoints($('acPoints').value);
  if (err || !pts.length) return;
  const tr = acTol('acTolR'), ta = acTol('acTolA'), res = acRes && acRes.points;
  const PINK = '#ff7ad9', GOOD = '#3fcf7a', BAD = '#ff3b3b';
  c.save();
  c.lineWidth = 1; c.font = FONT; c.textAlign = 'left'; c.textBaseline = 'bottom';
  pts.forEach((p, k) => {
    const rs = res && res.length === pts.length ? res[k] : null;
    const col = rs ? (rs.seen > 0 ? GOOD : BAD) : PINK;
    const r0 = Math.max(0, p.r - tr), r1 = p.r + tr, a0 = p.a - ta, a1 = p.a + ta;
    if (r0 <= R) {
      c.strokeStyle = col; c.globalAlpha = 0.8; c.setLineDash([4, 3]); c.beginPath();
      for (let a = a0; a <= a1 + 1e-6; a += 1) { const x = px(r1, a), y = py(r1, a); if (a === a0) c.moveTo(x, y); else c.lineTo(x, y); }
      c.lineTo(px(r1, a1), py(r1, a1));
      for (let a = a1; a >= a0 - 1e-6; a -= 1) c.lineTo(px(r0, a), py(r0, a));
      c.closePath(); c.stroke(); c.setLineDash([]); c.globalAlpha = 1;
    }
    const x = px(p.r, p.a), y = py(p.r, p.a);
    c.strokeStyle = col; c.lineWidth = 1.5; c.beginPath();
    c.moveTo(x - 6, y); c.lineTo(x + 6, y); c.moveTo(x, y - 6); c.lineTo(x, y + 6); c.stroke(); c.lineWidth = 1;
    c.fillStyle = col;
    c.fillText((k + 1) + (rs ? '  ' + rs.seen + '/' + rs.n : ''), x + 8, y - 6);
    if (rs && rs.seen > 0 && rs.r_mes != null && rs.a_mes != null) {
      const mx = px(rs.r_mes, rs.a_mes), my = py(rs.r_mes, rs.a_mes);
      c.strokeStyle = col; c.globalAlpha = 0.7; c.beginPath(); c.moveTo(x, y); c.lineTo(mx, my); c.stroke(); c.globalAlpha = 1;
      c.fillStyle = col; c.strokeStyle = 'rgba(0,0,0,0.7)';
      c.beginPath(); c.moveTo(mx, my - 5); c.lineTo(mx + 4, my); c.lineTo(mx, my + 5); c.lineTo(mx - 4, my); c.closePath(); c.fill(); c.stroke();
    }
  });
  c.restore();
}

// ---------- named configurations (stored on the server, ~/aeris_scan/configs.json) ----------
async function refreshConfigs(select) {
  try {
    const d = await (await fetch('/api/configs')).json();
    const sel = $('cfgSel'), keep = select || sel.value || d.default;
    sel.innerHTML = '';
    const names = Object.keys(d.configs).sort((a, b) => a.localeCompare(b));
    if (!names.length) { const o = document.createElement('option'); o.value = ''; o.textContent = '(aucune)'; sel.appendChild(o); }
    for (const n of names) {
      const o = document.createElement('option');
      o.value = n; o.textContent = (n === d.default ? '★ ' : '') + n;
      sel.appendChild(o);
    }
    if (names.includes(keep)) sel.value = keep;
  } catch (e) { showMsg('Erreur réseau : ' + e, true); }
}
async function cfgDo(action, name, done, mkDefault) {
  if (!name) { showMsg('Erreur : aucune configuration choisie', true); return; }
  const j = await post('/api/configs', { action, name, default: !!mkDefault });
  if (j.ok) { showMsg('Configuration « ' + name + ' » ' + done); refreshConfigs(action === 'delete' ? '' : name); }
}

function bindControls() {
  bindFb();
  $('btnApply').onclick = () => post('/api/settings', {
    scan_start: num('sStart'), scan_stop: num('sStop'), scan_step: num('sStep'),
    max_range: num('sMax'), min_range: num('sMin'), range_corr: num('sCorr'), settle_reads: Math.round(num('sSettle')) });
  $('sNSamples').onchange = () => post('/api/settings', { n_samples: Math.round(num('sNSamples')) });
  $('sScanMode').onchange = () => {
    settings.scan_mode = $('sScanMode').value; updateCoarseEnabled(); requestRedraw();
    post('/api/settings', { scan_mode: $('sScanMode').value });
  };
  $('sCoarse').onchange = () => { const v = num('sCoarse'); if (v > 0) post('/api/settings', { coarse_step: v }); };
  $('sAimWidth').onchange = () => { const v = num('sAimWidth'); if (v >= 2 && v <= 120) post('/api/settings', { aim_width: v }); };
  $('sAimPersist').onchange = () => { const v = Math.round(num('sAimPersist')); if (v >= 1 && v <= 50) post('/api/settings', { aim_persist: v }); };
  $('btnSettle').onclick = () => {
    setSettleRes('test en cours...', null); showMsg('test du tampon écarté en cours...');
    post('/api/settle_test', {}).then((j) => { if (!j.ok) setSettleRes('', null); });
  };
  $('sTaper').onchange = () => post('/api/settings', { taper: $('sTaper').value });
  // max range slider: follows while dragging, sent on release (rebuilds the grid and the beam table)
  $('sMaxR').oninput = () => { $('sMaxRV').textContent = $('sMaxR').value; $('sMax').value = $('sMaxR').value; };
  $('sMaxR').onchange = () => post('/api/settings', { max_range: num('sMaxR') });
  $('btnPause').onclick = () => post('/api/settings', { paused: !status.paused });
  $('bw').oninput = syncOutputs;
  $('btnBw').onclick = () => post('/api/settings', { bw_mhz: num('bw') });
  // CFAR sliders send on release (change), outputs follow while dragging
  for (const [id, key] of [['cBias', 'cfar_bias'], ['cGuard', 'cfar_guard'], ['cRef', 'cfar_ref'],
                           ['cSmooth', 'cfar_smooth'], ['avgReads', 'avg_reads']]) {
    $(id).oninput = syncOutputs;
    $(id).onchange = () => post('/api/settings', { [key]: Math.round(num(id)) });
  }
  // hardware gains: send on release
  for (const [id, key] of [['gRx', 'rx_gain'], ['gTx', 'tx_gain'], ['gEl', 'elem_gain']]) {
    $(id).oninput = syncOutputs;
    $(id).onchange = () => post('/api/settings', { [key]: Math.round(num(id)) });
  }
  const postStare = () => {
    const b = { stare: $('spStare').checked }, ang = num('spStareAng');
    if (isFinite(ang)) b.stare_angle = ang;
    settings.stare = b.stare; requestRedraw();
    post('/api/settings', b);
  };
  $('spStare').onchange = postStare;
  $('spStareAng').onchange = postStare;
  $('cSmall').onchange = () => post('/api/settings', { cfar_smallest: $('cSmall').checked });
  $('cMti').onchange = () => post('/api/settings', { mti: $('cMti').checked });
  $('btnAutocal').onclick = () => {
    const txt = $('acPoints').value.trim();
    if (!txt) { showMsg('calibration auto lancée : progression et journal sous le bouton'); post('/api/autocal', {}); return; }
    const { pts, err } = parsePoints(txt);
    if (err) { showMsg(err, true); return; }
    if (!pts.length) { showMsg('aucun point valide dans « Points connus »', true); return; }
    acRes = null; acPostedKey = acKey(pts); requestRedraw();
    showMsg('calibration sur ' + pts.length + ' point' + (pts.length > 1 ? 's' : '') + ' lancée : progression et journal sous le bouton');
    post('/api/autocal', { points: pts, tol_r: acTol('acTolR'), tol_a: acTol('acTolA') });
  };
  acInit();
  $('gAuto').onchange = () => post('/api/settings', { auto_gain: $('gAuto').checked });
  $('cfgLoad').onclick = () => cfgDo('load', $('cfgSel').value, 'chargée');
  $('cfgDel').onclick = () => { const n = $('cfgSel').value; if (n && confirm('Supprimer la configuration « ' + n + ' » ?')) cfgDo('delete', n, 'supprimée'); };
  $('cfgDef').onclick = () => cfgDo('default', $('cfgSel').value, 'chargée au démarrage');
  $('cfgSave').onclick = () => {
    const n = $('cfgName').value.trim();
    if (!n) { showMsg('Erreur : donne un nom à la configuration', true); return; }
    cfgDo('save', n, 'enregistrée', $('cfgMkDef').checked);
  };
  $('cfgSel').onchange = () => { $('cfgName').value = $('cfgSel').value; };
  refreshConfigs();
  $('bgRec').onclick = () => post('/api/background', { action: 'record' });
  $('bgClr').onclick = () => post('/api/background', { action: 'clear' });
  // local display options
  $('chkMirror').onchange = () => { opts.mirror = $('chkMirror').checked; requestRedraw(); };
  $('points').onchange = () => { opts.points = $('points').value; requestRedraw(); };
  $('chkPrev').onchange = () => { opts.keepPrev = $('chkPrev').checked; requestRedraw(); };
  $('palette').onchange = () => { lutB = buildLut($('palette').value); drawColorBar(); rebuildImage(); };
  const lv = () => {
    opts.lo = num('bLo'); opts.hi = num('bHi'); syncOutputs(); drawColorBar(); rebuildImage();
  };
  $('bLo').oninput = lv; $('bHi').oninput = lv;
  opts.mirror = $('chkMirror').checked; opts.points = $('points').value; opts.keepPrev = $('chkPrev').checked;
  opts.lo = num('bLo'); opts.hi = num('bHi');
  syncOutputs(); drawColorBar();
}
// result of POST /api/settle_test (SSE 'settle_test': {fresh, text, details})
function setSettleRes(text, fresh) {
  const e = $('settleRes'); e.textContent = text;
  e.className = 'note' + (fresh === true ? ' on' : (fresh === false ? ' rec' : ''));
}
function onSettleTest(d) {
  const t = d.text || (d.fresh === true ? 'tampon frais' : d.fresh === false ? 'tampon périmé' : 'test non concluant');
  setSettleRes(t, d.fresh == null ? null : !!d.fresh);
  showMsg(t, false);
}
function drawColorBar() {
  const c = $('cbar'), x = c.getContext('2d');
  for (let k = 0; k < c.width; k++) { x.fillStyle = lutB.css[Math.round(k / (c.width - 1) * 255)]; x.fillRect(k, 0, 1, c.height); }
}

// ---------- info box ----------
function fmt(v, d) { return v == null ? '--' : v.toFixed(d); }
function updateInfo() {
  $('iMode').textContent = steerMode;
  $('iNA').textContent = NA || '--';
  $('iSweep').textContent = sweepS == null ? '--' : sweepS.toFixed(2) + ' s';
  let cy = '--';
  if (sweepInfo) {
    if (sweepInfo.mode === 'adaptive' && sweepInfo.n_coarse != null) cy = sweepInfo.n_coarse + ' gros + ' + (sweepInfo.n_fine != null ? sweepInfo.n_fine : '?') + ' fins';
    else if (sweepInfo.mode === 'aim') cy = aimTxt(sweepInfo.aim) + (sweepInfo.n_angles != null ? ' · ' + sweepInfo.n_angles + ' pas' : '');
    else if (sweepInfo.n_angles != null) cy = sweepInfo.n_angles + ' pas';
  }
  $('iCycle').textContent = cy;
  $('iSteer').textContent = fmt(ema.steer, 1); $('iRx').textContent = fmt(ema.rx, 1); $('iProc').textContent = fmt(ema.proc, 1);
  $('iBg').textContent = status.recording_bg ? 'enregistrement...' : (status.background ? 'oui' : 'non');
  const bs = $('bgState');
  bs.textContent = status.recording_bg ? 'enregistrement du fond...' : (status.background ? 'fond : enregistré' : 'fond : aucun');
  bs.className = 'note ' + (status.recording_bg ? 'rec' : (status.background ? 'on' : ''));
  const sb = $('stareBadge'), so = stareOn();
  sb.hidden = !so;
  if (so) sb.textContent = 'FAISCEAU FIXE' + (lastAngle != null ? ' ' + lastAngle.toFixed(1) + '°' : '');
  const m = $('iMsg');
  const showUi = uiMsg && performance.now() - uiMsgT < 6000;
  m.textContent = showUi ? uiMsg : (status.msg || '');
  m.className = 'msg' + (showUi && uiMsgErr ? ' err' : '');
}
setInterval(updateInfo, 250);

// ---------- helpers ----------
function niceStep(raw, cands) { for (const c of cands) if (c >= raw) return c; return cands[cands.length - 1]; }
const RAD = Math.PI / 180;
const FONT = '10px ui-monospace,Menlo,Consolas,monospace';
// Angle convention: > 0 = LEFT (counter-clockwise seen from above), < 0 = right, 0 = straight ahead.
const STALE_A = 0.38;                 // alpha of angles not visited in the last cycle (adaptive / aim modes)
const AIM_COL = '#c77dff';            // aim mode: band around the tracked target
function scanModeNow() { return settings.scan_mode || (sweepInfo && sweepInfo.mode) || 'full'; }
function adaptiveOn() { return scanModeNow() === 'adaptive'; }
function aimOn() { return scanModeNow() === 'aim'; }
// partial scan (adaptive or aim): an angle whose last visit is older than the previous cycle keeps its value but is shown faded
function partialOn() { const m = scanModeNow(); return m === 'adaptive' || m === 'aim'; }
function isStale(i) { const r = curRec[i]; return !!r && partialOn() && r.pass < passId - 1; }
// aim state of the last sweep -> info line text
function aimTxt(a) {
  if (!a || a.state !== 'track' || a.center == null) return 'visée : recherche globale';
  let t = 'visée ' + signed(a.center, 0) + '° ±' + (Math.round(a.width / 2 * 10) / 10) + '°' + (a.r != null ? ' · ' + a.r.toFixed(1).replace('.', ',') + ' m' : '');
  if (a.miss > 0) t += ' (manqué ' + a.miss + '/' + a.persist + ')';
  return t;
}
function signed(a, d) { const t = (Math.round(a * 100) / 100).toFixed(d == null ? 0 : d); return a > 0 ? '+' + t : t; }
function sideTxt(a) { return a > 0.05 ? ' (gauche)' : (a < -0.05 ? ' (droite)' : ''); }
function passTxt(k) { return k === 'coarse' ? 'passe grossière' : (k === 'fine' ? 'passe fine' : (k === 'aim' ? 'visée' : '')); }

// ---------- top view ----------
const GHOST_COL = 'rgba(125,138,152,0.55)';   // detections recognised as ghosts (sidelobes) by the end-of-sweep step
function drawTop() {
  const W = size.top.w, H = size.top.h, c = ctxT;
  c.setTransform(dpr, 0, 0, dpr, 0, 0);
  c.fillStyle = '#080a0d'; c.fillRect(0, 0, W, H);
  topHits = []; topGeom = null;
  if (!cfg || NA === 0) { c.fillStyle = '#7d8a98'; c.font = '12px sans-serif'; c.fillText('en attente de la configuration...', 20, 40); return; }
  let a0 = angles[0], a1 = angles[NA - 1];
  if (a1 - a0 < 1) { a0 -= 5; a1 += 5; }
  const R = maxRange;
  // bounds of the sector polygon (origin + arc)
  let xmin = 0, xmax = 0, ymin = 0, ymax = 0;
  for (let a = a0; a <= a1 + 0.001; a += 0.5) {
    const x = R * Math.sin(a * RAD), y = R * Math.cos(a * RAD);
    if (x < xmin) xmin = x; if (x > xmax) xmax = x; if (y < ymin) ymin = y; if (y > ymax) ymax = y;
  }
  const halfx = Math.max(Math.abs(xmin), Math.abs(xmax), R * 0.05);
  const mL = 44, mT = 22, mB = 26;
  const scale = Math.min((W - 2 * mL) / (2 * halfx), (H - mT - mB) / Math.max(ymax - ymin, 1e-6));
  const ox = W / 2, oy = H - mB + ymin * scale, sx = opts.mirror ? -1 : 1;
  topGeom = { ox, oy, scale, sx };
  const px = (r, th) => ox - sx * r * Math.sin(th * RAD) * scale;   // th > 0 drawn to the LEFT
  const py = (r, th) => oy - r * Math.cos(th * RAD) * scale;

  c.lineWidth = 1; c.font = FONT;
  // range rings
  for (let r = 1; r <= R + 1e-6; r += 1) {
    c.strokeStyle = '#25303b'; c.beginPath();
    for (let a = a0; a <= a1 + 0.001; a += 1) { const x = px(r, a), y = py(r, a); if (a === a0) c.moveTo(x, y); else c.lineTo(x, y); }
    c.stroke();
    c.fillStyle = '#7d8a98'; c.textAlign = sx > 0 ? 'left' : 'right'; c.textBaseline = 'middle';
    c.fillText(r.toFixed(0) + ' m', px(r, a0) + 6 * sx, py(r, a0));
  }
  // spokes every 30 deg
  c.strokeStyle = '#1d2630'; c.fillStyle = '#566472'; c.textAlign = 'center'; c.textBaseline = 'bottom';
  for (let a = Math.ceil(a0 / 30) * 30; a <= a1 + 1e-6; a += 30) {
    c.beginPath(); c.moveTo(ox, oy); c.lineTo(px(R, a), py(R, a)); c.stroke();
    c.fillText(signed(a) + '°', px(R * 1.0, a) + 0, py(R, a) - 4);
  }
  // sector edges
  c.strokeStyle = '#4a5b6c'; c.beginPath();
  c.moveTo(px(R, a0), py(R, a0)); c.lineTo(ox, oy); c.lineTo(px(R, a1), py(R, a1)); c.stroke();
  // minimum range arc
  if (minRange > 0) {
    c.strokeStyle = '#5a4a28'; c.setLineDash([3, 3]); c.beginPath();
    for (let a = a0; a <= a1 + 0.001; a += 1) { const x = px(minRange, a), y = py(minRange, a); if (a === a0) c.moveTo(x, y); else c.lineTo(x, y); }
    c.stroke(); c.setLineDash([]);
  }
  // previous sweep (faded)
  if (opts.keepPrev) {
    c.globalAlpha = 0.28;
    for (let i = 0; i < NA; i++) {
      const p = prevRec[i]; if (!p) continue;
      for (const d of pointsOf(p)) {
        if (d.r > R) continue;
        c.fillStyle = ghostOf(i, d.r) ? GHOST_COL : LUT_V.css[colorIndex(d.db)];
        c.beginPath(); c.arc(px(d.r, angles[i]), py(d.r, angles[i]), 2.2, 0, 6.2832); c.fill();
      }
      if (!p.c) continue;
      c.fillStyle = ghostOf(i, p.c.r) ? GHOST_COL : LUT_V.css[colorIndex(p.c.db)];
      c.beginPath(); c.arc(px(p.c.r, angles[i]), py(p.c.r, angles[i]), 5, 0, 6.2832); c.fill();
    }
    c.globalAlpha = 1;
  }
  // every CFAR peak of the current sweep, coloured by level
  for (let i = 0; i < NA; i++) {
    const rec = curRec[i]; if (!rec) continue;
    c.globalAlpha = isStale(i) ? STALE_A : 1;
    for (const d of pointsOf(rec)) {
      if (d.r > R) continue;
      const x = px(d.r, angles[i]), y = py(d.r, angles[i]), g = ghostOf(i, d.r);
      c.fillStyle = g ? GHOST_COL : LUT_V.css[colorIndex(d.db)];
      c.beginPath(); c.arc(x, y, g ? 2.2 : 2.6, 0, 6.2832); c.fill();
      topHits.push({ x, y, i, r: d.r, db: d.db, kind: g ? 'fantôme' : 'pic', g });
    }
  }
  c.globalAlpha = 1;
  // closest point per angle
  c.strokeStyle = 'rgba(0,0,0,0.6)';
  for (let i = 0; i < NA; i++) {
    const rec = curRec[i]; if (!rec || !rec.c) continue;
    c.globalAlpha = isStale(i) ? STALE_A : 1;
    const x = px(rec.c.r, angles[i]), y = py(rec.c.r, angles[i]), g = ghostOf(i, rec.c.r);
    c.fillStyle = g ? GHOST_COL : LUT_V.css[colorIndex(rec.c.db)];
    c.beginPath(); c.arc(x, y, 5, 0, 6.2832); c.fill(); c.stroke();
    topHits.push({ x, y, i, r: rec.c.r, db: rec.c.db, kind: g ? 'plus proche (fantôme)' : 'plus proche', g });
  }
  c.globalAlpha = 1;
  if (fbActive()) drawCibles(c, px, py, R, W, H);   // end-of-sweep step: rings on the sources (nothing when off or empty)
  // aim mode: band around the tracked target (nothing while searching)
  const aim = sweepInfo && sweepInfo.mode === 'aim' ? sweepInfo.aim : null;
  if (aimOn() && aim && aim.state === 'track' && aim.center != null && aim.width > 0) {
    const b0 = aim.center - aim.width / 2, b1 = aim.center + aim.width / 2;
    c.beginPath(); c.moveTo(ox, oy);
    for (let a = b0; a < b1; a += 1) c.lineTo(px(R, a), py(R, a));
    c.lineTo(px(R, b1), py(R, b1)); c.closePath();
    c.fillStyle = 'rgba(199,125,255,0.10)'; c.fill();
    c.strokeStyle = 'rgba(199,125,255,0.75)'; c.lineWidth = 1; c.stroke();
  }
  // current beam
  if (lastAngle != null) {
    c.strokeStyle = '#ff3b3b'; c.lineWidth = 1.5; c.beginPath();
    c.moveTo(ox, oy); c.lineTo(px(R, lastAngle), py(R, lastAngle)); c.stroke(); c.lineWidth = 1;
  }
  // angle chosen for the spectrum window
  if (spOpen && selAngle != null && !stareOn()) {
    c.strokeStyle = '#3fb6c9'; c.setLineDash([5, 4]); c.beginPath();
    c.moveTo(ox, oy); c.lineTo(px(R, selAngle), py(R, selAngle)); c.stroke(); c.setLineDash([]);
  }
  if (stareOn()) {
    const t = 'FAISCEAU FIXE' + (lastAngle != null ? '  ' + lastAngle.toFixed(1) + '°' : '');
    c.font = 'bold 12px ui-monospace,Menlo,Consolas,monospace'; c.textAlign = 'right'; c.textBaseline = 'top';
    const tw = c.measureText(t).width;
    c.fillStyle = '#5a3a10'; c.fillRect(W - tw - 22, 6, tw + 14, 20);
    c.strokeStyle = '#e0a030'; c.strokeRect(W - tw - 21.5, 6.5, tw + 13, 19);
    c.fillStyle = '#ffd9a0'; c.fillText(t, W - 15, 10); c.font = FONT;
  }
  c.font = FONT; c.fillStyle = '#566472'; c.textAlign = 'right'; c.textBaseline = 'bottom';
  c.fillText('angle + = gauche' + (partialOn() ? ' · estompé = non visité' : ''), W - 8, H - 6);
  drawAcPoints(c, px, py, R);
  // radar marker
  c.fillStyle = '#3fb6c9'; c.beginPath(); c.arc(ox, oy, 4, 0, 6.2832); c.fill();
}

// ---------- B-scan ----------
function drawB() {
  const W = size.b.w, H = size.b.h, c = ctxB;
  c.setTransform(dpr, 0, 0, dpr, 0, 0);
  c.fillStyle = '#080a0d'; c.fillRect(0, 0, W, H);
  bGeom = null;
  if (!cfg || NA === 0 || NR === 0) return;
  const ML = 54, MR = 14, MT = 22, MB = 34;
  const pw = W - ML - MR, ph = H - MT - MB;
  if (pw < 20 || ph < 20) return;
  const R = maxRange || ranges[NR - 1], a0 = angles[0] - aStep / 2, span = NA * aStep;
  const dr = NR > 1 ? (ranges[NR - 1] - ranges[0]) / (NR - 1) : 1;
  bGeom = { ML, MT, pw, ph, R, a0, span, dr };
  // positive angles on the LEFT of the screen (reversed axis); 'mirror' restores the left-to-right order
  const flip = !opts.mirror;
  const xOf = (a) => { let u = (a - a0) / span; if (flip) u = 1 - u; return ML + u * pw; };
  const yOf = (r) => MT + ph - r / R * ph;
  c.fillStyle = '#0d1116'; c.fillRect(ML, MT, pw, ph);
  // image (clipped to plot)
  c.save(); c.beginPath(); c.rect(ML, MT, pw, ph); c.clip();
  c.imageSmoothingEnabled = false;
  const yTop = yOf(ranges[NR - 1] + dr / 2), yBot = yOf(ranges[0] - dr / 2);
  if (flip) { c.translate(ML + pw, 0); c.scale(-1, 1); c.drawImage(off, 0, yTop, pw, yBot - yTop); }
  else c.drawImage(off, ML, yTop, pw, yBot - yTop);
  c.restore();
  const adaptive = adaptiveOn(), partial = partialOn(), cw = pw / NA;
  if (partial) {   // fade the columns not visited in the last cycle
    c.fillStyle = 'rgba(8,10,13,0.55)';
    for (let i = 0; i < NA; i++) {
      if (!isStale(i)) continue;
      c.fillRect(xOf(angles[i]) - cw / 2 - 0.3, MT, cw + 0.6, ph);
    }
  }
  // min range line
  if (minRange > 0) {
    c.strokeStyle = 'rgba(224,160,48,0.5)'; c.setLineDash([3, 3]); c.beginPath();
    c.moveTo(ML, yOf(minRange)); c.lineTo(ML + pw, yOf(minRange)); c.stroke(); c.setLineDash([]);
  }
  // every CFAR peak (white rings over the heat map)
  c.strokeStyle = 'rgba(255,255,255,0.75)'; c.lineWidth = 1;
  for (let i = 0; i < NA; i++) {
    const rec = curRec[i]; if (!rec) continue;
    c.globalAlpha = isStale(i) ? STALE_A : 1;
    for (const d of pointsOf(rec)) {
      if (d.r > R) continue;
      c.beginPath(); c.arc(xOf(angles[i]), yOf(d.r), 2.2, 0, 6.2832); c.stroke();
    }
  }
  c.globalAlpha = 1;
  // closest points
  c.fillStyle = '#ff3b3b';
  for (let i = 0; i < NA; i++) {
    const rec = curRec[i]; if (!rec || !rec.c || rec.c.r > R) continue;
    c.globalAlpha = isStale(i) ? STALE_A : 1;
    c.beginPath(); c.arc(xOf(angles[i]), yOf(rec.c.r), 2.5, 0, 6.2832); c.fill();
  }
  c.globalAlpha = 1;
  if (partial) {   // pass of the last visit of each angle: blue = coarse, orange = fine, violet = aim
    for (let i = 0; i < NA; i++) {
      const rec = curRec[i]; if (!rec || !rec.kind || isStale(i)) continue;
      c.fillStyle = rec.kind === 'fine' ? '#ffb03b' : (rec.kind === 'aim' ? AIM_COL : '#6fa8ff');
      c.fillRect(xOf(angles[i]) - cw / 2, MT + ph - 4, Math.max(1, cw), 4);
    }
  }
  if (spOpen && selAngle != null && !stareOn()) {
    c.strokeStyle = '#3fb6c9'; c.setLineDash([4, 3]); c.beginPath();
    const x = xOf(selAngle); c.moveTo(x, MT); c.lineTo(x, MT + ph); c.stroke(); c.setLineDash([]);
  }
  // cursor
  if (lastAngle != null) {
    c.strokeStyle = 'rgba(255,59,59,0.9)'; c.beginPath();
    const x = xOf(lastAngle); c.moveTo(x, MT); c.lineTo(x, MT + ph); c.stroke();
  }
  // frame and ticks
  c.strokeStyle = '#3a4755'; c.strokeRect(ML + 0.5, MT + 0.5, pw, ph);
  c.font = FONT; c.fillStyle = '#9aa7b5'; c.strokeStyle = '#2a3541';
  const aStepT = niceStep(span / Math.max(1, pw / 46), [1, 2, 5, 10, 15, 20, 30, 45, 90]);
  c.textAlign = 'center'; c.textBaseline = 'top';
  for (let a = Math.ceil(a0 / aStepT) * aStepT; a <= a0 + span + 1e-6; a += aStepT) {
    const x = xOf(a); c.beginPath(); c.moveTo(x, MT + ph); c.lineTo(x, MT + ph + 4); c.stroke();
    c.fillText(signed(a, 0).replace(/\.0+$/, ''), x, MT + ph + 6);
  }
  c.fillText('angle (°)   + = gauche', ML + pw / 2, MT + ph + 19);
  if (partial) {
    c.textAlign = 'right'; c.textBaseline = 'top'; c.fillStyle = '#9aa7b5';
    c.fillText(adaptive ? 'adaptatif : bleu = grossier, orange = fin, estompé = non visité' : 'visée : bleu = recherche, violet = bande visée, estompé = non visité', ML + pw, 6);
  }
  const rStepT = niceStep(R / Math.max(1, ph / 26), [0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 50]);
  c.textAlign = 'right'; c.textBaseline = 'middle';
  for (let r = 0; r <= R + 1e-6; r += rStepT) {
    const y = yOf(r); c.beginPath(); c.moveTo(ML - 4, y); c.lineTo(ML, y); c.stroke();
    c.fillText(r.toFixed(rStepT < 0.5 ? 2 : (rStepT < 1 ? 1 : 0)), ML - 6, y);
  }
  c.save(); c.translate(9, MT + ph / 2); c.rotate(-Math.PI / 2); c.textAlign = 'center'; c.textBaseline = 'top';
  c.fillText('distance (m)', 0, 0); c.restore();
}

// ---------- hover tooltips ----------
const tip = $('tip');
function showTip(ev, text) {
  tip.textContent = text; tip.hidden = false;
  const x = Math.min(ev.clientX + 14, window.innerWidth - tip.offsetWidth - 4);
  const y = Math.min(ev.clientY + 14, window.innerHeight - tip.offsetHeight - 4);
  tip.style.left = x + 'px'; tip.style.top = y + 'px';
}
cvTop.addEventListener('mousemove', (ev) => {
  const rc = cvTop.getBoundingClientRect(), mx = ev.clientX - rc.left, my = ev.clientY - rc.top;
  let best = null, bd = 16 * 16;
  for (const h of topHits) { if (!h.src) continue; const d = (h.x - mx) ** 2 + (h.y - my) ** 2; if (d < bd) { bd = d; best = h; } }  // sources first
  if (best) { showTip(ev, srcTip(best)); return; }
  bd = 12 * 12;
  for (const h of topHits) { if (h.src) continue; const d = (h.x - mx) ** 2 + (h.y - my) ** 2; if (d < bd) { bd = d; best = h; } }
  if (!best) { tip.hidden = true; return; }
  const n = pointsOf(curRec[best.i]).length;
  const gt = best.g ? '\nfantôme · zone ' + best.g.zone + (best.g.source_idx != null && cibles && cibles.sources && cibles.sources[best.g.source_idx]
    ? ' de la source ' + (best.g.source_idx + 1) + ' (' + cibles.sources[best.g.source_idx].r.toFixed(1) + ' m, ' + signed(cibles.sources[best.g.source_idx].a_fin, 1) + '°)' : '') : '';
  const kd = curRec[best.i] ? passTxt(curRec[best.i].kind) : '';
  showTip(ev, best.kind + (isStale(best.i) ? ' (non visité ce cycle)' : '') + (kd ? ' · ' + kd : '') + '\nangle ' + signed(angles[best.i], 1) + '°' + sideTxt(angles[best.i]) + '\nr     ' + best.r.toFixed(2) + ' m\nniveau ' + best.db.toFixed(1) + ' dB' + (n ? '\npics à cet angle : ' + n : '') + gt);
});
cvTop.addEventListener('mouseleave', () => { tip.hidden = true; });
cvB.addEventListener('mousemove', (ev) => {
  if (!bGeom || !cfg) { tip.hidden = true; return; }
  const g = bGeom, rc = cvB.getBoundingClientRect(), mx = ev.clientX - rc.left, my = ev.clientY - rc.top;
  if (mx < g.ML || mx > g.ML + g.pw || my < g.MT || my > g.MT + g.ph) { tip.hidden = true; return; }
  let u = (mx - g.ML) / g.pw; if (!opts.mirror) u = 1 - u;
  const ia = Math.min(NA - 1, Math.max(0, Math.floor(u * NA)));
  const r = (g.MT + g.ph - my) / g.ph * g.R;
  const k = Math.round((r - ranges[0]) / g.dr);
  let db = NaN; if (k >= 0 && k < NR) db = grid[ia * NR + k];
  showTip(ev, 'angle ' + signed(angles[ia], 1) + '°' + sideTxt(angles[ia]) + (isStale(ia) ? ' (non visité ce cycle)' : '') + '\nr     ' + r.toFixed(2) + ' m\nniveau ' + (db === db ? db.toFixed(1) + ' dB' : '--'));
});
cvB.addEventListener('mouseleave', () => { tip.hidden = true; });


// ---------- spectrum / CFAR / gains window ----------
const spWin = $('spWin'), spBar = $('spBar'), spWrap = $('spWrap'), spCv = $('spCv'), ctxS = spCv.getContext('2d');
const spSize = { w: 300, h: 200 };
let spOpen = false, spGeom = null, spMouse = null, spHist = [];
const WIN_KEY = 'aeris.spwin';
let winSt = {};
try { winSt = JSON.parse(localStorage.getItem(WIN_KEY)) || {}; } catch (e) { winSt = {}; }

function stareOn() {
  if (lastStep && lastStep.stare != null) return !!lastStep.stare;
  return !!settings.stare;
}
function angIdx(a) { return Math.min(NA - 1, Math.max(0, Math.round((a - angles[0]) / aStep))); }
function pickAngle(a) {
  if (!NA) return;
  selAngle = angles[angIdx(a)]; spHist = [];
  if (stareOn()) showMsg('Faisceau fixe actif : le spectre suit le faisceau fixe');
  requestRedraw();
}
function spShown() {
  if (stareOn() || selAngle == null) return lastStep;
  return stepByAngle[angIdx(selAngle)] || null;
}
function spPushHist(s) {
  const t = performance.now(); let lo = Infinity, hi = -Infinity;
  for (const arr of [s.profile, s.thr]) {
    if (!arr) continue;
    for (let k = 0; k < arr.length; k++) { const v = arr[k]; if (v != null && isFinite(v)) { if (v < lo) lo = v; if (v > hi) hi = v; } }
  }
  if (lo > hi) return;
  spHist.push({ t, lo, hi });
  while (spHist.length > 1 && t - spHist[0].t > 1000) spHist.shift();
}
function spYRange(st) {
  if ($('spYFix').checked) {
    let lo = parseFloat($('spYLo').value), hi = parseFloat($('spYHi').value);
    if (!isFinite(lo)) lo = -100;
    if (!isFinite(hi)) hi = 0;
    if (hi <= lo + 1) hi = lo + 1;
    return [lo, hi];
  }
  let lo = Infinity, hi = -Infinity;
  const now = performance.now();
  for (const h of spHist) if (now - h.t <= 1500) { if (h.lo < lo) lo = h.lo; if (h.hi > hi) hi = h.hi; }
  if (st) for (const arr of [st.profile, st.thr]) {
    if (!arr) continue;
    for (let k = 0; k < arr.length; k++) { const v = arr[k]; if (v != null && isFinite(v)) { if (v < lo) lo = v; if (v > hi) hi = v; } }
  }
  if (!(lo <= hi)) return [-100, 0];
  const m = Math.max(3, (hi - lo) * 0.08);
  lo = Math.floor((lo - m) / 5) * 5; hi = Math.ceil((hi + m) / 5) * 5;
  return [lo, hi];
}
function median(arr) {
  const v = []; for (let k = 0; k < arr.length; k++) { const x = arr[k]; if (x != null && isFinite(x)) v.push(x); }
  if (!v.length) return null;
  v.sort((p, q) => p - q); const n = v.length;
  return n % 2 ? v[(n - 1) / 2] : (v[n / 2 - 1] + v[n / 2]) / 2;
}
function setInd(id, text, cls) { const e = $(id); if (e.textContent !== text) e.textContent = text; e.className = cls || ''; }
function updateSpInfo(st) {
  const follow = selAngle == null || stareOn();
  $('spFollow').classList.toggle('active', follow);
  const ang = st ? (st.angle != null ? st.angle : angles[st.i | 0]) : null;
  const angTxt = ang != null && isFinite(ang) ? ang.toFixed(1) + '°' : '--';
  $('spAngTxt').textContent = stareOn() ? 'faisceau fixe : ' + angTxt : (follow ? 'suit le balayage : ' + angTxt : 'angle choisi : ' + angTxt);
  const adc = st ? st.adc_dbfs : null;
  if (adc != null && isFinite(adc)) {
    const cls = adc >= -1 ? 'bad' : adc >= -6 ? 'warn' : 'ok';
    setInd('spAdc', adc.toFixed(1) + ' dBFS' + (adc >= -1 ? ' SATURATION' : ''), cls);
  } else setInd('spAdc', '--');
  const med = st && st.profile ? median(st.profile) : null;
  setInd('spNoise', med == null ? '--' : med.toFixed(1) + ' dB');
  setInd('spPeaks', st && st.peaks ? String(st.peaks.length) : '--');
  setInd('spDets', st && st.detections ? String(st.detections.length) : '--');
  return ang;
}
function spProbe(mx, my) {
  const g = spGeom, st = spShown();
  if (!g || !st || !st.profile) return null;
  if (mx < g.ML || mx > g.ML + g.pw || my < g.MT || my > g.MT + g.ph) return null;
  const r = (mx - g.ML) / g.pw * g.R;
  const dr = NR > 1 ? (ranges[NR - 1] - ranges[0]) / (NR - 1) : 1;
  const k = Math.min(NR - 1, Math.max(0, Math.round((r - ranges[0]) / dr)));
  const p = st.profile[k], t = st.thr ? st.thr[k] : null;
  return { k, r: ranges[k], p: (p != null && isFinite(p)) ? p : null, t: (t != null && isFinite(t)) ? t : null };
}
function drawSpectrum() {
  if (!spOpen) return;
  const W = spSize.w, H = spSize.h, c = ctxS;
  c.setTransform(dpr, 0, 0, dpr, 0, 0);
  c.fillStyle = '#080a0d'; c.fillRect(0, 0, W, H);
  spGeom = null;
  const st = spShown();
  const ang = updateSpInfo(st);
  c.font = FONT;
  if (!cfg || NR === 0) { c.fillStyle = '#7d8a98'; c.textAlign = 'left'; c.textBaseline = 'top'; c.fillText('en attente de la configuration...', 12, 12); return; }
  const ML = 46, MR = 10, MT = 24, MB = 30;
  const pw = W - ML - MR, ph = H - MT - MB;
  if (pw < 40 || ph < 30) return;
  const R = maxRange || ranges[NR - 1];
  const [yl, yh] = spYRange(st);
  const xOf = (r) => ML + r / R * pw, yOf = (db) => MT + ph - (db - yl) / (yh - yl) * ph;
  spGeom = { ML, MT, pw, ph, R, yl, yh };
  c.fillStyle = '#0d1116'; c.fillRect(ML, MT, pw, ph);
  const yS = niceStep((yh - yl) / Math.max(1, ph / 28), [1, 2, 5, 10, 20, 50]);
  const xS = niceStep(R / Math.max(1, pw / 62), [0.25, 0.5, 1, 2, 5, 10, 20, 50]);
  c.lineWidth = 1; c.strokeStyle = '#1d2630'; c.fillStyle = '#9aa7b5';
  c.textAlign = 'right'; c.textBaseline = 'middle';
  for (let v = Math.ceil(yl / yS) * yS; v <= yh + 1e-6; v += yS) {
    const y = Math.round(yOf(v)) + 0.5;
    c.beginPath(); c.moveTo(ML, y); c.lineTo(ML + pw, y); c.stroke(); c.fillText(String(Math.round(v * 100) / 100), ML - 5, y);
  }
  c.textAlign = 'center'; c.textBaseline = 'top';
  for (let r = 0; r <= R + 1e-6; r += xS) {
    const x = Math.round(xOf(r)) + 0.5;
    c.beginPath(); c.moveTo(x, MT); c.lineTo(x, MT + ph); c.stroke(); c.fillText(r.toFixed(xS < 1 ? 2 : 0), x, MT + ph + 4);
  }
  c.fillText('distance (m)', ML + pw / 2, MT + ph + 16);
  c.save(); c.translate(10, MT + ph / 2); c.rotate(-Math.PI / 2); c.textBaseline = 'top'; c.fillText('niveau (dB)', 0, 0); c.restore();

  c.save(); c.beginPath(); c.rect(ML, MT, pw, ph); c.clip();
  if (minRange > 0) {
    const xm = xOf(Math.min(minRange, R));
    c.fillStyle = 'rgba(130,140,150,0.22)'; c.fillRect(ML, MT, xm - ML, ph);
    c.strokeStyle = 'rgba(224,160,48,0.5)'; c.setLineDash([3, 3]); c.beginPath(); c.moveTo(xm, MT); c.lineTo(xm, MT + ph); c.stroke(); c.setLineDash([]);
  }
  const trace = (arr) => {
    let pen = false; c.beginPath();
    const n = Math.min(arr.length, NR);
    for (let k = 0; k < n; k++) {
      const v = arr[k];
      if (v == null || !isFinite(v)) { pen = false; continue; }
      const x = xOf(ranges[k]), y = yOf(v);
      if (!pen) { c.moveTo(x, y); pen = true; } else c.lineTo(x, y);
    }
    c.stroke();
  };
  if (st && st.thr) { c.strokeStyle = '#ff4040'; c.lineWidth = 1.5; c.setLineDash([6, 4]); trace(st.thr); c.setLineDash([]); }
  if (st && st.profile) { c.strokeStyle = '#ffe27a'; c.lineWidth = 1.5; trace(st.profile); }
  c.lineWidth = 1;
  if (st && st.peaks) {
    c.fillStyle = '#8fd3e0';
    for (const p of st.peaks) {
      if (!p || p[0] > R) continue;
      c.beginPath(); c.arc(xOf(p[0]), yOf(p[1]), 2.2, 0, 6.2832); c.fill();
    }
  }
  const tri = (x, y, s) => { c.beginPath(); c.moveTo(x, y - 1); c.lineTo(x - s, y - 1 - s * 1.6); c.lineTo(x + s, y - 1 - s * 1.6); c.closePath(); };
  if (st && st.detections) {
    const dets = st.detections.filter((d) => d && d.r <= R);
    const top = dets.slice().sort((p, q) => q.db - p.db).slice(0, 8);
    c.fillStyle = '#5ee08a'; c.strokeStyle = '#06210f';
    for (const d of dets) { tri(xOf(d.r), yOf(d.db), 4); c.fill(); c.stroke(); }
    c.fillStyle = '#c9f5d8'; c.textAlign = 'center'; c.textBaseline = 'bottom';
    for (const d of top) c.fillText(d.r.toFixed(2) + ' m', xOf(d.r), Math.max(MT + 12, yOf(d.db) - 12));
  }
  if (st && st.closest && st.closest.r <= R) {
    const x = xOf(st.closest.r), y = yOf(st.closest.db);
    c.fillStyle = '#ff9f1c'; c.strokeStyle = '#ffffff'; c.lineWidth = 1.5;
    tri(x, y, 6); c.fill(); c.stroke();
    c.beginPath(); c.arc(x, y - 6, 10, 0, 6.2832); c.stroke(); c.lineWidth = 1;
  }
  const pr = spMouse ? spProbe(spMouse.x, spMouse.y) : null;
  if (pr) {
    c.strokeStyle = 'rgba(255,255,255,0.35)'; c.beginPath();
    const x = Math.round(xOf(pr.r)) + 0.5; c.moveTo(x, MT); c.lineTo(x, MT + ph);
    c.moveTo(ML, spMouse.y); c.lineTo(ML + pw, spMouse.y); c.stroke();
    if (pr.p != null) { c.fillStyle = '#fff'; c.beginPath(); c.arc(xOf(pr.r), yOf(pr.p), 3, 0, 6.2832); c.fill(); }
  }
  c.restore();
  c.strokeStyle = '#3a4755'; c.strokeRect(ML + 0.5, MT + 0.5, pw, ph);
  c.textBaseline = 'top'; c.textAlign = 'left'; c.fillStyle = '#cfd8e3'; c.font = '11px ui-monospace,Menlo,Consolas,monospace';
  c.fillText('Spectre · angle ' + (ang != null && isFinite(ang) ? ang.toFixed(1) + '°' : '--'), ML, 6);
  c.font = FONT; c.textAlign = 'right';
  let lx = ML + pw;
  for (const [txt, col] of [['détection', '#5ee08a'], ['pic', '#8fd3e0'], ['seuil', '#ff4040'], ['profil', '#ffe27a']]) {
    c.fillStyle = col; c.fillText(txt, lx, 7); lx -= c.measureText(txt).width + 10;
  }
}
function fitSpectrum() {
  dpr = window.devicePixelRatio || 1;
  const w = Math.max(10, spWrap.clientWidth), h = Math.max(10, spWrap.clientHeight);
  spCv.width = Math.round(w * dpr); spCv.height = Math.round(h * dpr);
  spSize.w = w; spSize.h = h; requestRedraw();
}
if (window.ResizeObserver) new ResizeObserver(fitSpectrum).observe(spWrap);

function placeWin(x, y) {
  const w = spWin.offsetWidth;
  x = Math.min(Math.max(x, 80 - w), window.innerWidth - 80);
  y = Math.min(Math.max(y, 0), window.innerHeight - 30);
  spWin.style.left = Math.round(x) + 'px'; spWin.style.top = Math.round(y) + 'px';
}
function saveWin() {
  try {
    if (spOpen) {
      const r = spWin.getBoundingClientRect();
      if (r.width > 0) winSt = Object.assign(winSt, { x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height) });
    }
    winSt.open = spOpen;
    localStorage.setItem(WIN_KEY, JSON.stringify(winSt));
  } catch (e) {}
}
function setSpOpen(v) {
  spOpen = !!v; spWin.hidden = !spOpen;
  if (spOpen) {
    const w = Math.min(winSt.w || 920, window.innerWidth), h = Math.min(winSt.h || 580, window.innerHeight);
    spWin.style.width = w + 'px'; spWin.style.height = h + 'px';
    placeWin(winSt.x != null ? winSt.x : window.innerWidth - w - 12, winSt.y != null ? winSt.y : 40);
    fitSpectrum();
    spHist = []; if (lastStep) spPushHist(spShown() || lastStep);
  }
  saveWin(); requestRedraw();
}
let spDrag = null;
spBar.addEventListener('pointerdown', (ev) => {
  if (ev.target.closest('button')) return;
  const r = spWin.getBoundingClientRect();
  spDrag = { dx: ev.clientX - r.left, dy: ev.clientY - r.top };
  try { spBar.setPointerCapture(ev.pointerId); } catch (e) {}
  ev.preventDefault();
});
spBar.addEventListener('pointermove', (ev) => { if (spDrag) placeWin(ev.clientX - spDrag.dx, ev.clientY - spDrag.dy); });
const endDrag = () => { if (spDrag) { spDrag = null; saveWin(); } };
spBar.addEventListener('pointerup', endDrag); spBar.addEventListener('pointercancel', endDrag);
let saveT = null;
if (window.ResizeObserver) new ResizeObserver(() => { clearTimeout(saveT); saveT = setTimeout(saveWin, 300); }).observe(spWin);
window.addEventListener('resize', () => { if (spOpen) { const r = spWin.getBoundingClientRect(); placeWin(r.left, r.top); } });
$('btnSpec').onclick = () => setSpOpen(true);
$('spClose').onclick = () => setSpOpen(false);
$('spFollow').onclick = () => { selAngle = null; spHist = []; requestRedraw(); };
$('spYFix').onchange = () => requestRedraw();
$('spYLo').oninput = $('spYHi').oninput = () => requestRedraw();
spCv.addEventListener('mousemove', (ev) => {
  const rc = spCv.getBoundingClientRect();
  spMouse = { x: ev.clientX - rc.left, y: ev.clientY - rc.top };
  const pr = spProbe(spMouse.x, spMouse.y);
  if (!pr) tip.hidden = true;
  else showTip(ev, 'r      ' + pr.r.toFixed(2) + ' m\nprofil ' + (pr.p == null ? '--' : pr.p.toFixed(1) + ' dB') +
    '\nseuil  ' + (pr.t == null ? '--' : pr.t.toFixed(1) + ' dB') +
    '\nmarge  ' + (pr.p != null && pr.t != null ? (pr.p - pr.t).toFixed(1) + ' dB' : '--'));
  requestRedraw();
});
spCv.addEventListener('mouseleave', () => { spMouse = null; tip.hidden = true; requestRedraw(); });
// click on top view / B-scan: choose the angle shown in the spectrum
cvTop.addEventListener('click', (ev) => {
  if (!topGeom || !cfg) return;
  const rc = cvTop.getBoundingClientRect(), g = topGeom;
  const dx = -(ev.clientX - rc.left - g.ox) * g.sx / g.scale, dy = (g.oy - (ev.clientY - rc.top)) / g.scale;
  if (dx * dx + dy * dy < 1e-4) return;
  if (ev.shiftKey) {   // Shift+click: add the clicked point (r to 0.1 m, theta to 1 deg) to "Points connus"
    const r = Math.round(Math.hypot(dx, dy) * 10) / 10, a = Math.round(Math.atan2(dx, dy) / RAD) || 0;
    const f = $('acPoints'), t = f.value.trim();
    f.value = (t && !/[;\n]$/.test(t) ? t + ' ; ' : (t ? t + ' ' : '')) + r + ' ' + a;
    acChanged();
    return;
  }
  pickAngle(Math.atan2(dx, dy) / RAD);
});
cvB.addEventListener('click', (ev) => {
  if (!bGeom || !cfg) return;
  const g = bGeom, rc = cvB.getBoundingClientRect(), mx = ev.clientX - rc.left, my = ev.clientY - rc.top;
  if (mx < g.ML || mx > g.ML + g.pw || my < g.MT || my > g.MT + g.ph) return;
  let u = (mx - g.ML) / g.pw; if (!opts.mirror) u = 1 - u;
  pickAngle(angles[Math.min(NA - 1, Math.max(0, Math.floor(u * NA)))]);
});

// ---------- panneau caméra ZR30 + YOLO ----------
// Le serveur relaie /video.mjpg depuis web_scan/zr30_video.py (PC qui affiche la page, port 8090).
// Le panneau n'apparaît que si la caméra répond, et disparaît quand elle s'arrête.
// Contrôles d'élévation (fieldset #camCtl) : seulement si /video/etat contient un bloc "elevation" (caméra récente) ;
// commandes par POST /video/commande (relais du serveur vers le PC de la caméra), JSON {mode, elevation, <réglage>}.
// Réglages connus de la caméra : [libellé, min, max, pas, aide] (mêmes bornes que zr30_elevation.CHAMPS ; la caméra reste juge : 400).
const CAM_REG = {
  elev_max: ['Élévation max (°)', 0, 90, 1, 'Plage de recherche : de 0° à cette élévation (bornée par la nacelle).'],
  saut_az: ['Saut d\'azimut (°)', 1, 180, 1, 'Si l\'azimut radar saute de plus que ça (autre cible), la recherche reprend à 0°.'],
  palier: ['Palier (champ)', 0.1, 1, 0.05, 'Pas de montée de la recherche, en fraction du champ vertical.'],
  marge: ['Marge bord', 0, 0.3, 0.01, 'Marge minimale de la boîte du drone à chaque bord de l\'image (fraction).'],
  marge_zoom: ['Marge après zoom', 0, 0.3, 0.01, 'Marge prévue après un zoom avant (doit rester au-dessus de la marge bord).'],
  hauteur_max: ['Hauteur max boîte', 0.2, 0.95, 0.05, 'Hauteur maximale de la boîte du drone après zoom (fraction de l\'image).'],
  pas_zoom: ['Pas de zoom (x)', 1.15, 3, 0.05, 'Facteur de zoom maximal par pas.'],
  zoom_min: ['Zoom min', 1, 30, 0.5, ''], zoom_max: ['Zoom max', 1, 30, 0.5, ''],
  vote: ['Détections requises', 1, 5, 1, 'Images avec drone nécessaires pour le confirmer.'],
  perdu_apres: ['Perdu après (s)', 0.3, 10, 0.1, 'Secondes sans détection avant l\'état « perdu ».'],
  latence: ['Latence vidéo (s)', 0, 2, 0.05, 'Retard de la vidéo ; vide = valeur de detection.py.'],
  stabilite: ['Stabilité (s)', 0, 1, 0.05, 'Attitude stable avant de juger une image.'],
  autour: ['Recherche autour (°)', 1, 90, 1, 'Après une perte : demi-amplitude de la recherche autour de la dernière élévation.'],
  perte_reflexions: ['Demi-tours perte', 1, 10, 1, 'Demi-tours avant d\'élargir la recherche à toute la plage.'],
  attente_max: ['Attente max (s)', 1, 30, 1, 'Temps maximal par palier sans image valable.'],
  anticipation: ['Anticipation (s)', 0, 1, 0.05, 'Expérimental : avance ajoutée à la latence.'],
  decentre: ['Décentrage max', 0.1, 0.5, 0.05, ''], zone_morte: ['Zone morte', 0, 0.2, 0.01, 'Pas de correction sous cette fraction du champ.'],
  zoom_recherche: ['Zoom recherche', 1, 30, 0.5, 'Zoom de recherche imposé ; vide = selon la distance radar.'],
};
const CAM_REG_MIN = ['elev_max', 'saut_az'];                   // shown even if the camera sends no "reglages"
const CAM_NOT_REG = new Set(['mode', 'elevation', 'elevation_fixe']);
function initVideo() {
  const wrap = $('wrapVideo'), im = $('vidImg'), st = $('vidState'), big = $('vidBig');
  const setSt = (txt, cls) => { st.textContent = txt; st.className = 'vstate ' + cls; };
  let actif = false, echecs = 0, regSig = '', elevTxt = '';
  big.addEventListener('click', () => {
    wrap.classList.toggle('big'); big.textContent = wrap.classList.contains('big') ? 'Réduire' : 'Agrandir';
  });
  // The MJPEG stream is read with fetch instead of <img src>: each frame is seen, so a stream that stalls without an
  // error (frozen picture: relay, Wi-Fi, camera restart) is detected and reopened by itself, no Cmd-R needed.
  // Browsers that cannot stream a fetch body fall back to <img src> (reopened on error and on stall).
  const canStream = !!(window.fetch && window.ReadableStream && window.AbortController && window.TextDecoder && window.URL && URL.createObjectURL);
  let vidCtl = null, vidLastT = 0, vidUrl = null, vidRestarts = 0, vidTimer = null, lastImages = null;
  const HDR_END = [13, 10, 13, 10];
  const dec = canStream ? new TextDecoder() : null;
  function findSeq(a, seq, from) {
    outer: for (let i = from || 0; i <= a.length - seq.length; i++) {
      for (let k = 0; k < seq.length; k++) if (a[i + k] !== seq[k]) continue outer;
      return i;
    }
    return -1;
  }
  function vidStop() {
    clearTimeout(vidTimer); vidTimer = null;
    if (vidCtl) { try { vidCtl.abort(); } catch (e) {} vidCtl = null; }
  }
  function vidShow(bytes) {
    const url = URL.createObjectURL(new Blob([bytes], { type: 'image/jpeg' }));
    const old = vidUrl; vidUrl = url; im.src = url;
    if (old) setTimeout(() => URL.revokeObjectURL(old), 2000);
    vidLastT = performance.now();
  }
  async function vidRun() {
    vidStop();
    if (!actif) return;
    const ctl = new AbortController(); vidCtl = ctl; vidLastT = performance.now();
    try {
      const r = await fetch('/video.mjpg?_=' + Date.now(), { cache: 'no-store', signal: ctl.signal });
      if (!r.ok || !r.body) throw new Error('HTTP ' + r.status);
      const rd = r.body.getReader();
      let buf = new Uint8Array(0);
      for (;;) {
        const { value, done } = await rd.read();
        if (done) break;
        const nb = new Uint8Array(buf.length + value.length); nb.set(buf); nb.set(value, buf.length); buf = nb;
        for (;;) {   // parts: "--frame\r\nContent-Type...\r\nContent-Length: n\r\n\r\n" + n bytes of JPEG
          const he = findSeq(buf, HDR_END, 0);
          if (he < 0) { if (buf.length > 8192) buf = new Uint8Array(0); break; }   // no header in 8 kB: resync
          const m = /content-length:\s*(\d+)/i.exec(dec.decode(buf.subarray(0, he)));
          if (!m) { buf = buf.slice(he + 4); continue; }
          const n = +m[1], start = he + 4;
          if (buf.length < start + n) break;
          vidShow(buf.slice(start, start + n));
          buf = buf.slice(start + n);
        }
      }
    } catch (e) {
      if (ctl.signal.aborted) return;   // stopped on purpose (restart, panel hidden)
    }
    if (vidCtl === ctl) { vidCtl = null; if (actif) vidTimer = setTimeout(vidRun, 1000); }   // stream ended: reopen
  }
  function vidStart() {
    if (canStream) vidRun();
    else im.src = '/video.mjpg?_=' + Date.now();
  }
  function vidRestart(why) {
    vidRestarts++;
    clog('vidéo relancée (' + why + '), n°' + vidRestarts);
    vidLastT = performance.now();
    vidStart();
  }
  im.addEventListener('error', () => { if (actif && !canStream) setTimeout(() => { if (actif) vidRestart('erreur du flux'); }, 2000); });
  document.addEventListener('visibilitychange', () => { if (!document.hidden && actif) vidRestart('onglet de nouveau visible'); });

  // ----- elevation controls -----
  const ctl = $('camCtl'), camMsg = $('camMsg');
  const setCamMsg = (t, err) => { camMsg.textContent = t; camMsg.className = 'msg' + (err ? ' err' : (t ? ' ok' : '')); };
  const f1 = (v, u) => (v == null || !isFinite(v)) ? '--' : Number(v).toFixed(1) + u;
  function buildRegs(keys) {
    const box = $('camRegs'); box.innerHTML = '';
    for (const k of keys) {
      const m = CAM_REG[k] || [k, null, null, 'any', ''];
      const lab = document.createElement('label'), inp = document.createElement('input');
      lab.title = m[4] || k; lab.append(m[0]);
      inp.type = 'number'; inp.id = 'camReg_' + k; inp.step = m[3];
      if (m[1] != null) { inp.min = m[1]; inp.max = m[2]; }
      inp.onchange = () => {
        const v = parseFloat(inp.value);
        if (!isFinite(v)) { setCamMsg(m[0] + ' : valeur illisible', true); return; }
        camPost({ [k]: v });
      };
      lab.appendChild(inp); box.appendChild(lab);
    }
  }
  function updateCam(e) {
    ctl.hidden = false;
    $('camIMode').textContent = e.mode || '--';
    $('camIEtat').textContent = e.etat || '--';
    $('camITang').textContent = f1(e.tangage, '°');
    $('camIZoom').textContent = e.zoom == null ? '--' : Number(e.zoom).toFixed(1) + 'x';
    $('camIAz').textContent = f1(e.azimut, '°');
    elevTxt = (e.mode && e.mode !== 'radar' ? ' · élév. ' + e.mode + (e.etat && e.etat !== e.mode ? ' ' + e.etat : '') + ' ' + f1(e.tangage, '°') + ' ' + (e.zoom == null ? '' : Number(e.zoom).toFixed(1) + 'x') : '');
    const act = document.activeElement;
    for (const r of document.getElementsByName('camMode')) if (r !== act) r.checked = r.value === e.mode;
    const rg = (e.reglages && typeof e.reglages === 'object') ? e.reglages : null;
    if (rg && rg.elevation != null && $('camElev') !== act) $('camElev').value = rg.elevation;
    else if (rg && rg.elevation_fixe != null && $('camElev') !== act) $('camElev').value = rg.elevation_fixe;
    const keys = rg ? Object.keys(rg).filter((k) => !CAM_NOT_REG.has(k)) : CAM_REG_MIN;
    const sig = keys.join(',');
    if (sig !== regSig) { regSig = sig; buildRegs(keys); }
    if (rg) for (const k of keys) { const inp = $('camReg_' + k); if (inp && inp !== act) inp.value = rg[k] == null ? '' : rg[k]; }
  }
  async function camPost(body) {
    setCamMsg('envoi...');
    try {
      const r = await fetch('/video/commande', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      const txt = await r.text();
      let j = null; try { j = JSON.parse(txt); } catch (e) {}
      if (!r.ok) {
        const why = r.status === 400 ? ' (valeur refusée par la caméra)' : r.status === 502 ? ' (caméra injoignable depuis le serveur)'
          : r.status === 404 ? ' (vidéo désactivée sur le serveur)' : '';
        setCamMsg('Erreur ' + r.status + why + ' : ' + ((j && (j.erreur || j.error)) || txt.slice(0, 120) || 'sans détail'), true);
        etat();   // put the controls back to the camera's real state
        return false;
      }
      const e = j && (j.elevation || (j.mode ? j : null));
      if (e) updateCam(e);
      setCamMsg('envoyé : ' + JSON.stringify(body) + (j && j.ignores && j.ignores.length ? ' (ignoré : ' + j.ignores.join(', ') + ')' : ''));
      return true;
    } catch (e) { setCamMsg('Erreur réseau : ' + e, true); return false; }
  }
  for (const r of document.getElementsByName('camMode')) r.onchange = () => { if (r.checked) camPost({ mode: r.value }); };
  $('camSend').onclick = () => {
    const v = parseFloat($('camElev').value);
    if (!isFinite(v) || v < -90 || v > 90) { setCamMsg('Élévation : un nombre entre -90 et 90°', true); return; }
    camPost({ mode: 'fixe', elevation: v });
  };

  async function etat() {
    try {
      const r = await fetch('/video/etat', { cache: 'no-store' });
      if (!r.ok) throw new Error(r.status);
      const j = await r.json();
      echecs = 0;
      if (!actif) { actif = true; wrap.hidden = false; vidLastT = performance.now(); vidStart(); }
      else if (canStream) {
        // stalled: no frame for 7 s (the camera re-sends its last frame every 5 s at most), or new frames on the
        // camera side (count growing, age < 2 s) that never reach us for 3 s
        const quiet = performance.now() - vidLastT;
        const fresh = j.images && j.age_s != null && j.age_s < 2 && lastImages != null && j.images > lastImages;
        if (quiet > 7000 || (fresh && quiet > 3000)) vidRestart('image figée depuis ' + (quiet / 1000).toFixed(1) + ' s');
      } else if (j.images && lastImages != null && j.images > lastImages + 50 && performance.now() - vidLastT > 15000) {
        vidLastT = performance.now(); vidRestart('rafraîchissement de sécurité');   // <img> fallback: no way to see frames
      }
      lastImages = j.images;
      if (j.elevation && typeof j.elevation === 'object') updateCam(j.elevation);
      else { ctl.hidden = true; elevTxt = ''; }   // old camera without elevation: no controls
      if (!j.images) setSt('en attente de la première position radar' + elevTxt, 'wait');
      else setSt(j.images + ' images, dernière il y a ' + (j.age_s == null ? '--' : j.age_s.toFixed(1)) + ' s' + elevTxt
                 + (vidRestarts ? ' · flux relancé ' + vidRestarts + ' fois' : ''), 'ok');
    } catch (e) {
      if (++echecs >= 2 && actif) { actif = false; vidStop(); wrap.hidden = true; ctl.hidden = true; im.removeAttribute('src'); lastImages = null; }
    }
  }
  etat(); setInterval(etat, 1000);
}

// ---------- start ----------
initVideo();
bindControls();
setSpOpen(!!winSt.open || /[?&]spectre=1/.test(location.search));
resizeAll();
connect();
