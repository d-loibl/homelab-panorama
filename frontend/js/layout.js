// 3D-Force-Layout.
//
// Bewusst simpel gehalten (O(n^2) Abstossung): bei ~40 Knoten sind das <1600
// Paare pro Schritt, das kostet nichts. Dafuer ist es nachvollziehbar und
// braucht keine Fremdbibliothek.
//
// Drei Kraefte:
//   1. Abstossung  - alle Knoten druecken sich weg (Uebersicht)
//   2. Federn      - Kanten ziehen zusammen (Struktur)
//   3. Cluster     - Knoten werden zu ihrem Gruppen-Anker gezogen (Ordnung)
// Gepinnte Knoten aus config.yaml bewegen sich nie.

const REPULSION = 560;
const SPRING = 0.012;
const CLUSTER = 0.042;
const CENTER = 0.0015;
const DAMPING = 0.86;
const MAX_SPEED = 2.2;

export class ForceLayout {
  constructor() {
    this.nodes = new Map(); // id -> {x,y,z,vx,vy,vz,pin,anchor,group}
    this.edges = [];
    this.energy = 1;
  }

  // Knoten uebernehmen, ohne bestehende Positionen zu verlieren: neue Container
  // sollen sich einfuegen, nicht die ganze Szene neu wuerfeln.
  sync(state) {
    const anchors = new Map(state.groups.map((g) => [g.id, g.anchor]));
    const seen = new Set();

    for (const n of state.nodes) {
      seen.add(n.id);
      let p = this.nodes.get(n.id);
      const anchor = anchors.get(n.group) || [0, 0, 0];
      if (!p) {
        // Startposition nahe am Gruppenanker -> Layout konvergiert schneller
        // und die Cluster bilden sich sichtbar statt zufaellig.
        p = {
          x: anchor[0] + (Math.random() - 0.5) * 18,
          y: anchor[1] + (Math.random() - 0.5) * 18,
          z: anchor[2] + (Math.random() - 0.5) * 18,
          vx: 0, vy: 0, vz: 0,
        };
        this.nodes.set(n.id, p);
      }
      p.anchor = anchor;
      p.group = n.group;
      p.pin = n.pin || null;
      p.mass = n.kind === 'host' ? 6 : 1;
      if (p.pin) {
        [p.x, p.y, p.z] = p.pin;
        p.vx = p.vy = p.vz = 0;
      }
    }
    for (const id of [...this.nodes.keys()]) if (!seen.has(id)) this.nodes.delete(id);

    this.edges = state.edges
      .filter((e) => this.nodes.has(e.source) && this.nodes.has(e.target))
      .map((e) => ({
        a: this.nodes.get(e.source),
        b: this.nodes.get(e.target),
        rest: e.kind === 'host' ? 28 : 20,
        k: e.kind === 'host' ? 1 : 0.55,
      }));
    // Nur bei echter Topologie-Aenderung neu aufheizen. Sonst wuerde die Szene
    // bei jedem Push (alle 2 s) wieder losdriften und nie zur Ruhe kommen.
    const key = `${state.nodes.length}:${state.edges.length}:${[...this.nodes.keys()].sort().join()}`;
    if (key !== this._topologyKey) {
      this._topologyKey = key;
      this.energy = Math.max(this.energy, 0.6);
    }
  }

  step() {
    const list = [...this.nodes.values()];
    if (!list.length) return;

    for (const p of list) { p.fx = 0; p.fy = 0; p.fz = 0; }

    for (let i = 0; i < list.length; i++) {
      const a = list[i];
      for (let j = i + 1; j < list.length; j++) {
        const b = list[j];
        let dx = a.x - b.x, dy = a.y - b.y, dz = a.z - b.z;
        let d2 = dx * dx + dy * dy + dz * dz;
        if (d2 < 0.01) { dx = Math.random() - 0.5; dy = Math.random() - 0.5; d2 = 0.01; }
        const d = Math.sqrt(d2);
        const f = (REPULSION * a.mass * b.mass) / d2 / d;
        a.fx += dx * f; a.fy += dy * f; a.fz += dz * f;
        b.fx -= dx * f; b.fy -= dy * f; b.fz -= dz * f;
      }
    }

    for (const e of this.edges) {
      const dx = e.b.x - e.a.x, dy = e.b.y - e.a.y, dz = e.b.z - e.a.z;
      const d = Math.hypot(dx, dy, dz) || 0.001;
      const f = SPRING * e.k * (d - e.rest) / d;
      e.a.fx += dx * f; e.a.fy += dy * f; e.a.fz += dz * f;
      e.b.fx -= dx * f; e.b.fy -= dy * f; e.b.fz -= dz * f;
    }

    let energy = 0;
    for (const p of list) {
      if (p.pin) { [p.x, p.y, p.z] = p.pin; continue; }
      const [ax, ay, az] = p.anchor;
      p.fx += (ax - p.x) * CLUSTER - p.x * CENTER;
      p.fy += (ay - p.y) * CLUSTER - p.y * CENTER;
      p.fz += (az - p.z) * CLUSTER - p.z * CENTER;

      p.vx = (p.vx + p.fx) * DAMPING;
      p.vy = (p.vy + p.fy) * DAMPING;
      p.vz = (p.vz + p.fz) * DAMPING;

      const speed = Math.hypot(p.vx, p.vy, p.vz);
      if (speed > MAX_SPEED) {
        const s = MAX_SPEED / speed;
        p.vx *= s; p.vy *= s; p.vz *= s;
      }
      p.x += p.vx; p.y += p.vy; p.z += p.vz;
      energy += speed;
    }
    this.energy = energy / list.length;
  }

  // Ein paar Schritte im Voraus, damit beim ersten Frame schon Struktur da ist.
  settle(steps = 220) {
    for (let i = 0; i < steps; i++) this.step();
  }

  get(id) { return this.nodes.get(id); }
  reset() {
    for (const p of this.nodes.values()) {
      if (p.pin) continue;
      p.x = p.anchor[0] + (Math.random() - 0.5) * 18;
      p.y = p.anchor[1] + (Math.random() - 0.5) * 18;
      p.z = p.anchor[2] + (Math.random() - 0.5) * 18;
      p.vx = p.vy = p.vz = 0;
    }
    this.settle(160);
  }
}
