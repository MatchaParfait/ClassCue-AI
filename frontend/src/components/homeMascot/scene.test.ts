import { describe, expect, it } from "vitest";
import { frameInViewport, idlePose, PLAY_SECONDS, stageAmount } from "./scene";

const rig = { eye: { x: 180.29, y: 90.71 }, left: 85, top: 46, right: 363, floor: 533, center: 216 };
const desktop = { left: 1105, right: 1343, top: 82.875, bottom: 267.3125 };
const hero = { left: 32, right: 1408, top: 84, bottom: 268.3125 };

describe("home mascot framing", () => {
  it("begins and ends at the exact idle image position and clipping box", () => {
    const screen = { width: 1440, height: 900 };
    const start = frameInViewport(desktop, hero, screen, rig, 0);
    expect(start).toEqual(frameInViewport(desktop, hero, screen, rig, PLAY_SECONDS));
    expect(start!.x + rig.eye.x * start!.scale).toBeCloseTo(desktop.left + 117 * 238 / 400);
    expect(start!.y + rig.eye.y * start!.scale).toBeCloseTo(desktop.top + 82 * 238 / 400);
    expect(idlePose(rig.eye).scale).toBeCloseTo(start!.scale / (238 / 400));
    expect(start!.clip).toEqual({ left: 1105, right: 97, top: 84, bottom: 632.6875 });
  });

  it.each([
    [1440, 900, desktop, hero],
    [320, 390, { left: 165, top: 93, right: 299, bottom: 196.84 }, { left: 16, top: 80, right: 304, bottom: 269 }],
  ] as const)("keeps the complete pose in a local overflow region (%ipx)", (width, height, guide, banner) => {
    const step = frameInViewport(guide, banner, { width, height }, rig, 2);
    expect(step).not.toBeNull();
    expect(step!.x + rig.left * step!.scale).toBeGreaterThanOrEqual(step!.clip.left);
    expect(step!.x + rig.right * step!.scale).toBeLessThanOrEqual(width - step!.clip.right);
    expect(step!.y + rig.floor * step!.scale).toBeLessThan(height - step!.clip.bottom);
    expect(step!.y + rig.top * step!.scale).toBeGreaterThanOrEqual(step!.clip.top - .01);
    expect(step!.y + rig.top * step!.scale).toBeLessThan(banner.top);
  });

  it("does not leave a floating frame after the hero scrolls away or collapses", () => {
    expect(frameInViewport({ left: 165, top: -190, right: 299, bottom: -86 },
      { left: 16, top: -203, right: 304, bottom: -14 }, { width: 320, height: 390 }, rig, 1)).toBeNull();
    expect(frameInViewport({ ...desktop, right: desktop.left }, hero, { width: 1440, height: 900 }, rig, 1)).toBeNull();
  });

  it("forms a single smooth opening and closing envelope, never extending past the rest pose", () => {
    const series = Array.from({ length: 401 }, (_, i) => stageAmount(i / 100));
    expect(series[0]).toBe(0);
    expect(series[400]).toBe(0);
    expect(series[36]).toBe(1);
    expect(series[364]).toBeCloseTo(1);
    expect(series.slice(1, 37).every((v, i) => v >= series[i])).toBe(true);
    expect(series.slice(365).every((v, i) => v <= series[364 + i])).toBe(true);
    expect(stageAmount(-1)).toBe(0);
    expect(stageAmount(7)).toBe(0);
  });
});
