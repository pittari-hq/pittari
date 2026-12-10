import * as THREE from "three";

/**
 * The landing page background: a slow flight up a valley toward a sunset over
 * water, raymarched at low resolution and then printed as dots. The sun sits
 * under the pointer, and the hour follows how high it is. Sizes and the pointer
 * are in CSS pixels; the pointer is measured from the centre of the viewport,
 * y up.
 */
export interface Built {
  frame(
    renderer: THREE.WebGLRenderer,
    t: number,
    dt: number,
    px: number,
    py: number,
  ): void;
  dispose(): void;
}

const VERT = /* glsl */ `
varying vec2 vUv;
void main() {
  vUv = uv;
  gl_Position = vec4(position.xy, 0.0, 1.0);
}`;

const NOISE = /* glsl */ `
const vec3 INK = vec3(0.059, 0.063, 0.071);
float hash(vec2 p) {
  vec3 p3 = fract(vec3(p.xyx) * 0.1031);
  p3 += dot(p3, p3.yzx + 33.33);
  return fract((p3.x + p3.y) * p3.z);
}
float vnoise(vec2 p) {
  vec2 i = floor(p);
  vec2 f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  return mix(mix(hash(i), hash(i + vec2(1.0, 0.0)), u.x),
             mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), u.x), u.y);
}
float fbm(vec2 p) {
  float a = 0.5;
  float s = 0.0;
  for (int i = 0; i < 5; i++) {
    s += a * vnoise(p);
    p = p * 2.03 + vec2(17.1, 9.2);
    a *= 0.5;
  }
  return s;
}`;

/** One full-screen shader pass. */
class Pass {
  readonly material: THREE.ShaderMaterial;
  private scene = new THREE.Scene();
  private camera = new THREE.Camera();
  private geometry = new THREE.PlaneGeometry(2, 2);

  constructor(fragment: string, uniforms: Record<string, THREE.IUniform>) {
    this.material = new THREE.ShaderMaterial({
      vertexShader: VERT,
      fragmentShader: fragment,
      uniforms,
      depthTest: false,
      depthWrite: false,
    });
    const mesh = new THREE.Mesh(this.geometry, this.material);
    mesh.frustumCulled = false;
    this.scene.add(mesh);
  }

  get u() {
    return this.material.uniforms;
  }

  render(
    renderer: THREE.WebGLRenderer,
    target: THREE.WebGLRenderTarget | null,
  ) {
    renderer.setRenderTarget(target);
    renderer.render(this.scene, this.camera);
  }

  dispose() {
    this.geometry.dispose();
    this.material.dispose();
  }
}

/** How far the horizon sits below the middle of the screen, as a share of its height. */
const HORIZON = 0.27;
const FOV = 0.95;

/**
 * The scene. uSunAt is where the sun sits on screen, from the centre, in
 * screen heights. uDusk runs from 0 (golden hour) to 1 (the sun is down).
 * Alpha is 1 for sky and 0 for land and water.
 */
const VALLEY = /* glsl */ `
uniform vec2 uRes;
uniform float uTime;
uniform vec2 uSunAt;
uniform float uDusk;
varying vec2 vUv;
${NOISE}

const float WATER = 0.07;
vec3 SUN;

float riverX(float z) {
  return 0.22 * sin(z * 0.11) + 0.1 * sin(z * 0.23 + 1.7);
}
float ground(vec2 p) {
  float valley = smoothstep(0.5, 3.2, abs(p.x - riverX(p.y)));
  float hgt = 0.0;
  float a = 1.0;
  vec2 q = p * 0.27;
  for (int i = 0; i < 4; i++) {
    hgt += a * vnoise(q);
    q = q * 2.07 + vec2(3.1, 1.7);
    a *= 0.47;
  }
  hgt /= 1.8;
  return hgt * hgt * 3.8 * valley;
}
vec3 sky(vec3 rd) {
  float y = max(rd.y, 0.0);
  float early = smoothstep(0.0, 0.45, uDusk);
  float late = smoothstep(0.45, 1.0, uDusk);
  vec3 low = mix(mix(vec3(0.90, 0.60, 0.30), vec3(0.97, 0.50, 0.34), early), vec3(0.52, 0.20, 0.42), late);
  vec3 mid = mix(mix(vec3(0.40, 0.47, 0.88), vec3(0.46, 0.48, 0.92), early), vec3(0.15, 0.15, 0.42), late);
  vec3 top = mix(mix(vec3(0.07, 0.09, 0.25), vec3(0.035, 0.04, 0.12), early), vec3(0.012, 0.014, 0.045), late);
  float band = mix(mix(0.15, 0.12, early), 0.06, late);
  vec3 c = mix(low, mid, smoothstep(0.0, band, y));
  c = mix(c, top, smoothstep(0.05, 0.42, y));

  float s = max(dot(rd, SUN), 0.0);
  c = mix(c, vec3(1.0, 0.90, 0.70), smoothstep(0.9984, 0.9990, s) * smoothstep(-0.012, 0.0, rd.y));
  c += vec3(1.0, 0.78, 0.52) * (pow(s, 60.0) * 0.45 + pow(s, 7.0) * 0.16) * (1.0 - 0.55 * late);

  // Long clouds, lit from below.
  float streak = fbm(vec2(rd.x * 2.6 / (y + 0.16) + uTime * 0.012, 1.9 / (y + 0.16)));
  float cloud = smoothstep(0.5, 0.78, streak) * smoothstep(0.015, 0.16, y) * smoothstep(0.75, 0.3, y);
  vec3 lit = mix(vec3(1.0, 0.70, 0.52), vec3(0.34, 0.33, 0.58), smoothstep(0.05, 0.32, y));
  c = mix(c, lit * (1.0 - 0.6 * late), cloud * 0.7);
  return c;
}

void main() {
  float asp = uRes.x / uRes.y;
  float z0 = uTime * 0.32;
  vec3 ro = vec3(riverX(z0), 0.46, z0);
  // Looking a little to one side of the valley puts its mouth off centre, clear of the text.
  vec3 ta = vec3(ro.x - 0.55, 0.46, z0 + 4.0);
  vec3 fw = normalize(ta - ro);
  vec3 rt = normalize(cross(fw, vec3(0.0, 1.0, 0.0)));
  vec3 up = cross(rt, fw);
  vec2 sc = (vUv - 0.5) * vec2(asp, 1.0);
  vec3 rd = normalize(fw + sc.x * rt * ${FOV.toFixed(2)} + (sc.y + ${HORIZON.toFixed(2)}) * up * ${FOV.toFixed(2)});
  SUN = normalize(fw + uSunAt.x * rt * ${FOV.toFixed(2)} + (uSunAt.y + ${HORIZON.toFixed(2)}) * up * ${FOV.toFixed(2)});

  float tt = 0.05;
  bool hit = false;
  vec3 pos = ro;
  for (int i = 0; i < 72; i++) {
    pos = ro + rd * tt;
    float dy = pos.y - max(ground(pos.xz), WATER);
    if (dy < 0.002 * tt) { hit = true; break; }
    tt += max(0.03, dy * 0.45);
    if (tt > 42.0) break;
  }

  // A ray that skims the water takes more steps than the march allows. It still
  // ends on the water, which is flat, so the water runs all the way to the horizon.
  bool water = false;
  if (!hit && rd.y < -0.001) {
    tt = (ro.y - WATER) / -rd.y;
    pos = ro + rd * tt;
    hit = true;
    water = true;
  }

  vec3 col = sky(rd);
  if (hit) {
    vec3 haze = sky(normalize(vec3(rd.x, 0.09, rd.z))) * 0.8;
    float g = ground(pos.xz);
    vec3 surf;
    water = water || g < WATER;
    if (water) {
      vec2 wv = pos.xz * 3.0 + vec2(0.0, uTime * 0.5);
      vec3 n = normalize(vec3((vnoise(wv) - 0.5) * 0.07, 1.0, (vnoise(wv * vec2(1.0, 0.35) + 7.3) - 0.5) * 0.34));
      vec3 rf = reflect(rd, n);
      rf.y = abs(rf.y);
      float fres = 0.35 + 0.65 * pow(1.0 - max(dot(-rd, n), 0.0), 3.0);
      // Dimmer than the sky it mirrors, so the horizon reads as a line the sun can sink behind.
      surf = sky(rf) * fres * 0.5 + vec3(0.01, 0.014, 0.04);
      // The sun's path across the water.
      surf += vec3(1.0, 0.72, 0.46) * pow(max(dot(rf, SUN), 0.0), 90.0) * 0.5 * smoothstep(-0.03, 0.02, SUN.y);
    } else {
      float e = 0.015 + tt * 0.012;
      vec3 n = normalize(vec3(g - ground(pos.xz + vec2(e, 0.0)), e, g - ground(pos.xz + vec2(0.0, e))));
      float dif = max(dot(n, SUN), 0.0) * smoothstep(-0.04, 0.03, SUN.y);
      float rim = pow(1.0 - max(dot(n, -rd), 0.0), 3.0);
      surf = vec3(0.030, 0.034, 0.075);
      surf += vec3(0.95, 0.52, 0.34) * dif * 0.55;
      surf += vec3(0.42, 0.46, 0.92) * rim * 0.22;
      surf += vec3(0.55, 0.60, 1.0) * smoothstep(1.3, 2.6, pos.y) * (0.15 + 0.5 * n.y) * 0.5;
    }
    col = mix(surf, haze, (1.0 - exp(-tt * 0.06)) * (water ? 0.3 : 1.0));
  }
  gl_FragColor = vec4(col, hit ? 0.0 : 1.0);
}`;

/**
 * Prints the scene as dots: size carries brightness, colour carries the scene.
 * uStars brings out stars where the sky is dark.
 */
const DOTS = /* glsl */ `
uniform sampler2D uScene;
uniform vec2 uRes;
uniform float uCell;
uniform float uTime;
uniform float uStars;
varying vec2 vUv;
${NOISE}

void main() {
  vec2 q = vUv * uRes;
  vec2 id = floor(q / uCell);
  vec2 c = (id + 0.5) * uCell;

  vec4 scene = texture2D(uScene, c / uRes);
  vec3 s = scene.rgb;
  float dark = 1.0 - smoothstep(0.0, 0.22, dot(s, vec3(0.299, 0.587, 0.114)));
  float star = step(0.968, hash(id)) * scene.a * uStars * dark;
  s += vec3(0.72, 0.78, 1.0) * star * (0.3 + 0.25 * sin(uTime * 2.2 + hash(id + 3.1) * 40.0));

  float L = dot(s, vec3(0.299, 0.587, 0.114));
  float r = uCell * 0.52 * sqrt(clamp(L * 1.05, 0.0, 1.0));
  float a = smoothstep(r + 0.55, r - 0.55, distance(q, c));
  vec3 full = s / max(max(s.r, max(s.g, s.b)), 0.001);
  // Dark parts of the picture stay quiet: small dots, and dim ones.
  vec3 dotc = mix(s, full, 0.5 * smoothstep(0.03, 0.3, L));
  gl_FragColor = vec4(mix(INK, dotc, a), 1.0);
}`;

const smooth = (a: number, b: number, x: number) => {
  const k = Math.min(1, Math.max(0, (x - a) / (b - a)));
  return k * k * (3 - 2 * k);
};

export function build(
  _renderer: THREE.WebGLRenderer,
  w: number,
  h: number,
): Built {
  // The dots grow with the screen, so the picture looks the same on a large monitor.
  const unit = Math.min(w, h) < 700 ? 2 : Math.max(3, Math.round(h / 360));
  const target = new THREE.WebGLRenderTarget(
    Math.max(2, Math.ceil(w / unit)),
    Math.max(2, Math.ceil(h / unit)),
    {
      minFilter: THREE.NearestFilter,
      magFilter: THREE.NearestFilter,
      depthBuffer: false,
    },
  );
  const valley = new Pass(VALLEY, {
    uRes: { value: new THREE.Vector2(w, h) },
    uTime: { value: 0 },
    uSunAt: { value: new THREE.Vector2() },
    uDusk: { value: 0.45 },
  });
  const dots = new Pass(DOTS, {
    uScene: { value: target.texture },
    uRes: { value: new THREE.Vector2(w, h) },
    uCell: { value: unit * 4 },
    uTime: { value: 0 },
    uStars: { value: 0 },
  });

  return {
    frame(renderer, t, _dt, px, py) {
      // The sun stays in the lower part of the screen, below the text.
      const sx = px / h;
      const sy = Math.min(-0.16, Math.max(-0.42, py / h));
      const vy = (sy + HORIZON) * FOV;
      const height = vy / Math.hypot(sx * FOV, vy, 1);
      const dusk = 1 - smooth(-0.05, 0.2, height);

      valley.u.uTime.value = t;
      valley.u.uSunAt.value.set(sx, sy);
      valley.u.uDusk.value = dusk;
      valley.render(renderer, target);

      dots.u.uTime.value = t;
      dots.u.uStars.value = smooth(0.55, 1, dusk);
      dots.render(renderer, null);
    },
    dispose() {
      valley.dispose();
      dots.dispose();
      target.dispose();
    },
  };
}
