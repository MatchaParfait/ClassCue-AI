import { PerspectiveCamera, Vector3, Vector4 } from 'three';
import { expect, it } from 'vitest';
import { updateWitness } from './scenes/evidence-lens.js';
import { GravityJourney } from './scenes/gravity-journey.js';

it('binds a finite transit to the projected, visible inscription after the camera arrives', () => {
  const camera = new PerspectiveCamera(50, 1.2, .1, 220);
  const anchor = { center: new Vector3(.7, .2, -9) };
  const uniform = new Vector4();
  const journey = new GravityJourney();
  journey.start({ serial: 1, keys: ['3:1'] });
  const step = (dt, enabled = true) => { journey.advance(dt); updateWitness(uniform, anchor, camera, journey, enabled); };
  step(1.5); expect(uniform.w).toBe(0);
  step(.8); expect(uniform.w).toBe(1); expect(uniform.z).toBeGreaterThan(0);
  expect(uniform.x).toBeCloseTo(anchor.center.clone().project(camera).x);
  const frozen = uniform.clone();
  step(0); expect(uniform).toEqual(frozen);
  step(0, false); expect(uniform.w).toBe(0);
  step(1.8); expect(uniform.w).toBe(0);
});

it('never draws a cue for unseen or missing evidence, reset, or reduced motion', () => {
  const camera = new PerspectiveCamera(50, 1.2, .1, 220);
  const uniform = new Vector4(1, 1, 1, 1);
  const journey = new GravityJourney();
  journey.start({ serial: 1, keys: ['3:1'] }); journey.advance(2);
  for (const center of [null, new Vector3(.2, .2, 2), new Vector3(10, 0, -3)]) {
    updateWitness(uniform, center && { center }, camera, journey, true);
    expect(uniform.toArray()).toEqual([0, 0, 0, 0]);
  }
  journey.advance(0, true);
  updateWitness(uniform, { center: new Vector3(1, 0, -3) }, camera, journey, true);
  expect(uniform.w).toBe(0);
  journey.start({ serial: 2, reset: true }); journey.advance(1);
  updateWitness(uniform, { center: new Vector3(1, 0, -3) }, camera, journey, true);
  expect(uniform.w).toBe(0);
});
