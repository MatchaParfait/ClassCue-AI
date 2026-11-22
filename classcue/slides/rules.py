"""Visual rules for recognizing page changes and choosing representative slides.
根据画面变化识别 PPT 翻页，并选出有代表性的截图。
"""

from __future__ import annotations

from collections import OrderedDict
from functools import lru_cache

import cv2
import numpy as np
from skimage.metrics import structural_similarity

from .features import MaskedFeature
from .models import SlideCandidate, SlideRoi, check_stop

STABLE_WINDOW_MS = 1500
REPRESENTATIVE_TAIL_MS = 500
PRIMARY_MIN_DURATION_MS = 10_000
AUXILIARY_MIN_DURATION_MS = 2_000
FEATURE_WIDTH = 320
REFINE_WIDTH = 640
PIXEL_THRESHOLD = 18
COLOR_CHANGE_THRESHOLD = 48
STRUCTURE_THRESHOLD = 0.94
MIN_CHANGE_PIXELS = 16
MIN_COMPONENT_PIXELS = 3
MIN_CHANGE_SPAN = 10
MIN_CHANGED_AREA = 0.0008
PAGE_CHANGE_AREA = 0.35
PAGE_MIN_SIMILARITY = 0.55
EDGE_LOW = 50
EDGE_HIGH = 120
COVERAGE_LOSS_RATIO = 0.002
COVERAGE_PIXEL_THRESHOLD = 28
SELECTION_LOSS_RATIO = 0.02
SELECTION_COLOR_THRESHOLD = 40
SELECTION_COMPONENT_PIXELS = 10
CAPTION_BAND_START = 0.8
CAPTION_CORE_CHANGE_RATIO = 0.004
CAPTION_MIN_REPLACEMENTS = 3


def extraction_parameters() -> dict[str, int | float]:
    """Include visual thresholds in the cache identity when they change."""
    return {key: value for key, value in globals().items()
            if key.isupper() and isinstance(value, (int, float))}


def is_stable_run(duration_ms: int) -> bool:
    return duration_ms >= max(STABLE_WINDOW_MS, AUXILIARY_MIN_DURATION_MS)


def needs_refined_comparison(change: dict) -> bool:
    return not change["changed"] and change["raw_pixels"] >= MIN_COMPONENT_PIXELS * 2


def frame_feature(
    rgb: np.ndarray, roi: SlideRoi, ignored: tuple[SlideRoi, ...], width: int, *,
    include_edges: bool = True,
) -> dict:
    height, source_width = rgb.shape[:2]
    size = (max(8, min(width, source_width)), max(8, round(min(width, source_width) * height / source_width)))
    preview = cv2.resize(rgb, size, interpolation=cv2.INTER_AREA)
    valid = np.ones(preview.shape[:2], np.uint8)
    sx, sy = size[0] / source_width, size[1] / height
    for region in ignored:
        x0, y0 = max(roi.x, region.x), max(roi.y, region.y)
        x1 = min(roi.x + source_width, region.x + int(region.width))
        y1 = min(roi.y + height, region.y + int(region.height))
        if x1 > x0 and y1 > y0:
            valid[max(0, int((y0 - roi.y) * sy)):int(np.ceil((y1 - roi.y) * sy)),
                  max(0, int((x0 - roi.x) * sx)):int(np.ceil((x1 - roi.x) * sx))] = 0
    if not valid.any():
        raise ValueError("排除区域覆盖了整个 PPT 区域")
    preview[valid == 0] = 0
    gray = cv2.cvtColor(preview, cv2.COLOR_RGB2GRAY)
    edges = None
    if include_edges:
        edges = cv2.Canny(gray, EDGE_LOW, EDGE_HIGH)
        edges[cv2.erode(valid, np.ones((3, 3), np.uint8)) == 0] = 0
        edges = edges > 0
    return dict(rgb=preview, gray=gray, edges=edges, valid=valid > 0)


def _changed_pixels(delta: np.ndarray, threshold: int) -> np.ndarray:
    return cv2.inRange(delta, (0, 0, 0), (threshold, threshold, threshold)) == 0


def detect_difference(previous: dict, current: dict, compare) -> dict:
    delta = cv2.absdiff(previous["rgb"], current["rgb"])
    unchanged = cv2.inRange(
        delta, (0, 0, 0), (PIXEL_THRESHOLD, PIXEL_THRESHOLD, PIXEL_THRESHOLD),
    )
    raw_pixels = unchanged.size - cv2.countNonZero(unchanged)
    # SSIM can only remove pixels from this set, so the changed-pixel
    # minimum is unreachable. Preserve the count for high-resolution retry.
    if raw_pixels < MIN_CHANGE_PIXELS:
        return dict(changed=False, raw_pixels=raw_pixels)
    return compare(previous, current)


def _difference(previous: dict, current: dict) -> dict:
    delta = cv2.absdiff(previous["rgb"], current["rgb"])
    _, similarity_map = structural_similarity(previous["gray"], current["gray"],
                                               data_range=255, full=True)
    raw = _changed_pixels(delta, PIXEL_THRESHOLD)
    mask = (raw & (
        (similarity_map < STRUCTURE_THRESHOLD) | _changed_pixels(delta, COLOR_CHANGE_THRESHOLD)
    )).astype(np.uint8)
    mask &= current["valid"].astype(np.uint8)
    return summarize_difference(
        current, mask, int(raw.sum()),
        float(similarity_map[current["valid"]].mean()),
    )


class CpuDifference:
    """Reuse exact 7x7 integer moments without changing the SSIM rules."""

    def __init__(self):
        self.frames = OrderedDict()

    @staticmethod
    def _box(value: np.ndarray) -> np.ndarray:
        return cv2.boxFilter(
            value, cv2.CV_64F, (7, 7), normalize=False, borderType=cv2.BORDER_REFLECT,
        ).astype(np.int32)

    def _frame(self, feature: dict):
        key = id(feature)
        if key in self.frames and self.frames[key][0] is feature:
            self.frames.move_to_end(key)
            return self.frames[key][1]
        gray = feature["gray"].astype(np.float64)
        total = self._box(gray)
        variance = 49 * self._box(gray * gray) - total * total
        data = gray, total, variance
        self.frames[key] = feature, data
        while len(self.frames) > 8:
            self.frames.popitem(last=False)
        return data

    def __call__(self, previous: dict, current: dict) -> dict:
        x, sx, vx = self._frame(previous)
        y, sy, vy = self._frame(current)
        product = sx * sy
        covariance = 49 * self._box(x * y) - product
        # With uint8 input these products fit int32. Keeping unnormalised
        # moments avoids repeated filters and cancellation in the variance.
        luminance = (2 * product + 2.55**2 * 49**2) / (
            sx * sx + sy * sy + 2.55**2 * 49**2
        )
        contrast = (2 * covariance + 7.65**2 * 49 * 48) / (
            vx + vy + 7.65**2 * 49 * 48
        )
        similarity = luminance * contrast
        delta = cv2.absdiff(previous["rgb"], current["rgb"])
        raw = _changed_pixels(delta, PIXEL_THRESHOLD)
        mask = (raw & ((similarity < STRUCTURE_THRESHOLD)
                       | _changed_pixels(delta, COLOR_CHANGE_THRESHOLD)) & current["valid"])
        return summarize_difference(
            current, mask.astype(np.uint8), int(raw.sum()),
            float(similarity[current["valid"]].mean()),
        )


def summarize_difference(current: dict, mask: np.ndarray, raw_pixels: int, similarity: float) -> dict:
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    keep = np.zeros(count, np.uint8)
    if count > 1:
        keep[1:] = (stats[1:, cv2.CC_STAT_AREA] >= MIN_COMPONENT_PIXELS)
    cleaned = keep[labels] > 0
    components = stats[keep > 0]
    pixels = int(components[:, cv2.CC_STAT_AREA].sum())
    span = int(max(
        np.max(components[:, cv2.CC_STAT_LEFT] + components[:, cv2.CC_STAT_WIDTH])
        - np.min(components[:, cv2.CC_STAT_LEFT]),
        np.max(components[:, cv2.CC_STAT_TOP] + components[:, cv2.CC_STAT_HEIGHT])
        - np.min(components[:, cv2.CC_STAT_TOP]),
    )) if pixels else 0
    area = pixels / max(int(current["valid"].sum()), 1)
    # Retain thin formula strokes; remove isolated speckles, not whole small regions.
    area_threshold = MIN_CHANGED_AREA * min(1.0, (FEATURE_WIDTH / current["gray"].shape[1]) ** 2)
    changed = pixels >= MIN_CHANGE_PIXELS and span >= MIN_CHANGE_SPAN and area >= area_threshold
    return dict(changed=changed, area=area, raw_pixels=raw_pixels,
                similarity=similarity, mask=cleaned)


def _covers(complete: dict, partial: dict) -> bool:
    """Conservative visual containment, including colour and existing strokes."""
    edges = partial["edges"]
    count = int(edges.sum())
    delta = cv2.absdiff(complete["rgb"], partial["rgb"])
    if count < 8:
        complete_bg = np.median(complete["rgb"][complete["valid"]], axis=0)
        partial_bg = np.median(partial["rgb"][partial["valid"]], axis=0)
        return (np.max(np.abs(complete_bg - partial_bg)) < 8
                and float(_changed_pixels(delta, PIXEL_THRESHOLD)[partial["valid"]].mean())
                < PAGE_CHANGE_AREA)
    nearby = cv2.dilate(complete["edges"].astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    changed = _changed_pixels(delta, COVERAGE_PIXEL_THRESHOLD)
    lost = edges & (~nearby | changed)
    if int(lost.sum()) > max(2, int(count * COVERAGE_LOSS_RATIO)):
        return False
    # A stroke touching an old formula can change a symbol rather than add a new line.
    old_nearby = cv2.dilate(edges.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    added = complete["edges"] & ~edges
    touched = added & old_nearby & changed
    return int(touched.sum()) <= max(2, int(count * COVERAGE_LOSS_RATIO))


def same_page(previous: dict, current: dict, *, compare=None) -> bool:
    difference = (compare or _difference)(previous, current)
    if not difference["changed"]:
        return True
    if _covers(current, previous) or _covers(previous, current):
        return True
    return (difference["area"] < PAGE_CHANGE_AREA
            and difference["similarity"] >= PAGE_MIN_SIMILARITY)

def information_score(feature: dict) -> float:
    """Estimate stable visual information without OCR or semantic inference."""
    valid = feature["valid"]
    if not valid.any():
        return 0.0
    edge_density = float(feature["edges"][valid].mean())
    contrast = min(1.0, float(np.std(feature["gray"][valid])) / 96.0)
    return round(min(1.0, 0.7 * min(1.0, edge_density * 8.0) + 0.3 * contrast), 6)


def preferred_candidates(candidates: list[SlideCandidate], *, should_stop=None) -> set[int]:
    """Select content representatives without deleting any time-addressable state."""
    if not candidates:
        return set()
    features = _selection_features([candidate.feature for candidate in candidates], should_stop=should_stop)

    @lru_cache(maxsize=16)
    def prepared(index):
        return _selection_data(features[index])
    # Select representatives directly, so approximate equality cannot discard
    # both members of a pair or collapse a chain with no surviving endpoint.
    order = sorted(range(len(candidates)), key=lambda i: (
        int(features[i]["edges"].sum()), candidates[i].information_score,
        candidates[i].visible_until_ms - candidates[i].visible_from_ms,
        candidates[i].start_ms,
    ), reverse=True)
    preferred: set[int] = set()
    for index in order:
        check_stop(should_stop)
        covered = False
        for other in preferred:
            check_stop(should_stop)
            if _selection_covers(features[other], features[index],
                                 complete_data=prepared(other), partial_data=prepared(index)):
                covered = True
                break
        if covered:
            continue
        replaced = set()
        for other in preferred:
            check_stop(should_stop)
            if _selection_covers(features[index], features[other],
                                 complete_data=prepared(index), partial_data=prepared(other)):
                replaced.add(other)
        preferred.difference_update(replaced)
        preferred.add(index)
    return preferred


def _has_selection_detail(mask: np.ndarray) -> bool:
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), 8)
    if count <= 1:
        return False
    components = stats[1:]
    return bool(np.any(
        (components[:, cv2.CC_STAT_AREA] >= SELECTION_COMPONENT_PIXELS)
        & (np.maximum(components[:, cv2.CC_STAT_WIDTH],
                      components[:, cv2.CC_STAT_HEIGHT]) >= 5)
    ))


def _selection_data(feature: dict) -> tuple[np.ndarray, np.ndarray]:
    return (cv2.GaussianBlur(feature["rgb"], (3, 3), 0),
            cv2.dilate(feature["edges"].astype(np.uint8), np.ones((3, 3), np.uint8)) > 0)


def _selection_covers(
    complete: dict, partial: dict, *, complete_data=None, partial_data=None,
) -> bool:
    """Tolerate recording noise, but retain coherent missing or modified strokes."""
    valid = complete["valid"] & partial["valid"]
    edges = partial["edges"] & valid
    count = int(edges.sum())
    if count < 8:
        return _covers(complete, partial)
    kernel = np.ones((3, 3), np.uint8)
    complete_rgb, nearby = complete_data if complete_data is not None else _selection_data(complete)
    # Blur suppresses JPEG/antialiasing noise without weakening geometric checks.
    partial_rgb = partial_data[0] if partial_data is not None else cv2.GaussianBlur(partial["rgb"], (3, 3), 0)
    delta = cv2.absdiff(complete_rgb, partial_rgb)
    changed = _changed_pixels(delta, PIXEL_THRESHOLD)
    # Canny may toggle a faint compression/watermark edge even when the actual
    # pixels barely changed. Such an edge is not missing page information.
    lost = edges & ~nearby & changed
    recolored = edges & _changed_pixels(delta, SELECTION_COLOR_THRESHOLD)
    missing = lost | recolored
    if int(missing.sum()) > max(3, int(count * SELECTION_LOSS_RATIO)):
        return False
    if _has_selection_detail(missing):
        return False
    # New strokes intersecting an old symbol may turn "-" into "+", not merely
    # complete an animation. Ignore subpixel edge jitter, not such modifications.
    old_nearby = cv2.dilate(edges.astype(np.uint8), kernel) > 0
    added = complete["edges"] & valid & ~old_nearby & changed
    count, labels, stats, _ = cv2.connectedComponentsWithStats(added.astype(np.uint8), 8)
    near_old = cv2.dilate(edges.astype(np.uint8), np.ones((7, 7), np.uint8)) > 0
    for component in range(1, count):
        x, y, width, height, area = stats[component]
        if area < SELECTION_COMPONENT_PIXELS or max(width, height) < 5:
            continue
        region = labels[y:y + height, x:x + width] == component
        if np.any(region & near_old[y:y + height, x:x + width]):
            return False
    return True


def _selection_features(features: list[dict], *, should_stop=None) -> list[dict]:
    """Ignore recurrent footer replacements only within repeated-body clusters."""
    if len(features) <= CAPTION_MIN_REPLACEMENTS:
        return features
    height, width = features[0]["gray"].shape
    band_start = round(height * CAPTION_BAND_START)
    groups: list[list[int]] = []

    @lru_cache(maxsize=8)
    def blurred(index):
        return cv2.GaussianBlur(features[index]["rgb"], (3, 3), 0)
    for index, feature in enumerate(features):
        check_stop(should_stop)
        for group in groups:
            anchor = group[0]
            valid = feature["valid"][:band_start] & features[anchor]["valid"][:band_start]
            delta = cv2.absdiff(blurred(index)[:band_start], blurred(anchor)[:band_start])
            changed = _changed_pixels(delta, PIXEL_THRESHOLD)
            if valid.any() and float(changed[valid].mean()) <= CAPTION_CORE_CHANGE_RATIO:
                group.append(index)
                break
        else:
            groups.append([index])
    selected = list(features)
    kernel = np.ones((3, 3), np.uint8)
    replacements: list[tuple[list[int], list[np.ndarray]]] = []
    for group in groups:
        check_stop(should_stop)
        row_changes = []
        for previous, current in zip(group, group[1:]):
            before = features[previous]["edges"][band_start:]
            after = features[current]["edges"][band_start:]
            delta = cv2.absdiff(blurred(previous)[band_start:], blurred(current)[band_start:])
            changed = _changed_pixels(delta, PIXEL_THRESHOLD)
            lost = before & ~(cv2.dilate(after.astype(np.uint8), kernel) > 0) & changed
            added = after & ~(cv2.dilate(before.astype(np.uint8), kernel) > 0) & changed
            # Require repeated replacement, not just lines accumulating at the
            # bottom of a slide. A single formula change must remain visible.
            if int(lost.sum()) < 12 or int(added.sum()) < 12:
                continue
            changes = lost | added
            xs = np.nonzero(changes)[1]
            if xs.size and int(xs.max() - xs.min()) >= width * 0.15:
                row_changes.append(changes.any(axis=1))
        if row_changes:
            replacements.append((group, row_changes))
    all_changes = [change for _, changes in replacements for change in changes]
    if len(all_changes) < CAPTION_MIN_REPLACEMENTS:
        return features
    recurring = np.sum(all_changes, axis=0) >= 2
    masked_cache = OrderedDict()
    for group, changes in replacements:
        # A subtitle band learned from several body layouts also applies to a
        # page shown for only two spoken sentences, not only long-held pages.
        rows = np.any(changes, axis=0) & recurring
        if not rows.any():
            continue
        rows = cv2.dilate(rows.astype(np.uint8)[:, None], np.ones((5, 1), np.uint8))[:, 0] > 0
        for index in group:
            selected[index] = MaskedFeature(features[index], band_start, rows, masked_cache)
    return selected
