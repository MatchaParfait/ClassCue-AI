export const MEDIA_WIDTH = 480;
export const MEDIA_HEIGHT = 576;
export const MEDIA_FPS = 60;
export const PLAY_SECONDS = 4;
export const VISUAL_START = 0.10; // Exact poster frames before the rig starts moving.
export const VISUAL_END = PLAY_SECONDS - 2 / MEDIA_FPS; // The last two source frames use the poster.
export const PORTRAIT_WIDTH = 400;
export const PORTRAIT_HEIGHT = 310;
const PORTRAIT_EYE = { x: 117, y: 82 };
const PORTRAIT_SCALE = 1.27;

export type Point = { x: number; y: number };
export type Rect = Pick<DOMRect, "left" | "top" | "right" | "bottom">;
export type Extent = { width: number; height: number };
export type Pose = Point & { scale: number };
export type Rig = { eye: Point; left: number; top: number; right: number; floor: number; center: number };

export function idlePose(eye: Point): Pose {
  return { x: PORTRAIT_EYE.x - eye.x * PORTRAIT_SCALE, y: PORTRAIT_EYE.y - eye.y * PORTRAIT_SCALE, scale: PORTRAIT_SCALE };
}

const limit = (value: number, min: number, max: number) => Math.max(min, Math.min(max, value));
const lerp = (a: number, b: number, t: number) => a + (b - a) * t;
const ease = (p: number) => {
  const t = limit(p, 0, 1);
  return t * t * (3 - 2 * t);
};

export function stageAmount(seconds: number) {
  // Camera framing only: both looks are the same rigid 3D animation.
  return ease(seconds / .36) * ease((PLAY_SECONDS - seconds) / .36);
}

export function frameInViewport(guide: Rect, hero: Rect, viewport: Extent, rig: Rig, seconds: number) {
  const width = guide.right - guide.left;
  const base = idlePose(rig.eye);
  const k = width / PORTRAIT_WIDTH;
  const idle = { x: guide.left + base.x * k, y: guide.top + base.y * k, scale: base.scale * k };
  const q = stageAmount(seconds);
  const left = Math.max(0, guide.left, hero.left);
  const right = Math.min(viewport.width, guide.right, hero.right);
  const top = Math.max(0, hero.top, guide.top);
  const bottom = Math.min(viewport.height, guide.bottom, hero.bottom);
  const overhang = Math.min(56, Math.max(0, (hero.bottom - hero.top) * .32));
  const stageTop = Math.max(4, hero.top - overhang);
  const floor = bottom - 3;
  if (right - left < 24 || bottom - top < 20 || floor <= stageTop) return null;
  const stageScale = Math.min(idle.scale * .91, (floor - stageTop) / (rig.floor - rig.top),
    (right - left - 4) / (rig.right - rig.left));
  const stageX = limit((left + right) / 2 - rig.center * stageScale,
    left + 2 - rig.left * stageScale, right - 2 - rig.right * stageScale);
  return {
    x: lerp(idle.x, stageX, q),
    y: lerp(idle.y, floor - rig.floor * stageScale, q),
    scale: lerp(idle.scale, stageScale, q),
    clip: { top: lerp(top, stageTop, q), right: viewport.width - right, bottom: viewport.height - bottom, left },
  };
}
