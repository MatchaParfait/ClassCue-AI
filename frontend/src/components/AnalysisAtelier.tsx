import { memo, useId } from "react";
import type { EvidenceCue } from "../cyberspace/runtime";
import type { AnalysisPreview, Marker, MarkerMode } from "../types";
import "./AnalysisAtelier.css";

// An illustrated, non-interactive finder. The small stars are actual returned
// markers, in list order, not a confidence score, scan position or progress.
const sparkle = "M0 -13 Q1.7 -2.1 10 0 Q1.7 2.1 0 13 Q-1.7 2.1 -10 0 Q-1.7 -2.1 0 -13Z";
const route = "M28 225 A222 166 0 1 1 472 225 A222 166 0 1 1 28 225";
const stamps = Array.from({length: 12}, (_, i) => {
  const angle = ((i * 137.51) + 227) * Math.PI / 180;
  return [250 + 222 * Math.cos(angle), 225 + 166 * Math.sin(angle)];
});

export function OrbitSeal() {
  return <svg className="orbit-seal" viewBox="0 0 56 56" fill="none" aria-hidden="true">
    <circle cx="28" cy="28" r="17.4" fill="currentColor" opacity=".12" />
    <circle cx="28" cy="28" r="17.4" stroke="currentColor" strokeWidth="1.4" strokeDasharray="45 9" transform="rotate(-12 28 28)" />
    <path d="M11 27C-8 54 37 36 50 20C55 13 47 12 41 15" stroke="currentColor" strokeLinecap="round" strokeWidth="2" />
    <path d={sparkle} fill="currentColor" transform="translate(28 25) scale(.85)" />
    <path d={sparkle} fill="currentColor" transform="translate(44 7) scale(.36)" />
    <circle cx="12" cy="38" r="2.7" fill="currentColor" />
  </svg>;
}

export const StarChart = memo(function StarChart({ markers, cue, selected }: {
  markers: Marker[]; cue: EvidenceCue | null; selected: number | null;
}) {
  const id = useId().replaceAll(":", "");
  const active = markers.findIndex(item => item.id === (selected ?? cue?.id));
  const first = active >= 0 && active < markers.length - stamps.length ? active : Math.max(0, markers.length - stamps.length);
  // A pinned selection must not receive a celebratory flash for a later item.
  const arrived = cue?.phase === "arrival" && active >= 0 && markers[active].id === cue.id;
  return <svg className="star-chart" viewBox="0 0 500 450" aria-hidden="true" focusable="false">
    <defs>
      <linearGradient id={id+"gold"} x1="0" y1="0" x2="1" y2=".45">
        <stop stopColor="var(--atelier-tint)" stopOpacity=".1" /><stop offset=".25" stopColor="var(--atelier-seed)" stopOpacity=".85" />
        <stop offset=".63" stopColor="var(--atelier-tint)" stopOpacity=".12" /><stop offset=".87" stopColor="var(--atelier-milk)" stopOpacity=".84" />
        <stop offset="1" stopColor="var(--atelier-seed)" stopOpacity=".24" />
      </linearGradient>
      <radialGradient id={id+"flare"}>
        <stop stopColor="var(--atelier-seed)" stopOpacity=".9"/><stop offset=".32" stopColor="var(--atelier-flare)" stopOpacity=".29"/>
        <stop offset="1" stopColor="var(--atelier-flare)" stopOpacity="0"/>
      </radialGradient>
    </defs>
    <g transform="rotate(21 250 225)" fill="none">
      <path d={route} stroke={"url(#"+id+"gold)"} strokeWidth=".95" />
      <path d="M31 176 A233 174 0 0 1 178 57 M328 389 A233 174 0 0 0 477 266" stroke="var(--atelier-tint)" strokeWidth=".8" opacity=".65" />
      <ellipse cx="250" cy="225" rx="241" ry="183" stroke="var(--atelier-tint)" strokeWidth="1.8" strokeLinecap="round" strokeDasharray=".15 11.25" opacity=".48" />
      {arrived && <path className="star-chart-comet" key={cue.serial} d={route} pathLength="100" stroke="var(--atelier-seed)" strokeWidth="2.5" strokeLinecap="round" />}
      {markers.slice(first, first + stamps.length).map((marker,i) => {
        // Keep surviving stars stationary when a thirteenth result arrives.
        const [x,y] = stamps[(first + i) % stamps.length], focus = first + i === active;
        return <g key={marker.id} transform={`translate(${x} ${y}) rotate(-21)`}>
          <circle r={focus ? 39 : 19} fill={"url(#"+id+"flare)"} />
          <path d={sparkle} transform={focus ? "scale(1.6)" : "scale(.75)"} fill="var(--atelier-milk)" />
          {focus && <g className="star-chart-focus"><circle r="14" stroke="var(--atelier-seed)" opacity=".68"/><circle r="23" stroke="var(--atelier-milk)" strokeDasharray="2 5" /></g>}
        </g>;
      })}
    </g>
    <g fill="var(--atelier-milk)">
      <path d="M222 31 A15 15 0 1 1 210 7 A13 13 0 0 0 222 31" />
      <path d={sparkle} transform="translate(221 14) scale(.47)"/>
      <path d={sparkle} transform="translate(311 412) scale(.94)" />
      <path d="M263 401Q278 407 295 409M328 410Q345 411 360 409" fill="none" stroke="currentColor" />
    </g>
  </svg>;
});

type Chunk = NonNullable<AnalysisPreview["modes"][MarkerMode]>;

// Cap DOM work on multi-hour lectures. Completion and current index are
// separate backend values (out-of-order, skipped and retry states matter).
export function ChapterRail({ chunk, running }: { chunk: Chunk; running: boolean }) {
  const total = Math.floor(chunk.total_chunks);
  if (!Number.isFinite(total) || total < 1) return null;
  const count = Math.min(24, total);
  return <div className="chapter-rail" aria-hidden="true">
    {Array.from({ length: count }, (_, i) => {
      const left = Math.floor(i * total / count), right = Math.floor((i+1)*total/count);
      const current = running && chunk.current_chunk != null && chunk.current_chunk > left && chunk.current_chunk <= right;
      return <i key={i} data-state={current ? "active" : chunk.completed_chunks >= right ? "done" : "waiting"} />;
    })}
  </div>;
}
