import type { MascotLook } from "./preference";
import { MEDIA_FPS, type Point, type Rig } from "./scene";

// Pixel coordinates measured on the authored 480 × 576 neutral render.
type Box = readonly [number, number, number, number];
type Iris = { cropRect: Box; spriteRect: Box; safeTravelPx: readonly [number, number]; clipPolygonPx: ReadonlyArray<readonly [number, number]> };
const LOOKS: Record<MascotLook, { eye: Point; irises: Iris[] }> = {
  flat: { eye: {"x": 180.29, "y": 90.71}, irises: [
    {"cropRect": [166, 77, 31, 28], "spriteRect": [0, 0, 31, 28], "safeTravelPx": [3.1, 2.15], "clipPolygonPx": [[186, 78], [182, 79], [179, 81], [174, 88], [174, 92], [173, 93], [174, 97], [177, 101], [181, 102], [181, 102], [188, 99], [192, 95], [194, 91], [195, 84], [194, 81], [190, 78]]},
    {"cropRect": [147, 70, 17, 24], "spriteRect": [34, 0, 17, 24], "safeTravelPx": [0.68, 1.04], "clipPolygonPx": [[162, 72], [157, 78], [153, 89], [154, 89], [156, 83], [163, 72]]},
  ] },
  matte: { eye: {"x": 180.14, "y": 91.17}, irises: [
    {"cropRect": [166, 77, 31, 28], "spriteRect": [0, 0, 31, 28], "safeTravelPx": [3.1, 2.15], "clipPolygonPx": [[189, 78], [183, 79], [180, 81], [176, 85], [174, 89], [174, 97], [175, 99], [178, 101], [185, 101], [192, 95], [195, 87], [194, 82], [189, 78]]},
    {"cropRect": [147, 70, 17, 24], "spriteRect": [34, 0, 17, 24], "safeTravelPx": [0.68, 1.04], "clipPolygonPx": [[163, 72], [156, 80], [154, 86], [154, 89], [154, 89], [158, 83], [158, 80], [160, 76], [163, 72]]},
  ] },
};
export const EYE_BOX: Box = [147, 70, 50, 35];
// Inside the neutral silhouette; transparent corners must never receive clicks.
export const HIT_BOX: Box = [88, 50, 254, 217];
export const HIT_OUTLINE = [
  [205, 51], [220, 51], [241, 62], [253, 80], [260, 96], [264, 123],
  [284, 151], [309, 182], [320, 205], [332, 237], [338, 266],
  [92, 266], [99, 249], [117, 214], [139, 181], [160, 163], [168, 143],
  [166, 129], [158, 116], [152, 106], [154, 87], [166, 71], [185, 57],
];
export const VIDEO_TYPE = 'video/webm; codecs="vp9"';

export function mascotArt(look: MascotLook) {
  const prefix = `${import.meta.env.BASE_URL}art/naiwa/naiwa-${look}-`;
  return {
    idle: prefix + "idle.png",
    // The desktop host may cache the older 30 fps file at this path for an hour.
    video: prefix + `laugh.webm?v=${MEDIA_FPS}`,
    eyeBase: prefix + "eye-base.png",
    eyeSheet: prefix + "eyes.png",
    irises: LOOKS[look].irises,
    // Conservative alpha envelope over both complete animations.
    rig: { eye: LOOKS[look].eye, left: 85, top: 46, right: 363, floor: 533, center: 216 } satisfies Rig,
  };
}
