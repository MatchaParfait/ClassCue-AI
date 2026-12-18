import { memo, useId } from "react";
import "./OrbitLaunch.css";

const arc = "M-22 395 Q495 287 810 334 T1332 349";
const sight = "M359 264 Q434 265 499 172 Q536 118 602 162";
const glyph = "M0 -8 Q1 -1 6 0 Q1 1 0 8 Q-1 1 -6 0 Q-1 -1 0 -8";
const atlas = [[[18,237],[65,182],[94,188],[122,133],[152,158],[191,113]],
  [[841,140],[856,177],[900,160],[940,188],[952,155],[1005,181],[1063,146]],
  [[360,90],[397,68],[457,96],[467,70],[438,53],[442,25]]];

// The horizon sits in front of the camera and below every control. Unlike
// the evidence constellation, these three faint groups are sky decoration.
export const SkyHorizon = memo(function SkyHorizon({ arrival }: { arrival: number | null }) {
  const id = useId().replaceAll(":", "");
  return <svg viewBox="0 0 1300 500" preserveAspectRatio="none" className="sky-horizon" aria-hidden="true" focusable="false">
    <defs>
      <linearGradient id={id+"edge"}>
        <stop stopColor="var(--atelier-tint)" stopOpacity="0" /><stop offset=".39" stopColor="var(--atelier-tint)" stopOpacity=".77" />
        <stop offset=".56" stopColor="#fffff4" /><stop offset=".67" stopColor="var(--atelier-tint)" stopOpacity=".83" />
        <stop offset="1" stopColor="var(--atelier-tint)" stopOpacity="0" />
      </linearGradient>
      <linearGradient id={id+"surface"} x1="0" y1="0" x2="0" y2="1">
        <stop stopColor="var(--atelier-haze)" stopOpacity=".06" /><stop offset=".46" stopColor="var(--atelier-night)" stopOpacity=".7" /><stop offset="1" stopColor="var(--atelier-night)" stopOpacity=".98"/>
      </linearGradient>
      <radialGradient id={id+"sun"}>
        <stop stopColor="var(--atelier-milk)" stopOpacity=".76"/><stop offset=".26" stopColor="var(--atelier-seed)" stopOpacity=".25"/><stop offset="1" stopColor="var(--atelier-flare)" stopOpacity="0"/>
      </radialGradient>
    </defs>
    <g className="sky-ink" fill="var(--atelier-tint)">
      {atlas.map((group,i) => <g key={i}>
        <polyline points={group.map(pt=>pt.join(",")).join(" ")} fill="none" stroke="var(--atelier-tint)" strokeWidth=".75" opacity=".55" />
        {group.map(([x,y],j) => j % 3 === 0 ? <path key={j} d={glyph} transform={`translate(${x} ${y}) scale(.74)`} /> : <circle key={j} cx={x} cy={y} r="1.6"/>)}
      </g>)}
    </g>
    <path d={arc+" V550 H-30Z"} fill={"url(#"+id+"surface)"} />
    <path d={arc} stroke={"url(#"+id+"edge)"} strokeWidth="1.3" fill="none" />
    <path d="M-12 349 Q402 430 677 343 T1310 274" fill="none" stroke={"url(#"+id+"edge)"} strokeDasharray=".1 8" strokeLinecap="round" strokeWidth="2" opacity=".55"/>
    <ellipse cx="677" cy="324" rx="137" ry="25" fill={"url(#"+id+"sun)"} />
    {arrival !== null && <path key={arrival} d={sight} className="sky-comet" pathLength="100" stroke="var(--atelier-milk)" strokeLinecap="round" strokeWidth="2.5" fill="none" />}
  </svg>;
});
