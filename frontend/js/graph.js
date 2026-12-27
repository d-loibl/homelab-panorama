// Die sichtbare Szene: Knoten, Kanten, Traffic-Partikel, Sternenfeld.
//
// Alle Knoten stecken in einer InstancedMesh und alle Halos/Partikel in je
// einem Points-Objekt -> konstant wenige Draw Calls, egal ob 20 oder 200
// Container. Die Bewegung selbst rechnet die CPU (bei dieser Groessenordnung
// billiger als der Umbau auf GPU-Attribute).

import * as THREE from 'three';

const MAX_PARTICLES = 3000;
const INTRO_FADE = 0.55;   // Sekunden pro Knoten-Einblendung
const FOCUS_MAX_NEIGHBOURS = 16;

function glowTexture() {
  const size = 128;
  const c = document.createElement('canvas');
  c.width = c.height = size;
  const ctx = c.getContext('2d');
  const g = ctx.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
  g.addColorStop(0.0, 'rgba(255,255,255,1)');
  g.addColorStop(0.25, 'rgba(255,255,255,0.55)');
  g.addColorStop(0.55, 'rgba(255,255,255,0.14)');
  g.addColorStop(1.0, 'rgba(255,255,255,0)');
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, size, size);
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

// Points mit individueller Groesse pro Punkt (PointsMaterial kann das nicht).
function spriteMaterial(map, scale = 1) {
  return new THREE.ShaderMaterial({
    uniforms: { uMap: { value: map }, uScale: { value: scale } },
    vertexShader: /* glsl */ `
      attribute float aSize;
      attribute float aAlpha;
      varying vec3 vColor;
      varying float vAlpha;
      uniform float uScale;
      void main() {
        vColor = color;
        vAlpha = aAlpha;
        vec4 mv = modelViewMatrix * vec4(position, 1.0);
        gl_PointSize = aSize * uScale * (300.0 / -mv.z);
        gl_Position = projectionMatrix * mv;
      }`,
    fragmentShader: /* glsl */ `
      uniform sampler2D uMap;
      varying vec3 vColor;
      varying float vAlpha;
      void main() {
        vec4 tex = texture2D(uMap, gl_PointCoord);
        gl_FragColor = vec4(vColor, 1.0) * tex * vAlpha;
      }`,
    transparent: true,
    depthWrite: false,
    blending: THREE.AdditiveBlending,
    vertexColors: true,
  });
}

export class Graph {
  constructor(scene, maxNodes = 256) {
    this.scene = scene;
    this.maxNodes = maxNodes;
    this.nodes = [];           // Scene-State-Knoten in Renderreihenfolge
    this.byId = new Map();
    this.hidden = new Set();   // ausgeblendete Gruppen (Legende)
    this.glow = glowTexture();
    this.introStart = null;   // Zeitpunkt, ab dem sich die Szene aufbaut
    this.introDone = false;
    this._tmpObj = new THREE.Object3D();
    this._color = new THREE.Color();

    this._buildNodes();
    this._buildEdges();
    this._buildParticles();
    this._buildStars();
  }

  // -- Aufbau ---------------------------------------------------------------

  _buildNodes() {
    // Zwei Formen: Container/Host als Kugel, VMs und externe Geraete als
    // Kristall. Die Form traegt die Unterscheidung mit, nicht nur die Farbe -
    // bei acht Gruppen ist der Farbkreis sonst ueberladen.
    const mat = () => new THREE.MeshBasicMaterial({ toneMapped: false });
    this.cores = new THREE.InstancedMesh(
      new THREE.IcosahedronGeometry(1, 3), mat(), this.maxNodes);
    this.crystals = new THREE.InstancedMesh(
      new THREE.OctahedronGeometry(1.25, 0), mat(), this.maxNodes);
    for (const m of [this.cores, this.crystals]) {
      m.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
      m.count = 0;
      m.frustumCulled = false;
      this.scene.add(m);
    }

    // Halo als additiver Sprite hinter dem Kern - das ist der Teil, den der
    // Bloom-Pass spaeter aufblueht.
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(new Float32Array(this.maxNodes * 3), 3));
    g.setAttribute('color', new THREE.BufferAttribute(new Float32Array(this.maxNodes * 3), 3));
    g.setAttribute('aSize', new THREE.BufferAttribute(new Float32Array(this.maxNodes), 1));
    g.setAttribute('aAlpha', new THREE.BufferAttribute(new Float32Array(this.maxNodes), 1));
    this.halos = new THREE.Points(g, spriteMaterial(this.glow, 1));
    this.halos.frustumCulled = false;
    this.scene.add(this.halos);
  }

  _buildEdges() {
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(new Float32Array(this.maxNodes * 24), 3));
    g.setAttribute('color', new THREE.BufferAttribute(new Float32Array(this.maxNodes * 24), 3));
    this.lines = new THREE.LineSegments(
      g,
      new THREE.LineBasicMaterial({
        vertexColors: true, transparent: true, opacity: 0.85,
        blending: THREE.AdditiveBlending, depthWrite: false, toneMapped: false,
      }),
    );
    this.lines.frustumCulled = false;
    this.scene.add(this.lines);
  }

  _buildParticles() {
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(new Float32Array(MAX_PARTICLES * 3), 3));
    g.setAttribute('color', new THREE.BufferAttribute(new Float32Array(MAX_PARTICLES * 3), 3));
    g.setAttribute('aSize', new THREE.BufferAttribute(new Float32Array(MAX_PARTICLES), 1));
    g.setAttribute('aAlpha', new THREE.BufferAttribute(new Float32Array(MAX_PARTICLES), 1));
    this.particles = new THREE.Points(g, spriteMaterial(this.glow, 0.55));
    this.particles.frustumCulled = false;
    this.scene.add(this.particles);
    this.flow = []; // {edge, t, speed}
  }

  _buildStars() {
    const count = 2600;
    const pos = new Float32Array(count * 3);
    const col = new Float32Array(count * 3);
    const size = new Float32Array(count);
    const alpha = new Float32Array(count);
    const c = new THREE.Color();
    for (let i = 0; i < count; i++) {
      // Gleichverteilt in einer Kugelschale weit ausserhalb der Szene.
      const r = 380 + Math.random() * 620;
      const th = Math.random() * Math.PI * 2;
      const ph = Math.acos(2 * Math.random() - 1);
      pos[i * 3] = r * Math.sin(ph) * Math.cos(th);
      pos[i * 3 + 1] = r * Math.cos(ph);
      pos[i * 3 + 2] = r * Math.sin(ph) * Math.sin(th);
      c.setHSL(0.55 + Math.random() * 0.12, 0.5, 0.6 + Math.random() * 0.3);
      col[i * 3] = c.r; col[i * 3 + 1] = c.g; col[i * 3 + 2] = c.b;
      size[i] = 1.2 + Math.random() * 3.4;
      alpha[i] = 0.18 + Math.random() * 0.5;
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(pos, 3));
    g.setAttribute('color', new THREE.BufferAttribute(col, 3));
    g.setAttribute('aSize', new THREE.BufferAttribute(size, 1));
    g.setAttribute('aAlpha', new THREE.BufferAttribute(alpha, 1));
    this.stars = new THREE.Points(g, spriteMaterial(this.glow, 1));
    this.stars.frustumCulled = false;
    this.scene.add(this.stars);
  }

  // -- Zustandsuebernahme ---------------------------------------------------

  setState(state) {
    this.state = state;
    this.groupColor = new Map(state.groups.map((g) => [g.id, new THREE.Color(g.color)]));
    this.nodes = state.nodes;
    this.byId = new Map(state.nodes.map((n) => [n.id, n]));
    state.nodes.forEach((n, i) => {
      n._phase = n._phase ?? (i * 1.7) % Math.PI;
    });
    if (!this.introDone) this._planIntro(state);
    this.adj = new Map(state.nodes.map((n) => [n.id, new Set()]));
    for (const e of state.edges) {
      this.adj.get(e.source)?.add(e.target);
      this.adj.get(e.target)?.add(e.source);
    }
    this._syncFlow(state);
  }

  // Jedem Knoten eine Einblendverzoegerung geben: erst der Host, dann Gruppe
  // fuer Gruppe in der Reihenfolge der Legende. Das laesst das Netz vom Zentrum
  // nach aussen wachsen, statt alles auf einmal hinzuknallen.
  _planIntro(state) {
    const order = new Map(state.groups.map((g, i) => [g.id, i]));
    const seen = new Map();
    for (const n of state.nodes) {
      if (n.kind === 'host') { n._delay = 0; continue; }
      const gi = order.get(n.group) ?? 99;
      const within = seen.get(n.group) || 0;
      seen.set(n.group, within + 1);
      n._delay = 0.3 + gi * 0.19 + within * 0.055;
    }
    this.introLength = Math.max(1, ...state.nodes.map((n) => n._delay || 0)) + INTRO_FADE;
  }

  startIntro(time) {
    this.introStart = time;
    this.introDone = false;
  }

  // 0 = noch nicht da, 1 = voll sichtbar. Leichtes Ueberschwingen am Ende.
  _appear(n, time) {
    if (this.introStart === null) return 1;
    const x = (time - this.introStart - (n._delay || 0)) / INTRO_FADE;
    if (x <= 0) return 0;
    if (x >= 1) return 1;
    const k = x - 1;
    return 1 + 2.70158 * k * k * k + 1.70158 * k * k;   // easeOutBack
  }

  // Partikel pro Kante an das aktuelle Gewicht anpassen (statt jedes Mal alles
  // neu zu erzeugen - so bleibt der Fluss bei einem Update ungestoert).
  _syncFlow(state) {
    const traffic = state.edges.filter((e) => e.kind === 'traffic' || e.kind === 'link');
    const wanted = new Map();
    let budget = MAX_PARTICLES;
    for (const e of traffic) {
      // Kein gemessener Durchsatz -> keine Partikel. Eine erfundene Bewegung
      // waere schlimmer als eine ruhige Linie.
      const n = e.weight <= 0.06 ? 0 : Math.min(budget, Math.round(2 + e.weight * 20));
      budget -= n;
      wanted.set(`${e.source}>${e.target}`, { edge: e, n });
    }
    const current = new Map();
    for (const p of this.flow) {
      const k = `${p.edge.source}>${p.edge.target}`;
      if (!current.has(k)) current.set(k, []);
      current.get(k).push(p);
    }
    const next = [];
    for (const [key, { edge, n }] of wanted) {
      const have = current.get(key) || [];
      for (let i = 0; i < n; i++) {
        const p = have[i] || { t: Math.random(), speed: 0 };
        p.edge = edge;
        p.speed = 0.09 + edge.weight * 0.5 + (i % 5) * 0.008;
        next.push(p);
      }
    }
    this.flow = next;
  }

  setGroupVisible(groupId, visible) {
    if (visible) this.hidden.delete(groupId);
    else this.hidden.add(groupId);
  }

  // -- Frame ----------------------------------------------------------------

  update(layout, time, dt, selectedId, hoverId) {
    if (!this.state) return;
    // Fokus: beim Hover/Klick tritt alles zurueck, was nicht direkt mit dem
    // Knoten verbunden ist. Das ist der groesste Lesbarkeitsgewinn im Graph.
    this.focusId = hoverId || selectedId || null;
    // Knoten mit sehr vielen Nachbarn (der Host haengt an allem) bringen im
    // Fokusmodus nichts - "alles ausser allem abdunkeln" ist keine Information.
    const neighbours = this.focusId ? this.adj?.get(this.focusId) : null;
    this.focusSet = neighbours && neighbours.size <= FOCUS_MAX_NEIGHBOURS
      ? new Set([this.focusId, ...neighbours])
      : null;
    this._updateNodes(layout, time, selectedId, hoverId);
    this._updateEdges(layout, time);
    this._updateParticles(layout, dt);
    this.stars.rotation.y = time * 0.004;
    if (this.introStart !== null && time - this.introStart > this.introLength) {
      this.introStart = null;
      this.introDone = true;
    }
  }

  _updateNodes(layout, time, selectedId, hoverId) {
    const obj = this._tmpObj;
    const hPos = this.halos.geometry.attributes.position.array;
    const hCol = this.halos.geometry.attributes.color.array;
    const hSize = this.halos.geometry.attributes.aSize.array;
    const hAlpha = this.halos.geometry.attributes.aAlpha.array;

    let k = 0;     // Index im Halo-Puffer (alle Knoten)
    let i = 0;     // Kugeln
    let j = 0;     // Kristalle
    for (const n of this.nodes) {
      const p = layout.get(n.id);
      if (!p || this.hidden.has(n.group)) continue;
      // Kristallform fuer alles, was kein Container ist.
      const crystal = n.kind === 'vm' || n.kind === 'external' || n.kind === 'router';
      const appear = this._appear(n, time);
      n._appear = appear;
      if (appear <= 0) continue;   // noch nicht dran - gar nicht erst zeichnen

      const base = n.kind === 'host' ? 4.0
        : n.kind === 'internet' ? 3.6
        : n.kind === 'router' ? 3.0
        : n.kind === 'vm' ? 2.8
        : n.kind === 'external' ? 2.6
        : n.kind === 'client' ? 1.2 : 1.9;
      const load = n.online ? n.load : 0;
      // Pulsieren = Traffic. Frequenz steigt leicht mit der Last, damit
      // beschaeftigte Dienste auch "nervoeser" wirken.
      const pulse = 1 + 0.16 * n.traffic * Math.sin(time * (2.4 + load * 3) + n._phase);
      const grow = n.kind === 'host' ? 1 : 1 + load * 0.55;
      const r = base * grow * pulse * (n.id === selectedId ? 1.35 : 1) * appear;

      obj.position.set(p.x, p.y, p.z);
      obj.scale.setScalar(r);
      obj.rotation.set(
        time * (crystal ? 0.16 : 0.05) + n._phase, time * (crystal ? 0.22 : 0.07), 0);
      obj.updateMatrix();
      (crystal ? this.crystals : this.cores).setMatrixAt(crystal ? j : i, obj.matrix);

      const col = this._color.copy(this.groupColor.get(n.group) || this._color.setHex(0x8a94a6));
      if (!n.online) {
        col.setHex(0x2a3446);
      } else {
        // Grundhelligkeit + Last: unbelastete Dienste gluehen matt,
        // ausgelastete werden hell und ziehen ins Weisse.
        const pale = n.group === 'net';
        const hot = n.kind === 'host' ? 0.12 : pale ? 0.05 : 0.45;
        col.multiplyScalar(
          n.kind === 'host' ? 0.85 : pale ? 0.5 + load * 0.3 : 0.55 + load * 0.9);
        col.lerp({ r: 1, g: 0.95, b: 0.85 }, load * hot);
      }
      if (n.id === hoverId || n.id === selectedId) col.multiplyScalar(1.6);
      const dim = this.focusSet && !this.focusSet.has(n.id) ? 0.14 : 1;
      col.multiplyScalar(dim);
      (crystal ? this.crystals : this.cores).setColorAt(crystal ? j : i, col);
      if (crystal) j++; else i++;

      hPos[k * 3] = p.x; hPos[k * 3 + 1] = p.y; hPos[k * 3 + 2] = p.z;
      hCol[k * 3] = col.r; hCol[k * 3 + 1] = col.g; hCol[k * 3 + 2] = col.b;
      hSize[k] = r * (n.kind === 'host' ? 2.6 : n.kind === 'internet' ? 3.4
        : crystal ? 5.5 : n.kind === 'client' ? 5.0 : 7.5);
      hAlpha[k] = (n.online
        ? (n.kind === 'host' ? 0.30 : n.group === 'net' ? 0.16 + load * 0.2
          : 0.22 + load * 0.55 + n.traffic * 0.12)
        : 0.06) * dim * Math.min(1, appear);
      k++;
    }

    this.cores.count = i;
    this.crystals.count = j;
    for (const m of [this.cores, this.crystals]) {
      m.instanceMatrix.needsUpdate = true;
      if (m.instanceColor) m.instanceColor.needsUpdate = true;
    }
    this.halos.geometry.setDrawRange(0, k);
    for (const a of ['position', 'color', 'aSize', 'aAlpha']) {
      this.halos.geometry.attributes[a].needsUpdate = true;
    }
  }

  _updateEdges(layout, time) {
    const pos = this.lines.geometry.attributes.position.array;
    const col = this.lines.geometry.attributes.color.array;
    let v = 0;
    for (const e of this.state.edges) {
      const a = layout.get(e.source);
      const b = layout.get(e.target);
      const na = this.byId.get(e.source);
      const nb = this.byId.get(e.target);
      if (!a || !b || !na || !nb) continue;
      if (this.hidden.has(na.group) || this.hidden.has(nb.group)) continue;
      if (v + 6 > pos.length) break;

      pos[v] = a.x; pos[v + 1] = a.y; pos[v + 2] = a.z;
      pos[v + 3] = b.x; pos[v + 4] = b.y; pos[v + 5] = b.z;

      // Eine Kante erscheint erst, wenn beide Enden da sind.
      const born = Math.min(na._appear ?? 1, nb._appear ?? 1);
      if (born <= 0) continue;
      const lit = !this.focusSet || e.source === this.focusId || e.target === this.focusId;
      const dim = (lit ? 1 : 0.08) * Math.min(1, born);
      let c;
      if (e.kind === 'host') {
        // Skelettlinien bleiben dezent, sonst erschlaegt das Sternnetz alles.
        const k = na.online && nb.online ? 0.10 + e.weight * 0.5 : 0.035;
        c = this._color.setRGB(0.30 * k, 0.45 * k, 0.75 * k);
      } else if (e.kind === 'link') {
        // Abgeleitete Dienstbeziehung: deutlich sichtbar, damit man die
        // Compose-Gruppen erkennt, auch wenn gerade nichts fliesst.
        c = this._color.copy(this.groupColor.get(nb.group) || this._color.setHex(0x8a94a6));
        c.multiplyScalar(0.22 + e.weight * 0.5);
      } else {
        c = this._color.copy(this.groupColor.get(nb.group) || this._color.setHex(0x8a94a6));
        c.multiplyScalar(0.10 + e.weight * 0.28);
      }
      c.multiplyScalar(dim);
      col[v] = c.r; col[v + 1] = c.g; col[v + 2] = c.b;
      col[v + 3] = c.r; col[v + 4] = c.g; col[v + 5] = c.b;
      v += 6;
    }
    this.lines.geometry.setDrawRange(0, v / 3);
    this.lines.geometry.attributes.position.needsUpdate = true;
    this.lines.geometry.attributes.color.needsUpdate = true;
  }

  _updateParticles(layout, dt) {
    const pos = this.particles.geometry.attributes.position.array;
    const col = this.particles.geometry.attributes.color.array;
    const size = this.particles.geometry.attributes.aSize.array;
    const alpha = this.particles.geometry.attributes.aAlpha.array;
    let i = 0;
    for (const p of this.flow) {
      const a = layout.get(p.edge.source);
      const b = layout.get(p.edge.target);
      const nb = this.byId.get(p.edge.target);
      const na = this.byId.get(p.edge.source);
      if (!a || !b || !nb || !na) continue;
      p.t += p.speed * dt;
      if (p.t > 1) p.t -= 1;
      if (this.hidden.has(na.group) || this.hidden.has(nb.group)) continue;

      const t = p.t;
      pos[i * 3] = a.x + (b.x - a.x) * t;
      pos[i * 3 + 1] = a.y + (b.y - a.y) * t;
      pos[i * 3 + 2] = a.z + (b.z - a.z) * t;

      const c = this._color.copy(this.groupColor.get(nb.group) || this._color.setHex(0x8a94a6));
      c.lerp({ r: 1, g: 1, b: 1 }, 0.35);
      col[i * 3] = c.r; col[i * 3 + 1] = c.g; col[i * 3 + 2] = c.b;
      size[i] = 3.2 + p.edge.weight * 4.4;
      // An den Enden ausblenden -> die Partikel "verschwinden" im Knoten,
      // statt hart aufzupoppen.
      const lit = !this.focusSet
        || p.edge.source === this.focusId || p.edge.target === this.focusId;
      const born = Math.min(na._appear ?? 1, nb._appear ?? 1);
      alpha[i] = Math.min(1, Math.sin(t * Math.PI) * 2.2)
        * (0.5 + p.edge.weight * 0.8) * (lit ? 1 : 0.07) * Math.max(0, Math.min(1, born));
      i++;
    }
    this.particles.geometry.setDrawRange(0, i);
    for (const a of ['position', 'color', 'aSize', 'aAlpha']) {
      this.particles.geometry.attributes[a].needsUpdate = true;
    }
  }
}
