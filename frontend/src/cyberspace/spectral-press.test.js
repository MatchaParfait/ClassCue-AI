import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { SpectralPress } from './scenes/spectral-press.js';
import { GravityJourney } from './scenes/gravity-journey.js';
import { subtitlePhrases } from './scenes/gravity-atlas.js';
import { mapMarkers } from './scenes/core.js';

const subtitles = [{ id: 9, start_ms: 100, end_ms: 6500, text: '问题很小时，可以直接求解。' }];
const marker = { id: -8, start_ms: 100, end_ms: 6500, title: '递归边界', source_quote: '可以直接求解' };
const mappings = mapMarkers({ subtitles, markers: [marker] });
const entries = subtitlePhrases(subtitles);
const anchor = { entry: entries[0], matched: [6,7,8,9,10,11] };
const atlas = { entries, markerByKey: new Map(mappings[0].keys.map(k => [k, -8])) };
let press, ctx, journey, u;
beforeEach(() => {
  ctx = { fillText: vi.fn(), fillRect: vi.fn(), measureText: text => ({ width: Array.from(text).length * 42 }) };
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(ctx);
  u = {}; press = new SpectralPress(u); journey = new GravityJourney();
});
afterEach(() => { press.dispose(); vi.restoreAllMocks(); });

it('has no placeholder text when the transcript is empty and clears a previous result', () => {
  const empty = { entries: [], markerByKey: new Map() };
  press.update(empty, null, null, journey, 0, 1);
  expect(ctx.fillText).not.toHaveBeenCalled();
  expect(u.uPrintMap.value).toBeNull();
  press.update(atlas, null, null, journey, 1, 1);
  expect(ctx.fillText.mock.calls[0][0]).toBe(entries[0].text);
  expect(u.uPrint.value.y).toBeLessThan(0);
  press.update(empty, null, null, journey, 1.1, 1);
  expect(u.uPrint.value.toArray()).toEqual([0, 0, 0, 0]);
});

it('prints exactly the matched quote and title once, follows the existing clock and releases the plate', () => {
  journey.start({ serial: 1, keys: mappings[0].keys }); journey.advance(.8);
  const draw = () => press.update(atlas, anchor, mappings[0], journey, 1.9, .8);
  draw();
  expect(ctx.fillText.mock.calls.map(c => c[0])).toEqual([marker.source_quote, marker.title]);
  expect(u.uPrint.value.toArray()).toEqual([4, .8, .8, 6]);
  const version = u.uPrintMap.value.version;
  journey.advance(0); draw();
  expect(u.uPrint.value.y).toBe(.8);
  journey.advance(1.3); draw();
  expect(u.uPrint.value.y).toBeCloseTo(2.1);
  expect(u.uPrintMap.value.version).toBe(version);
  journey.advance(3); draw();
  expect(u.uPrint.value.x).toBe(0);
  const release = vi.spyOn(u.uPrintMap.value, 'dispose');
  press.dispose(); expect(release).toHaveBeenCalledOnce();
});

it('never presents a time-only overlap, stale key, absent anchor, or reset as matched output', () => {
  journey.start({ serial: 1, keys: mappings[0].keys }); journey.advance(1.8);
  const [segment] = mapMarkers({ subtitles, markers: [{ ...marker, source_quote: '并非原文' }] });
  expect(segment.match).toBe('segment');
  for (const [a, m] of [[anchor, segment], [null, mappings[0]], [anchor, { ...mappings[0], id: 2 }]]) {
    press.update(atlas, a, m, journey, .5, 1);
    expect(u.uPrint.value.y).toBeLessThan(0);
  }
  journey.start({ serial: 2, reset: true });
  press.update(atlas, anchor, mappings[0], journey, .5, 1);
  expect(ctx.fillText.mock.calls.map(c => c[0])).toEqual([entries[0].text]);
});

it('shows a still, bounded excerpt for reduced motion without tearing a non-BMP character', () => {
  const title = '一二三四五六七八九𠮷学十一';
  journey.start({ serial: 1, keys: mappings[0].keys }); journey.advance(0, true);
  press.update(atlas, anchor, { ...mappings[0], title }, journey, 0, 1);
  expect(ctx.fillText.mock.calls.at(-1)[0]).toBe('一二三四五六七八九𠮷…');
  expect(u.uPrint.value.w).toBe(-6);
});

it('elides still excerpts on portrait, restores moving text, and ignores equal API refreshes', () => {
  journey.advance(0, true);
  press.update(atlas, null, null, journey, 0, 1, .7);
  expect(ctx.fillText.mock.calls.at(-1)[0]).toBe('问题很小时，…');
  const cloned = { ...atlas, entries: entries.map(entry => ({ ...entry })) };
  press.update(cloned, null, null, journey, 0, 1, .7);
  expect(ctx.fillText).toHaveBeenCalledOnce();
  journey.advance(0, false);
  press.update(cloned, null, null, journey, 0, 1, .7);
  expect(ctx.fillText.mock.calls.at(-1)[0]).toBe(entries[0].text);
});
