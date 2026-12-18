import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { DemoExcerpt, EvidencePosition, transcriptIndex } from "./EvidencePosition";

const lines = [
  { id: 1, start_ms: 4000, end_ms: 5000, text: "分解" },
  { id: 2, start_ms: 1000, end_ms: 3000, text: "合并" },
];

it("indexes the actual subtitle time range even when the first line arrives last", () => {
  const index = transcriptIndex(lines)!;
  expect(index.at(0)).toBe(0);
  expect(index.at(3000)).toBe(.5);
  expect(index.at(6100)).toBe(1);
  expect(index.path.match(/M/g)).toHaveLength(2);
  const span = { start_ms: 2000, end_ms: 4000 };
  const markup = renderToStaticMarkup(<EvidencePosition lines={lines} span={span} />);
  expect(markup).toContain("00:02");
  expect(markup).toContain("00:04");
  expect(markup).toContain('x="25%"');
  expect(markup).toContain('width="50%"');
});

it("does not simulate a reading position when there is no corresponding transcript", () => {
  expect(transcriptIndex([])).toBeNull();
  expect(transcriptIndex([{ ...lines[0], text: "  " }])).toBeNull();
  expect(renderToStaticMarkup(<EvidencePosition lines={lines} span={{ start_ms: 5000, end_ms: 6000 }} />)).toBe("");
  const gap = { start_ms: 3000, end_ms: 4000 };
  expect(renderToStaticMarkup(<EvidencePosition lines={lines} span={gap} />)).toBe("");
  expect(renderToStaticMarkup(<EvidencePosition lines={[...lines, { ...gap, id: 3, text: "  " }]} span={gap} />)).toBe("");
  expect(renderToStaticMarkup(<DemoExcerpt lines={[]} position={0} />)).toBe("");
  const sample = renderToStaticMarkup(<DemoExcerpt lines={lines} position={1} />);
  expect(sample).toContain("字幕摘录");
  expect(sample).toContain("合并");
  expect(sample).not.toContain("考点原文");
});

it("keeps the rail size bounded for a long lecture", () => {
  const many = Array.from({length: 8000}, (_, i) => ({ id: i, start_ms: i * 500, end_ms: i * 500 + 200, text: "片段" }));
  expect(transcriptIndex(many)!.path.match(/M/g)).toHaveLength(72);
});
