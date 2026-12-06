// Gamkers lab - holographic 3D car driven by decoded CAN state.
// The body is generated procedurally (lofted cross-sections), so doors, lamps and
// wheels are real parts that can light up / spin. No external model files needed.
import * as THREE from './vendor/three.module.min.js';

const XR = -2.35, XF = 2.35;          // rear / front bumper (m), +x = forward, +z = right
const NK = 28;                         // half-section index: 0 = bottom centre .. 28 = roof centre
const WX = 1.42, WR = 0.34, TRACK = 0.79, ARCH = 0.40;
const lerp = THREE.MathUtils.lerp, clamp = THREE.MathUtils.clamp;

// ---- side / plan profiles (keypoints, then smoothed) ------------------------
const KP = {
  w: [[-2.35, .56], [-2.3, .74], [-2.2, .85], [-1.9, .915], [1.7, .915], [2.05, .88], [2.25, .78], [2.35, .58]],
  zb: [[-2.35, .44], [-2.2, .27], [-1.95, .2], [1.95, .2], [2.2, .27], [2.35, .42]],
  zs: [[-2.35, .62], [-2.15, .76], [0, .74], [2.0, .70], [2.35, .58]],
  zbelt: [[-2.35, .84], [-2.2, .99], [-1.6, 1.03], [-1.0, 1.0], [.9, .97], [1.9, .84], [2.35, .64]],
  ztop: [[-2.35, .88], [-2.25, 1.03], [-1.7, 1.07], [-1.55, 1.10], [-.95, 1.38], [-.2, 1.43], [.15, 1.42], [.95, 1.0], [1.9, .87], [2.35, .67]],
};
const NS = 240, PR = {};
for (const [key, kp] of Object.entries(KP)) {
  let a = [];
  for (let i = 0; i < NS; i++) {
    const x = lerp(XR, XF, i / (NS - 1));
    let j = 1; while (j < kp.length - 1 && x > kp[j][0]) j++;
    const [x0, v0] = kp[j - 1], [x1, v1] = kp[j];
    a.push(lerp(v0, v1, clamp((x - x0) / (x1 - x0), 0, 1)));
  }
  for (let pass = 0; pass < 3; pass++) {
    a = a.map((_, i) => { let s = 0, n = 0; for (let d = -5; d <= 5; d++) { const k = i + d; if (k >= 0 && k < NS) { s += a[k]; n++; } } return s / n; });
  }
  PR[key] = a;
}
function prof(x) {
  const f = clamp((x - XR) / (XF - XR), 0, 1) * (NS - 1), i = Math.min(NS - 2, Math.floor(f)), t = f - i;
  const g = k => lerp(PR[k][i], PR[k][i + 1], t);
  let w = g('w'), zb = g('zb'), zs = g('zs'), zbelt = g('zbelt'), ztop = g('ztop');
  for (const xc of [WX, -WX]) { const d = Math.abs(x - xc); if (d < ARCH) zb = Math.max(zb, WR + .02 + Math.sqrt(ARCH * ARCH - d * d)); }
  zs = Math.max(zs, zb + .05); zbelt = Math.max(zbelt, zs + .06); ztop = Math.max(ztop, zbelt + .03);
  return { w, zb, zs, zbelt, ztop };
}
const _sec = new Map();
function section(x) {
  const key = Math.round(x * 4000); let c = _sec.get(key); if (c) return c;
  const p = prof(x), w = p.w, dz = p.ztop - p.zbelt, cab = clamp((dz - .05) / .25, 0, 1);
  const P = [[0, p.zb], [.78 * w, p.zb], [.975 * w, p.zb + .45 * (p.zs - p.zb)], [w, p.zs], [.975 * w, p.zbelt],
    [lerp(.93, .80, cab) * w, p.zbelt + .55 * dz], [lerp(.80, .60, cab) * w, p.ztop - .12 * dz], [0, p.ztop]];
  const pts = [[-P[1][0], P[1][1]], ...P, [-P[6][0], P[6][1]]].map(([h, z]) => new THREE.Vector3(h, z, 0));
  c = new THREE.CatmullRomCurve3(pts, false, 'centripetal'); _sec.set(key, c); return c;
}
// k: 0..28 along one side (4 = rocker, 12 = shoulder, 16 = belt, 24 = roof rail), s: +1 right / -1 left
function surf(x, k, s) { const q = section(x).getPoint((1 + clamp(k, 0, NK) / 4) / 9); return new THREE.Vector3(x, q.y, s * q.x); }
function ring(x, r) { r = ((r % (2 * NK)) + 2 * NK) % (2 * NK); return r <= NK ? surf(x, r, 1) : surf(x, 2 * NK - r, -1); }
function lift(p, d = .012) { const n = new THREE.Vector3(0, p.y - .7, p.z).normalize(); return p.clone().addScaledVector(n, d); }

// ---- geometry builders ------------------------------------------------------
function bodyGeometry(NX) {
  const R = 2 * NK, pos = [], idx = [];
  for (let i = 0; i < NX; i++) { const x = lerp(XR, XF, i / (NX - 1)); for (let r = 0; r < R; r++) pos.push(...ring(x, r).toArray()); }
  for (let i = 0; i < NX - 1; i++) for (let r = 0; r < R; r++) {
    const a = i * R + r, b = i * R + (r + 1) % R, c = a + R, d = b + R; idx.push(a, c, b, b, c, d);
  }
  for (const [i, x] of [[0, XR], [NX - 1, XF]]) {           // end caps
    const ctr = pos.length / 3, p = prof(x); pos.push(x, (p.zb + p.ztop) / 2, 0);
    for (let r = 0; r < R; r++) idx.push(ctr, i * R + r, i * R + (r + 1) % R);
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3)); g.setIndex(idx); g.computeVertexNormals();
  return { g, pos, R };
}
function gridLines(pos, R, NX, istep, rstep) {
  const out = [], P = i => pos.slice(i * 3, i * 3 + 3);
  for (let r = 0; r < R; r += rstep) for (let i = 0; i < NX - 1; i++) out.push(...P(i * R + r), ...P((i + 1) * R + r));
  for (let i = 0; i < NX; i += istep) for (let r = 0; r < R; r++) out.push(...P(i * R + r), ...P(i * R + (r + 1) % R));
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(out, 3)); return g;
}
const poly = pts => new THREE.BufferGeometry().setFromPoints(pts);
function sheet(fn, nu, nv) {                                   // fn(u,v) -> Vector3 over the unit square
  const pos = [], idx = [];
  for (let j = 0; j <= nv; j++) for (let i = 0; i <= nu; i++) pos.push(...fn(i / nu, j / nv).toArray());
  for (let j = 0; j < nv; j++) for (let i = 0; i < nu; i++) { const a = j * (nu + 1) + i, b = a + 1, c = a + nu + 1, d = c + 1; idx.push(a, c, b, b, c, d); }
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3)); g.setIndex(idx); return g;
}
function edge(fn, n = 18) {                                     // closed outline of the unit square
  const pts = [];
  for (let i = 0; i < n; i++) pts.push(fn(i / n, 0));
  for (let i = 0; i < n; i++) pts.push(fn(1, i / n));
  for (let i = n; i > 0; i--) pts.push(fn(i / n, 1));
  for (let i = n; i > 0; i--) pts.push(fn(0, i / n));
  return poly(pts);
}
function onSide(row, k0, k1, s, d) { return (u, v) => { const k = lerp(k0, k1, v), [xa, xb] = row(k); return lift(surf(lerp(xa, xb, u), k, s), d); }; }
function onRing(x0, x1, r0, r1, d) { return (u, v) => lift(ring(lerp(x0, x1, u), lerp(r0, r1, v)), d); }

// doors: 0 FL, 1 FR, 2 RL, 3 RR  (left = -z)
const frontRow = k => [-.10, k <= 16 ? .97 : lerp(.93, .36, (k - 16) / 7.2)];
const rearRow = k => [k <= 16 ? -1.10 : lerp(-1.10, -.92, (k - 16) / 7.2), -.14];
const DOORS = [{ n: 0, s: -1, row: frontRow }, { n: 1, s: 1, row: frontRow }, { n: 2, s: -1, row: rearRow }, { n: 3, s: 1, row: rearRow }];

let _glowTex = null;
function glowTex() {
  if (_glowTex) return _glowTex;
  const c = document.createElement('canvas'); c.width = c.height = 128; const x = c.getContext('2d');
  const g = x.createRadialGradient(64, 64, 0, 64, 64, 64);
  g.addColorStop(0, 'rgba(255,255,255,1)'); g.addColorStop(.25, 'rgba(255,255,255,.55)'); g.addColorStop(1, 'rgba(255,255,255,0)');
  x.fillStyle = g; x.fillRect(0, 0, 128, 128); _glowTex = new THREE.CanvasTexture(c); return _glowTex;
}

const HOLO_VS = `varying vec3 vN; varying vec3 vV; varying vec3 vO;
void main(){ vO=position; vec4 mv=modelViewMatrix*vec4(position,1.); vV=-mv.xyz; vN=normalMatrix*normal; gl_Position=projectionMatrix*mv; }`;
const HOLO_FS = `uniform vec3 uColor; uniform float uScan; uniform float uOpacity; varying vec3 vN; varying vec3 vV; varying vec3 vO;
void main(){ float f=1.-abs(dot(normalize(vN),normalize(vV))); f=pow(f,2.2);
 float scan=exp(-pow((vO.x-uScan)*3.2,2.));
 gl_FragColor=vec4(uColor*(.55+.9*f+.8*scan), uOpacity*(.025+.5*f)+.11*scan); }`;
const GRID_VS = `varying vec3 vW; void main(){ vec4 w=modelMatrix*vec4(position,1.); vW=w.xyz; gl_Position=projectionMatrix*viewMatrix*w; }`;
const GRID_FS = `uniform vec3 uColor; uniform float uOpacity; varying vec3 vW;
void main(){ float d=length(vW.xz*vec2(.8,1.)); gl_FragColor=vec4(uColor, uOpacity*(1.-smoothstep(2.4,7.5,d))); }`;

const LOCK = new THREE.Color('#34e889'), UNLOCK = new THREE.Color('#ffb020'), AMBER = new THREE.Color('#ffa21a'), RED = new THREE.Color('#ff3040');
const ADD = { transparent: true, depthWrite: false, blending: THREE.AdditiveBlending };

// ---- widget -----------------------------------------------------------------
const WIDGETS = [];
export function createCar3D(host, { interactive = false, mini = false, onDoor = null } = {}) {
  let renderer;
  try { renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false, powerPreference: 'high-performance', preserveDrawingBuffer: !!window.__shot }); }
  catch (e) { return null; }
  if (!renderer.getContext()) return null;
  renderer.setPixelRatio(Math.min(devicePixelRatio || 1, mini ? 1.25 : 1.6));
  renderer.setClearColor(0x030806, 1);   // opaque: additive glow needs a solid backdrop

  host.innerHTML = '';
  const wrap = document.createElement('div'); wrap.className = 'c3' + (mini ? ' c3-mini' : ''); host.append(wrap);
  wrap.append(renderer.domElement);
  wrap.insertAdjacentHTML('beforeend', mini
    ? `<div class="c3-hud tr"><b data-h="doors">-</b></div>`
    : `<div class="c3-hud tl"><span>Speed</span><b data-h="spd">0</b><i>km/h</i></div>
       <div class="c3-hud tr"><span>Doors</span><b data-h="doors">-</b></div>
       <div class="c3-hud bl"><span class="c3-sig" data-h="L">&#9664;</span><span class="c3-sig" data-h="R">&#9654;</span><span data-h="brk" class="c3-brk">BRAKE</span></div>
       <div class="c3-hint">${interactive ? 'Drag to rotate &middot; scroll to zoom &middot; click a door to lock / unlock' : 'Drag to rotate'}</div>`);
  const H = k => wrap.querySelector(`[data-h="${k}"]`);
  const labels = mini ? [] : DOORS.map(d => { const e = document.createElement('div'); e.className = 'c3-lbl'; e.textContent = ['D1 FL', 'D2 FR', 'D3 RL', 'D4 RR'][d.n]; wrap.append(e); return e; });

  const scene = new THREE.Scene(), cam = new THREE.PerspectiveCamera(mini ? 30 : 28, 1, .1, 60);
  const holo = new THREE.Color('#34e889');
  const mats = [];                                         // materials that follow the accent colour
  const lineMat = o => { const m = new THREE.LineBasicMaterial({ color: holo, opacity: o, ...ADD }); m.userData.base = o; mats.push(m); return m; };

  const car = new THREE.Group(); scene.add(car);
  const NX = mini ? 70 : 120, body = bodyGeometry(NX);
  const holoMat = new THREE.ShaderMaterial({ vertexShader: HOLO_VS, fragmentShader: HOLO_FS, side: THREE.DoubleSide, ...ADD,
    uniforms: { uColor: { value: holo }, uScan: { value: 0 }, uOpacity: { value: .5 } } });
  car.add(new THREE.Mesh(body.g, holoMat));
  car.add(new THREE.LineSegments(gridLines(body.pos, body.R, NX, mini ? 4 : 3, mini ? 2 : 1), lineMat(mini ? .14 : .1)));

  // character lines
  const feat = lineMat(.85), xs = [...Array(160).keys()].map(i => lerp(XR + .01, XF - .01, i / 159));
  for (const s of [-1, 1]) for (const k of [4, 12, 16]) car.add(new THREE.Line(poly(xs.map(x => lift(surf(x, k, s), .004))), feat));
  car.add(new THREE.Line(poly(xs.map(x => lift(ring(x, NK), .004))), lineMat(.5)));
  for (const x of [XR + .01, XF - .01]) car.add(new THREE.LineLoop(poly([...Array(56).keys()].map(r => ring(x, r))), feat));

  // glass
  const glassMat = new THREE.MeshBasicMaterial({ color: holo, opacity: .07, side: THREE.DoubleSide, ...ADD }); mats.push(glassMat); glassMat.userData.base = .07;
  const glass = [onRing(.22, .9, 24.4, 31.6, .006), onRing(-1.52, -.98, 24.4, 31.6, .006)];
  for (const d of DOORS) {
    const [k0, k1] = [16.8, 22.6], fn = onSide(k => { const [a, b] = d.row(k); return [a + .06, b - .06]; }, k0, k1, d.s, .008);
    glass.push(fn);
  }
  for (const fn of glass) { car.add(new THREE.Mesh(sheet(fn, 10, 6), glassMat)); car.add(new THREE.LineLoop(edge(fn), feat)); }

  // doors (clickable fill + outline)
  const doorObjs = DOORS.map(d => {
    const fill = new THREE.Mesh(sheet(onSide(d.row, 3.5, 16, d.s, .014), 14, 10),
      new THREE.MeshBasicMaterial({ color: LOCK, opacity: .22, side: THREE.DoubleSide, ...ADD }));
    const line = new THREE.LineLoop(edge(onSide(d.row, 3.5, 23.2, d.s, .016), 20), new THREE.LineBasicMaterial({ color: LOCK, ...ADD, opacity: 1 }));
    fill.userData.n = d.n; car.add(fill, line);
    const mid = d.row(10), c = lift(surf((mid[0] + mid[1]) / 2, 10, d.s), .25);
    return { ...d, fill, line, c };
  });
  // handles
  for (const d of DOORS) { const [a] = d.row(15); car.add(new THREE.Line(poly([.0, .18].map(o => lift(surf(a + .12 + o, 14.5, d.s), .02))), feat)); }

  // lamp outlines + glows
  const lampFn = (x0, x1, k0, k1, s) => onSide(() => [x0, x1], k0, k1, s, .01);
  const sprite = (col, sc) => { const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: glowTex(), color: col, ...ADD })); s.scale.setScalar(sc); car.add(s); return s; };
  const L = { head: [], tail: [], ind: { [-1]: [], [1]: [] } };
  for (const s of [-1, 1]) {
    car.add(new THREE.LineLoop(edge(lampFn(2.0, 2.3, 10, 13.5, s), 8), feat));
    car.add(new THREE.LineLoop(edge(lampFn(-2.32, -2.1, 13, 16, s), 8), feat));
    const hp = surf(2.22, 11.8, s).add(new THREE.Vector3(.06, 0, 0)), h = sprite(new THREE.Color('#dff6ff'), .42); h.position.copy(hp); L.head.push(h);
    const tp = surf(-2.27, 14.5, s).add(new THREE.Vector3(-.06, 0, 0)), t = sprite(RED, .3); t.position.copy(tp); L.tail.push(t);
    for (const [x, k, dx] of [[2.12, 9, .07], [-2.25, 11.5, -.07]]) { const p = surf(x, k, s).add(new THREE.Vector3(dx, 0, s * .02)), a = sprite(AMBER, .5); a.position.copy(p); L.ind[s].push(a); }
    // mirror
    const m = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(.16, .1, .2)), feat);
    m.position.copy(surf(.80, 16.8, s)).add(new THREE.Vector3(0, .03, s * .1)); car.add(m);
  }

  // wheels
  const wheels = [];
  for (const x of [WX, -WX]) for (const s of [-1, 1]) {
    const g = new THREE.Group(); g.position.set(x, WR, s * TRACK);
    g.add(new THREE.LineSegments(new THREE.WireframeGeometry(new THREE.TorusGeometry(.262, .075, 6, mini ? 20 : 30)), lineMat(.55)));
    const sp = [];
    for (let i = 0; i < 6; i++) { const a = i / 6 * Math.PI * 2; sp.push(new THREE.Vector3(Math.cos(a) * .05, Math.sin(a) * .05, s * .05), new THREE.Vector3(Math.cos(a) * .19, Math.sin(a) * .19, s * .06)); }
    g.add(new THREE.LineSegments(poly(sp), feat));
    const circ = r => poly([...Array(33).keys()].map(i => new THREE.Vector3(Math.cos(i / 32 * 6.283) * r, Math.sin(i / 32 * 6.283) * r, s * .06)));
    g.add(new THREE.Line(circ(.195), feat), new THREE.Line(circ(.05), feat));
    car.add(g); wheels.push(g);
  }

  // interior
  if (!mini) {
    const im = lineMat(.32), box = (w, h, d, x, y, z, rz = 0) => { const b = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(w, h, d)), im); b.position.set(x, y, z); b.rotation.z = rz; car.add(b); };
    for (const [x, z] of [[.05, -.4], [.05, .4], [-.85, -.4], [-.85, .4]]) { box(.5, .1, .48, x, .55, z); box(.1, .62, .46, x - .27, .9, z, -.18); }
    const sw = new THREE.LineSegments(new THREE.WireframeGeometry(new THREE.TorusGeometry(.17, .012, 4, 22)), im);
    sw.position.set(.52, .95, -.4); sw.rotation.y = Math.PI / 2; sw.rotation.x = .35; car.add(sw);
    car.add(new THREE.Line(poly([...Array(21).keys()].map(i => new THREE.Vector3(.72, .9, lerp(-.8, .8, i / 20)))), im));
  }

  // floor grid + under-glow
  const gp = []; for (let v = -8; v <= 8.001; v += .5) { gp.push(v, 0, -5, v, 0, 5); } for (let v = -5; v <= 5.001; v += .5) gp.push(-8, 0, v, 8, 0, v);
  const gg = new THREE.BufferGeometry(); gg.setAttribute('position', new THREE.Float32BufferAttribute(gp, 3));
  const gridMat = new THREE.ShaderMaterial({ vertexShader: GRID_VS, fragmentShader: GRID_FS, ...ADD, uniforms: { uColor: { value: holo }, uOpacity: { value: .22 } } });
  const grid = new THREE.LineSegments(gg, gridMat); scene.add(grid);
  const glow = new THREE.Mesh(new THREE.PlaneGeometry(7, 3.4), new THREE.MeshBasicMaterial({ map: glowTex(), color: holo, opacity: .22, ...ADD }));
  glow.rotation.x = -Math.PI / 2; glow.position.y = .004; scene.add(glow); mats.push(glow.material); glow.material.userData.base = .22;

  // ---- camera / interaction ----
  const view = { az: .75, el: .3, r: mini ? 6.6 : 7.2, last: -1e9 };
  const target = new THREE.Vector3(0, .55, 0);
  let drag = null;
  const el = renderer.domElement; el.style.touchAction = 'none';
  const pick = e => {
    const b = el.getBoundingClientRect(), v = new THREE.Vector2((e.clientX - b.left) / b.width * 2 - 1, -(e.clientY - b.top) / b.height * 2 + 1);
    const rc = new THREE.Raycaster(); rc.setFromCamera(v, cam);
    const hit = rc.intersectObjects(doorObjs.map(d => d.fill))[0]; return hit ? hit.object.userData.n : null;
  };
  el.addEventListener('pointerdown', e => { drag = { x: e.clientX, y: e.clientY, moved: 0 }; el.setPointerCapture(e.pointerId); });
  el.addEventListener('pointermove', e => {
    if (drag) {
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y; drag.x = e.clientX; drag.y = e.clientY; drag.moved += Math.abs(dx) + Math.abs(dy);
      view.az -= dx * .008; view.el = clamp(view.el + dy * .005, .03, 1.25); view.last = performance.now();
    } else if (interactive) el.style.cursor = pick(e) !== null ? 'pointer' : 'grab';
  });
  el.addEventListener('pointerup', e => { if (drag && drag.moved < 6 && interactive && onDoor) { const n = pick(e); if (n !== null) onDoor(n); } drag = null; });
  if (!mini) el.addEventListener('wheel', e => { e.preventDefault(); view.r = clamp(view.r * (1 + e.deltaY * .001), 4.8, 13); view.last = performance.now(); }, { passive: false });
  el.addEventListener('dblclick', () => { view.az = .75; view.el = .3; view.r = mini ? 6.6 : 7.2; });

  const ro = new ResizeObserver(() => { const w = wrap.clientWidth, h = wrap.clientHeight; if (w && h) { renderer.setSize(w, h, false); cam.aspect = w / h; cam.updateProjectionMatrix(); } });
  ro.observe(wrap);

  // ---- state ----
  const st = { doors: [true, true, true, true], left: false, right: false, speed: 0, disp: 0, odo: 0, brake: 0, prevV: null, prevT: 0, brakeUntil: 0 };
  function set(d) {
    const now = performance.now();
    if (st.prevV !== null && now - st.prevT > 50) { const dec = (st.prevV - d.speed) / ((now - st.prevT) / 1000); if (dec > 6) st.brakeUntil = now + 450; }
    st.prevV = d.speed; st.prevT = now;
    st.doors = d.doors; st.left = d.left; st.right = d.right; st.speed = d.speed;
    const nOpen = d.doors.filter(x => !x).length, dl = H('doors');
    if (dl) { dl.textContent = nOpen ? `${nOpen} unlocked` : 'All locked'; dl.className = nOpen ? 'warn' : 'ok'; }
  }

  function readColors() {
    const v = getComputedStyle(document.documentElement).getPropertyValue('--holo').trim();
    if (v) { holo.set(v); mats.forEach(m => m.color && m.color.copy(holo)); }
  }
  readColors();

  let frame = 0;
  const w = {
    host, set, renderer, scene, cam,
    tick(t, dt) {
      if (!wrap.isConnected || wrap.offsetParent === null || !wrap.clientWidth) return;
      if (++frame % 30 === 1) readColors();
      st.disp += (st.speed - st.disp) * Math.min(1, dt * 4);
      const mps = st.disp / 3.6; st.odo += mps * dt;
      wheels.forEach(g => g.rotation.z = -st.odo / WR);
      grid.position.x = -(st.odo % .5);
      holoMat.uniforms.uScan.value = ((t * .55) % 1) * 7 - 3.5;
      const blink = (t % .8) < .45;
      for (const s of [-1, 1]) { const on = (s < 0 ? st.left : st.right) && blink; L.ind[s].forEach(a => { a.visible = on; }); }
      const braking = performance.now() < st.brakeUntil;
      L.tail.forEach(x => { x.scale.setScalar(braking ? .62 : .3); x.material.opacity = braking ? 1 : .7; });
      doorObjs.forEach(d => {
        const locked = st.doors[d.n], c = locked ? LOCK : UNLOCK;
        d.fill.material.color.copy(c); d.line.material.color.copy(c);
        d.fill.material.opacity = locked ? .07 : .2 + .12 * Math.sin(t * 5);
      });
      if (!drag && performance.now() - view.last > 6000) view.az += dt * .14;
      const r = view.r * Math.max(1, 1.4 / cam.aspect);   // back off on narrow panels so the car fits
      cam.position.set(target.x + r * Math.cos(view.el) * Math.cos(view.az), target.y + r * Math.sin(view.el), target.z + r * Math.cos(view.el) * Math.sin(view.az));
      cam.lookAt(target);
      renderer.render(scene, cam);
      if (!mini) {
        H('spd').textContent = Math.round(st.disp);
        H('L').classList.toggle('on', st.left && blink); H('R').classList.toggle('on', st.right && blink); H('brk').classList.toggle('on', braking);
        const W = wrap.clientWidth, Hh = wrap.clientHeight, camSide = Math.sign(cam.position.z) || 1;
        doorObjs.forEach((d, i) => {
          const p = d.c.clone().project(cam), lb = labels[i];
          lb.style.transform = `translate(${(p.x * .5 + .5) * W}px,${(-p.y * .5 + .5) * Hh}px) translate(-50%,-50%)`;
          lb.style.opacity = d.s === camSide ? 1 : .3;
          lb.classList.toggle('ul', !st.doors[d.n]);
        });
      }
    },
  };
  WIDGETS.push(w);
  return w;
}

// manual render hook (used by automated screenshots where requestAnimationFrame is paused)
window.__car3dRender = () => WIDGETS.forEach(w => w.tick(performance.now() / 1000, 1 / 30));

let lastT = performance.now();
(function loop(now) {
  const dt = Math.min(.1, (now - lastT) / 1000); lastT = now;
  for (const w of WIDGETS) w.tick(now / 1000, dt);
  requestAnimationFrame(loop);
})(performance.now());

