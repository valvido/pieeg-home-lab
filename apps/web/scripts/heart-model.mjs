// Converts the downloaded heart model (Heart.fbx) into public/models/heart/heart.bin: one
// indexed mesh in the heart's own frame (see src/projects/ecg/heart/anatomy.ts), 16 MB -> ~0.4 MB.
//
//   node scripts/heart-model.mjs <path>/source/Heart.fbx public/models/heart/heart.bin
//
// The textures are converted separately, for example on macOS:
//   sips -s format jpeg -s formatOptions 85 <...>_BaseColor.png --out public/models/heart/color.jpg
//   sips -s format jpeg -s formatOptions 92 <...>_Normal.png    --out public/models/heart/normal.jpg
//   sips -s format jpeg -s formatOptions 85 -Z 1024 <...>_Roughness.png --out public/models/heart/roughness.jpg
import fs from "node:fs";
globalThis.self = globalThis; globalThis.window = globalThis;
globalThis.document = { createElementNS: () => ({ style: {}, addEventListener(){}, removeEventListener(){} }) };
const web = new URL("..", import.meta.url).pathname;   // apps/web, for three
const { FBXLoader } = await import(web + "/node_modules/three/examples/jsm/loaders/FBXLoader.js");
const { mergeVertices } = await import(web + "/node_modules/three/examples/jsm/utils/BufferGeometryUtils.js");
const THREE = await import(web + "/node_modules/three/build/three.module.js");
console.warn = () => {};
const [src, out] = process.argv.slice(2);
const buf = fs.readFileSync(src);
const obj = new FBXLoader().parse(buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength), "");
obj.updateMatrixWorld(true);
let mesh; obj.traverse((o) => { if (o.isMesh) mesh = o; });
const g = mesh.geometry.clone().applyMatrix4(mesh.matrixWorld);
// quantise uvs and normals before merging so near-equal seam vertices fuse
const merged = mergeVertices(g, 1e-4);
const box = new THREE.Box3().setFromBufferAttribute(merged.attributes.position);
const c = box.getCenter(new THREE.Vector3()), size = box.getSize(new THREE.Vector3());
const unit = 3.0 / Math.max(size.x, size.y, size.z);   // the analysis below was done at this scale
// Into the app's heart frame: the long axis of the ventricles (fitted through the slice centres
// between the apex and the base) onto +y, the apex at y = -1, the AV groove (base) at y = 0.78.
const P0 = new THREE.Vector3(-0.008, -0.5, 0.018), axis = new THREE.Vector3(-0.146, 1, -0.019).normalize();
const R = new THREE.Quaternion().setFromUnitVectors(axis, new THREE.Vector3(0, 1, 0));
const BASE_MODEL_Y = 0.45;
const n = merged.attributes.position.count, idx = merged.index.array;
const P = merged.attributes.position, N = merged.attributes.normal, U = merged.attributes.uv;
const q = new THREE.Vector3(), tmp = [];
let apex = Infinity;
for (let i = 0; i < n; i++) {
  q.set((P.getX(i) - c.x) * unit, (P.getY(i) - c.y) * unit, (P.getZ(i) - c.z) * unit).sub(P0).applyQuaternion(R);
  tmp.push(q.x, q.y, q.z); apex = Math.min(apex, q.y);
}
const baseQ = new THREE.Vector3(-0.146 * (BASE_MODEL_Y - P0.y), BASE_MODEL_Y - P0.y, -0.019 * (BASE_MODEL_Y - P0.y)).applyQuaternion(R).y;
const scale = 1.78 / (baseQ - apex);
console.log("vertices", n, "triangles", idx.length / 3, "scale", scale.toFixed(3));
const pos = new Float32Array(n * 3), nor = new Int8Array(n * 4), uv = new Uint16Array(n * 2);
for (let i = 0; i < n; i++) {
  pos[i*3] = tmp[i*3] * scale; pos[i*3+1] = (tmp[i*3+1] - apex) * scale - 1; pos[i*3+2] = tmp[i*3+2] * scale;
  const v = new THREE.Vector3(N.getX(i), N.getY(i), N.getZ(i)).normalize().applyQuaternion(R);
  nor[i*4] = Math.round(v.x * 127); nor[i*4+1] = Math.round(v.y * 127); nor[i*4+2] = Math.round(v.z * 127);
  uv[i*2] = Math.round(Math.min(1, Math.max(0, U.getX(i))) * 65535); uv[i*2+1] = Math.round(Math.min(1, Math.max(0, U.getY(i))) * 65535);
}
const yb = [Infinity, -Infinity]; for (let i = 0; i < n; i++) { yb[0] = Math.min(yb[0], pos[i*3+1]); yb[1] = Math.max(yb[1], pos[i*3+1]); }
console.log("heart-frame y range", yb.map((v) => v.toFixed(2)));
const index = n < 65536 ? new Uint16Array(idx) : new Uint32Array(idx);
const header = new Uint32Array([0x54524548, n, index.length, index.BYTES_PER_ELEMENT]); // "HERT"
const parts = [header, pos, nor, uv, index].map((a) => Buffer.from(a.buffer, a.byteOffset, a.byteLength));
fs.writeFileSync(out, Buffer.concat(parts));
console.log("wrote", out, fs.statSync(out).size, "bytes");
