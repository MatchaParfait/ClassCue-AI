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
function transcriptRange(lines: Subtitle[]) {
  let start = Infinity, end = -Infinity;
  for (const line of lines) {
    if (!(line.end_ms > line.start_ms) || !line.text.trim()) continue;
    start = Math.min(start, line.start_ms); end = Math.max(end, line.end_ms);
  }
  if (!Number.isFinite(end - start) || end <= start) return null;
  const at = (ms: number) => clamp((ms - start) / (end - start));
  return { at, start, end };
}

// Preserve the density index for consumers that need it. The time ruler
// itself only needs the extent; don't walk every character on long lectures.
export function transcriptIndex(lines: Subtitle[]) {
  const range = transcriptRange(lines);
  if (!range) return null;
  const { at, start, end } = range;
  const density = Array<number>(bins).fill(0);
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
  const index = useMemo(() => transcriptRange(lines), [lines]);
  if (!index || !(span.end_ms > span.start_ms) || span.end_ms <= index.start || span.start_ms >= index.end) return null;
  // A break between two lines is not evidence. Use the same half-open
  // temporal intersection as mapMarkers, and ignore blank placeholders.
  if (!lines.some(line => line.end_ms > line.start_ms && line.start_ms < span.end_ms
    && line.end_ms > span.start_ms && line.text.trim())) return null;
  const left = index.at(span.start_ms) * 100;
  const width = index.at(span.end_ms) * 100 - left;
  return <span className="evidence-position" title="当前片段在字幕时间轴上的位置">
    <time>{clock(span.start_ms)} – {clock(span.end_ms)}</time>
    <svg viewBox="0 0 288 18" aria-hidden="true" preserveAspectRatio="none">
      <path d="M0,9H288" opacity=".35" stroke="currentColor" strokeWidth="2" />
      <path d="M0,9H288" opacity=".5" stroke="currentColor" strokeWidth="7" strokeDasharray="2 22" />
      <rect x={left + "%"} y="5" width={width + "%"} height="8" rx="4" opacity=".85" fill="currentColor" />
      <line x1={left + "%"} x2={left + "%"} y1="3" y2="15" strokeWidth="4" strokeLinecap="round" stroke="white" />
    </svg>
  </span>;
});

export function DemoExcerpt({ lines, marker, position }: { lines: Subtitle[]; marker?: Marker; position: number }) {
  const sample = lines.length ? lines[position % lines.length] : undefined;
  const span = marker ?? sample;
  if (!span) return null;
  return <div className="demo-excerpt" data-evidence={Boolean(marker)}>
    <div><span>{marker ? "考点原文" : "字幕摘录"}</span><EvidencePosition lines={lines} span={span} /></div>
    {marker && <strong>{marker.title}</strong>}
    <blockquote key={span.start_ms}>{marker ? marker.source_quote : sample?.text}</blockquote>
  </div>;
}
