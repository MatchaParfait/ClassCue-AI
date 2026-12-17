import * as THREE from 'three';
import { rowPhase } from './scenes/asr-layout.js';
import { AsrLoom, loomPalette } from './asr-loom.js';

// A monotonic source watermark survives polling, rolling previews and remounts.
export class TranscriptArrivals {
  constructor(previous) { this.primed = previous?.primed ?? false; this.until = previous?.until ?? -1; }
  observe(subtitles, enabled) {
    const fresh = subtitles.filter(s => s.text.trim() && s.end_ms > this.until);
    const first = !this.primed;
    this.primed = true;
    for (const s of fresh) this.until = Math.max(this.until, s.end_ms);
    return !first && enabled ? fresh.map(s => s.id) : [];
  }
  snapshot() { return { primed: this.primed, until: this.until }; }
}

const pointVertex = `
  attribute float seed;
  uniform float clock;
  uniform float size;
  varying float light;
  void main() {
    vec4 p = modelViewMatrix * vec4(position, 1.0);
    gl_Position = projectionMatrix * p;
    gl_PointSize = clamp(size * 38.0 / max(10.0, -p.z), 1.0, size * 2.0);
    light = .65 + .35 * sin(seed * 18.0 + clock * .22);
  }`;
const pointFragment = `
  uniform vec3 tint;
  uniform float opacity;
  varying float light;
  void main() {
    float r = length(gl_PointCoord - .5) * 2.0;
    float a = (1.0 - smoothstep(.10, 1.0, r)) * opacity * light;
    if (a < .003) discard;
    gl_FragColor = vec4(tint, a);
  }`;

function points(positions, tint, size, opacity) {
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
  geometry.setAttribute('seed', new THREE.Float32BufferAttribute(positions.filter((_, i) => i % 3 === 0).map((_, i) => (i * .618034) % 1), 1));
  const material = new THREE.ShaderMaterial({ vertexShader: pointVertex, fragmentShader: pointFragment,
    uniforms: { clock: { value: 0 }, tint: { value: tint }, size: { value: size }, opacity: { value: opacity } },
    transparent: true, depthTest: true, depthWrite: false, blending: THREE.AdditiveBlending });
  const mesh = new THREE.Points(geometry, material);
  mesh.frustumCulled = false;
  return mesh;
}

export class AsrStage {
  constructor(scene, variant = 'nailong') {
    const palette = loomPalette(variant);
    this.tint = new THREE.Vector3(...palette[1]);
    this.group = new THREE.Group(); scene.add(this.group);
    this.group.visible = false;
    this.bursts = 0; this.pending = null; this.started = null; this.disposed = false;
    this.loom = new AsrLoom(this.group, palette);
    this.row = 0;
    this.flow = points(new Array(48 * 3).fill(0), this.tint, 3.6, .92);
    this.flow.visible = false; this.group.add(this.flow);
    this.arrival = points([0, 0, 0], this.tint, 76, 0);
    this.arrival.visible = false; this.group.add(this.arrival);
    this.target = new THREE.Vector3();
    this.sample = new THREE.Vector3();
    this.curve = new THREE.QuadraticBezierCurve3();
  }

  enqueue(ids) { if (ids.length) this.pending = new Set(ids); }
  update(clock, { active, reduced, records = [], positionOf, presence = 1, subtitles, flowClock = 0, degraded = false }) {
    if (this.disposed) return;
    this.group.visible = active;
    if (!active || reduced) {
      this.pending = null; this.started = null; this.destination = null; this.flow.visible = this.arrival.visible = false;
    }
    if (!active) return;
    if (this.destination) {
      if (this.destination.queued || this.destination.departure < 1e6) {
        this.destination = this.started = null;
        this.flow.visible = this.arrival.visible = false;
      } else if (positionOf) {
        // Follow the actual moving cell, rather than the prior frame's position.
        this.target.copy(positionOf(this.destination));
        this.curve.v2.copy(this.target);
      }
    }
    if (this.started === null && this.pending) {
      let record;
      for (let i = records.length - 1; i >= 0; --i) {
        const r = records[i];
        if (this.pending.has(r.subtitleId) && r.departure >= 1e6) { record = r; break; }
      }
      if (record && positionOf) {
        this.target.copy(positionOf(record));
        this.row = record.asr ? rowPhase(record.asr) : 0;
        this.destination = record;
        this.curve.v0.set(11.8, -4.70, -9);
        this.curve.v1.set(7.4, -4.3, -2);
        this.curve.v2.copy(this.target);
        this.started = clock; this.pending = null; this.bursts++;
      }
    }
    const p = this.started === null ? 2 : (clock - this.started) / 1.34;
    const pulse = Math.max(0, 1 - Math.abs(p - 1) / .40);
    this.loom.update(clock, { reduced, degraded, subtitles, presence, flowClock, row: this.row, pulse });
    if (this.started === null) return;
    this.flow.visible = p < 1 && !degraded;
    if (this.flow.visible) {
      const attr = this.flow.geometry.attributes.position;
      for (let i = 0; i < attr.count; i++) {
        const t = Math.max(0, Math.min(1, p - i * .0025));
        const point = this.curve.getPoint(t * t * (3 - 2 * t), this.sample);
        point.y += Math.sin(i * 2.4) * .017;
        attr.setXYZ(i, point.x, point.y, point.z);
      }
      attr.needsUpdate = true;
      this.flow.material.uniforms.opacity.value = Math.min(1, p * 6, (1 - p) * 7) * .70;
    }
    this.arrival.visible = pulse > 0;
    this.arrival.position.copy(this.target);
    this.arrival.material.uniforms.opacity.value = pulse * .42;
    if (p >= 1.4) this.started = this.destination = null;
  }

  dispose() {
    if (this.disposed) return;
    this.disposed = true; this.group.removeFromParent();
    this.group.traverse(object => { object.geometry?.dispose(); object.material?.dispose(); });
    this.loom.dispose();
    this.pending = this.destination = null;
  }
}
