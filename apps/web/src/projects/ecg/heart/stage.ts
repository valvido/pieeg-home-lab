import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";
import type { Vec3 } from "./vcg";

/**
 * A three.js scene in a box of the page: renderer, camera, mouse control, light, and a
 * loop that calls frame() on every animation frame while the page is open.
 */
export type Stage = {
  scene: THREE.Scene;
  camera: THREE.PerspectiveCamera;
  controls: OrbitControls;
  /** Move the camera to look from a direction (three.js frame), at the same distance. */
  lookFrom(direction: THREE.Vector3): void;
  dispose(): void;
};

export type StageOptions = {
  /** Soft studio reflections and gentler lights, for realistic (wet, glossy) materials. */
  studio?: boolean;
};

export function createStage(el: HTMLElement, frame: (now: number) => void, distance = 6.5, { studio = false }: StageOptions = {}): Stage {
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  renderer.setSize(el.clientWidth, el.clientHeight);
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  el.appendChild(renderer.domElement);

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(35, el.clientWidth / el.clientHeight, 0.1, 100);
  camera.position.set(0, 0.4, distance);

  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  controls.enablePan = false;
  controls.minDistance = distance * 0.45;
  controls.maxDistance = distance * 2;

  let environment: THREE.Texture | null = null;
  if (studio) {
    const pmrem = new THREE.PMREMGenerator(renderer);
    const room = new RoomEnvironment();
    environment = pmrem.fromScene(room, 0.04).texture;
    room.dispose();
    pmrem.dispose();
    scene.environment = environment;
    scene.environmentIntensity = 0.35;
    scene.add(new THREE.HemisphereLight(0xfff1ea, 0x251c2a, 0.45));
    // The lights travel with the camera, so the side you look at is always the lit one,
    // however the heart is turned. Positions are in the camera's frame (it looks down -z);
    // the lights aim at the origin, where the controls turn around.
    scene.add(camera);
    const key = new THREE.DirectionalLight(0xfff3e8, 2.2);
    key.position.set(1.2, 1.6, 2);       // from just above and to the right of the viewer
    camera.add(key);
    const fill = new THREE.DirectionalLight(0xffe0d8, 0.8);
    fill.position.set(-2, -0.6, 1.5);    // softer, from the lower left, to open the shadows
    camera.add(fill);
    const rim = new THREE.DirectionalLight(0xb8c8ff, 0.9);
    rim.position.set(-1, 1.5, -3);       // from behind, to outline the edges
    camera.add(rim);
  } else {
    scene.add(new THREE.HemisphereLight(0xfff4ee, 0x2a2440, 1.1));
    const key = new THREE.DirectionalLight(0xffffff, 2.2);
    key.position.set(3, 4, 5);
    scene.add(key);
    const rim = new THREE.DirectionalLight(0x8fb4ff, 1.2);
    rim.position.set(-4, 1, -4);
    scene.add(rim);
  }

  // Ease the camera to a new direction when a view button is pressed
  let flight: { from: THREE.Vector3; to: THREE.Vector3; t0: number } | null = null;
  const lookFrom = (direction: THREE.Vector3) => {
    const to = direction.clone().normalize().multiplyScalar(camera.position.length());
    flight = { from: camera.position.clone(), to, t0: performance.now() };
  };

  let raf = requestAnimationFrame(function loop(now) {
    if (flight) {
      const u = Math.min(1, (now - flight.t0) / 600);
      const e = u * u * (3 - 2 * u);
      // along the sphere, not through it
      const length = flight.from.length() + (flight.to.length() - flight.from.length()) * e;
      camera.position.copy(flight.from).lerp(flight.to, e).setLength(length);
      if (u === 1) flight = null;
    }
    controls.update();
    frame(now);
    renderer.render(scene, camera);
    raf = requestAnimationFrame(loop);
  });

  const resize = new ResizeObserver(() => {
    const w = el.clientWidth, h = el.clientHeight;
    if (!w || !h) return;
    renderer.setSize(w, h);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
  });
  resize.observe(el);

  return {
    scene,
    camera,
    controls,
    lookFrom,
    dispose() {
      cancelAnimationFrame(raf);
      resize.disconnect();
      controls.dispose();
      scene.traverse((o) => {
        if (o instanceof THREE.Mesh || o instanceof THREE.Line || o instanceof THREE.Sprite) {
          o.geometry.dispose();
          const m = o.material as THREE.Material & { map?: THREE.Texture | null };
          m.map?.dispose();
          m.dispose();
        }
      });
      environment?.dispose();
      renderer.dispose();
      renderer.domElement.remove();
    },
  };
}

/**
 * From the Frank frame of the vector (x left, y feet, z back) to three.js as seen from the
 * front (x to the person's left, which is the viewer's right, y up, z to the front).
 */
export function toScene(v: Vec3, scale: number, out = new THREE.Vector3()) {
  return out.set(v[0] * scale, -v[1] * scale, -v[2] * scale);
}

/** A text label that always faces the camera. */
export function label(text: string, color: string, height = 0.16) {
  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d")!;
  const font = "600 48px ui-sans-serif, system-ui, -apple-system, sans-serif";
  ctx.font = font;
  canvas.width = Math.ceil(ctx.measureText(text).width) + 24;
  canvas.height = 64;
  ctx.font = font;
  ctx.fillStyle = color;
  ctx.textBaseline = "middle";
  ctx.fillText(text, 12, 34);
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  const sprite = new THREE.Sprite(new THREE.SpriteMaterial({ map: texture, depthWrite: false, transparent: true }));
  sprite.scale.set((height * canvas.width) / canvas.height, height, 1);
  return sprite;
}
