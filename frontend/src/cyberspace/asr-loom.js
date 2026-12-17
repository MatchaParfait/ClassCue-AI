import * as THREE from 'three';
import { infinityFrame, RIPPLE, RIPPLE_GLSL } from './scenes/asr-layout.js';

const SAMPLES = 128;
const WINDOW_MS = 32000;

// This is subtitle cadence, not a microphone level meter. A bin covers 250 ms
// of source time; spaces between segments stay dark. Never read the media file.
export function speechScore(subtitles, bins = new Uint8Array(SAMPLES)) {
  bins.fill(0);
  const end = subtitles.reduce((t, s) => s.text.trim() && s.end_ms > s.start_ms && Number.isFinite(s.end_ms) ? Math.max(t, s.end_ms) : t, 0);
  if (!end) return bins;
  const start = end - WINDOW_MS;
  for (const s of subtitles) {
    if (s.end_ms <= start || !(s.end_ms > s.start_ms) || !s.text.trim()) continue;
    const a = Math.max(0, Math.floor((s.start_ms - start) * bins.length / WINDOW_MS));
    const b = Math.min(bins.length, Math.ceil((s.end_ms - start) * bins.length / WINDOW_MS));
    const count = Array.from(s.text.replace(/\s/gu, '')).length;
    const strength = Math.min(255, Math.round(55 + 27000 * count / (s.end_ms - s.start_ms)));
    for (let i = a; i < b; i++) {
      const edge = Math.min(1, (i - a + .65) / 2, (b - i - .35) / 2);
      bins[i] = Math.max(bins[i], Math.round(strength * edge));
    }
  }
  return bins;
}

export function loomPalette(variant) {
  if (variant.startsWith('dafeiyu')) return [[.20,.69,1.00], [.37,1.00,.89], [.27,.32,1.00]];
  if (variant === 'gpt') return [[.69,.54,1.00], [.47,.89,1.00], [.98,.37,.76]];
  return [[1.00,.65,.13], [1.00,.94,.47], [1.00,.28,.11]];
}

function surface(steps, across, project) {
  const positions = [], axes = [], uvs = [], indices = [];
  for (let i = 0; i <= steps; i++) {
    const phase = i / steps;
    const { center, normal } = project(phase);
    across.forEach((s, j) => {
      positions.push(...center); axes.push(...normal); uvs.push(phase, s);
      if (!i || !j) return;
      const k = i * across.length + j;
      indices.push(k - across.length - 1, k - 1, k, k, k - across.length, k - across.length - 1);
    });
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
  geometry.setAttribute('axis', new THREE.Float32BufferAttribute(axes, 3));
  geometry.setAttribute('uv', new THREE.Float32BufferAttribute(uvs, 2));
  geometry.setIndex(indices);
  return geometry;
}

const globals = /* glsl */`
  uniform float clock, flowClock, unfold, pulse, origin, motion;
  uniform vec3 tint, ice, ink;
  uniform sampler2D score;
  const float TAU = 6.2831853;
  varying vec2 coord;
  varying float depth;
`;
const filament = /* glsl */`
  float strand(float d, float width) {
    float aa = max(.0001, fwidth(d) * .55);
    return 1.0 - smoothstep(max(0., width - aa), width + aa, abs(d));
  }
  float bell(float d) { return exp2(-d*d); }
`;

// Both sides start as standing sound waves, and fold onto the exact same
// arc-length parametrisation, yaw, section and flow clock as the actual glyphs.
const weaveVertex = /* glsl */`
  attribute vec3 axis;
  ${RIPPLE_GLSL}
  void main() {
    coord = uv;
    float s = uv.x, a = uv.y, t = TAU * s;
    float turn = sin(t);
    float x = cos(t);
    float m = clock * .93;
    float side = 2.*smoothstep(-.26,.26,turn) - 1.;
    float swell = .65 + .35 * sin(x*6. - m + side);
    float wave = sin(2.*t)*(.9 + 3.4*swell) + sin(5.*t + m) * .55;
    float twist = cos(x*6. + side + m*.7);
    vec3 sound = vec3(29.*x, 3.3 + wave + a*(1.+1.12*twist) + a*a*.20, -13. + turn*2. + a*.45);
    float ripple = ringRipple(s, flowClock) * 2.3 * ${RIPPLE.amplitude} * motion;
    vec3 q = position + axis*(a*2.3 + ripple);
    q.z += cos(a*1.1) * 1.472;
    vec3 band = vec3(.8660254*q.x + .5*q.z, q.y + 3.6, -.5*q.x + .8660254*q.z - 10.54);
    vec3 p = mix(sound, band, unfold);
    depth = smoothstep(-18.,-4.,p.z);
    gl_Position = projectionMatrix * modelViewMatrix * vec4(p,1.);
  }
`;

const weaveFragment = /* glsl */`
  void main() {
    float s = coord.x, a = coord.y, v = abs(a);
    float theta = TAU*s;
    float light = .5 + .5*cos(theta*3. - clock*1.3 + a*.68);
    float edge = v - 1.166;
    float falloff = 1. - smoothstep(1.13,1.57,v);
    float track = texture2D(score, vec2(s,.5)).r;
    float distanceToRow = abs(fract(s - origin + .5) - .5);
    float burst = bell(distanceToRow*12.)*pulse;
    vec3 hue = mix(ink, tint, .18 + .74*light);
    vec3 rim = mix(tint, ice, .5+.5*cos(theta*2. + clock*1.1 + a));
    float shuttle = pow(max(0.,cos(theta*2.-clock*1.8)),24.);
    // Distinct crossing fibres in the listening pose; switch to fine ruled
    // paper behind the text, so the moving weave never erases the glyphs.
    float weave = a*7. + .25*sin(theta*6. + clock);
    float warp = strand(fract(weave+.5)-.5,.055);
    float glare = bell((a - sin(theta*3.-clock*.7)*.65)*2.3);
    float lead = a - .38*sin(theta*5.-clock*1.45);
    float focus = pow(max(0.,cos(theta*4. - clock*1.6 + a*.16)),8.);
    vec3 waiting = hue*(.23+warp*.79)*(.62+light) + rim*(.26*glare + .63*strand(a,.014));
    waiting += (rim+vec3(.24)) * (strand(edge,.018)*.92 + bell(edge*9.)*.30);
    waiting += mix(ice,vec3(1.),focus) * (bell(lead*4.)*.24 + strand(lead,.017))*(.42+focus);
    float fade = smoothstep(.015,.35,abs(sin(theta)));
    float paper = 1. - smoothstep(1.11,1.18,v);
    float weaveLight = .025 + .085*glare + .052*track + burst*.12;
    vec3 fabric = (vec3(.012,.018,.040) + hue*weaveLight + ink*(.045+.055*light))*paper;
    float hair = strand(edge,.017) + .54*strand(edge-.072,.006);
    float mesh = .08 * strand(fract(s*162.+.5)-.5,.035) * paper;
    float signal = .35 + .48*light + .55*shuttle + .6*burst;
    fabric += rim*(hair*signal + bell(edge*8.5)*(.35+.26*burst) + mesh*.48);
    fabric += tint*bell(edge*4.)*(.12+.23*light);
    fabric += ice * (hair+.18*bell(edge*3.)) * (.30+shuttle);
    fabric += vec3(1.)*(.60*shuttle+.46*burst)*strand(edge,.011);
    // A tiny secondary timing track lives outside the type.
    fabric += ice * strand(edge-.135,.010)*track*step(0.,a)*.68;
    float z = .69+.31*depth;
    vec3 color = mix(waiting, fabric, unfold)*z;
    float alpha = mix((.60+.35*light)*fade, mix(.86,.97,paper), unfold)*falloff;
    if (alpha < .003) discard;
    gl_FragColor = vec4(color, alpha);
  }
`;

// A calibrated halo opens into a wide receiving orbit. Build a thin annulus,
// not a viewport-sized transparent plane, so its centre costs no fragments.
const orbitVertex = /* glsl */`
  void main(){
    coord=uv;
    float t=TAU*uv.x;
    vec2 ring = vec2(cos(t),sin(t));
    vec2 radius = mix(vec2(9.1),vec2(18.6,8.28),unfold);
    vec2 p = ring*(radius+uv.y*1.24);
    p.y += 3.2;
    p.x -= 2.5*unfold;
    depth=.6+.4*ring.y;
    gl_Position=projectionMatrix*modelViewMatrix*vec4(p,-14.5,1.);
  }
`;
const orbitFragment = /* glsl */`
  void main(){
    float s=coord.x, a=coord.y;
    float glint = pow(max(0.,cos((s*2. - clock*.077)*TAU)),16.);
    float spokes = strand(fract(s*180.+.5)-.5,.046);
    float major = strand(fract(s*36.+.5)-.5,.06);
    float ticks = spokes*step(.13,a)*step(a,.29+.18*major);
    float sweep = .5+.5*sin(s*TAU*6.-clock);
    vec3 color=mix(tint,ice,glint);
    float l = strand(a,.022)*(.32+sweep*.38+glint*.92) + bell(a*3.)*(.13+glint*.32)
      + ticks*(.33+.34*major) + strand(a+.23,.012)*step(.2,sweep)*.15
      + strand(a-.60,.008)*step(.83,sweep)*.4;
    float twinkle = pow(max(0.,cos((s*2.-clock*.077)*TAU)),400.);
    l += glint*bell(a*1.8)*.22 + twinkle*(.55*bell(a*2.) + 1.9*bell(a*8.));
    gl_FragColor=vec4(color,l*(1.-unfold)*(.51+.49*depth));
  }
`;

const scoreVertex = /* glsl */`
  void main(){
    coord=uv;
    depth=0.;
    gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);
  }
`;
const scoreFragment = /* glsl */`
  void main(){
    float x = coord.x, y = (coord.y-.5)*2.;
    float u = (floor(x*${SAMPLES}.0)+.5)/${SAMPLES}.0;
    float v = texture2D(score,vec2(u,.5)).r;
    float width = .16 + .06*v;
    float ticks = strand(fract(x*${SAMPLES}.0)-.5,width);
    float focus = bell((x-.963)*12.);
    float bars = ticks * (1. - smoothstep(.01+.66*v,.06+.66*v,abs(y)));
    float edge = smoothstep(.0,.09,x)*(1.-smoothstep(.96,1.,x));
    vec3 color=mix(tint,ice,.45*v + .4*focus);
    float l = strand(y,.009)*.44 + bell(y*3.)*.082 + bars*(.25 + .60*v + .28*pulse*focus);
    gl_FragColor=vec4(color,l*edge*unfold);
  }
`;


// A sparse far field for depth. One bounded draw; no per-frame buffer churn.
function dust(uniforms) {
  const points = [];
  for (let i = 1; i <= 1350; i++) {
    const x = (i * .618033989) % 1;
    const y = (i * .754877666) % 1;
    points.push((x - .5) * 80, (y - .5) * 42 + 2, -21 - i % 11);
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute('position', new THREE.Float32BufferAttribute(points, 3));
  const material = new THREE.ShaderMaterial({ uniforms, transparent: true, depthWrite: false,
    blending: THREE.AdditiveBlending,
    vertexShader: globals + `
      void main() {
        float seed=fract(position.x*13.23+position.y*8.53);
        float glow=pow(seed,15.);
        vec3 p=position;
        p.y+=.22*sin(seed*23.+clock*.2);
        gl_Position=projectionMatrix*modelViewMatrix*vec4(p,1.);
        gl_PointSize=1.35+2.4*glow+step(.94,glow)*12.;
        depth=.12+seed*.44+.20*sin(clock*.92+position.z);
        coord=vec2(seed,glow);
      }
    `,
    fragmentShader: globals + `
      void main() {
        vec2 v=gl_PointCoord-.5;
        float r=dot(v,v);
        float pin=exp2(-r*9.);
        float star=exp2(-r*38.) + exp2(-r*9.)*.12 + .33*exp2(-min(v.x*v.x,v.y*v.y)*730.-r*14.);
        vec3 color=mix(tint,vec3(1.),coord.x*.82);
        gl_FragColor=vec4(color,mix(pin,star,step(.94,coord.y))*depth);
      }
    `,
  });
  const stars = new THREE.Points(geometry, material);
  stars.frustumCulled = false;
  stars.renderOrder = -8;
  return stars;
}

export class AsrLoom {
  constructor(group, palette) {
    const [tint, ice, ink] = palette.map(rgb => new THREE.Vector3(...rgb));
    this.bins = new Uint8Array(SAMPLES);
    this.texture = new THREE.DataTexture(this.bins, SAMPLES, 1, THREE.RedFormat);
    this.texture.needsUpdate = true;
    const uniforms = this.uniforms = {
      tint: { value: tint }, ice: { value: ice }, ink: { value: ink },
      clock: { value: 0 }, flowClock: { value: 0 }, unfold: { value: 0 },
      origin: { value: 0 }, pulse: { value: 0 }, motion: { value: 0 }, score: { value: this.texture },
    };
    const make = (geometry, vertex, fragment, order, solid = false) => {
      const material = new THREE.ShaderMaterial({
        uniforms, vertexShader: globals + vertex, fragmentShader: globals + filament + fragment,
        transparent: true, side: THREE.DoubleSide, depthWrite: solid, depthTest: true,
        blending: solid ? THREE.NormalBlending : THREE.AdditiveBlending,
      });
      material.forceSinglePass = true;
      const mesh = new THREE.Mesh(geometry, material);
      mesh.frustumCulled = false;
      mesh.renderOrder = order;
      group.add(mesh);
      return mesh;
    };
    this.stars = dust(uniforms);
    group.add(this.stars);
    const strip = surface(288, [-1.6,-1.1,-.55,0,.55,1.1,1.6], infinityFrame);
    this.weave = make(strip, weaveVertex, weaveFragment, -3, true);
    const circle = surface(256, [-1,1], () => ({center:[0,0,0],normal:[0,0,0]}));
    this.orbit = make(circle, orbitVertex, orbitFragment, -6);
    this.score = make(new THREE.PlaneGeometry(17.6,1.46), scoreVertex, scoreFragment, -4);
    this.score.position.set(3.75,-4.70,-9);
  }

  update(clock, { reduced, degraded, subtitles, presence, flowClock, row, pulse }) {
    const u = this.uniforms;
    u.clock.value = reduced ? 0 : clock;
    u.flowClock.value = flowClock;
    const turn = Math.min(1, presence / .72);
    u.unfold.value = turn * turn * (3 - 2 * turn);
    u.motion.value = reduced ? 0 : 1;
    u.pulse.value = reduced ? 0 : pulse;
    u.origin.value = row;
    // The two translucent waiting wings can cross each other. Only the
    // unfolded near strip needs to occlude lettering on the rear crossing.
    this.weave.material.depthWrite = presence > .71;
    this.weave.position.y = reduced ? 0 : Math.sin(clock*.48) * .14 * presence;
    this.orbit.visible = !degraded && u.unfold.value < 1;
    this.stars.visible = !degraded;
    this.score.visible = presence > .01 && Boolean(subtitles?.length);
    if (this.source !== subtitles) {
      this.source = subtitles;
      speechScore(subtitles ?? [], this.bins);
      this.texture.needsUpdate = true;
    }
  }

  dispose() {
    this.texture.dispose();
    this.source = null;
  }
}
