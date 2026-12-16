type Rect = Pick<DOMRect, "left" | "right" | "top" | "bottom">;
type PlacementOptions = { minSideWidth?: number; controlsBottom?: number };
export type PreviewPlacement = { left: number; top: number; width: number; side: "left" | "right" | "above" | "below" };

// Keep the hovered row visible and never reserve space inside the result list.
export function placeSearchPreview(anchor: Rect, dialog: Rect, viewport: { width: number; height: number }, options: PlacementOptions = {}): PreviewPlacement | null {
  const margin = 16, gap = 12, caption = 92;
  const width = Math.min(560, Math.max(360, viewport.width * .44), viewport.width - margin * 2);
  const clamp = (value: number, low: number, high: number) => Math.max(low, Math.min(high, value));
  // A theme can opt into a smaller sidecar to leave the query and all rows visible.
  // Without a minimum this preserves the full-size preview and its original fallback.
  const right = viewport.width - dialog.right - margin - gap;
  const left = dialog.left - margin - gap;
  const sideWidth = Math.min(width, Math.max(right, left), (viewport.height - margin * 2 - caption) * 16 / 9);
  if (sideWidth >= (options.minSideWidth ?? width)) {
    const height = sideWidth * 9 / 16 + caption;
    const top = clamp((anchor.top + anchor.bottom - height) / 2, margin, viewport.height - height - margin);
    return right >= sideWidth
      ? { left: dialog.right + gap, top, width: sideWidth, side: "right" }
      : { left: dialog.left - gap - sideWidth, top, width: sideWidth, side: "left" };
  }
  // A vertical fallback may cover other result rows, never the query or controls.
  const topLimit = Math.max(margin, (options.controlsBottom ?? 0) + 4);
  const above = anchor.top - topLimit - gap;
  const below = viewport.height - anchor.bottom - margin - gap;
  const side = above >= below ? "above" : "below";
  const available = Math.max(above, below);
  if (available < caption + 100) return null;
  const fitted = Math.min(width, (available - caption) * 16 / 9);
  const fittedHeight = fitted * 9 / 16 + caption;
  return {
    left: clamp(anchor.right - fitted, margin, viewport.width - fitted - margin),
    top: side === "above" ? anchor.top - gap - fittedHeight : anchor.bottom + gap,
    width: fitted, side,
  };
}
