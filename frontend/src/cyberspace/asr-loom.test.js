import { expect, it, vi } from 'vitest';
import { Scene, Vector3 } from 'three';
import { AsrStage } from './asr-stage.js';
import { speechScore, loomPalette } from './asr-loom.js';

const sample = (start_ms, end_ms, text) => ({ start_ms, end_ms, text });
const lines = [sample(0, 1000, '甲乙'), sample(28000, 30000, '丙'), sample(31500, 32000, '丁')];
const active = { active: true, reduced: false, subtitles: lines, flowClock: 4 };

it('indexes the last 32 seconds by real subtitle duration, leaving gaps and invalid spans unlit', () => {
  const bins = speechScore(lines);
  expect(bins).toHaveLength(128);
  expect(bins[0]).toBeGreaterThan(0);
  expect(bins.slice(4, 112).some(Boolean)).toBe(false);
  expect(bins[113]).toBeGreaterThan(0);
  expect(bins.slice(120, 126).some(Boolean)).toBe(false);
  expect(bins[127]).toBeGreaterThan(0);
  expect(speechScore([...lines, sample(33000, 33000, '错'), sample(34000, 35000, '   ')])).toEqual(bins);
  expect(speechScore([...lines].reverse())).toEqual(bins);
  expect(speechScore([]).some(Boolean)).toBe(false);
});

it('encodes cadence, not a random level or amount of completed work', () => {
  const short = speechScore([sample(0, 1000, '声')]);
  const fast = speechScore([sample(0, 1000, '声纹织机')]);
  expect(fast[126]).toBeGreaterThan(short[126]);
  expect(speechScore([sample(0, 1000, '声 纹 织 机')])).toEqual(fast);
  const rolled = speechScore([...lines, sample(64000, 65000, '尾')]);
  expect(rolled.slice(0, 124).some(Boolean)).toBe(false);
  expect(rolled[126]).toBeGreaterThan(0);
});

it('follows the live glyph and releases the flight when the source is evicted', () => {
  const stage = new AsrStage(new Scene());
  const destination = { subtitleId: 9, asr: { slot: 2, slots: 8 }, departure: 1e6 };
  const pos = new Vector3(2, 1, 2);
  const context = { ...active, records: [destination], positionOf: () => pos };
  stage.enqueue([9]);
  stage.update(.1, context);
  expect(stage.loom.uniforms.origin.value).toBe(.25);
  pos.set(3, 2, 1);
  stage.update(.3, context);
  expect(stage.curve.v2.toArray()).toEqual([3, 2, 1]);
  destination.queued = true;
  stage.update(.8, context);
  expect(stage.flow.visible).toBe(false);
  expect(stage.loom.uniforms.pulse.value).toBe(0);
  expect(stage.destination).toBeNull();
  stage.dispose();
});

it('uses bounded buffers and reuses the same cadence texture across frames and theme choices', () => {
  const stage = new AsrStage(new Scene(), 'dafeiyu-rice');
  const loom = stage.loom, texture = loom.texture;
  const dispose = vi.spyOn(texture, 'dispose');
  stage.update(.1, active);
  const version = texture.version;
  for (let frame = 0; frame < 40; frame++) stage.update(1 + frame / 30, active);
  expect(texture.version).toBe(version);
  expect(loom.weave.geometry.attributes.position.count).toBeLessThan(2500);
  expect(loom.weave.material.depthWrite).toBe(true);
  stage.update(3, { ...active, presence: 0, subtitles: [] });
  expect(texture.version).toBe(version + 1);
  expect(loom.weave.material.depthWrite).toBe(false);
  expect(loom.score.visible).toBe(false);
  stage.update(4, { ...active, degraded: true, reduced: true });
  expect(loom.orbit.visible).toBe(false);
  expect(loom.uniforms.motion.value).toBe(0);
  expect(loom.uniforms.clock.value).toBe(0);
  expect(loom.score.visible).toBe(true);
  stage.dispose(); stage.dispose();
  expect(dispose).toHaveBeenCalledOnce();
  expect(loomPalette('dafeiyu-rice')).toEqual(loomPalette('dafeiyu31'));
  expect(loomPalette('gpt')).not.toEqual(loomPalette('gravity'));
});
