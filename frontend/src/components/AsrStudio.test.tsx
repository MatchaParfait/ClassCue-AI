import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { expect, it } from "vitest";
import type { Subtitle } from "../types";
import { AsrDemoLine, AsrLegend } from "./AsrStudio";

const lines: Subtitle[] = Array.from({ length: 30 }, (_, i) => ({
  id: i, start_ms: 1000 * i, end_ms: 1000 * (i + 1), text: "字".repeat(i + 1),
}));

function markup(element: JSX.Element) {
  const host = document.createElement("div");
  const root = createRoot(host);
  flushSync(() => root.render(element));
  const output = host.cloneNode(true) as HTMLDivElement;
  root.unmount();
  return output;
}

it("does not invent a signal before preview text arrives", () => {
  const empty = markup(<AsrLegend lines={[]} />);
  expect(empty.textContent).toContain("等待文字输出");
  expect(empty.querySelector(".asr-score")).toBeNull();
  expect(markup(<AsrLegend lines={[{ ...lines[0], text: " " }]} />).querySelector(".asr-score")).toBeNull();
});

it("separates the rolling preview count from 24 recent relative text lengths", () => {
  const legend = markup(<AsrLegend lines={lines} />);
  expect(legend.querySelector("b")?.textContent).toBe("30");
  const bars = legend.querySelectorAll(".asr-score path");
  expect(bars).toHaveLength(24);
  const heights = [...bars].map(node => Number(node.getAttribute("d")!.split("v")[1]));
  expect(heights[0]).toBeCloseTo(24 * 7 / 30);
  expect(heights.at(-1)).toBeCloseTo(24);
  expect(legend.querySelector(".asr-score")?.getAttribute("aria-label")).toBe("最近 24 条预览的相对字数");
});

it("uses the excerpt's actual video timestamp rather than the playback clock", () => {
  const item = { ...lines[3], start_ms: 430905, text: "样例课：分治算法" };
  const example = markup(<AsrDemoLine line={item} lines={[item]} />);
  expect(example.querySelector("time")?.textContent).toBe("7:10");
  expect(example.querySelector(".task-space-accessible-text")?.textContent).toBe(item.text);
});
