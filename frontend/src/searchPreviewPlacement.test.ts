import { expect, it } from "vitest";
import { placeSearchPreview } from "./searchPreviewPlacement";

const dialog = { left: 600, right: 1320, top: 100, bottom: 800 };
const row = { left: 616, right: 1304, top: 400, bottom: 450 };

it("uses the outside of a search dialog when a large preview fits there", () => {
  expect(placeSearchPreview(row, dialog, { width: 1920, height: 1080 })).toMatchObject({ side: "right", width: 560, left: 1332 });
});
it.each([1099, 1024, 390])("fits a preview at width %i without covering the selected row", width => {
  const anchor = { left: 16, right: width - 16, top: 390, bottom: 440 };
  const result = placeSearchPreview(anchor, { left: 10, right: width - 10, top: 50, bottom: 700 }, { width, height: 728 })!;
  const height = result.width * 9 / 16 + 92;
  expect(result.left).toBeGreaterThanOrEqual(16);
  expect(result.left + result.width).toBeLessThanOrEqual(width - 16);
  expect(result.top).toBeGreaterThanOrEqual(16);
  expect(result.top + height).toBeLessThanOrEqual(728 - 16);
  expect(result.top + height <= anchor.top || result.top >= anchor.bottom).toBe(true);
});
it("avoids showing a preview when there is too little height around the row", () => {
  expect(placeSearchPreview({ left: 16, right: 700, top: 130, bottom: 180 }, { left: 10, right: 710, top: 10, bottom: 300 }, { width: 720, height: 300 })).toBeNull();
});

it("fits a compact preview beside the results only when the theme opts in", () => {
  const centered = { left: 360, right: 1080, top: 72, bottom: 852 };
  const viewport = { width: 1440, height: 960 };
  expect(placeSearchPreview(row, centered, viewport)?.side).toBe("below");
  expect(placeSearchPreview(row, centered, viewport, 240)).toMatchObject({ side: "right", left: 1092, width: 332 });
  expect(placeSearchPreview(row, { ...centered, left: 290, right: 1176 }, viewport, 240))
    .toMatchObject({ side: "left", left: 16, width: 262 });
});

it("falls back above or below the active row instead of making an unreadable thumbnail", () => {
  const viewport = { width: 1024, height: 720 };
  const placement = placeSearchPreview(row, { left: 152, right: 872, top: 60, bottom: 660 }, viewport, 240)!;
  expect(placement.side).toBe("above");
  expect(placement.top + placement.width * 9 / 16 + 92).toBeLessThan(row.top);
});
