import { Captions, ListMusic } from "lucide-react";
import { memo } from "react";
import { SubtitleReveal } from "./SubtitleReveal";
import type { Subtitle } from "../types";

const WINDOW = 24;

// A small speech-bubble monogram, intentionally independent of audio input.
export function AsrSeal() {
  return <svg width="64" height="58" viewBox="0 0 68 60" className="asr-seal" fill="none" aria-hidden="true">
    <path d="M48 8C34 1 10 6 6 23C2 37 12 47 24 48L23 55Q23 58 26 56L37 48C51 46 60 35 57 21"
      stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" fill="currentColor" fillOpacity=".10" />
    <path d="M15 29v-4m6 9V20m6 19V14m6 18V22m6 14V17m6 13v-6" stroke="currentColor" strokeWidth="3.1" strokeLinecap="round" />
    <path fill="currentColor" d="M56 1q1 10 10 11-9 1-10 11-1-10-10-11 9-1 10-11M59 33q.6 5 5 6-4.4.6-5 6-.6-5.4-5-6 4.4-1 5-6" />
    <path d="M8 14C2 15 1 20 3 22M38 51Q48 50 54 44" stroke="currentColor" strokeWidth="1.25" strokeLinecap="round" opacity=".55" />
  </svg>;
}

// Each stroke is one preview line, not simulated audio or model confidence.
// Keep the window bounded, including when a transcript is being realigned.
const TextScore = memo(function TextScore({ lines }: { lines: Subtitle[] }) {
  const count = lines.slice(-WINDOW).map(line => Array.from(line.text.trim()).length);
  const max = Math.max(1, ...count);
  if (!count.some(Boolean)) return null;
  return <svg width="120" height="26" className="asr-score" role="img" aria-label={`最近 ${count.length} 条预览的相对字数`}
    viewBox={`0 0 ${WINDOW * 5} 28`} preserveAspectRatio="none">
    <title>每条字幕的字数，越高表示文字越多</title>
    {count.map((size, index) => {
      const half = 12 * size / max;
      const x = 2.5 + (WINDOW - count.length + index) * 5;
      return size ? <path key={index} d={`M${x} ${14 - half}v${2 * half}`} /> : null;
    })}
  </svg>;
});

export function AsrLegend({ lines }: { lines: Subtitle[] }) {
  return <div className="task-space-strip-heading asr-legend">
    <h3><Captions size={18} aria-hidden="true" />{lines.length ? "本次转写片段" : "字幕记录"}</h3>
    <span>{lines.length ? <><b>{lines.length}</b> 条预览</> : "等待文字输出"}</span>
    {lines.length > 0 && <TextScore lines={lines} />}
  </div>;
}

export function AsrDemoLine({ line, lines, reduced }: { line: Subtitle; lines: Subtitle[]; reduced?: boolean }) {
  const seconds = Math.floor(line.start_ms / 1000);
  const stamp = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
  return <blockquote className="subtitle-demo-quote asr-demo-line">
    <span><ListMusic size={16} aria-hidden="true" /> 示例字幕 <TextScore lines={lines} /></span>
    <div key={line.id} className="asr-demo-sentence">
      <time>{stamp}</time>
      <strong><SubtitleReveal text={line.text} durationMs={810} state={reduced ? "settled" : "active"} fromOrbit={!reduced} /></strong>
    </div>
  </blockquote>;
}
