
const vm = require('vm'), fs = require('fs');
const src = fs.readFileSync(require('path').join(__dirname, '..', 'static', 'app.js'), 'utf8');
let fails = 0; const ok = (c, m) => { console.log((c ? 'ok: ' : 'ECHEC: ') + m); if (!c) fails++; };
const calls = [];   // canvas calls
const mkCtx = () => new Proxy({ _fill: null }, {
  get(t, k) { if (k in t) return t[k]; if (k === 'measureText') return () => ({ width: 40 });
    return (...a) => { calls.push({ n: String(k), a, fill: t.fillStyle, stroke: t.strokeStyle, lw: t.lineWidth }); }; },
  set(t, k, v) { t[k] = v; return true; } });
const ctx = mkCtx();
const els = {};
const mkEl = (id) => { const e = { id, value: '', checked: false, hidden: false, style: {}, children: [], options: [], textContent: '', className: '', title: '', disabled: false,
  clientWidth: 600, clientHeight: 400, width: 0, height: 0, listeners: {}, defaultValue: '1', min: '0', max: '100', min2: 0,
  classList: { toggle() {}, contains() { return false; }, add() {}, remove() {} },
  addEventListener(t, f) { this.listeners[t] = f; }, removeAttribute() {}, setAttribute() {}, focus() {},
  appendChild(c) { this.children.push(c); return c; }, append(c) { this.children.push(c); },
  getContext() { return ctx; }, getBoundingClientRect() { return { left: 0, top: 0, width: 600, height: 400 }; },
  set innerHTML(v) { this.children = []; }, get innerHTML() { return ''; } }; return e; };
const getEl = (id) => els[id] || (els[id] = mkEl(id));
const radios = ['radar', 'yolo', 'fixe'].map((v) => Object.assign(mkEl('r_' + v), { value: v }));
let fetchLog = [], FETCH = null;
const sandbox = {
  console, Math, JSON, Date, Array, Object, Set, Map, Number, String, Boolean, Float32Array, Uint8ClampedArray, parseFloat, isFinite, Promise, Error, setTimeout: () => 0, clearTimeout() {},
  setInterval: () => 0, performance: { now: () => 1000 }, navigator: { userAgent: 'node' }, localStorage: { getItem() { return null; }, setItem() {} }, location: { search: '' },
  document: { getElementById: getEl, createElement: (t) => { const e = mkEl(t); let _id = t; Object.defineProperty(e, 'id', { get() { return _id; }, set(v) { _id = v; els[v] = e; } }); return e; }, getElementsByName: () => radios, activeElement: null, addEventListener() {}, hidden: false },
  window: { devicePixelRatio: 1, addEventListener() {} }, requestAnimationFrame: () => 0, Blob: function () {}, URL: {},
  EventSource: function () { this.addEventListener = () => {}; this.close = () => {}; },
  fetch: (url, o) => { fetchLog.push({ url, body: o && o.body ? JSON.parse(o.body) : null }); return FETCH(url, o); },
};
sandbox.window.PerformanceObserver = undefined;
FETCH = async (url) => ({ ok: false, status: 404, text: async () => '', json: async () => ({}) });
vm.createContext(sandbox);
vm.runInContext(src, sandbox, { filename: 'app.js' });
const run = (code) => vm.runInContext(code, sandbox);
const sleep = (ms) => new Promise((r) => setTimeout === undefined ? r() : global.setTimeout(r, ms));

(async () => {
  // ---- config + steps
  const angles = []; for (let a = -60; a <= 60; a += 2) angles.push(a);
  const ranges = []; for (let r = 0; r <= 10; r += 0.05) ranges.push(+r.toFixed(2));
  run('dispatch')('config', { angles, ranges, max_range: 10, min_range: 0, n_samples: 4096, settings: { fin_balayage: true, fb_rtol: 0.3, fb_method: '1.67', tapers: ['Uniforme'], taper: 'Uniforme' }, steer_mode: 'x' });
  ok(els.fbOn.checked === true && els.fbRtol.value === 0.3 && els.fbMethod.value === '1.67', 'config -> fbOn coche + fb_rtol + fb_method relus');
  for (let i = 0; i < 61; i++) {
    const dets = [];
    if (angles[i] === 20) dets.push({ r: 5, db: -30 });
    if (angles[i] === 10) dets.push({ r: 5, db: -45 });        // ghost lobe
    if (angles[i] === -20) dets.push({ r: 5.04, db: -50 });    // ghost flanc, r within 5 cm
    if (angles[i] === -30) dets.push({ r: 5.2, db: -50 });     // NOT a ghost (r too far)
    if (angles[i] === 40) dets.push({ r: 5, db: -52 });        // ghost lobe6 but with a=40.4: nearest step
    run('dispatch')('step', { i, angle: angles[i], detections: dets, peaks: dets.map((d) => [d.r, d.db]), closest: dets[0] || null, profile: [] });
  }
  const cib = { taper: 'Uniforme', methode: '1.67', pas: 2, n_angles: 61,
    sources: [{ r: 5, a_fin: 19.6, a_faisceau: 20, db: -30, snr: 25, fiable: true, n_pts: 5, fantomes: 3 }, { r: 8, a_fin: -35, a_faisceau: -34, db: -60, snr: 6, fiable: false, n_pts: 2, fantomes: 0 }],
    fantomes: [{ r: 5, a: 10, db: -45, source_idx: 0, zone: 'lobe1' }, { r: 5.0, a: -20, db: -50, source_idx: 0, zone: 'flanc' }, { r: 5.0, a: 40.4, db: -52, source_idx: 0, zone: 'lobe6' }],
    choix: 0, piste: true, avert: null };
  const draw = () => { calls.length = 0; run('drawTop')(); return calls.slice(); };
  const dots = (cl) => cl.filter((c) => c.n === 'arc' && (c.a[2] === 2.6 || c.a[2] === 2.2));
  const GH = 'rgba(125,138,152,0.55)';
  // before cibles: nothing marked
  let cl = draw();
  ok(!cl.some((c) => c.fill === GH), 'sans cibles : aucun point grise');
  run('dispatch')('cibles', cib);
  cl = draw();
  const ghostDots = cl.filter((c) => c.n === 'fill' && c.fill === GH);
  ok(ghostDots.length >= 3, 'fantomes (lobe1, flanc r+0,04, lobe6 a au pas pres) grises : ' + ghostDots.length + ' remplissages gris');
  ok(run('ghostOf')(angles.indexOf(-30), 5.2) === null, 'r a 0,2 m : pas un fantome');
  ok(run('ghostOf')(angles.indexOf(20), 5) === null, 'detection de la vraie source non grisee');
  ok(run('ghostOf')(angles.indexOf(40), 5) && run('ghostOf')(angles.indexOf(40), 5).zone === 'lobe6', 'zone lobe6 reconnue comme fantome');
  ok(run('ghostOf')(angles.indexOf(38), 5) === null && run('ghostOf')(angles.indexOf(42), 5) === null, 'fantome a 40,4 : pas sur les pas voisins');
  const rings = cl.filter((c) => c.n === 'arc' && c.a[2] === 13 && c.stroke === '#ffd93b');
  const rings2 = cl.filter((c) => c.n === 'arc' && c.a[2] === 9);
  ok(rings.length === 1 && rings2.length === 1, 'source choisie (r13 jaune) + autre source (r9)');
  ok(cl.some((c) => c.n === 'fillText' && /5\.0 m/.test(c.a[0])), 'etiquette de la source choisie');
  // tooltip on the chosen source
  const hits = run('topHits'); const hs = hits.find((h) => h.src && h.chosen);
  els.cvTop.listeners.mousemove({ clientX: hs.x + 2, clientY: hs.y + 1 });
  ok(/source 1 \(choisie\)/.test(els.tip.textContent) && /fiable  oui/.test(els.tip.textContent) && /lobe1 1/.test(els.tip.textContent) && /snr/.test(els.tip.textContent), 'infobulle source : ' + JSON.stringify(els.tip.textContent));
  const hg = hits.find((h) => h.g && h.g.zone === 'lobe1');
  els.cvTop.listeners.mousemove({ clientX: hg.x, clientY: hg.y });
  ok(/fantôme/.test(els.tip.textContent) && /lobe1/.test(els.tip.textContent), 'infobulle fantome : ' + JSON.stringify(els.tip.textContent));
  ok(/choix : 5\.00 m/.test(els.fbInfo.textContent), 'panneau : ' + JSON.stringify(els.fbInfo.textContent));
  // avert + piste
  run('dispatch')('cibles', Object.assign({}, cib, { avert: 'pondération Blackman : lobes calculés' }));
  cl = draw();
  ok(cl.some((c) => c.n === 'fillText' && /Blackman/.test(c.a[0])) && /Blackman/.test(els.fbInfo.textContent) && els.fbInfo.className.includes('warn'), 'avert affiche (vue de dessus + panneau)');
  // empty cibles clears
  run('dispatch')('cibles', { sources: [], fantomes: [], choix: null, piste: false, avert: null });
  cl = draw();
  ok(!cl.some((c) => c.fill === GH) && !cl.some((c) => c.n === 'arc' && (c.a[2] === 13 || c.a[2] === 9)), 'cibles vide : marquage efface');
  // unchecked: nothing even with cibles
  run('dispatch')('cibles', cib);
  els.fbOn.checked = false; fetchLog = []; FETCH = async (u) => ({ ok: true, status: 200, json: async () => ({ ok: true, settings: { fin_balayage: false } }), text: async () => '{}' });
  els.fbOn.onchange();
  await sleep(20);
  cl = draw();
  ok(!cl.some((c) => c.fill === GH) && !cl.some((c) => c.n === 'arc' && (c.a[2] === 13 || c.a[2] === 9)), 'fin_balayage decochee : aucun dessin supplementaire');
  ok(fetchLog[0].url === '/api/settings' && fetchLog[0].body.fin_balayage === false && fetchLog.some((f) => f.url === '/api/config'), 'POST /api/settings {fin_balayage:false} puis relecture /api/config : ' + JSON.stringify(fetchLog.map((f) => f.url)));
  // a late cibles event while off is stored but not drawn
  run('dispatch')('cibles', cib); cl = draw(); ok(!cl.some((c) => c.fill === GH), 'cibles recu decoche : rien');
  // parameters
  fetchLog = []; FETCH = async () => ({ ok: true, status: 200, json: async () => ({ ok: true, settings: {} }), text: async () => '{}' });
  els.fbTop.value = '8'; els.fbTop.onchange(); await sleep(10);
  ok(fetchLog[0].body.fb_top === 8, 'fb_top envoye');
  fetchLog = []; els.fbTop.value = '30'; els.fbTop.onchange(); await sleep(10);
  ok(fetchLog.length === 0, 'fb_top hors bornes : rien envoye');
  els.fbMethod.value = '1.5'; els.fbMethod.onchange(); await sleep(10);
  ok(fetchLog[0].body.fb_method === '1.5', 'fb_method envoye en chaine');
  els.fbGuard.value = '2'; els.fbGuard.onchange(); await sleep(10);
  ok(fetchLog.some((f) => f.body && f.body.fb_guard === 2), 'fb_guard envoye');
  // new config clears
  run('dispatch')('config', { angles, ranges, max_range: 10, settings: { fin_balayage: true } });
  ok(run('cibles') === null, 'nouveau config : cibles oubliees');

  // ---- camera panel
  const etat = (extra) => ({ images: 12, age_s: 0.3, ...extra });
  const EL = { mode: 'yolo', etat: 'recherche', tangage: 12.34, zoom: 2.1, azimut: 5, reglages: { mode: 'yolo', elevation: 0, elevation_fixe: 0, elev_max: 60, saut_az: 20, palier: 0.6, latence: null, zoom_recherche: null } };
  let etatBody = etat({ elevation: EL });
  FETCH = async (url, o) => url === '/video/etat' ? { ok: true, status: 200, json: async () => etatBody } : { ok: false, status: 404, json: async () => ({}), text: async () => '' };
  // re-run initVideo to refresh with new stub (it was run at load with 404)
  run('initVideo')(); await sleep(30);
  ok(els.camCtl.hidden === false && els.camIEtat.textContent === 'recherche' && els.camITang.textContent === '12.3°' && els.camIZoom.textContent === '2.1x' && els.camIMode.textContent === 'yolo', 'bloc elevation affiche : ' + els.camIEtat.textContent + ' ' + els.camITang.textContent);
  ok(radios[1].checked && !radios[0].checked, 'radio yolo coche');
  ok(els.camRegs.children.length === 5 && els.camReg_elev_max && els.camReg_elev_max.value === 60 && els.camReg_saut_az.value === 20, 'champs de reglages construits (' + els.camRegs.children.length + ') : elev_max, saut_az');
  ok(/élév\. yolo recherche/.test(els.vidState.textContent), 'etat sur la video : ' + els.vidState.textContent);
  // POST fixed
  fetchLog = []; FETCH = async (url, o) => url === '/video/commande' ? { ok: true, status: 200, text: async () => JSON.stringify({ ...EL, mode: 'fixe', etat: 'fixe' }) } : { ok: true, status: 200, json: async () => etatBody };
  els.camElev.value = '35'; els.camSend.onclick(); await sleep(20);
  ok(fetchLog[0].url === '/video/commande' && fetchLog[0].body.mode === 'fixe' && fetchLog[0].body.elevation === 35, 'POST /video/commande {mode:fixe, elevation:35}');
  ok(els.camIMode.textContent === 'fixe' && /envoyé/.test(els.camMsg.textContent), 'reponse affichee (etat nu) : ' + els.camMsg.textContent);
  // radio
  fetchLog = []; radios[0].checked = true; radios[0].onchange(); await sleep(10);
  ok(fetchLog[0].body.mode === 'radar' && Object.keys(fetchLog[0].body).length === 1, 'radio radar -> {mode}');
  // reglage
  fetchLog = []; els.camReg_elev_max.value = '45'; els.camReg_elev_max.onchange(); await sleep(10);
  ok(fetchLog[0].body.elev_max === 45, 'reglage elev_max envoye');
  // invalid elevation
  fetchLog = []; els.camElev.value = '120'; els.camSend.onclick(); await sleep(5);
  ok(fetchLog.length === 0 && /entre -90 et 90/.test(els.camMsg.textContent) && els.camMsg.className.includes('err'), 'elevation hors bornes : refusee localement');
  // 400 and 502
  FETCH = async (url) => url === '/video/commande' ? { ok: false, status: 400, text: async () => '{"erreur":"elev_max hors bornes [0, 90] (reçu 200)"}' } : { ok: true, status: 200, json: async () => etatBody };
  els.camReg_elev_max.value = '200'; els.camReg_elev_max.onchange(); await sleep(20);
  ok(/Erreur 400/.test(els.camMsg.textContent) && /hors bornes/.test(els.camMsg.textContent) && els.camMsg.className.includes('err'), '400 lisible : ' + els.camMsg.textContent);
  FETCH = async (url) => url === '/video/commande' ? { ok: false, status: 502, text: async () => '{"ok": false, "erreur": "camera injoignable"}' } : { ok: true, status: 200, json: async () => etatBody };
  els.camElev.value = '10'; els.camSend.onclick(); await sleep(20);
  ok(/Erreur 502/.test(els.camMsg.textContent) && /injoignable/.test(els.camMsg.textContent), '502 lisible : ' + els.camMsg.textContent);
  FETCH = async (url) => { throw new Error('offline'); };
  els.camSend.onclick(); await sleep(10); ok(/réseau/.test(els.camMsg.textContent), 'erreur reseau lisible');
  // old camera: no elevation block -> controls hidden
  etatBody = etat({}); FETCH = async () => ({ ok: true, status: 200, json: async () => etatBody });
  run('initVideo')(); await sleep(30);
  ok(els.camCtl.hidden === true && els.wrapVideo.hidden === false, 'ancienne camera sans bloc elevation : controles masques, video visible');
  // reglages absent -> at least elev_max, saut_az
  etatBody = etat({ elevation: { mode: 'radar', etat: 'radar', tangage: null, zoom: null, azimut: null } }); run('initVideo')(); await sleep(30);
  ok(els.camCtl.hidden === false && els.camRegs.children.length === 2 && els.camIEtat.textContent === 'radar' && els.camITang.textContent === '--', 'sans reglages : elev_max + saut_az seulement, null -> --');
  console.log(fails ? 'ECHECS: ' + fails : 'TOUT OK'); process.exit(fails ? 1 : 0);
})().catch((e) => { console.log('EXC', e); process.exit(2); });
