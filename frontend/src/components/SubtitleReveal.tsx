import { memo, useLayoutEffect, useMemo, useRef, useState, type CSSProperties } from "react";

const segmenter = new Intl.Segmenter("zh", { granularity: "grapheme" });
const MAX_VISIBLE_CHARACTERS = 160;

const RevealCharacter = memo(function RevealCharacter({ character, index, count, duration }: { character: string; index: number; count: number; duration: number }) {
  // Keep an existing glyph's animation clock when a streaming sentence grows.
  const [style] = useState(() => ({
    "--glyph-delay": `${index * Math.min(34, Math.max(0, duration - Math.min(440, duration * .4)) / Math.max(1, count - 1))}ms`,
    "--glyph-duration": `${Math.min(440, duration * .4)}ms`,
    "--spark-x": `${index % 2 ? 5 : -4}px`,
    "--spark-y": `${-5 - index % 4}px`,
  }) as CSSProperties);
  return <span className="task-space-reveal-glyph" style={style} data-ink={character.trim() ? "true" : "false"}>
    <span>{character}</span>
  </span>;
});

export const SubtitleReveal = memo(function SubtitleReveal({ text, durationMs = 1540, state = "active", fromOrbit }: { text: string; durationMs?: number; state?: "pending" | "active" | "settled"; fromOrbit?: boolean }) {
  const characters = useMemo(() => Array.from(segmenter.segment(text), part => part.segment), [text]);
  const shown = characters.slice(0, MAX_VISIBLE_CHARACTERS);
  const count = shown.length + Number(characters.length > shown.length);
  const ink = useRef<HTMLSpanElement>(null);
  const flight = fromOrbit && state !== "settled" && count <= 42;
  useLayoutEffect(() => {
    const line = ink.current;
    if (!line) return;
    if (!flight) { delete line.dataset.orbit; return; }
    // A single read batch on a new sentence, never a per-frame layout. Measure
    // actual glyph advances so CJK, Latin and the second line all share a source.
    const glyphs = Array.from(line.querySelectorAll<HTMLElement>(".task-space-reveal-glyph"),
      el => ({ el, x: -el.offsetLeft, y: -el.offsetTop }));
    // Font overhang adds a few pixels to scrollHeight even for a two-line
    // sentence. A glyph centre past the clip edge means a real overflow.
    const limit = line.clientHeight;
    if (glyphs.some(({ el, y }) => -y + el.offsetHeight / 2 > limit)) {
      delete line.dataset.orbit;
      return;
    }
    for (const { el, x, y } of glyphs) {
      el.style.setProperty("--asr-x", `${x}px`);
      el.style.setProperty("--asr-y", `${y}px`);
    }
    // Keep the same animation name through a streaming correction, or
    // measuring the replacement could restart every existing letter.
    line.dataset.orbit = "true";
  }, [text, flight]);
  return <span className="task-space-subtitle-copy" title={text} data-reveal={state}>
    <span className="task-space-accessible-text">{text}</span>
    <span ref={ink} className="task-space-subtitle-ink" aria-hidden="true">{shown.map((character, index) =>
      <RevealCharacter key={`${index}:${character}`} character={character} index={index} count={count} duration={durationMs} />
    )}{characters.length > shown.length && <RevealCharacter key="ellipsis" character="…" index={shown.length} count={count} duration={durationMs} />}</span>
  </span>;
});
