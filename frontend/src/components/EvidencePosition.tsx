import { memo, useMemo } from "react";
import type { Marker, Subtitle } from "../types";
import "./EvidencePosition.css";

type Span = Pick<Subtitle, "start_ms" | "end_ms">;
const bins = 72;
const clamp = (n: number) => Math.min(1, Math.max(0, n));
const clock = (ms: number) => {
  const seconds = Math.floor(ms / 1000);
  return [Math.floor(seconds / 60), seconds % 60].map(n => String(n).padStart(2, "0")).join(":");
};

// The rail is an index into the actual transcript, not audio amplitude, model
// attention, or inference progress. Render one path even for long lectures.
export function transcriptIndex(lines: Subtitle[]) {
  let start = Infinity, end = -Infinity;
  for (const line of lines) {
    if (!(line.end_ms > line.start_ms) || !line.text.trim()) continue;
    start = Math.min(start, line.start_ms); end = Math.max(end, line.end_ms);
  }
  if (!Number.isFinite(end - start) || end <= start) return null;
  const density = Array<number>(bins).fill(0);
  const at = (ms: number) => clamp((ms - start) / (end - start));
  for (const line of lines) {
    if (!(line.end_ms > line.start_ms)) continue;
    const slot = Math.min(bins - 1, Math.floor(at(line.start_ms) * bins));
    density[slot] += Array.from(line.text.trim()).length;
  }
  const max = Math.max(1, ...density);
  const path = density.map((count, i) => {
    if (!count) return "";
    const h = Math.round(Math.sqrt(count / max) * 12);
    return `M${i * 4 + 2},${15 - h}v${h}`;
  }).join("");
  return { path, at, start, end };
}

export const EvidencePosition = memo(function EvidencePosition({ lines, span }: { lines: Subtitle[]; span: Span }) {
  const index = useMemo(() => transcriptIndex(lines), [lines]);
  if (!index || !(span.end_ms > span.start_ms) || span.end_ms <= index.start || span.start_ms >= index.end) return null;
  // A break between two lines is not evidence. Use the same half-open
  // temporal intersection as mapMarkers, and ignore blank placeholders.
  if (!lines.some(line => line.end_ms > line.start_ms && line.start_ms < span.end_ms
    && line.end_ms > span.start_ms && line.text.trim())) return null;
  const left = index.at(span.start_ms) * 100;
  const width = index.at(span.end_ms) * 100 - left;
  return <span className="evidence-position" title="字幕分布与当前片段的位置">
    <time>{clock(span.start_ms)} – {clock(span.end_ms)}</time>
    <svg viewBox="0 0 288 18" aria-hidden="true" preserveAspectRatio="none">
      <path d="M0,16H288" opacity=".3" stroke="currentColor" />
      <path d={index.path} opacity=".68" strokeWidth="2.2" strokeLinecap="round" stroke="currentColor" />
      <rect x={left + "%"} width={width + "%"} height="17" rx="2" opacity=".4" fill="currentColor" />
      <line x1={left + "%"} x2={left + "%"} y1="1" y2="17" strokeWidth="2" strokeLinecap="round" stroke="white" />
    </svg>
  </span>;
});

export function DemoExcerpt({ lines, marker, position }: { lines: Subtitle[]; marker?: Marker; position: number }) {
  const sample = lines.length ? lines[position % lines.length] : undefined;
  const span = marker ?? sample;
  if (!span) return null;
  return <div className="demo-excerpt" data-evidence={Boolean(marker)}>
    <div><span>{marker ? "考点原文" : "字幕摘录"}</span><EvidencePosition lines={lines} span={span} /></div>
    <blockquote key={span.start_ms}>{marker ? marker.source_quote : sample?.text}</blockquote>
  </div>;
}
