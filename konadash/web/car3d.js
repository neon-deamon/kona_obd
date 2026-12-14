// Kona Elektro als 3D-Modell (three.js, lokal gebündelt). Stilisiert nachgebaut aus Grundformen:
// kompaktes SUV, geschlossener Grill mit Ladeklappe, schmales Tagfahrlicht, Radlauf-Verkleidung,
// Farbe "Dark Knight". Türen, Heckklappe und Haube sind eigene Teile mit Scharnier.
// Schnittstelle: window.Car3D.update({doors:{fl,fr,rl,rr}, trunk, hood, lights, on, hazard, charging, speed, nodata})
import * as THREE from "three";
import { OrbitControls } from "three/addons/OrbitControls.js";
import { RoomEnvironment } from "three/addons/RoomEnvironment.js";

const host = document.getElementById("car3d");

function webglOk() {
  try {
    const c = document.createElement("canvas");
    return !!(window.WebGLRenderingContext && (c.getContext("webgl2") || c.getContext("webgl")));
  } catch (e) { return false; }
}

if (host && webglOk()) init();

function init() {
  // ------------------------------------------------------------------ Grundgerüst
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: "low-power" });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.05;
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  host.appendChild(renderer.domElement);

  const scene = new THREE.Scene();
  const pmrem = new THREE.PMREMGenerator(renderer);
  scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
  scene.environmentIntensity = 0.75;

  const camera = new THREE.PerspectiveCamera(28, 2, 0.1, 100);
  const HOME = new THREE.Vector3(4.9, 2.2, -5.2);
  camera.position.copy(HOME);
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.target.set(0, 0.62, 0);
  controls.enableDamping = true;
  controls.dampingFactor = 0.08;
  controls.enablePan = false;
  controls.minDistance = 5.2;
  controls.maxDistance = 12;
  controls.minPolarAngle = 0.35;
  controls.maxPolarAngle = 1.48;
  controls.autoRotateSpeed = 0.6;
  controls.update();
  renderer.domElement.addEventListener("dblclick", () => { camera.position.copy(HOME); controls.target.set(0, 0.62, 0); });

  scene.add(new THREE.HemisphereLight(0xbcd6ff, 0x1a1e24, 0.55));
  const key = new THREE.DirectionalLight(0xffffff, 1.6);
  key.position.set(3, 6, -4);
  scene.add(key);
  const rim = new THREE.DirectionalLight(0x7fd8ff, 0.7);
  rim.position.set(-5, 3, 5);
  scene.add(rim);

  // ------------------------------------------------------------------ Materialien
  const paint = new THREE.MeshPhysicalMaterial({ color: 0x474d56, metalness: 0.6, roughness: 0.3, clearcoat: 1, clearcoatRoughness: 0.05, side: THREE.DoubleSide });
  const glass = new THREE.MeshPhysicalMaterial({ color: 0x0a0f15, metalness: 0.3, roughness: 0.05, clearcoat: 1, clearcoatRoughness: 0.02, side: THREE.DoubleSide });
  const black = new THREE.MeshStandardMaterial({ color: 0x101215, roughness: 0.75, metalness: 0.1 });
  const trim = new THREE.MeshStandardMaterial({ color: 0x1c1f24, roughness: 0.55, metalness: 0.2 });
  const tire = new THREE.MeshStandardMaterial({ color: 0x0c0d0f, roughness: 0.9 });
  const rimMat = new THREE.MeshStandardMaterial({ color: 0x8e959f, metalness: 0.85, roughness: 0.3 });
  const rimDark = new THREE.MeshStandardMaterial({ color: 0x2a2e34, metalness: 0.6, roughness: 0.4 });
  const interior = new THREE.MeshStandardMaterial({ color: 0x15110d, roughness: 0.95, emissive: 0xc98a4a, emissiveIntensity: 0, polygonOffset: true, polygonOffsetFactor: -1, side: THREE.DoubleSide });
  const drlMat = new THREE.MeshStandardMaterial({ color: 0x9aa6b4, emissive: 0xeaf6ff, emissiveIntensity: 0 });
  const headMat = new THREE.MeshStandardMaterial({ color: 0x20262e, emissive: 0xdfefff, emissiveIntensity: 0, metalness: 0.5, roughness: 0.2 });
  const tailMat = new THREE.MeshStandardMaterial({ color: 0x3a0608, emissive: 0xff1a22, emissiveIntensity: 0 });
  const amberMat = new THREE.MeshStandardMaterial({ color: 0x4a3008, emissive: 0xffa21a, emissiveIntensity: 0 });
  const portMat = new THREE.MeshPhysicalMaterial({ color: 0x3a3f47, metalness: 0.65, roughness: 0.32, clearcoat: 1, emissive: 0x3fc1e8, emissiveIntensity: 0 });
  const seamMat = new THREE.LineBasicMaterial({ color: 0x07080a, transparent: true, opacity: 0.85 });

  const car = new THREE.Group();
  scene.add(car);

  // ------------------------------------------------------------------ Form (Maße in m)
  // x = nach vorn, y = hoch, z = nach rechts (Fahrerseite links = -z)
  const AX_F = 1.25, AX_R = -1.35, WR = 0.33, ARCH = 0.43;

  // Breite der Karosserie (halbe) abhängig von Position und Höhe: runde Ecken, Schulter, Schweller
  function hw(x, y) {
    let w = 0.9;
    if (x > 1.35) w -= 0.36 * Math.pow((x - 1.35) / 0.78, 2.4);
    if (x < -1.68) w -= 0.17 * Math.pow((-1.68 - x) / 0.45, 2);
    if (y > 0.8) w -= 0.1 * Math.pow((y - 0.8) / 0.24, 2);
    if (y < 0.42) w -= 0.05 * Math.pow((0.42 - y) / 0.14, 2);
    return Math.max(0.3, w);
  }
  // Glaskabine: nach oben eingezogen
  function hwg(x, y) {
    let w = 0.81 - (y - 1.0) * 0.27;
    if (x > 0.45) w -= 0.05 * Math.pow((x - 0.45) / 0.5, 2);
    if (x < -1.55) w -= 0.08 * Math.pow((-1.55 - x) / 0.4, 2);
    return w;
  }

  const smooth = (pts, n) => new THREE.CatmullRomCurve3(pts.map(([x, y]) => new THREE.Vector3(x, y, 0)), false, "centripetal").getPoints(n).map((v) => [v.x, v.y]);
  const arc = (c, from, to) => {
    const out = [];
    for (let i = 0; i <= 16; i++) { const a = Math.PI - (i / 16) * Math.PI; out.push([c + ARCH * Math.cos(a), 0.33 + ARCH * Math.sin(a)]); }
    return out;
  };

  // Seitenprofil Unterbau: vorn unten -> Front -> Haube -> Gürtellinie -> Heck -> Unterkante mit Radläufen
  const topPath = smooth([[1.98, 0.3], [2.08, 0.36], [2.125, 0.48], [2.13, 0.6], [2.1, 0.71], [2.03, 0.8], [1.9, 0.86], [1.6, 0.9], [1.25, 0.94], [0.95, 0.975],
    [0.4, 0.99], [-0.5, 1.005], [-1.4, 1.025], [-1.84, 1.03], [-1.98, 0.995], [-2.06, 0.92], [-2.105, 0.8], [-2.12, 0.62], [-2.115, 0.46], [-2.08, 0.36], [-2.0, 0.31]], 90);
  const profile = [...topPath, [-1.8, 0.31], ...arc(AX_R), [0.8, 0.3], ...arc(AX_F), [1.7, 0.3]];
  const bodyTop = (x) => { // Oberkante (Haube/Gürtel) bei x
    let best = null;
    for (let i = 0; i < topPath.length - 1; i++) {
      const [x0, y0] = topPath[i], [x1, y1] = topPath[i + 1];
      if ((x0 - x) * (x1 - x) <= 0 && y0 > 0.8 && y1 > 0.8 && x0 !== x1) { const y = y0 + (y1 - y0) * (x - x0) / (x1 - x0); best = best == null ? y : Math.max(best, y); }
    }
    return best ?? 0.95;
  };

  function extrudeDeformed(pts, widthFn, mat, bevel = 0.05) {
    const shape = new THREE.Shape(pts.map(([x, y]) => new THREE.Vector2(x, y)));
    const g = new THREE.ExtrudeGeometry(shape, { depth: 2, steps: 1, bevelEnabled: true, bevelThickness: bevel, bevelSize: bevel * 0.8, bevelSegments: 5, curveSegments: 8 });
    g.translate(0, 0, -1);
    const p = g.attributes.position, lim = 1 + bevel;
    for (let i = 0; i < p.count; i++) {
      const x = p.getX(i), y = p.getY(i), z = p.getZ(i);
      p.setZ(i, (z / lim) * widthFn(x, y));
    }
    g.computeVertexNormals();
    return new THREE.Mesh(g, mat);
  }

  car.add(extrudeDeformed(profile, hw, paint, 0.07));

  // Glaskabine und Dach
  const ghPath = smooth([[0.96, 0.95], [0.62, 1.16], [0.1, 1.465], [-0.4, 1.515], [-1.0, 1.525], [-1.42, 1.515], [-1.58, 1.48], [-1.78, 1.27], [-1.92, 1.05], [-1.9, 0.98]], 60);
  car.add(extrudeDeformed([...ghPath, [0.95, 0.95]], hwg, glass, 0.04));
  const ghTop = (x) => {
    for (let i = 0; i < ghPath.length - 1; i++) {
      const [x0, y0] = ghPath[i], [x1, y1] = ghPath[i + 1];
      if ((x0 - x) * (x1 - x) <= 0 && x0 !== x1) return y0 + (y1 - y0) * (x - x0) / (x1 - x0);
    }
    return 1.0;
  };
  // Dach in Wagenfarbe (Glas bleibt rundum sichtbar = "schwebendes" Dach)
  car.add(gridMesh(paint, 16, 8, (u, v) => {
    const x = -1.5 + u * 1.55, y = ghTop(x) + 0.012;
    return [x, y, (v * 2 - 1) * (hwg(x, y) - 0.07)];
  }));
  // Dachreling
  for (const s of [-1, 1]) {
    const pts = []; for (let i = 0; i <= 20; i++) { const x = -1.45 + i * 0.075; const y = ghTop(x) + 0.05; pts.push(new THREE.Vector3(x, y, s * (hwg(x, y) - 0.1))); }
    const rail = new THREE.Mesh(new THREE.TubeGeometry(new THREE.CatmullRomCurve3(pts), 40, 0.018, 6), rimMat);
    car.add(rail);
  }

  // Unterboden, Radhaus-Schatten, Verkleidungen
  const under = new THREE.Mesh(new THREE.BoxGeometry(3.7, 0.22, 1.36), black); under.position.set(-0.05, 0.36, 0); car.add(under);
  for (const [cx] of [[AX_F], [AX_R]]) for (const s of [-1, 1]) {
    const clad = new THREE.Mesh(new THREE.TorusGeometry(ARCH + 0.03, 0.05, 8, 28, Math.PI), trim);
    clad.position.set(cx, 0.33, s * (hw(cx, 0.6) + 0.005)); clad.scale.z = 0.6; car.add(clad);
    const well = new THREE.Mesh(new THREE.CylinderGeometry(ARCH - 0.01, ARCH - 0.01, 0.3, 24, 1, false, 0, Math.PI), black);
    well.rotation.x = Math.PI / 2; well.rotation.y = Math.PI / 2; well.position.set(cx, 0.33, s * 0.72); car.add(well);
  }
  for (const s of [-1, 1]) {
    const sill = new THREE.Mesh(new THREE.BoxGeometry(1.7, 0.08, 0.04), trim); sill.position.set(-0.07, 0.34, s * (hw(0, 0.34) - 0.005)); car.add(sill);
  }
  const fBump = new THREE.Mesh(new THREE.BoxGeometry(0.06, 0.09, 1.0), trim); fBump.position.set(2.1, 0.39, 0); car.add(fBump);
  const rBump = new THREE.Mesh(new THREE.BoxGeometry(0.06, 0.1, 1.15), trim); rBump.position.set(-2.1, 0.4, 0); car.add(rBump);

  // ------------------------------------------------------------------ Räder
  const wheels = [];
  function wheel() {
    const g = new THREE.Group();
    const t = new THREE.Mesh(new THREE.CylinderGeometry(WR, WR, 0.22, 40), tire); t.rotation.x = Math.PI / 2; g.add(t);
    const r = new THREE.Mesh(new THREE.CylinderGeometry(0.235, 0.235, 0.226, 36), rimDark); r.rotation.x = Math.PI / 2; g.add(r);
    // Aero-Felge: Scheibe mit flachen Speichen
    for (let i = 0; i < 5; i++) {
      const sp = new THREE.Mesh(new THREE.BoxGeometry(0.2, 0.055, 0.012), rimMat);
      const a = (i / 5) * Math.PI * 2; sp.position.set(Math.cos(a) * 0.11, Math.sin(a) * 0.11, 0.115); sp.rotation.z = a; g.add(sp);
      const sp2 = sp.clone(); sp2.position.z = -0.115; g.add(sp2);
    }
    const hub = new THREE.Mesh(new THREE.CylinderGeometry(0.045, 0.045, 0.24, 16), rimMat); hub.rotation.x = Math.PI / 2; g.add(hub);
    return g;
  }
  for (const cx of [AX_F, AX_R]) for (const s of [-1, 1]) { const w = wheel(); w.position.set(cx, WR, s * 0.77); car.add(w); wheels.push(w); }

  // ------------------------------------------------------------------ Hilfen für Flächen
  // Gitterfläche, deren Punkte eine Funktion (u,v) -> [x,y,z] liefert
  function gridGeo(nu, nv, fn) {
    const pos = [], idx = [];
    for (let j = 0; j <= nv; j++) for (let i = 0; i <= nu; i++) pos.push(...fn(i / nu, j / nv));
    for (let j = 0; j < nv; j++) for (let i = 0; i < nu; i++) {
      const a = j * (nu + 1) + i, b = a + 1, c = a + nu + 1, d = c + 1;
      idx.push(a, c, b, b, c, d);
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3)); g.setIndex(idx); g.computeVertexNormals();
    return g;
  }
  function gridMesh(mat, nu, nv, fn) { return new THREE.Mesh(gridGeo(nu, nv, fn), mat); }
  function outline(nu, nv, fn) {
    const pts = [];
    for (let i = 0; i <= nu; i++) pts.push(fn(i / nu, 0));
    for (let j = 0; j <= nv; j++) pts.push(fn(1, j / nv));
    for (let i = nu; i >= 0; i--) pts.push(fn(i / nu, 1));
    for (let j = nv; j >= 0; j--) pts.push(fn(0, j / nv));
    return new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts.map((p) => new THREE.Vector3(...p))), seamMat);
  }
  const archTop = (x) => {
    let y = 0.36;
    for (const c of [AX_F, AX_R]) { const dx = Math.abs(x - c); if (dx < ARCH + 0.04) y = Math.max(y, 0.33 + Math.sqrt(Math.max(0, (ARCH + 0.04) ** 2 - dx * dx)) + 0.02); }
    return y;
  };

  // Teil mit Scharnier: Pivot-Gruppe am Drehpunkt, Inhalt in Wagenkoordinaten
  function hinged(px, py, pz) {
    const pivot = new THREE.Group(); pivot.position.set(px, py, pz);
    const inner = new THREE.Group(); inner.position.set(-px, -py, -pz);
    pivot.add(inner); car.add(pivot);
    return { pivot, inner };
  }

  // ------------------------------------------------------------------ Türen
  const doors = {};
  function makeDoor(id, xFront, xRear, side) {
    const zh = hw(xFront, 0.7) + 0.006;
    const h = hinged(xFront, 0, side * zh);
    const panelFn = (u, v) => { const x = xFront + (xRear - xFront) * u; const yb = Math.max(0.4, archTop(x)); const y = yb + (0.975 - yb) * v; return [x, y, side * (hw(x, y) + 0.006)]; };
    const winTop = (x) => Math.max(1.0, ghTop(x) - 0.055);
    const winFn = (u, v) => { const x = xFront + (xRear - xFront) * u; const y = 0.985 + (winTop(x) - 0.985) * v; return [x, y, side * (hwg(x, y) + 0.008)]; };
    h.inner.add(gridMesh(paint, 14, 10, panelFn), outline(14, 10, panelFn));
    h.inner.add(gridMesh(glass, 14, 6, winFn), outline(14, 6, winFn));
    // Öffnung dahinter (Innenraum mit Licht), nur sichtbar wenn offen
    const ap = new THREE.Group();
    ap.add(gridMesh(interior, 14, 10, (u, v) => { const p = panelFn(u, v); p[2] -= side * 0.003; return p; }));
    ap.add(gridMesh(interior, 14, 6, (u, v) => { const p = winFn(u, v); p[2] -= side * 0.004; return p; }));
    ap.visible = false; car.add(ap);
    doors[id] = { pivot: h.pivot, ap, side, cur: 0, target: 0 };
    return h;
  }
  const fl = makeDoor("fl", 0.86, -0.14, -1), fr = makeDoor("fr", 0.86, -0.14, 1);
  makeDoor("rl", -0.16, -0.98, -1); makeDoor("rr", -0.16, -0.98, 1);
  // Außenspiegel (an der Vordertür) mit Blinker
  const hazards = [];
  for (const [h, s] of [[fl, -1], [fr, 1]]) {
    const m = new THREE.Mesh(new THREE.SphereGeometry(0.1, 20, 12), paint); m.scale.set(1.0, 0.62, 1.25); m.position.set(0.7, 1.06, s * 1.0); h.inner.add(m);
    const arm = new THREE.Mesh(new THREE.BoxGeometry(0.1, 0.04, 0.12), black); arm.position.set(0.72, 1.02, s * 0.9); h.inner.add(arm);
    const bl = new THREE.Mesh(new THREE.BoxGeometry(0.05, 0.018, 0.16), amberMat); bl.position.set(0.79, 1.05, s * 1.02); h.inner.add(bl); hazards.push(bl);
  }

  // ------------------------------------------------------------------ Haube und Heckklappe
  const hoodX0 = 0.97, hoodX1 = 1.95;
  const hoodH = hinged(hoodX0, bodyTop(hoodX0), 0);
  const hoodFn = (u, v) => { const x = hoodX0 + (hoodX1 - hoodX0) * u; const y = bodyTop(x) + 0.008; return [x, y, (v * 2 - 1) * (hw(x, y) - 0.02)]; };
  hoodH.inner.add(gridMesh(paint, 16, 12, hoodFn), outline(16, 12, hoodFn));
  const hoodAp = gridMesh(interior, 16, 12, (u, v) => { const p = hoodFn(u, v); p[1] -= 0.004; return p; }); hoodAp.visible = false; car.add(hoodAp);
  const hood = { pivot: hoodH.pivot, ap: hoodAp, cur: 0, target: 0 };

  const tgPath = [[-1.555, 1.49], [-1.78, 1.27], [-1.93, 1.05], [-2.0, 0.995], [-2.06, 0.92], [-2.1, 0.8]];
  const tgAt = (t) => { const n = tgPath.length - 1, f = Math.min(n - 1e-6, t * n), i = Math.floor(f), k = f - i; const [x0, y0] = tgPath[i], [x1, y1] = tgPath[i + 1]; return [x0 + (x1 - x0) * k, y0 + (y1 - y0) * k]; };
  const tgH = hinged(-1.555, 1.5, 0);
  const tgGlassFn = (u, v) => { const [x, y] = tgAt(u * 0.4); return [x - 0.012, y + 0.004, (v * 2 - 1) * (hwg(x, y) - 0.07)]; };
  const tgPanelFn = (u, v) => { const [x, y] = tgAt(0.4 + u * 0.6); return [x - 0.01, y, (v * 2 - 1) * (hw(x, y) - 0.12)]; };
  tgH.inner.add(gridMesh(glass, 8, 10, tgGlassFn), gridMesh(paint, 8, 10, tgPanelFn), outline(8, 10, tgPanelFn));
  const tgAp = new THREE.Group();
  tgAp.add(gridMesh(interior, 8, 10, (u, v) => { const p = tgGlassFn(u, v); p[0] += 0.006; return p; }), gridMesh(interior, 8, 10, (u, v) => { const p = tgPanelFn(u, v); p[0] += 0.006; return p; }));
  tgAp.visible = false; car.add(tgAp);
  const trunk = { pivot: tgH.pivot, ap: tgAp, cur: 0, target: 0 };
  // Rücklicht oben an der Heckklappe (geht mit hoch)
  const tails = [];
  for (const s of [-1, 1]) {
    const tl = new THREE.Mesh(new THREE.BoxGeometry(0.03, 0.03, 0.32), tailMat); tl.position.set(-2.035, 0.965, s * 0.5); tl.rotation.y = s * 0.35; tgH.inner.add(tl); tails.push(tl);
    const low = new THREE.Mesh(new THREE.BoxGeometry(0.03, 0.07, 0.2), tailMat); low.position.set(-2.125, 0.56, s * 0.56); low.rotation.y = s * 0.45; car.add(low); tails.push(low);
    const ra = new THREE.Mesh(new THREE.BoxGeometry(0.03, 0.035, 0.08), amberMat); ra.position.set(-2.12, 0.66, s * 0.6); ra.rotation.y = s * 0.45; car.add(ra); hazards.push(ra);
  }

  // ------------------------------------------------------------------ Front
  const drls = [], heads = [];
  for (const s of [-1, 1]) {
    const d = new THREE.Mesh(new THREE.BoxGeometry(0.03, 0.022, 0.34), drlMat); d.position.set(2.0, 0.84, s * 0.5); d.rotation.y = -s * 0.45; d.rotation.z = 0.35; car.add(d); drls.push(d);
    const housing = new THREE.Mesh(new THREE.BoxGeometry(0.05, 0.13, 0.24), trim); housing.position.set(2.115, 0.6, s * 0.52); housing.rotation.y = -s * 0.5; car.add(housing);
    const lens = new THREE.Mesh(new THREE.BoxGeometry(0.02, 0.07, 0.17), headMat); lens.position.set(2.14, 0.6, s * 0.52); lens.rotation.y = -s * 0.5; car.add(lens); heads.push(lens);
    const fa = new THREE.Mesh(new THREE.BoxGeometry(0.03, 0.03, 0.1), amberMat); fa.position.set(2.1, 0.7, s * 0.6); fa.rotation.y = -s * 0.55; car.add(fa); hazards.push(fa);
  }
  // geschlossener Grill mit feinen Rippen und Ladeklappe (links vorn)
  for (let i = 0; i < 6; i++) { const r = new THREE.Mesh(new THREE.BoxGeometry(0.012, 0.008, 0.6), trim); r.position.set(2.137, 0.52 + i * 0.03, 0); car.add(r); }
  const port = new THREE.Mesh(new THREE.BoxGeometry(0.03, 0.13, 0.2), portMat); port.position.set(2.135, 0.73, -0.2); car.add(port);

  // ------------------------------------------------------------------ Boden, Licht auf der Straße, Ladekabel
  function radialTex(stops, size = 256) {
    const c = document.createElement("canvas"); c.width = c.height = size;
    const g = c.getContext("2d"), gr = g.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
    stops.forEach(([o, col]) => gr.addColorStop(o, col)); g.fillStyle = gr; g.fillRect(0, 0, size, size);
    const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; return t;
  }
  const floorTex = radialTex([[0, "rgba(63,193,232,0.16)"], [0.45, "rgba(63,193,232,0.05)"], [1, "rgba(63,193,232,0)"]]);
  const floor = new THREE.Mesh(new THREE.PlaneGeometry(11, 11), new THREE.MeshBasicMaterial({ map: floorTex, transparent: true, depthWrite: false }));
  floor.rotation.x = -Math.PI / 2; floor.position.y = 0.001; scene.add(floor);
  // Fahrbahnraster, das bei Fahrt nach hinten läuft
  const gridC = document.createElement("canvas"); gridC.width = gridC.height = 256;
  { const g = gridC.getContext("2d"); g.strokeStyle = "rgba(140,170,200,0.22)"; g.lineWidth = 2; for (let i = 0; i <= 256; i += 64) { g.beginPath(); g.moveTo(i, 0); g.lineTo(i, 256); g.stroke(); g.beginPath(); g.moveTo(0, i); g.lineTo(256, i); g.stroke(); } }
  const gridTex = new THREE.CanvasTexture(gridC); gridTex.wrapS = gridTex.wrapT = THREE.RepeatWrapping; gridTex.repeat.set(6, 6);
  const fade = radialTex([[0, "#fff"], [0.55, "#888"], [1, "#000"]]);
  const road = new THREE.Mesh(new THREE.PlaneGeometry(12, 12), new THREE.MeshBasicMaterial({ map: gridTex, alphaMap: fade, transparent: true, opacity: 0.7, depthWrite: false }));
  road.rotation.x = -Math.PI / 2; road.position.y = 0.002; scene.add(road);
  const shadow = new THREE.Mesh(new THREE.PlaneGeometry(5.0, 2.6), new THREE.MeshBasicMaterial({ map: radialTex([[0, "rgba(0,0,0,0.75)"], [0.6, "rgba(0,0,0,0.45)"], [1, "rgba(0,0,0,0)"]]), transparent: true, depthWrite: false }));
  shadow.rotation.x = -Math.PI / 2; shadow.position.y = 0.004; scene.add(shadow);
  const add = (map, w, h, x, z, color) => {
    const m = new THREE.Mesh(new THREE.PlaneGeometry(w, h), new THREE.MeshBasicMaterial({ map, color, transparent: true, opacity: 0, blending: THREE.AdditiveBlending, depthWrite: false }));
    m.rotation.x = -Math.PI / 2; m.position.set(x, 0.006, z); scene.add(m); return m;
  };
  const pool = radialTex([[0, "rgba(255,255,255,0.9)"], [0.5, "rgba(255,255,255,0.25)"], [1, "rgba(255,255,255,0)"]]);
  const headPool = add(pool, 5.0, 2.6, 4.4, 0, 0xdcecff);
  const tailPool = add(pool, 1.6, 2.4, -2.6, 0, 0xff2a30);
  const chargePool = add(pool, 6, 4.4, 0.2, 0, 0x3fc1e8);
  const hazardPool = add(pool, 6.5, 4.5, 0, 0, 0xffa21a);
  // Ladekabel vom Grill zur Säule seitlich
  const cable = new THREE.Mesh(new THREE.TubeGeometry(new THREE.CatmullRomCurve3([
    new THREE.Vector3(2.16, 0.73, -0.2), new THREE.Vector3(2.45, 0.6, -0.4), new THREE.Vector3(2.7, 0.05, -0.9), new THREE.Vector3(2.9, 0.05, -1.8), new THREE.Vector3(3.2, 0.9, -2.6)]), 60, 0.025, 8), black);
  cable.visible = false; scene.add(cable);

  // ------------------------------------------------------------------ Zustand und Animation
  const state = { lights: 0, on: 0, hazard: 0, charging: 0, speed: 0, nodata: 1 };
  const eased = { lights: 0, on: 0, charging: 0 };
  let userMoved = false;
  controls.addEventListener("start", () => { userMoved = true; });

  window.Car3D = {
    _debug: { camera, controls, setView(az, el = 1.15, dist = 8.6) { userMoved = true; camera.position.set(Math.cos(az) * Math.sin(el) * dist, Math.cos(el) * dist + 0.62, Math.sin(az) * Math.sin(el) * dist); controls.update(); } },
    update(s) {
      for (const k of ["fl", "fr", "rl", "rr"]) doors[k].target = s.doors?.[k] ? 1 : 0;
      trunk.target = s.trunk ? 1 : 0; hood.target = s.hood ? 1 : 0;
      Object.assign(state, { lights: s.lights ? 1 : 0, on: s.on ? 1 : 0, hazard: s.hazard ? 1 : 0, charging: s.charging ? 1 : 0, speed: s.speed || 0, nodata: s.nodata ? 1 : 0 });
    },
  };
  host.classList.add("ready");
  document.getElementById("car")?.classList.add("hidden-2d");

  function resize() {
    const w = host.clientWidth, h = host.clientHeight;
    if (!w || !h) return;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    // schmale Ansicht: etwas weiter weg, damit das ganze Auto ins Bild passt
    camera.fov = w / h < 1.6 ? 36 : 28;
    camera.updateProjectionMatrix();
  }
  new ResizeObserver(resize).observe(host);
  resize();

  let last = performance.now();
  let wheelAngle = 0, roadOff = 0, t = 0;
  function tick() {
    requestAnimationFrame(tick);
    if (document.hidden || !host.offsetParent) return;   // Übersicht nicht sichtbar -> nichts rendern
    const now = performance.now(), dt = Math.min((now - last) / 1000, 0.1); last = now;
    t += dt;
    const ease = (o) => { o.cur += (o.target - o.cur) * Math.min(1, dt * 3.2); return o.cur; };
    for (const d of Object.values(doors)) {
      const e = ease(d); d.pivot.rotation.y = d.side * e * 1.1; d.ap.visible = e > 0.02;
    }
    { const e = ease(hood); hood.pivot.rotation.z = e * 0.7; hood.ap.visible = e > 0.02; }
    { const e = ease(trunk); trunk.pivot.rotation.z = -e * 1.25; trunk.ap.visible = e > 0.02; }
    const anyOpen = Object.values(doors).some((d) => d.cur > 0.02) || trunk.cur > 0.02;
    interior.emissiveIntensity = anyOpen ? 0.28 : 0;

    for (const k of ["lights", "on", "charging"]) eased[k] += (state[k] - eased[k]) * Math.min(1, dt * 4);
    drlMat.emissiveIntensity = 2.4 * Math.max(eased.on, eased.lights);
    headMat.emissiveIntensity = 3 * eased.lights;
    tailMat.emissiveIntensity = 0.6 * eased.on + 2.2 * eased.lights;
    headPool.material.opacity = 0.55 * eased.lights;
    tailPool.material.opacity = 0.35 * eased.lights;
    
    const blink = state.hazard && (t % 0.8) < 0.4 ? 1 : 0;
    amberMat.emissiveIntensity = blink * 3;
    hazardPool.material.opacity = blink * 0.22;
    const pulse = 0.6 + 0.4 * Math.sin(t * 3);
    portMat.emissiveIntensity = eased.charging * 2 * pulse;
    chargePool.material.opacity = eased.charging * 0.35 * pulse;
    cable.visible = state.charging > 0;
    floor.material.opacity = state.nodata ? 0.4 : 1;

    // Fahrt: Räder drehen, Raster läuft nach hinten (gedeckelt, damit es ruhig bleibt)
    const v = Math.min(state.speed, 60) / 3.6;
    wheelAngle -= (v / WR) * dt; wheels.forEach((w) => { w.rotation.z = wheelAngle; });
    roadOff = (roadOff + v * dt / 2) % 1; gridTex.offset.x = roadOff;

    controls.autoRotate = !userMoved && !anyOpen && state.speed < 1 && !state.charging;
    controls.update();
    renderer.render(scene, camera);
  }
  tick();
}
