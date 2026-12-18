import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { ChapterRail, StarChart } from "./AnalysisAtelier";
import type { Marker } from "../types";

const markers = Array.from({ length: 300 }, (_, i) => ({ id: -1-i } as Marker));
const arrival = { serial: 3, phase: "arrival" as const, id: -2 };

it("lights the orbit for a real arrival, never a different selected result or a reduced-motion cue", () => {
  const chart = (data: Marker[], selected: number | null, phase: "arrival" | "travel" | "still") =>
    renderToStaticMarkup(<StarChart markers={data} selected={selected} cue={{ ...arrival, phase }} />);
  expect(chart([], null, "arrival")).not.toContain("star-chart-comet");
  expect(chart(markers, -3, "arrival")).not.toContain("star-chart-comet");
  expect(chart(markers, -2, "still")).not.toContain("star-chart-comet");
  expect(chart(markers, null, "travel")).not.toContain("star-chart-comet");
  expect(chart(markers, -2, "arrival")).toContain("star-chart-comet");
  expect(chart(markers, null, "arrival")).toContain("star-chart-focus");
  expect(chart(markers, null, "arrival").match(/<circle /g)).toHaveLength(14); // Twelve stars plus the finder.
});

it("shows the current chunk only while analyzing, and bounds work for very long courses", () => {
  const state = { completed_chunks: 1, total_chunks: 3, current_chunk: 2,
    candidate_count: 0, truncated: false, markers: [] };
  const markup = (total_chunks: number, running: boolean) =>
    renderToStaticMarkup(<ChapterRail chunk={{...state, total_chunks}} running={running} />);
  expect(markup(0, true)).toBe("");
  expect(markup(3, true)).toMatch(/"done".*"active".*"waiting"/);
  expect(markup(3, false)).not.toContain('"active"');
  expect(markup(4000, true).match(/<i /g)).toHaveLength(24);
});

it("keeps the same star in place when another result enters the twelve-star window", () => {
  const position = (length: number) => renderToStaticMarkup(<StarChart
    markers={markers.slice(0, length)} selected={-12} cue={null} />)
    .match(/<g transform="(translate[^"]+)"><circle r="39"/)?.[1];
  expect(position(12)).toMatch(/translate/);
  expect(position(13)).toEqual(position(12));
});
