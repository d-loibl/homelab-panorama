// WebSocket-Anbindung mit automatischem Reconnect.
// Der Server pusht vollstaendige Scene-States, der Client haelt keinen Verlauf.
//
// Ein versteckter Tab zeichnet nichts (der Browser haelt requestAnimationFrame
// an), seine Verbindung wuerde den Server aber im vollen Poll-Takt halten.
// Deshalb trennt er sich nach kurzer Zeit und verbindet sich beim Zurueckkommen.

const HIDDEN_CLOSE_MS = 15000;

export function connect({ onState, onStatus }) {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  const url = `${proto}://${location.host}/ws`;
  let socket = null;      // null = getrennt, ggf. laeuft retryTimer
  let retry = 0;
  let retryTimer = null;
  let hiddenTimer = null;

  function open() {
    clearTimeout(retryTimer);
    onStatus?.('connecting');
    const ws = new WebSocket(url);
    let keepalive = null;
    let live = false;
    socket = ws;

    ws.onopen = () => {
      if (socket !== ws) return;
      retry = 0;
      // Keepalive: haelt Proxies (NPM) davon ab, die Verbindung zu kappen.
      keepalive = setInterval(() => {
        if (ws.readyState === WebSocket.OPEN) ws.send('ping');
      }, 25000);
    };

    ws.onmessage = (ev) => {
      if (socket !== ws) return;
      // Erst mit dem ersten Bild "live": nach einer Pause wartet der Server auf
      // frische Daten, bis dahin steht hier noch die alte Szene.
      if (!live) { live = true; onStatus?.('live'); }
      try {
        onState(JSON.parse(ev.data));
      } catch (err) {
        console.error('Scene-State nicht lesbar', err);
      }
    };

    ws.onclose = () => {
      clearInterval(keepalive);
      if (socket !== ws) return;     // selbst getrennt oder schon ersetzt
      socket = null;
      onStatus?.('offline');
      if (document.hidden) return;   // visibilitychange verbindet wieder
      retry = Math.min(retry + 1, 6);
      retryTimer = setTimeout(open, 500 * 2 ** (retry - 1)); // 0.5s .. 16s
    };

    ws.onerror = () => ws.close();
  }

  function disconnect() {
    clearTimeout(retryTimer);
    const ws = socket;
    socket = null;
    ws?.close();
    onStatus?.('offline');
  }

  document.addEventListener('visibilitychange', () => {
    clearTimeout(hiddenTimer);
    if (document.hidden) hiddenTimer = setTimeout(disconnect, HIDDEN_CLOSE_MS);
    else if (!socket) open();
  });

  if (!document.hidden) open();
  return disconnect;
}
