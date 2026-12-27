// Drives frontend/js/net.js with a fake browser and a fake clock.
// Run by tests/test_net_js.py, or directly: node tests/net_test.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

let now = 0;
let nextId = 1;
const timers = new Map();
const add = (fn, ms, every) => { timers.set(nextId, { fn, at: now + ms, every }); return nextId++; };
globalThis.setTimeout = (fn, ms) => add(fn, ms);
globalThis.setInterval = (fn, ms) => add(fn, ms, ms);
globalThis.clearTimeout = globalThis.clearInterval = (id) => timers.delete(id);
function advance(ms) {
  const end = now + ms;
  for (;;) {
    const due = [...timers].filter(([, x]) => x.at <= end).sort((a, b) => a[1].at - b[1].at)[0];
    if (!due) break;
    const [id, x] = due;
    now = x.at;
    if (x.every) x.at += x.every; else timers.delete(id);
    x.fn();
  }
  now = end;
}

const sockets = [];
globalThis.WebSocket = class {
  static OPEN = 1;
  constructor() { this.readyState = 0; this.sent = []; sockets.push(this); }
  accept() { this.readyState = 1; this.onopen(); }
  send(m) { this.sent.push(m); }
  close() { this.readyState = 2; }              // close event follows later
  finish() { this.readyState = 3; this.onclose(); }
};
let onVisibility;
globalThis.location = { protocol: 'http:', host: 'panorama' };
globalThis.document = { hidden: false, addEventListener: (_, fn) => { onVisibility = fn; } };
const setHidden = (hidden) => { document.hidden = hidden; onVisibility(); };

const source = readFileSync(new URL('../frontend/js/net.js', import.meta.url), 'utf8');
const { connect } = await import(`data:text/javascript,${encodeURIComponent(source)}`);
let states = 0;
let status = null;
connect({ onState: () => { states += 1; }, onStatus: (s) => { status = s; } });
const last = () => sockets.at(-1);
last().accept();
assert.equal(status, 'connecting');   // the scene may still be an old one
last().onmessage({ data: '{}' });
assert.equal(states, 1);
assert.equal(status, 'live');

// A short glance at another tab keeps the connection.
setHidden(true); advance(5000); setHidden(false); advance(60000);
assert.equal(sockets.length, 1);
assert.equal(last().readyState, 1);

// Hidden for longer: closed, and no reconnect while hidden.
setHidden(true); advance(20000);
assert.equal(last().readyState, 2);
const old = last();
advance(3600000);
assert.equal(sockets.length, 1);

// Visible again: reconnects at once. The late close event of the old socket
// neither opens a second connection nor stops the new keepalive.
setHidden(false);
assert.equal(sockets.length, 2);
last().accept();
old.finish();
advance(60000);
assert.equal(sockets.length, 2);
assert.equal(last().sent.length, 2);

// Server restart: reconnect with backoff, as before.
last().finish(); advance(500);
assert.equal(sockets.length, 3);
last().finish(); advance(999);
assert.equal(sockets.length, 3);
advance(1);
assert.equal(sockets.length, 4);

// Connection lost while hidden: wait until somebody looks.
last().accept(); setHidden(true); last().finish(); advance(3600000);
assert.equal(sockets.length, 4);
setHidden(false);
assert.equal(sockets.length, 5);

// Hidden while a retry is pending, then back: exactly one connection.
last().finish(); setHidden(true); setHidden(false); advance(60000);
assert.equal(sockets.length, 6);
