// Live test of the video auto-reconnect of app.js (initVideo) against a local fake camera (no hardware).
// node web_scan/tests/t_video_relance.js   (needs python3)
const vm = require('vm'), fs = require('fs'), path = require('path'), cp = require('child_process');
const src = fs.readFileSync(path.join(__dirname, '..', 'static', 'app.js'), 'utf8');
const PORT = 18093, BASE = 'http://127.0.0.1:' + PORT;
const srv = cp.spawn('python3', [path.join(__dirname, 'fake_mjpeg.py'), String(PORT)]);
let conns = []; srv.stdout.on('data', (d) => { for (const l of String(d).trim().split('\n')) conns.push(l); });
let fails = 0; const ok = (c, m) => { console.log((c ? 'ok: ' : 'ECHEC: ') + m); if (!c) fails++; };
const els = {};
let frames = 0;
const mkEl = (id) => ({ id, value: '', checked: false, hidden: false, style: {}, children: [], options: [], textContent: '', className: '',
  classList: { toggle() {}, contains() { return false; }, add() {}, remove() {} }, listeners: {},
  addEventListener(t, f) { this.listeners[t] = f; }, removeAttribute() {}, setAttribute() {}, appendChild(c) { return c; }, append() {},
  getContext() { return new Proxy({}, { get: (t, k) => (k in t ? t[k] : () => ({ width: 1 })), set: (t, k, v) => { t[k] = v; return true; } }); },
  getBoundingClientRect() { return { left: 0, top: 0, width: 600, height: 400 }; }, clientWidth: 600, clientHeight: 400 });
const getEl = (id) => els[id] || (els[id] = mkEl(id));
const img = getEl('vidImg');
Object.defineProperty(img, 'src', { set(v) { if (String(v).startsWith('blob:')) frames++; }, get() { return ''; } });
let nUrl = 0;
const sandbox = {
  console, Math, JSON, Date, Array, Object, Set, Map, Number, String, Boolean, Float32Array, Uint8Array, Uint8ClampedArray, parseFloat, isFinite, Promise, Error,
  setTimeout, clearTimeout, setInterval, clearInterval, performance, navigator: { userAgent: 'node' },
  localStorage: { getItem() { return null; }, setItem() {} }, location: { search: '' },
  document: { getElementById: getEl, createElement: mkEl, getElementsByName: () => [], activeElement: null, addEventListener() {}, hidden: false },
  requestAnimationFrame: () => 0, Blob: function (parts) { this.size = parts[0].length; }, TextDecoder, ReadableStream, AbortController,
  EventSource: function () { this.addEventListener = () => {}; this.close = () => {}; this.readyState = 0; },
  fetch: (u, o) => (String(u).startsWith('/video') ? fetch(BASE + u, o) : Promise.resolve({ ok: false, status: 404, json: async () => ({}), text: async () => '' })),
};
sandbox.URL = { createObjectURL: () => 'blob:' + (++nUrl), revokeObjectURL() {} };
sandbox.window = { devicePixelRatio: 1, addEventListener() {}, fetch: sandbox.fetch, ReadableStream, AbortController, TextDecoder, URL: sandbox.URL };
vm.createContext(sandbox);
setTimeout(() => {
  try { vm.runInContext(src, sandbox, { filename: 'app.js' }); } catch (e) { console.log('chargement app.js :', e.message); }
}, 500);
const t0 = Date.now();
const at = (s) => new Promise((r) => setTimeout(r, s * 1000 - (Date.now() - t0)));
(async () => {
  await at(1.8); const f1 = frames;
  ok(f1 >= 5, 'premières images affichées (' + f1 + ')');
  await at(6.5);
  ok(conns.length >= 2, 'flux figé (connexion 1) relancé tout seul : ' + conns.join(' | '));
  await at(10);
  ok(conns.length >= 3, 'flux fermé (connexion 2) rouvert tout seul : ' + conns.join(' | '));
  const f2 = frames; await at(12);
  ok(frames > f2 + 5, 'les images continuent après les relances (' + f2 + ' -> ' + frames + ')');
  ok(/relancé/.test(els.vidState.textContent), 'état affiché : ' + els.vidState.textContent);
  srv.kill(); console.log(fails ? 'ECHECS: ' + fails : 'TOUT OK'); process.exit(fails ? 1 : 0);
})();
