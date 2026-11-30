import * as THREE from "three";

/**
 * A sculpted, textured heart (public/models/heart, converted from an FBX by
 * scripts/heart-model.mjs). It is the same for everyone; only when it moves and where the
 * electrical wave is comes from the recording (see HeartState).
 *
 * The model has no rig and no labelled parts, so the motion is a smooth field over space:
 * below the AV groove the ventricles shorten, squeeze and twist; above it the atria squeeze
 * and swell; the great vessels ride up and down with the base. Being smooth over space, it
 * never tears the surface.
 *
 * The heart's own frame: +y from the apex to the base, +x to the person's left, +z to the
 * front. The converted model is already in it (apex at y = -1, AV groove at y = 0.78).
 * heartToBody() turns it as it sits in the chest.
 */

/** What to show, all from Phase in vcg.ts. */
export type HeartState = {
  atria: number;          // contraction 0 relaxed to 1
  ventricles: number;
  pFront: number;         // progress of the P wave over the atria, 0 to 1
  qrsFront: number;       // the QRS over the ventricles
  tFront: number;         // the T wave: the ventricles recover
};

export const RESTING: HeartState = { atria: 0, ventricles: 0, pFront: -1, qrsFront: -1, tFront: -1 };

const APEX_Y = -1;
const BASE_Y = 0.78;       // the AV groove
const VESSELS_Y = 1.32;    // above this, the great vessels leave the heart
const SHORTENING = 0.09;   // the base moves towards the apex by this part of the length
const SQUEEZE = 0.12;      // the walls move in by this part of the radius
const TWIST = 0.14;        // rad between apex and base at full contraction
const ATRIAL_SQUEEZE = 0.1;
const ATRIAL_FILL = 0.05;  // the atria swell while the ventricles contract and their valves are shut

// The light of the electrical wave
const FRONT = new THREE.Color(1.0, 0.78, 0.3);      // the depolarisation wave itself
const ACTIVE = new THREE.Color(0.12, 0.03, 0.01);   // muscle that is depolarised
const RECOVER = new THREE.Color(0.18, 0.45, 0.85);  // the repolarisation wave (T)

const ANTERIOR_GROOVE = 1.3;      // between the ventricles, in front
const POSTERIOR_GROOVE = -2.15;
const SINUS = new THREE.Vector3(-0.32, 1.08, 0.15);   // the sinus node, where the SVC meets the right atrium

/** Where a pacing lead's tip sits, in the heart's own frame. */
export type LeadSite = "lbb" | "his" | "rv" | "biv" | "septum";
const LEAD_TIP: Record<LeadSite, THREE.Vector3> = {
  rv: new THREE.Vector3(-0.3, -0.72, 0.38),      // tip of the right ventricle, near the apex
  septum: new THREE.Vector3(-0.08, 0.15, 0.32),  // the right side of the septum, below the valve
  lbb: new THREE.Vector3(-0.08, 0.15, 0.32),
  his: new THREE.Vector3(-0.15, 0.62, 0.3),      // just below the tricuspid valve, at the His bundle
  biv: new THREE.Vector3(-0.3, -0.72, 0.38),
};
const LV_LATERAL = new THREE.Vector3(0.62, -0.15, -0.1);   // the second lead of a biventricular device
// The lead runs in through the superior vena cava and the right atrium
const LEAD_ENTRY = [new THREE.Vector3(-0.32, 1.75, 0.12), new THREE.Vector3(-0.36, 1.1, 0.2), new THREE.Vector3(-0.42, 0.75, 0.32)];

/** The rotation from the heart's frame into the body as three.js shows it (x left, y up, z front). */
export function heartToBody(): THREE.Euler {
  // The apex points to the left, to the feet and to the front: tip it forward, then turn it left.
  return new THREE.Euler(THREE.MathUtils.degToRad(-25), 0, THREE.MathUtils.degToRad(40), "ZYX");
}

const wrap = (a: number) => Math.atan2(Math.sin(a), Math.cos(a));
const bump = (d: number, w: number) => Math.exp(-((d / w) ** 2));
const smooth = (a: number, b: number, x: number) => {
  const u = Math.max(0, Math.min(1, (x - a) / (b - a)));
  return u * u * (3 - 2 * u);
};

/** Where a point of the ventricles is at contraction c. */
function contractVentricles(x: number, y: number, z: number, c: number, out: THREE.Vector3) {
  const s = Math.min(1, Math.max(0, (y - APEX_Y) / (BASE_Y - APEX_Y)));
  const squeeze = 1 - SQUEEZE * c * (0.35 + 0.65 * Math.sin(Math.PI * s * 0.85));
  const twist = TWIST * c * (0.5 - s);
  const cos = Math.cos(twist), sin = Math.sin(twist);
  return out.set((x * cos - z * sin) * squeeze, APEX_Y + (y - APEX_Y) * (1 - SHORTENING * c), (x * sin + z * cos) * squeeze);
}

/** How far a point at height y comes down at contraction c, with the base. */
const baseDrop = (y: number, c: number) => -(y - APEX_Y) * SHORTENING * c;

// ---- Loading: the mesh and its textures, once for every heart on the page ----

type ModelData = {
  geometry: THREE.BufferGeometry;
  maps: { color: THREE.Texture; normal: THREE.Texture; roughness: THREE.Texture };
};

let loading: Promise<ModelData> | null = null;

function loadModel(): Promise<ModelData> {
  if (loading) return loading;
  const dir = `${import.meta.env.BASE_URL}models/heart/`;
  const textures = new THREE.TextureLoader();
  const texture = async (name: string, srgb: boolean) => {
    const t = await textures.loadAsync(dir + name);
    if (srgb) t.colorSpace = THREE.SRGBColorSpace;
    t.anisotropy = 8;
    return t;
  };
  loading = Promise.all([
    fetch(dir + "heart.bin").then((r) => {
      if (!r.ok) throw new Error(`heart.bin: ${r.status}`);
      return r.arrayBuffer();
    }),
    texture("color.jpg", true),
    texture("normal.jpg", false),
    texture("roughness.jpg", false),
  ]).then(([buffer, color, normal, roughness]) => ({ geometry: parseMesh(buffer), maps: { color, normal, roughness } }));
  loading.catch(() => { loading = null; });   // let a later page try again
  return loading;
}

/** heart.bin: "HERT", vertex count, index count, index bytes; positions f32, normals i8x4, uvs u16x2, index. */
function parseMesh(buffer: ArrayBuffer): THREE.BufferGeometry {
  const [magic, n, ni, ib] = new Uint32Array(buffer, 0, 4);
  if (magic !== 0x54524548) throw new Error("heart.bin: not a heart mesh");
  let o = 16;
  const position = new Float32Array(buffer, o, n * 3); o += n * 12;
  const normal = new Int8Array(buffer, o, n * 4); o += n * 4;
  const uv = new Uint16Array(buffer, o, n * 2); o += n * 4;
  const index = ib === 2 ? new Uint16Array(buffer, o, ni) : new Uint32Array(buffer, o, ni);
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.BufferAttribute(position, 3));
  // normals as floats: they are rewritten while the heart moves
  const nf = new Float32Array(n * 3);
  for (let i = 0; i < n; i++) {
    const x = normal[i * 4], y = normal[i * 4 + 1], z = normal[i * 4 + 2];
    const l = Math.hypot(x, y, z) || 1;
    nf[i * 3] = x / l; nf[i * 3 + 1] = y / l; nf[i * 3 + 2] = z / l;
  }
  g.setAttribute("normal", new THREE.BufferAttribute(nf, 3));
  g.setAttribute("uv", new THREE.BufferAttribute(uv, 2, true));
  g.setIndex(new THREE.BufferAttribute(index, 1));
  return g;
}

// ---- The heart ----

/**
 * The material. glowing: the per-vertex colour "glow" is added as light the muscle gives
 * off, for the electrical wave.
 */
function material(maps: ModelData["maps"], ghost: boolean) {
  if (ghost) {
    return new THREE.MeshStandardMaterial({
      map: maps.color,
      roughness: 0.6,
      transparent: true,
      opacity: 0.18,
      depthWrite: false,
      side: THREE.DoubleSide,
    });
  }
  const m = new THREE.MeshPhysicalMaterial({
    map: maps.color,
    normalMap: maps.normal,
    roughnessMap: maps.roughness,
    roughness: 1,
    metalness: 0,
    // a hint of the moist epicardium, soft rather than glossy
    clearcoat: 0.12,
    clearcoatRoughness: 0.5,
  });
  m.onBeforeCompile = (shader) => {
    shader.vertexShader = "attribute vec3 glow;\nvarying vec3 vGlow;\n" +
      shader.vertexShader.replace("#include <begin_vertex>", "#include <begin_vertex>\nvGlow = glow;");
    shader.fragmentShader = "varying vec3 vGlow;\n" +
      shader.fragmentShader.replace("#include <emissivemap_fragment>",
        "#include <emissivemap_fragment>\ntotalEmissiveRadiance += vGlow;");
  };
  return m;
}

export type HeartModel = {
  group: THREE.Group;
  /** Resolves once the mesh and its textures are in the group. */
  ready: Promise<void>;
  update(state: HeartState): void;
  /**
   * A pacemaker lead at this site, or none. The activation then starts at its tip: through the
   * heart's own wiring with His or left bundle pacing (the usual order), slowly through the
   * muscle and out of step from the tip of the right ventricle.
   */
  setPacing(site: LeadSite | null): void;
  dispose(): void;
};

/** ghost: see-through and without the electrical light, to sit behind the vector loops. */
export function createHeart({ ghost = false } = {}): HeartModel {
  const group = new THREE.Group();
  const inner = new THREE.Group();     // in the heart's own frame
  inner.position.y = 0.05;
  group.add(inner);
  group.rotation.copy(heartToBody());
  group.updateMatrixWorld(true);

  let disposed = false;
  let heart: ReturnType<typeof build> | null = null;
  let last: HeartState = { ...RESTING };
  let site: LeadSite | null = null;
  let lead: THREE.Mesh | null = null;

  const ready = loadModel().then((data) => {
    if (disposed) return;
    heart = build(data, ghost);
    inner.add(heart.mesh);
    heart.setOrder(site);
    heart.update(last);
  });
  ready.catch((e) => console.error("The heart model did not load:", e));

  return {
    group,
    ready,
    update(state) {
      last = state;
      heart?.update(state);
    },
    setPacing(next) {
      if (next === site) return;
      site = next;
      heart?.setOrder(site);
      if (lead) {
        inner.remove(lead);
        lead.geometry.dispose();
        (lead.material as THREE.Material).dispose();
        lead = null;
      }
      if (site && !ghost) {
        const tips = site === "biv" ? [LEAD_TIP.rv, LV_LATERAL] : [LEAD_TIP[site]];
        const group = new THREE.Group();
        const material = new THREE.MeshStandardMaterial({ color: 0xd9dde6, roughness: 0.35, metalness: 0.6 });
        for (const tip of tips) {
          const curve = new THREE.CatmullRomCurve3([...LEAD_ENTRY, tip.clone().multiplyScalar(0.97)]);
          group.add(new THREE.Mesh(new THREE.TubeGeometry(curve, 48, 0.018, 8, false), material));
          const ball = new THREE.Mesh(new THREE.SphereGeometry(0.035, 12, 8), material);
          ball.position.copy(tip);
          group.add(ball);
        }
        lead = group as unknown as THREE.Mesh;
        inner.add(group);
      }
      heart?.update(last);
    },
    dispose() {
      disposed = true;
      if (heart) {
        heart.mesh.geometry.dispose();
        (heart.mesh.material as THREE.Material).dispose();   // the textures are shared: kept
        inner.remove(heart.mesh);
      }
    },
  };
}

function build(data: ModelData, ghost: boolean) {
  const geometry = data.geometry.clone();
  const mesh = new THREE.Mesh(geometry, material(data.maps, ghost));
  if (ghost) mesh.renderOrder = 1;

  const pos = geometry.attributes.position as THREE.BufferAttribute;
  const nor = geometry.attributes.normal as THREE.BufferAttribute;
  const index = geometry.index!.array;
  const n = pos.count;
  const rest = (pos.array as Float32Array).slice();
  const restNormal = (nor.array as Float32Array).slice();

  // --- Per vertex, at rest: which part it belongs to and when its wave reaches it ---
  const wV = new Float32Array(n);      // ventricles
  const wVes = new Float32Array(n);    // great vessels (of what is not ventricle)
  const wA = new Float32Array(n);      // atria: what glows with the P wave
  const orderV = new Float32Array(n);
  const orderA = new Float32Array(n);
  const atrialCentre = new THREE.Vector3();
  let atrialMass = 0;
  const p = new THREE.Vector3();
  for (let i = 0; i < n; i++) {
    p.fromArray(rest, i * 3);
    const s = (p.y - APEX_Y) / (BASE_Y - APEX_Y);
    wV[i] = 1 - smooth(0.9, 1.1, s);
    wVes[i] = smooth(VESSELS_Y - 0.1, VESSELS_Y + 0.1, p.y);
    wA[i] = (1 - wV[i]) * (1 - wVes[i]);
    // Activation: the septum and the apex first, the free walls next, the base last. Recovery
    // runs the other way round, which is why the T wave points the same way as the QRS.
    const az = Math.atan2(p.z / 0.88, p.x);
    const septum = Math.max(bump(wrap(az - ANTERIOR_GROOVE), 0.6), bump(wrap(az - POSTERIOR_GROOVE), 0.6));
    orderV[i] = Math.min(1, 0.08 + 0.62 * Math.pow(Math.max(0, s), 1.3) + 0.3 * (1 - septum));
    // The P wave spreads from the sinus node over both atria
    orderA[i] = Math.min(1, p.distanceTo(SINUS) / 1.25);
    atrialCentre.addScaledVector(p, wA[i]);
    atrialMass += wA[i];
  }
  atrialCentre.divideScalar(Math.max(atrialMass, 1e-6));
  const ownOrder = orderV.slice();

  /** The activation order of the ventricles: the heart's own, or from a pacing lead's tip. */
  function setOrder(site: LeadSite | null) {
    if (!site || site === "his" || site === "lbb" || site === "septum") {
      orderV.set(ownOrder);   // through the heart's own wiring: the usual, fast order
      return;
    }
    const tips = site === "biv" ? [LEAD_TIP.rv, LV_LATERAL] : [LEAD_TIP[site]];
    let far = 1e-6;
    const d = new Float32Array(n);
    for (let i = 0; i < n; i++) {
      p.fromArray(rest, i * 3);
      d[i] = Math.min(...tips.map((t) => p.distanceTo(t)));
      if (wV[i] > 0.5) far = Math.max(far, d[i]);
    }
    // muscle to muscle, cell by cell: a wave spreading from the tip, the far wall last
    for (let i = 0; i < n; i++) orderV[i] = Math.min(1, d[i] / far);
  }

  // --- Normals while moving: the model's own normals, turned by how the smooth surface turns ---
  // Vertices split at UV seams share one smooth normal, so the seams stay closed.
  const weld = new Uint32Array(n);
  {
    const ids = new Map<string, number>();
    for (let i = 0; i < n; i++) {
      const key = `${Math.round(rest[i * 3] * 1e4)},${Math.round(rest[i * 3 + 1] * 1e4)},${Math.round(rest[i * 3 + 2] * 1e4)}`;
      let id = ids.get(key);
      if (id === undefined) ids.set(key, (id = ids.size));
      weld[i] = id;
    }
  }
  const groups = Math.max(...weld) + 1;
  const acc = new Float32Array(groups * 3);
  const smoothNormals = (a: Float32Array, out: Float32Array) => {
    acc.fill(0);
    for (let t = 0; t < index.length; t += 3) {
      const i0 = index[t] * 3, i1 = index[t + 1] * 3, i2 = index[t + 2] * 3;
      const ux = a[i1] - a[i0], uy = a[i1 + 1] - a[i0 + 1], uz = a[i1 + 2] - a[i0 + 2];
      const vx = a[i2] - a[i0], vy = a[i2 + 1] - a[i0 + 1], vz = a[i2 + 2] - a[i0 + 2];
      const nx = uy * vz - uz * vy, ny = uz * vx - ux * vz, nz = ux * vy - uy * vx;
      let g = weld[index[t]] * 3;
      acc[g] += nx; acc[g + 1] += ny; acc[g + 2] += nz;
      g = weld[index[t + 1]] * 3;
      acc[g] += nx; acc[g + 1] += ny; acc[g + 2] += nz;
      g = weld[index[t + 2]] * 3;
      acc[g] += nx; acc[g + 1] += ny; acc[g + 2] += nz;
    }
    for (let i = 0; i < n; i++) {
      const g = weld[i] * 3;
      const l = Math.hypot(acc[g], acc[g + 1], acc[g + 2]) || 1;
      out[i * 3] = acc[g] / l; out[i * 3 + 1] = acc[g + 1] / l; out[i * 3 + 2] = acc[g + 2] / l;
    }
  };
  const smoothRest = new Float32Array(n * 3);
  smoothNormals(rest, smoothRest);
  const smoothNow = new Float32Array(n * 3);

  const glow = ghost ? null : new THREE.BufferAttribute(new Float32Array(n * 3), 3);
  if (glow) geometry.setAttribute("glow", glow);

  const q = new THREE.Vector3(), color = new THREE.Color();
  const add = (c: THREE.Color, w: number) => {
    color.r += c.r * w; color.g += c.g * w; color.b += c.b * w;
  };
  /** Light of the electrical wave at one vertex: front, depolarised muscle and the recovery wave. */
  const light = (o: number, front: number, recovery: number, width: number, w: number) => {
    if (w < 1e-3) return;
    if (front >= -0.3 && front <= 1.6) add(FRONT, 0.85 * w * bump(o - front, width));
    // depolarised from when the front passed until the recovery wave passes (in reverse order)
    if (front > o && !(recovery > 1 - o)) add(ACTIVE, w);
    if (recovery >= -0.3 && recovery <= 1.6) add(RECOVER, 0.45 * w * bump(1 - o - recovery, width * 1.6));
  };

  function update(state: HeartState) {
    const c = state.ventricles;
    const k = 1 - ATRIAL_SQUEEZE * state.atria + ATRIAL_FILL * c;
    const atrialDrop = baseDrop(atrialCentre.y, c) * 0.9;
    const vesselDrop = baseDrop(BASE_Y, c) * 0.55;
    const a = pos.array as Float32Array;
    for (let i = 0; i < n; i++) {
      const x = rest[i * 3], y = rest[i * 3 + 1], z = rest[i * 3 + 2];
      let ox = 0, oy = 0, oz = 0;
      const v = wV[i];
      if (v > 1e-4) {
        contractVentricles(x, y, z, c, q);
        ox += v * q.x; oy += v * q.y; oz += v * q.z;
      }
      const upper = 1 - v;
      if (upper > 1e-4) {
        // atria squeeze about their centre and come down with the base; the vessels only come down
        const ves = wVes[i];
        const ax = atrialCentre.x + (x - atrialCentre.x) * k;
        const ay = atrialCentre.y + (y - atrialCentre.y) * k + atrialDrop;
        const az = atrialCentre.z + (z - atrialCentre.z) * k;
        ox += upper * ((1 - ves) * ax + ves * x);
        oy += upper * ((1 - ves) * ay + ves * (y + vesselDrop));
        oz += upper * ((1 - ves) * az + ves * z);
      }
      a[i * 3] = ox; a[i * 3 + 1] = oy; a[i * 3 + 2] = oz;
    }
    pos.needsUpdate = true;

    smoothNormals(a, smoothNow);
    const nn = nor.array as Float32Array;
    for (let i = 0; i < n * 3; i += 3) {
      const x = restNormal[i] + smoothNow[i] - smoothRest[i];
      const y = restNormal[i + 1] + smoothNow[i + 1] - smoothRest[i + 1];
      const z = restNormal[i + 2] + smoothNow[i + 2] - smoothRest[i + 2];
      const l = Math.hypot(x, y, z) || 1;
      nn[i] = x / l; nn[i + 1] = y / l; nn[i + 2] = z / l;
    }
    nor.needsUpdate = true;
    geometry.computeBoundingSphere();

    if (!glow) return;
    const g = glow.array as Float32Array;
    for (let i = 0; i < n; i++) {
      color.setRGB(0, 0, 0);
      light(orderV[i], state.qrsFront, state.tFront, 0.1, wV[i]);
      // The atria recover during the QRS, hidden in it on the ECG
      light(orderA[i], state.pFront, state.qrsFront, 0.14, wA[i]);
      g[i * 3] = color.r; g[i * 3 + 1] = color.g; g[i * 3 + 2] = color.b;
    }
    glow.needsUpdate = true;
  }

  return { mesh, update, setOrder };
}
