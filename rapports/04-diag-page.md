# 04 diag page
- Edited only web_scan/static/app.js: diagnostics block inserted before connect(), plus lastEvtT in dispatch() and outage tracking in es.onopen/onerror.
- Added: clog queue (cap 200, flush 2 s via fetch keepalive to /api/clientlog, re-queue on failure, sendBeacon on pagehide), stream-stale monitor (3 s, uses setConn), SSE outage/reconnect count, longtask observer (>300 ms, 1 msg/10 s with suppressed count), visibilitychange, JS heap growth >50 Mo every 30 s, page-open line.
- Check run: node --check web_scan/static/app.js -> OK (no output). No server/sim run.
- Doubt: stale alarm fires if the server sends no event for >3 s (e.g. paused with no periodic status event); not tested in browser.
