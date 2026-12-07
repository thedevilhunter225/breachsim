/**
 * The landing-page hero scene.
 *
 * The BreachSim shield is rebuilt in 3D from the logo's own outline: two plates
 * split by a glowing breach bolt. A tilted belt of nodes orbits it, standing in for a
 * company's employees. Simulated lures fly in from outside and land on a node, which
 * flashes teal when the lure is reported or red when it is clicked.
 *
 * Everything here is plain three.js, created and torn down imperatively, so React owns
 * only the element the canvas is mounted in.
 */
import {
  AdditiveBlending,
  BufferAttribute,
  BufferGeometry,
  Color,
  CurvePath,
  CylinderGeometry,
  DirectionalLight,
  DoubleSide,
  ExtrudeGeometry,
  Group,
  HalfFloatType,
  Line,
  LineBasicMaterial,
  LineCurve3,
  LineLoop,
  LineSegments,
  Mesh,
  MeshPhysicalMaterial,
  MeshStandardMaterial,
  NeutralToneMapping,
  PerspectiveCamera,
  PlaneGeometry,
  PMREMGenerator,
  PointLight,
  Points,
  Quaternion,
  Scene,
  ShaderMaterial,
  Shape,
  TorusGeometry,
  TubeGeometry,
  UnsignedByteType,
  Vector2,
  Vector3,
  WebGLRenderer,
  WebGLRenderTarget,
} from "three";
import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";
import { EffectComposer } from "three/addons/postprocessing/EffectComposer.js";
import { OutputPass } from "three/addons/postprocessing/OutputPass.js";
import { RenderPass } from "three/addons/postprocessing/RenderPass.js";
import { UnrealBloomPass } from "three/addons/postprocessing/UnrealBloomPass.js";

export type SceneEventKind = "reported" | "clicked" | "delivered";

export type SceneEvent = {
  kind: SceneEventKind;
  employee: string;
  department: string;
  lure: string;
  seconds: number;
};

export type BreachSceneOptions = {
  /** Element the canvas is appended to. It should fill the hero. */
  container: HTMLElement;
  /** Element marking where the shield should sit; the scene centres itself on it. */
  focus?: HTMLElement | null;
  reducedMotion: boolean;
  onReady?: () => void;
  onError?: () => void;
  onEvent?: (event: SceneEvent) => void;
};

export type BreachScene = {
  setActive(active: boolean): void;
  setScroll(progress: number): void;
  dispose(): void;
};

const DEPARTMENTS = ["Finance", "People", "Sales", "Operations", "Legal", "Engineering", "Support", "Procurement"];
const LURES = [
  "Invoice overdue",
  "Payroll update",
  "MFA re-enrolment",
  "Shared contract",
  "Parcel held at depot",
  "Benefits enrolment",
  "Expense claim rejected",
  "Password expiry notice",
];

const PALETTE = {
  clear: 0x02060f,
  node: 0x5d8fd6,
  nodeHot: 0xb4dcff,
  reported: 0x22e6c8,
  clicked: 0xff3d4a,
  lure: 0xcfe6ff,
  path: 0x3d8dff,
  ring: 0x4fa3ff,
  arc: 0x8cc8ff,
  bolt: 0x4ea8ff,
  breach: 0xff2a3a,
  trace: 0x9fd4ff,
  node3: 0xd9eeff,
  halo: 0x1f6fe0,
  pedestal: 0x2b8bff,
  dust: 0x86a9dc,
};

const TAU = Math.PI * 2;
const FOV = 35;
const BASE_CAMERA_Z = 11;
const SHIELD_SCALE = 0.052;
const TRAIL = 16;
const PATH_POINTS = 48;
const RIPPLES = 10;
const LURE_START = 2.8;

const clamp = (value: number, min = 0, max = 1) => Math.min(max, Math.max(min, value));
const lerp = (a: number, b: number, t: number) => a + (b - a) * t;
const damp = (current: number, target: number, lambda: number, dt: number) =>
  lerp(current, target, 1 - Math.exp(-lambda * dt));
const easeOutCubic = (t: number) => 1 - Math.pow(1 - clamp(t), 3);
const range = (min: number, max: number) => min + (max - min) * Math.random();
const gaussian = () => (Math.random() + Math.random() + Math.random() - 1.5) / 1.5;
function pick<T>(items: readonly T[]): T {
  return items[Math.floor(Math.random() * items.length)];
}

/* -------------------------------------------------------------------------- */
/* Logo geometry                                                              */
/* -------------------------------------------------------------------------- */

type Point = readonly [number, number];
type Segment = { to: Point; c1?: Point; c2?: Point };

// The logo is drawn on a 64×64 SVG grid. Shapes are re-centred on the shield and
// flipped to y-up; ExtrudeGeometry corrects the winding the flip reverses.
const ORIGIN: Point = [32, 34.2];

function toLocal([x, y]: Point): [number, number] {
  return [x - ORIGIN[0], ORIGIN[1] - y];
}

const to = (x: number, y: number): Segment => ({ to: [x, y] });

function outline(start: Point, segments: Segment[]): Shape {
  const shape = new Shape();
  shape.moveTo(...toLocal(start));
  for (const segment of segments) {
    const [x, y] = toLocal(segment.to);
    if (segment.c1 && segment.c2) {
      const [ax, ay] = toLocal(segment.c1);
      const [bx, by] = toLocal(segment.c2);
      shape.bezierCurveTo(ax, ay, bx, by, x, y);
    } else {
      shape.lineTo(x, y);
    }
  }
  return shape;
}

function leftPlateShape() {
  return outline([32, 4], [
    to(8, 12),
    to(8, 32),
    { c1: [8, 44.3], c2: [16.6, 55.7], to: [28.4, 60] },
    to(30.3, 46.4),
    to(24.8, 46),
    to(31.2, 35.2),
    to(24.3, 34.1),
    to(32, 25),
  ]);
}

function rightPlateShape() {
  return outline([36, 4], [
    to(36, 20.9),
    to(31.4, 30.5),
    to(38, 31.4),
    to(31.1, 42.8),
    to(36.3, 43.3),
    to(34.4, 64.4),
    { c1: [46.9, 59.6], c2: [56, 47.5], to: [56, 34.6] },
    to(56, 12),
  ]);
}

function boltShape() {
  return outline([33.4, 19.5], [
    to(26.6, 30.9),
    to(32.2, 31.5),
    to(27.1, 41.3),
    to(32.2, 41.8),
    to(30.6, 54.4),
    to(38.7, 38),
    to(33.3, 37.5),
    to(38.9, 27.8),
    to(33.4, 27.1),
    to(34.8, 19.5),
  ]);
}

/** Bakes the logo's linear gradient into vertex colours (positions are still in SVG units). */
function paintGradient(geometry: BufferGeometry, from: Point, toPoint: Point, stops: Array<[number, number]>) {
  const position = geometry.getAttribute("position");
  const colors = new Float32Array(position.count * 3);
  const stopColors = stops.map(([offset, hex]) => ({ offset, color: new Color(hex) }));
  const dx = toPoint[0] - from[0];
  const dy = toPoint[1] - from[1];
  const lengthSq = dx * dx + dy * dy;
  const color = new Color();
  for (let i = 0; i < position.count; i++) {
    const x = position.getX(i) + ORIGIN[0];
    const y = ORIGIN[1] - position.getY(i);
    const t = clamp(((x - from[0]) * dx + (y - from[1]) * dy) / lengthSq);
    let j = 0;
    while (j < stopColors.length - 2 && t > stopColors[j + 1].offset) j++;
    const a = stopColors[j];
    const b = stopColors[j + 1];
    color.copy(a.color).lerp(b.color, clamp((t - a.offset) / Math.max(b.offset - a.offset, 1e-5)));
    color.toArray(colors, i * 3);
  }
  geometry.setAttribute("color", new BufferAttribute(colors, 3));
}

function traceGeometry(points: Point[], z: number, radius: number) {
  const path = new CurvePath<Vector3>();
  for (let i = 0; i < points.length - 1; i++) {
    const [ax, ay] = toLocal(points[i]);
    const [bx, by] = toLocal(points[i + 1]);
    path.add(new LineCurve3(new Vector3(ax, ay, z), new Vector3(bx, by, z)));
  }
  return new TubeGeometry(path, 40, radius, 8, false);
}

/* -------------------------------------------------------------------------- */
/* Shaders                                                                    */
/* -------------------------------------------------------------------------- */

const UV_VERTEX = /* glsl */ `
  varying vec2 vUv;
  void main() {
    vUv = uv;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
  }
`;

const SOFT_POINT_FRAGMENT = /* glsl */ `
  varying vec3 vColor;
  varying float vAlpha;
  void main() {
    float d = length(gl_PointCoord - 0.5) * 2.0;
    if (d > 1.0) discard;
    float core = smoothstep(0.45, 0.0, d);
    float halo = pow(1.0 - d, 2.6) * 0.5;
    gl_FragColor = vec4(vColor, (core + halo) * vAlpha);
  }
`;

const NODE_VERTEX = /* glsl */ `
  uniform float uTime;
  uniform float uScale;
  uniform float uReveal;
  uniform float uMaxSize;
  uniform vec3 uBase;
  uniform vec3 uHot;
  uniform vec3 uReported;
  uniform vec3 uClicked;
  attribute float aSize;
  attribute float aSeed;
  attribute float aOrder;
  attribute float aFlashT;
  attribute float aKind;
  varying vec3 vColor;
  varying float vAlpha;
  void main() {
    vec4 mvPosition = modelViewMatrix * vec4(position, 1.0);
    float since = max(uTime - aFlashT, 0.0);
    float hit = step(0.5, aKind);
    float lasting = hit * (1.0 - step(2.5, aKind));
    float flash = hit * exp(-since * 2.4) * (aKind > 2.5 ? 0.45 : 1.0);
    float memory = lasting * exp(-since * 0.075) * 0.8;
    float twinkle = 0.5 + 0.5 * sin(uTime * (0.6 + aSeed * 1.8) + aSeed * 61.0);
    vec3 base = mix(uBase, uHot, twinkle * 0.4);
    vec3 kindColor = aKind > 2.5 ? uHot : (aKind > 1.5 ? uClicked : uReported);
    float tint = clamp(flash * 1.4 + memory, 0.0, 1.0);
    vColor = mix(base, kindColor, tint);
    float reveal = smoothstep(aOrder, aOrder + 0.12, uReveal * 1.12);
    vAlpha = reveal * (0.32 + 0.38 * twinkle + tint * 0.55 + flash * 1.5);
    float size = aSize * (1.0 + flash * 3.0 + memory * 0.5);
    gl_PointSize = min(size * uScale / max(-mvPosition.z, 0.1), uMaxSize);
    gl_Position = projectionMatrix * mvPosition;
  }
`;

const SPARK_VERTEX = /* glsl */ `
  uniform float uScale;
  uniform float uMaxSize;
  uniform float uOpacity;
  uniform vec3 uColor;
  attribute float aSize;
  attribute float aAlpha;
  varying vec3 vColor;
  varying float vAlpha;
  void main() {
    vec4 mvPosition = modelViewMatrix * vec4(position, 1.0);
    vColor = uColor;
    vAlpha = aAlpha * uOpacity;
    gl_PointSize = min(aSize * uScale / max(-mvPosition.z, 0.1), uMaxSize);
    gl_Position = projectionMatrix * mvPosition;
  }
`;

const DUST_VERTEX = /* glsl */ `
  uniform float uTime;
  uniform float uScale;
  uniform float uMaxSize;
  uniform float uOpacity;
  uniform vec3 uColor;
  attribute float aSize;
  attribute float aSeed;
  varying vec3 vColor;
  varying float vAlpha;
  void main() {
    vec4 mvPosition = modelViewMatrix * vec4(position, 1.0);
    float twinkle = 0.55 + 0.45 * sin(uTime * (0.3 + aSeed) + aSeed * 40.0);
    vColor = uColor;
    vAlpha = uOpacity * twinkle;
    gl_PointSize = min(aSize * uScale / max(-mvPosition.z, 0.1), uMaxSize);
    gl_Position = projectionMatrix * mvPosition;
  }
`;

const PATH_VERTEX = /* glsl */ `
  attribute float aT;
  varying float vT;
  void main() {
    vT = aT;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
  }
`;

const PATH_FRAGMENT = /* glsl */ `
  uniform float uHead;
  uniform float uOpacity;
  uniform vec3 uColor;
  varying float vT;
  void main() {
    float behind = uHead - vT;
    if (behind < 0.0) discard;
    gl_FragColor = vec4(uColor, exp(-behind * 2.2) * uOpacity);
  }
`;

const RING_FRAGMENT = /* glsl */ `
  uniform float uProgress;
  uniform vec3 uColor;
  varying vec2 vUv;
  void main() {
    float d = length(vUv - 0.5) * 2.0;
    float width = 0.05 + 0.12 * (1.0 - uProgress);
    float ring = 1.0 - smoothstep(0.0, width, abs(d - uProgress));
    float fill = (1.0 - smoothstep(0.0, max(uProgress, 0.001), d)) * 0.1;
    gl_FragColor = vec4(uColor, (ring + fill) * (1.0 - uProgress));
  }
`;

const HALO_FRAGMENT = /* glsl */ `
  uniform vec3 uColor;
  uniform float uIntensity;
  varying vec2 vUv;
  void main() {
    float r = length(vUv - 0.5) * 2.0;
    float glow = exp(-r * r * 4.5) * (1.0 - smoothstep(0.75, 1.0, r));
    gl_FragColor = vec4(uColor, glow * uIntensity);
  }
`;

const PEDESTAL_FRAGMENT = /* glsl */ `
  uniform float uTime;
  uniform float uReveal;
  uniform vec3 uColor;
  varying vec2 vUv;
  const float TAU = 6.28318530718;
  float gridLine(float value, float density) {
    float g = value * density;
    float w = fwidth(g);
    return 1.0 - smoothstep(0.0, w * 1.25, abs(fract(g - 0.5) - 0.5));
  }
  void main() {
    vec2 p = (vUv - 0.5) * 2.0;
    float r = length(p);
    if (r > 1.0) discard;
    float angle = atan(p.y, p.x);
    float rings = gridLine(r, 8.0) * smoothstep(0.1, 0.22, r);
    float spokes = gridLine(angle / TAU + 0.5, 48.0) * smoothstep(0.3, 0.55, r) * 0.4;
    float sweepAngle = mod(uTime * 0.5, TAU);
    float lag = mod(sweepAngle - angle + TAU * 4.0, TAU);
    float sweep = exp(-lag * 1.5) * smoothstep(1.0, 0.18, r) * 0.55;
    float centre = exp(-r * r * 28.0) * 0.55;
    float edge = smoothstep(1.0, 0.58, r);
    float revealed = 1.0 - smoothstep(uReveal - 0.12, uReveal, r);
    float alpha = (rings * 0.3 + spokes * 0.16 + sweep + centre) * edge * revealed;
    gl_FragColor = vec4(uColor, alpha);
  }
`;

const BACKDROP_FRAGMENT = /* glsl */ `
  uniform vec2 uGlow;
  uniform float uAspect;
  uniform vec3 uCore;
  uniform vec3 uMid;
  uniform vec3 uEdge;
  uniform vec3 uAccent;
  varying vec2 vUv;
  void main() {
    vec2 d = (vUv - uGlow) * vec2(uAspect, 1.0);
    float r = length(d);
    vec3 color = mix(uCore, uMid, smoothstep(0.0, 0.6, r));
    color = mix(color, uEdge, smoothstep(0.5, 1.35, r));
    vec2 a = (vUv - vec2(0.06, 0.02)) * vec2(uAspect, 1.0);
    color += uAccent * exp(-dot(a, a) * 2.6);
    gl_FragColor = vec4(color, 1.0);
  }
`;

/* -------------------------------------------------------------------------- */
/* Scene                                                                      */
/* -------------------------------------------------------------------------- */

type Lure = {
  state: "waiting" | "flying" | "fading";
  wakeAt: number;
  startTime: number;
  duration: number;
  fadeStart: number;
  target: number;
  outcome: SceneEventKind;
  p0: Vector3;
  p1: Vector3;
  p2: Vector3;
  path: Line<BufferGeometry, ShaderMaterial>;
};

type Ripple = { mesh: Mesh<PlaneGeometry, ShaderMaterial>; start: number; active: boolean };

function detectQuality(width: number, height: number) {
  const coarse = window.matchMedia("(pointer: coarse)").matches;
  const small = Math.min(width, height) < 700 || coarse;
  const cores = navigator.hardwareConcurrency || 8;
  const modest = small || cores <= 4;
  // Multisampling a half-float target is the costliest buffer here, and high-density
  // screens barely show the jaggies it removes, so only standard-density desktops pay for it.
  const dense = window.devicePixelRatio >= 1.5;
  return {
    nodes: small ? 720 : modest ? 1050 : 1400,
    edges: small ? 220 : 520,
    dust: small ? 420 : 1000,
    lures: small ? 5 : 8,
    samples: modest || dense ? 0 : 2,
    maxPixelRatio: 1.5,
  };
}

const noop: BreachScene = { setActive() {}, setScroll() {}, dispose() {} };

export function createBreachScene(options: BreachSceneOptions): BreachScene {
  const { container, focus, reducedMotion, onReady, onError, onEvent } = options;

  let renderer: WebGLRenderer;
  try {
    renderer = new WebGLRenderer({ antialias: false, alpha: false, powerPreference: "high-performance", stencil: false });
  } catch {
    onError?.();
    return noop;
  }

  const quality = detectQuality(container.clientWidth, container.clientHeight);
  renderer.setClearColor(PALETTE.clear, 1);
  renderer.toneMapping = NeutralToneMapping;
  renderer.toneMappingExposure = 1.05;
  const canvas = renderer.domElement;
  canvas.setAttribute("aria-hidden", "true");
  canvas.style.display = "block";
  canvas.style.width = "100%";
  canvas.style.height = "100%";
  container.appendChild(canvas);

  const scene = new Scene();
  const camera = new PerspectiveCamera(FOV, 1, 0.1, 140);
  camera.position.set(0, 0.45, BASE_CAMERA_Z);
  scene.add(camera);

  // Studio reflections for the metal plates, generated locally (no HDR download).
  const pmrem = new PMREMGenerator(renderer);
  const room = new RoomEnvironment();
  const environment = pmrem.fromScene(room, 0.035);
  room.dispose();
  pmrem.dispose();
  scene.environment = environment.texture;

  const pointMaterials: ShaderMaterial[] = [];
  const trackPoints = <T extends ShaderMaterial>(material: T) => {
    pointMaterials.push(material);
    return material;
  };

  /* Backdrop ------------------------------------------------------------- */
  const backdropMaterial = new ShaderMaterial({
    uniforms: {
      uGlow: { value: new Vector2(0.7, 0.5) },
      uAspect: { value: 1 },
      uCore: { value: new Color(0x0d2552) },
      uMid: { value: new Color(0x06132e) },
      uEdge: { value: new Color(0x02060f) },
      uAccent: { value: new Color(0x1a1042) },
    },
    vertexShader: UV_VERTEX,
    fragmentShader: BACKDROP_FRAGMENT,
    depthWrite: false,
    depthTest: false,
  });
  const backdrop = new Mesh(new PlaneGeometry(1, 1), backdropMaterial);
  backdrop.position.z = -30;
  backdrop.renderOrder = -10;
  camera.add(backdrop);

  /* Stage ---------------------------------------------------------------- */
  const stage = new Group();
  scene.add(stage);
  const shield = new Group();
  stage.add(shield);
  const shieldInner = new Group();
  shieldInner.scale.setScalar(SHIELD_SCALE);
  shield.add(shieldInner);

  const plateExtrude = {
    depth: 5,
    bevelEnabled: true,
    bevelThickness: 1.15,
    bevelSize: 0.75,
    bevelOffset: -0.75,
    bevelSegments: 6,
    curveSegments: 36,
  };
  const leftGeometry = new ExtrudeGeometry(leftPlateShape(), plateExtrude);
  leftGeometry.translate(0, 0, -2.5);
  paintGradient(leftGeometry, [10, 6], [46, 58], [
    [0, 0x12305e],
    [0.55, 0x1b4fa0],
    [1, 0x2b8bff],
  ]);
  const rightGeometry = new ExtrudeGeometry(rightPlateShape(), plateExtrude);
  rightGeometry.translate(0, 0, -2.5);
  paintGradient(rightGeometry, [44, 8], [44, 58], [
    [0, 0x4fa3ff],
    [1, 0x1e6fe0],
  ]);
  const plateMaterial = new MeshPhysicalMaterial({
    color: 0xffffff,
    vertexColors: true,
    metalness: 0.45,
    roughness: 0.3,
    clearcoat: 1,
    clearcoatRoughness: 0.08,
    envMapIntensity: 0.6,
  });
  const leftPlate = new Mesh(leftGeometry, plateMaterial);
  const rightPlate = new Mesh(rightGeometry, plateMaterial);
  shieldInner.add(leftPlate, rightPlate);

  const boltGeometry = new ExtrudeGeometry(boltShape(), {
    depth: 8,
    bevelEnabled: true,
    bevelThickness: 0.5,
    bevelSize: 0.35,
    bevelOffset: -0.35,
    bevelSegments: 3,
    curveSegments: 4,
  });
  boltGeometry.translate(0, 0, -4);
  const boltBlue = new Color(PALETTE.bolt);
  const boltRed = new Color(PALETTE.breach);
  const boltMaterial = new MeshStandardMaterial({
    color: 0x0b1d3c,
    emissive: boltBlue.clone(),
    emissiveIntensity: 0,
    metalness: 0.2,
    roughness: 0.32,
  });
  const bolt = new Mesh(boltGeometry, boltMaterial);
  shieldInner.add(bolt);

  // Circuit traces on the front face of the left plate.
  const FACE_Z = 5 + 1.15 - 2.5;
  const traceMaterial = new MeshStandardMaterial({
    color: 0x0d2a52,
    emissive: new Color(PALETTE.trace),
    emissiveIntensity: 0,
    roughness: 0.4,
    metalness: 0.1,
  });
  const terminalMaterial = new MeshStandardMaterial({
    color: 0x16365f,
    emissive: new Color(PALETTE.node3),
    emissiveIntensity: 0,
    roughness: 0.35,
    metalness: 0.15,
  });
  const traces: Point[][] = [
    [[13, 24], [19, 24], [22, 21]],
    [[13, 31], [22, 31]],
    [[13, 38], [19, 38], [22, 41]],
  ];
  for (const points of traces) leftPlate.add(new Mesh(traceGeometry(points, FACE_Z + 0.12, 0.7), traceMaterial));
  const terminalGeometry = new CylinderGeometry(1.9, 1.9, 0.8, 32);
  terminalGeometry.rotateX(Math.PI / 2);
  for (const y of [24, 31, 38]) {
    const terminal = new Mesh(terminalGeometry, terminalMaterial);
    const [x, ly] = toLocal([12, y]);
    terminal.position.set(x, ly, FACE_Z + 0.18);
    leftPlate.add(terminal);
  }

  const boltLight = new PointLight(PALETTE.bolt, 0, 6, 2);
  boltLight.position.set(0, -0.1, 1.1);
  shield.add(boltLight);

  // Glow behind the shield, so its silhouette separates from the backdrop.
  const haloBlue = new Color(PALETTE.halo);
  const haloRed = new Color(PALETTE.breach);
  const haloMaterial = new ShaderMaterial({
    uniforms: { uColor: { value: haloBlue.clone() }, uIntensity: { value: 0 } },
    vertexShader: UV_VERTEX,
    fragmentShader: HALO_FRAGMENT,
    transparent: true,
    depthWrite: false,
    blending: AdditiveBlending,
  });
  const halo = new Mesh(new PlaneGeometry(1, 1), haloMaterial);
  halo.scale.set(7.6, 7.6, 1);
  halo.position.set(0, -0.05, -1.4);
  stage.add(halo);

  /* HUD reticle ---------------------------------------------------------- */
  const reticle = new Group();
  stage.add(reticle);
  const tickPositions: number[] = [];
  const TICKS = 144;
  for (let i = 0; i < TICKS; i++) {
    const angle = (i / TICKS) * TAU;
    const inner = i % 12 === 0 ? 2.12 : 2.23;
    tickPositions.push(Math.cos(angle) * inner, Math.sin(angle) * inner, 0, Math.cos(angle) * 2.3, Math.sin(angle) * 2.3, 0);
  }
  const tickGeometry = new BufferGeometry();
  tickGeometry.setAttribute("position", new BufferAttribute(new Float32Array(tickPositions), 3));
  const tickMaterial = new LineBasicMaterial({
    color: PALETTE.ring,
    transparent: true,
    opacity: 0,
    blending: AdditiveBlending,
    depthWrite: false,
  });
  const ticks = new LineSegments(tickGeometry, tickMaterial);
  reticle.add(ticks);

  const circlePositions = new Float32Array(256 * 3);
  for (let i = 0; i < 256; i++) {
    const angle = (i / 256) * TAU;
    circlePositions.set([Math.cos(angle) * 2.44, Math.sin(angle) * 2.44, 0], i * 3);
  }
  const circleGeometry = new BufferGeometry();
  circleGeometry.setAttribute("position", new BufferAttribute(circlePositions, 3));
  const circleMaterial = new LineBasicMaterial({
    color: PALETTE.ring,
    transparent: true,
    opacity: 0,
    blending: AdditiveBlending,
    depthWrite: false,
  });
  reticle.add(new LineLoop(circleGeometry, circleMaterial));

  const arcMaterial = new ShaderMaterial({
    uniforms: { uColor: { value: new Color(PALETTE.arc) }, uOpacity: { value: 0 } },
    vertexShader: UV_VERTEX,
    fragmentShader: /* glsl */ `
      uniform vec3 uColor;
      uniform float uOpacity;
      varying vec2 vUv;
      void main() {
        // Fade the arc towards its tail so it reads as motion.
        gl_FragColor = vec4(uColor, uOpacity * smoothstep(0.0, 0.85, vUv.x));
      }
    `,
    transparent: true,
    depthWrite: false,
    blending: AdditiveBlending,
    side: DoubleSide,
  });
  const sparkMaterial = trackPoints(
    new ShaderMaterial({
      uniforms: {
        uScale: { value: 1 },
        uMaxSize: { value: 64 },
        uOpacity: { value: 0 },
        uColor: { value: new Color(PALETTE.node3) },
      },
      vertexShader: SPARK_VERTEX,
      fragmentShader: SOFT_POINT_FRAGMENT,
      transparent: true,
      depthWrite: false,
      blending: AdditiveBlending,
    }),
  );
  // Each arc fades towards its tail and carries a spark at its head. Arcs that spin
  // clockwise are mirrored so the head still leads.
  const arcGroups: Array<{ group: Group; speed: number }> = [];
  const arcSpecs = [
    { radius: 2.62, tube: 0.012, length: Math.PI * 0.42, offsets: [0, Math.PI], speed: 0.22 },
    { radius: 2.8, tube: 0.006, length: Math.PI * 0.2, offsets: [Math.PI * 0.35, Math.PI * 1.35], speed: -0.13 },
  ];
  for (const spec of arcSpecs) {
    const group = new Group();
    const geometry = new TorusGeometry(spec.radius, spec.tube, 6, 140, spec.length);
    for (const offset of spec.offsets) {
      const arc = new Mesh(geometry, arcMaterial);
      arc.rotation.z = offset;
      if (spec.speed < 0) arc.scale.y = -1;
      const spark = new BufferGeometry();
      spark.setAttribute(
        "position",
        new BufferAttribute(new Float32Array([Math.cos(spec.length) * spec.radius, Math.sin(spec.length) * spec.radius, 0]), 3),
      );
      spark.setAttribute("aSize", new BufferAttribute(new Float32Array([0.16]), 1));
      spark.setAttribute("aAlpha", new BufferAttribute(new Float32Array([1]), 1));
      arc.add(new Points(spark, sparkMaterial));
      group.add(arc);
    }
    reticle.add(group);
    arcGroups.push({ group, speed: spec.speed });
  }

  /* Pedestal ------------------------------------------------------------- */
  const pedestalMaterial = new ShaderMaterial({
    uniforms: { uTime: { value: 0 }, uReveal: { value: 0 }, uColor: { value: new Color(PALETTE.pedestal) } },
    vertexShader: UV_VERTEX,
    fragmentShader: PEDESTAL_FRAGMENT,
    transparent: true,
    depthWrite: false,
    blending: AdditiveBlending,
  });
  const pedestal = new Mesh(new PlaneGeometry(9.5, 9.5), pedestalMaterial);
  pedestal.rotation.x = -Math.PI / 2;
  pedestal.position.y = -2.2;
  stage.add(pedestal);

  /* Employee belt -------------------------------------------------------- */
  const belt = new Group();
  belt.rotation.set(0.36, 0, -0.24);
  stage.add(belt);
  const beltSpin = new Group();
  belt.add(beltSpin);

  const nodeCount = quality.nodes;
  const nodePositions = new Float32Array(nodeCount * 3);
  const nodeSizes = new Float32Array(nodeCount);
  const nodeSeeds = new Float32Array(nodeCount);
  const nodeOrder = new Float32Array(nodeCount);
  const nodeFlash = new Float32Array(nodeCount).fill(-1000);
  const nodeKinds = new Float32Array(nodeCount);
  const nodeAngles = new Float32Array(nodeCount);
  for (let i = 0; i < nodeCount; i++) {
    const angle = Math.random() * TAU;
    const radius = 3.05 + 1.7 * Math.pow(Math.random(), 1.5);
    const y = gaussian() * (0.05 + (radius - 3.05) * 0.075);
    nodePositions.set([Math.cos(angle) * radius, y, Math.sin(angle) * radius], i * 3);
    nodeSizes[i] = 0.05 + Math.pow(Math.random(), 4) * 0.085;
    nodeSeeds[i] = Math.random();
    nodeOrder[i] = angle / TAU;
    nodeAngles[i] = angle;
  }
  const nodeGeometry = new BufferGeometry();
  nodeGeometry.setAttribute("position", new BufferAttribute(nodePositions, 3));
  nodeGeometry.setAttribute("aSize", new BufferAttribute(nodeSizes, 1));
  nodeGeometry.setAttribute("aSeed", new BufferAttribute(nodeSeeds, 1));
  nodeGeometry.setAttribute("aOrder", new BufferAttribute(nodeOrder, 1));
  const flashAttribute = new BufferAttribute(nodeFlash, 1);
  const kindAttribute = new BufferAttribute(nodeKinds, 1);
  nodeGeometry.setAttribute("aFlashT", flashAttribute);
  nodeGeometry.setAttribute("aKind", kindAttribute);
  const nodeMaterial = trackPoints(
    new ShaderMaterial({
      uniforms: {
        uTime: { value: 0 },
        uScale: { value: 1 },
        uReveal: { value: 0 },
        uMaxSize: { value: 64 },
        uBase: { value: new Color(PALETTE.node) },
        uHot: { value: new Color(PALETTE.nodeHot) },
        uReported: { value: new Color(PALETTE.reported) },
        uClicked: { value: new Color(PALETTE.clicked) },
      },
      vertexShader: NODE_VERTEX,
      fragmentShader: SOFT_POINT_FRAGMENT,
      transparent: true,
      depthWrite: false,
      blending: AdditiveBlending,
    }),
  );
  beltSpin.add(new Points(nodeGeometry, nodeMaterial));

  // Sparse links between neighbouring nodes: the organisation as a graph.
  const order = Array.from({ length: nodeCount }, (_, index) => index).sort((a, b) => nodeAngles[a] - nodeAngles[b]);
  const edgePositions: number[] = [];
  const distance = (a: number, b: number) =>
    Math.hypot(
      nodePositions[a * 3] - nodePositions[b * 3],
      nodePositions[a * 3 + 1] - nodePositions[b * 3 + 1],
      nodePositions[a * 3 + 2] - nodePositions[b * 3 + 2],
    );
  for (let k = 0; k < order.length && edgePositions.length / 6 < quality.edges; k++) {
    const a = order[k];
    for (let step = 1; step <= 4; step++) {
      const b = order[(k + step) % order.length];
      if (distance(a, b) < 0.42 && Math.random() < 0.6) {
        edgePositions.push(...nodePositions.subarray(a * 3, a * 3 + 3), ...nodePositions.subarray(b * 3, b * 3 + 3));
        break;
      }
    }
  }
  const edgeGeometry = new BufferGeometry();
  edgeGeometry.setAttribute("position", new BufferAttribute(new Float32Array(edgePositions), 3));
  const edgeMaterial = new LineBasicMaterial({
    color: 0x3f7fd6,
    transparent: true,
    opacity: 0,
    blending: AdditiveBlending,
    depthWrite: false,
  });
  beltSpin.add(new LineSegments(edgeGeometry, edgeMaterial));

  /* Lures ---------------------------------------------------------------- */
  const cometCount = quality.lures * TRAIL;
  const cometPositions = new Float32Array(cometCount * 3);
  const cometAlpha = new Float32Array(cometCount);
  const cometSize = new Float32Array(cometCount);
  for (let l = 0; l < quality.lures; l++) {
    for (let i = 0; i < TRAIL; i++) cometSize[l * TRAIL + i] = 0.02 + 0.15 * Math.pow(1 - i / TRAIL, 1.4);
  }
  const cometGeometry = new BufferGeometry();
  const cometPositionAttribute = new BufferAttribute(cometPositions, 3);
  const cometAlphaAttribute = new BufferAttribute(cometAlpha, 1);
  cometGeometry.setAttribute("position", cometPositionAttribute);
  cometGeometry.setAttribute("aAlpha", cometAlphaAttribute);
  cometGeometry.setAttribute("aSize", new BufferAttribute(cometSize, 1));
  const cometMaterial = trackPoints(
    new ShaderMaterial({
      uniforms: {
        uScale: { value: 1 },
        uMaxSize: { value: 64 },
        uOpacity: { value: 1 },
        uColor: { value: new Color(PALETTE.lure) },
      },
      vertexShader: SPARK_VERTEX,
      fragmentShader: SOFT_POINT_FRAGMENT,
      transparent: true,
      depthWrite: false,
      blending: AdditiveBlending,
    }),
  );
  const comets = new Points(cometGeometry, cometMaterial);
  comets.frustumCulled = false;
  beltSpin.add(comets);

  const pathTemplate = new ShaderMaterial({
    uniforms: { uHead: { value: 0 }, uOpacity: { value: 0 }, uColor: { value: new Color(PALETTE.path) } },
    vertexShader: PATH_VERTEX,
    fragmentShader: PATH_FRAGMENT,
    transparent: true,
    depthWrite: false,
    blending: AdditiveBlending,
  });
  const pathT = new Float32Array(PATH_POINTS);
  for (let i = 0; i < PATH_POINTS; i++) pathT[i] = i / (PATH_POINTS - 1);
  const lures: Lure[] = [];
  for (let l = 0; l < quality.lures; l++) {
    const geometry = new BufferGeometry();
    geometry.setAttribute("position", new BufferAttribute(new Float32Array(PATH_POINTS * 3), 3));
    geometry.setAttribute("aT", new BufferAttribute(pathT, 1));
    const path = new Line(geometry, pathTemplate.clone());
    path.visible = false;
    path.frustumCulled = false;
    beltSpin.add(path);
    lures.push({
      state: "waiting",
      wakeAt: LURE_START + l * 0.42 + Math.random() * 0.4,
      startTime: 0,
      duration: 2,
      fadeStart: 0,
      target: 0,
      outcome: "delivered",
      p0: new Vector3(),
      p1: new Vector3(),
      p2: new Vector3(),
      path,
    });
  }
  pathTemplate.dispose();

  const rippleGeometry = new PlaneGeometry(1, 1);
  const rippleTemplate = new ShaderMaterial({
    uniforms: { uProgress: { value: 0 }, uColor: { value: new Color(PALETTE.reported) } },
    vertexShader: UV_VERTEX,
    fragmentShader: RING_FRAGMENT,
    transparent: true,
    depthWrite: false,
    blending: AdditiveBlending,
  });
  const ripples: Ripple[] = [];
  for (let i = 0; i < RIPPLES; i++) {
    const mesh = new Mesh(rippleGeometry, rippleTemplate.clone());
    mesh.visible = false;
    beltSpin.add(mesh);
    ripples.push({ mesh, start: 0, active: false });
  }
  const shockwave = new Mesh(rippleGeometry, rippleTemplate.clone());
  shockwave.material.uniforms.uColor.value.set(PALETTE.breach);
  shockwave.visible = false;
  stage.add(shockwave);
  rippleTemplate.dispose();
  let shockStart = -10;

  /* Dust ----------------------------------------------------------------- */
  const dustPositions: number[] = [];
  const dustSizes: number[] = [];
  const dustSeeds: number[] = [];
  while (dustSizes.length < quality.dust) {
    const radius = range(9, 30);
    const theta = Math.random() * TAU;
    const phi = Math.acos(range(-1, 1));
    const x = radius * Math.sin(phi) * Math.cos(theta);
    const y = radius * Math.cos(phi) * 0.7;
    const z = radius * Math.sin(phi) * Math.sin(theta);
    if (z > 3) continue;
    dustPositions.push(x, y, z);
    dustSizes.push(range(0.03, 0.11));
    dustSeeds.push(Math.random());
  }
  const dustGeometry = new BufferGeometry();
  dustGeometry.setAttribute("position", new BufferAttribute(new Float32Array(dustPositions), 3));
  dustGeometry.setAttribute("aSize", new BufferAttribute(new Float32Array(dustSizes), 1));
  dustGeometry.setAttribute("aSeed", new BufferAttribute(new Float32Array(dustSeeds), 1));
  const dustMaterial = trackPoints(
    new ShaderMaterial({
      uniforms: {
        uTime: { value: 0 },
        uScale: { value: 1 },
        uMaxSize: { value: 24 },
        uOpacity: { value: 0 },
        uColor: { value: new Color(PALETTE.dust) },
      },
      vertexShader: DUST_VERTEX,
      fragmentShader: SOFT_POINT_FRAGMENT,
      transparent: true,
      depthWrite: false,
      blending: AdditiveBlending,
    }),
  );
  const dust = new Points(dustGeometry, dustMaterial);
  scene.add(dust);

  /* Lights --------------------------------------------------------------- */
  const keyLight = new DirectionalLight(0xe6f0ff, 1.5);
  keyLight.position.set(-5, 6, 8);
  const rimLight = new DirectionalLight(0x3b8cff, 2.6);
  rimLight.position.set(6, 3, -6);
  scene.add(keyLight, rimLight);

  /* Post-processing ------------------------------------------------------ */
  const floatBuffers =
    renderer.extensions.has("EXT_color_buffer_float") || renderer.extensions.has("EXT_color_buffer_half_float");
  const composer = new EffectComposer(
    renderer,
    new WebGLRenderTarget(1, 1, {
      type: floatBuffers ? HalfFloatType : UnsignedByteType,
      samples: floatBuffers ? quality.samples : 0,
    }),
  );
  const renderPass = new RenderPass(scene, camera);
  const bloomPass = new UnrealBloomPass(new Vector2(256, 256), 0.9, 0.2, 0.85);
  // Weight the glow toward the sharp mips so it hugs the bolt and terminals instead of
  // hazing over the plates.
  bloomPass.compositeMaterial.uniforms.bloomFactors.value = [1, 0.7, 0.4, 0.15, 0.05];
  const outputPass = new OutputPass();
  composer.addPass(renderPass);
  composer.addPass(bloomPass);
  composer.addPass(outputPass);

  /* State ---------------------------------------------------------------- */
  const layoutState = { stageX: 0, stageY: 0, stageScale: 1 };
  const pointer = new Vector2();
  const pointerTarget = new Vector2();
  let scroll = 0;
  let scrollTarget = 0;
  let elapsed = 0;
  let breach = 0;
  let qualityScale = 1;
  let frameSamples = 0;
  let frameTotal = 0;
  let adapted = false;
  let ready = false;
  let wantActive = false;
  let running = false;
  let disposed = false;
  let raf = 0;
  let lastTime = 0;

  const scratch = new Vector3();
  const cameraLocal = new Vector3();
  const beltQuaternion = new Quaternion();

  function layout() {
    const width = Math.max(1, container.clientWidth);
    const height = Math.max(1, container.clientHeight);
    const pixelRatio = Math.max(0.75, Math.min(window.devicePixelRatio || 1, quality.maxPixelRatio) * qualityScale);
    renderer.setPixelRatio(pixelRatio);
    renderer.setSize(width, height, false);
    composer.setPixelRatio(pixelRatio);
    composer.setSize(width, height);
    camera.aspect = width / height;
    camera.updateProjectionMatrix();

    // Centre the stage on the focus element, measured in world units at z = 0.
    const tanHalf = Math.tan((FOV * Math.PI) / 360);
    const unitsPerPixel = (2 * tanHalf * BASE_CAMERA_Z) / height;
    const box = container.getBoundingClientRect();
    const target = focus?.getBoundingClientRect();
    let cx = width * 0.5;
    let cy = height * 0.5;
    let size = Math.min(width, height) * 0.7;
    if (target && target.width > 0 && target.height > 0) {
      cx = target.left + target.width / 2 - box.left;
      cy = target.top + target.height / 2 - box.top;
      size = Math.min(target.width, target.height);
    }
    layoutState.stageX = (cx - width / 2) * unitsPerPixel;
    layoutState.stageY = (height / 2 - cy) * unitsPerPixel;
    layoutState.stageScale = clamp((size * unitsPerPixel) / 5.4, 0.4, 1.12);

    const pointScale = (height * pixelRatio) / (2 * tanHalf);
    for (const material of pointMaterials) {
      material.uniforms.uScale.value = pointScale;
      material.uniforms.uMaxSize.value = (material === dustMaterial ? 18 : 72) * pixelRatio;
    }
    const backdropHeight = 2 * tanHalf * 30 * 1.12;
    backdrop.scale.set(backdropHeight * camera.aspect, backdropHeight, 1);
    backdropMaterial.uniforms.uAspect.value = camera.aspect;
  }

  function flashNode(index: number, kind: SceneEventKind) {
    nodeFlash[index] = elapsed;
    nodeKinds[index] = kind === "reported" ? 1 : kind === "clicked" ? 2 : 3;
    flashAttribute.needsUpdate = true;
    kindAttribute.needsUpdate = true;
  }

  function spawnRipple(position: Vector3, kind: SceneEventKind) {
    const ripple = ripples.find((candidate) => !candidate.active) ?? ripples[0];
    ripple.active = true;
    ripple.start = elapsed;
    ripple.mesh.visible = true;
    ripple.mesh.position.copy(position);
    ripple.mesh.material.uniforms.uColor.value.set(
      kind === "reported" ? PALETTE.reported : kind === "clicked" ? PALETTE.clicked : PALETTE.nodeHot,
    );
  }

  function pickTarget() {
    for (let attempt = 0; attempt < 12; attempt++) {
      const index = Math.floor(Math.random() * nodeCount);
      if (elapsed - nodeFlash[index] > 8) return index;
    }
    return Math.floor(Math.random() * nodeCount);
  }

  function launch(lure: Lure) {
    lure.target = pickTarget();
    const i = lure.target * 3;
    lure.p2.set(nodePositions[i], nodePositions[i + 1], nodePositions[i + 2]);

    // Start well outside the belt, but never next to the camera.
    beltSpin.updateWorldMatrix(true, false);
    beltSpin.worldToLocal(cameraLocal.copy(camera.position));
    const angle = nodeAngles[lure.target];
    for (let attempt = 0; attempt < 10; attempt++) {
      const startAngle = angle + range(-1.1, 1.1);
      const radius = range(7.5, 10.5);
      const height = range(1.4, 4.2) * (Math.random() < 0.72 ? 1 : -1);
      lure.p0.set(Math.cos(startAngle) * radius, height, Math.sin(startAngle) * radius);
      if (lure.p0.distanceTo(cameraLocal) > 8) break;
    }
    lure.p1
      .copy(lure.p0)
      .add(lure.p2)
      .multiplyScalar(0.5)
      .add(scratch.set(0, range(0.8, 2.2), 0));

    const positions = lure.path.geometry.getAttribute("position") as BufferAttribute;
    for (let k = 0; k < PATH_POINTS; k++) {
      bezier(lure, k / (PATH_POINTS - 1), scratch);
      positions.setXYZ(k, scratch.x, scratch.y, scratch.z);
    }
    positions.needsUpdate = true;

    const roll = Math.random();
    lure.outcome = roll < 0.5 ? "reported" : roll < 0.72 ? "clicked" : "delivered";
    lure.state = "flying";
    lure.startTime = elapsed;
    lure.duration = range(1.7, 2.7);
    lure.path.visible = true;
  }

  function bezier(lure: Lure, t: number, out: Vector3) {
    const u = 1 - t;
    return out
      .copy(lure.p0)
      .multiplyScalar(u * u)
      .addScaledVector(lure.p1, 2 * u * t)
      .addScaledVector(lure.p2, t * t);
  }

  function arrive(lure: Lure) {
    flashNode(lure.target, lure.outcome);
    spawnRipple(lure.p2, lure.outcome);
    if (lure.outcome === "clicked") {
      breach = 1;
      if (elapsed - shockStart > 1.2) shockStart = elapsed;
    }
    const hex = Math.floor(Math.random() * 0xffff)
      .toString(16)
      .toUpperCase()
      .padStart(4, "0");
    onEvent?.({
      kind: lure.outcome,
      employee: `EMP-${hex}`,
      department: pick(DEPARTMENTS),
      lure: pick(LURES),
      seconds: Math.round(lure.outcome === "clicked" ? range(4, 95) : range(14, 260)),
    });
    lure.state = "fading";
    lure.fadeStart = elapsed;
  }

  function updateLures() {
    let cometIndex = 0;
    for (const lure of lures) {
      const base = cometIndex;
      cometIndex += TRAIL;
      if (lure.state === "waiting") {
        for (let i = 0; i < TRAIL; i++) cometAlpha[base + i] = 0;
        if (elapsed >= lure.wakeAt) launch(lure);
        continue;
      }
      if (lure.state === "flying") {
        const progress = Math.max(0, (elapsed - lure.startTime) / lure.duration);
        if (progress >= 1) {
          arrive(lure);
        } else {
          const head = Math.pow(progress, 1.35);
          lure.path.material.uniforms.uHead.value = head;
          lure.path.material.uniforms.uOpacity.value = Math.min(1, progress * 5) * 0.6;
          for (let i = 0; i < TRAIL; i++) {
            const t = head - i * 0.018;
            if (t < 0) {
              cometAlpha[base + i] = 0;
              continue;
            }
            bezier(lure, t, scratch);
            cometPositions.set([scratch.x, scratch.y, scratch.z], (base + i) * 3);
            cometAlpha[base + i] = Math.pow(1 - i / TRAIL, 1.6) * Math.min(1, progress * 6);
          }
          continue;
        }
      }
      // Fading: the path dims away once the lure has landed.
      for (let i = 0; i < TRAIL; i++) cometAlpha[base + i] = 0;
      const fade = Math.max(0, (elapsed - lure.fadeStart) / 0.7);
      lure.path.material.uniforms.uHead.value = 1;
      lure.path.material.uniforms.uOpacity.value = 0.6 * (1 - Math.min(1, fade));
      if (fade >= 1) {
        lure.state = "waiting";
        lure.path.visible = false;
        lure.wakeAt = elapsed + range(0.3, 1.7);
      }
    }
    cometPositionAttribute.needsUpdate = true;
    cometAlphaAttribute.needsUpdate = true;
  }

  function update(dt: number) {
    const t = elapsed;
    pointer.x = damp(pointer.x, pointerTarget.x, 3, dt);
    pointer.y = damp(pointer.y, pointerTarget.y, 3, dt);
    scroll = damp(scroll, scrollTarget, 7, dt);

    const intro = easeOutCubic(t / 2.4);
    const assemble = easeOutCubic((t - 0.1) / 1.6);

    camera.position.set(pointer.x * 0.35, 0.45 + pointer.y * 0.18, BASE_CAMERA_Z + (1 - intro) * 6 + scroll * 2.4);
    camera.lookAt(0, 0, 0);

    stage.position.set(layoutState.stageX, layoutState.stageY + scroll * 1.6, 0);
    stage.scale.setScalar(layoutState.stageScale * (0.92 + 0.08 * intro));
    stage.rotation.y = damp(stage.rotation.y, pointer.x * 0.24, 2.5, dt);
    stage.rotation.x = damp(stage.rotation.x, -pointer.y * 0.1, 2.5, dt);

    shield.position.y = Math.sin(t * 0.8) * 0.06;
    shield.rotation.y = Math.sin(t * 0.33) * 0.3 - (1 - assemble) * 1.1 + scroll * 1.2;
    shield.rotation.x = Math.sin(t * 0.27) * 0.05;

    // The plates fly in from either side and lock around the bolt; scrolling splits them again.
    breach = Math.max(0, breach - dt * 1.4);
    const gap = lerp(26, 0.55, assemble) + scroll * 10 + breach * 1.4;
    leftPlate.position.set(-gap, 0, (1 - assemble) * -18);
    rightPlate.position.set(gap, 0, (1 - assemble) * -18);
    leftPlate.rotation.y = (1 - assemble) * 0.9 + scroll * 0.25;
    rightPlate.rotation.y = -(1 - assemble) * 0.9 - scroll * 0.25;

    const flicker = Math.sin(t * 97) * Math.sin(t * 41) > 0.05 ? 1 : 0.18;
    const ignite = t < 1.35 ? 0 : t < 1.95 ? flicker : 1;
    const pulse = 0.88 + 0.12 * Math.sin(t * 2.4);
    boltMaterial.emissive.copy(boltBlue).lerp(boltRed, Math.min(1, breach * 1.25));
    boltMaterial.emissiveIntensity = ignite * pulse * (2.3 + breach * 1.6);
    boltLight.color.copy(boltMaterial.emissive);
    boltLight.intensity = ignite * (3 + breach * 3);
    haloMaterial.uniforms.uIntensity.value = ignite * (0.55 + 0.08 * Math.sin(t * 1.7)) + breach * 0.25;
    haloMaterial.uniforms.uColor.value.copy(haloBlue).lerp(haloRed, Math.min(1, breach * 0.7));
    const power = easeOutCubic((t - 1.7) / 0.8);
    traceMaterial.emissiveIntensity = 0.95 * power;
    terminalMaterial.emissiveIntensity = power;

    const ring = easeOutCubic((t - 0.8) / 1.3);
    reticle.scale.setScalar(lerp(0.72, 1, ring) * (1 + scroll * 0.35));
    ticks.rotation.z += dt * 0.04;
    for (const { group, speed } of arcGroups) group.rotation.z += dt * speed;
    tickMaterial.opacity = 0.42 * ring;
    circleMaterial.opacity = 0.16 * ring;
    arcMaterial.uniforms.uOpacity.value = 0.9 * ring;
    sparkMaterial.uniforms.uOpacity.value = ring;

    pedestalMaterial.uniforms.uTime.value = t;
    pedestalMaterial.uniforms.uReveal.value = easeOutCubic((t - 0.4) / 1.8) * 1.1;

    beltSpin.rotation.y += dt * 0.045;
    nodeMaterial.uniforms.uTime.value = t;
    nodeMaterial.uniforms.uReveal.value = clamp((t - 1) / 2.2);
    edgeMaterial.opacity = 0.09 * clamp((t - 1.6) / 2);

    dust.rotation.y += dt * 0.006;
    dustMaterial.uniforms.uTime.value = t;
    dustMaterial.uniforms.uOpacity.value = 0.55 * easeOutCubic(t / 2);

    if (!reducedMotion) updateLures();

    beltSpin.updateWorldMatrix(true, false);
    beltSpin.getWorldQuaternion(beltQuaternion).invert().multiply(camera.quaternion);
    for (const ripple of ripples) {
      if (!ripple.active) continue;
      const progress = Math.max(0, (t - ripple.start) / 0.9);
      if (progress >= 1) {
        ripple.active = false;
        ripple.mesh.visible = false;
        continue;
      }
      ripple.mesh.quaternion.copy(beltQuaternion);
      ripple.mesh.scale.setScalar(0.25 + progress * 0.95);
      ripple.mesh.material.uniforms.uProgress.value = progress;
    }

    const shock = (t - shockStart) / 1.1;
    shockwave.visible = shock >= 0 && shock < 1;
    if (shockwave.visible) {
      shockwave.scale.setScalar(3.4 + shock * 5.5);
      shockwave.material.uniforms.uProgress.value = shock;
    }

    // Keep the backdrop's glow behind the stage wherever the layout puts it.
    scratch.copy(stage.position).project(camera);
    backdropMaterial.uniforms.uGlow.value.set(scratch.x * 0.5 + 0.5, scratch.y * 0.5 + 0.5);
  }

  function render() {
    composer.render();
  }

  function renderStill() {
    elapsed = 6;
    update(1 / 60);
    render();
  }

  function frame(now: number) {
    raf = requestAnimationFrame(frame);
    const frameTime = Math.max(0, (now - lastTime) / 1000);
    // Cap the step so a stalled frame does not jump the animation, but keep slow
    // devices close to real time instead of playing the intro in slow motion.
    const dt = Math.min(0.1, frameTime);
    lastTime = now;
    elapsed += dt;
    update(dt);
    render();

    // If the first seconds after the intro run slowly, drop resolution once. Frames
    // slower than 10 fps are ignored: they come from a throttled or hidden page.
    if (!adapted && elapsed > 3.4 && frameTime > 0 && frameTime < 0.1) {
      frameTotal += frameTime;
      frameSamples += 1;
      if (frameSamples >= 90) {
        adapted = true;
        if (frameTotal / frameSamples > 1 / 42) {
          qualityScale = 0.7;
          layout();
        }
      }
    }
  }

  function start() {
    if (running || disposed) return;
    running = true;
    lastTime = performance.now();
    raf = requestAnimationFrame(frame);
  }

  function stop() {
    running = false;
    cancelAnimationFrame(raf);
  }

  function syncLoop() {
    if (!ready || disposed) return;
    if (reducedMotion) return;
    if (wantActive) start();
    else stop();
  }

  const onPointerMove = (event: PointerEvent) => {
    pointerTarget.set((event.clientX / window.innerWidth) * 2 - 1, -((event.clientY / window.innerHeight) * 2 - 1));
  };
  window.addEventListener("pointermove", onPointerMove, { passive: true });

  const resizeObserver = new ResizeObserver(() => {
    if (disposed) return;
    layout();
    if (!ready) return;
    if (reducedMotion) renderStill();
    else if (!running) {
      // Paused off-screen: redraw at the current moment rather than restarting the clock.
      update(0);
      render();
    }
  });
  resizeObserver.observe(container);
  if (focus) resizeObserver.observe(focus);

  const onContextLost = (event: Event) => {
    event.preventDefault();
    stop();
    onError?.();
  };
  canvas.addEventListener("webglcontextlost", onContextLost);

  layout();
  update(0);
  // Compile every program up front, including the ones only shown later, so the first
  // lure or ripple does not stall a frame.
  const deferred = [...lures.map((lure) => lure.path), ...ripples.map((ripple) => ripple.mesh), shockwave];
  for (const object of deferred) object.visible = true;
  renderer
    .compileAsync(scene, camera)
    .catch(() => undefined)
    .then(() => {
      for (const object of deferred) object.visible = false;
      if (disposed) return;
      ready = true;
      if (reducedMotion) renderStill();
      else {
        // Draw the first frame now so the fade-in never shows an empty canvas.
        render();
        syncLoop();
      }
      onReady?.();
    });

  return {
    setActive(active: boolean) {
      wantActive = active;
      syncLoop();
    },
    setScroll(progress: number) {
      scrollTarget = clamp(progress);
      if (reducedMotion && ready) {
        scroll = scrollTarget;
        renderStill();
      }
    },
    dispose() {
      if (disposed) return;
      disposed = true;
      stop();
      window.removeEventListener("pointermove", onPointerMove);
      canvas.removeEventListener("webglcontextlost", onContextLost);
      resizeObserver.disconnect();
      scene.traverse((object) => {
        if (object instanceof Mesh || object instanceof Points || object instanceof Line) {
          object.geometry.dispose();
          const material = object.material;
          if (Array.isArray(material)) material.forEach((entry) => entry.dispose());
          else material.dispose();
        }
      });
      environment.dispose();
      bloomPass.dispose();
      outputPass.dispose();
      renderPass.dispose();
      composer.dispose();
      renderer.dispose();
      renderer.forceContextLoss();
      canvas.remove();
    },
  };
}
