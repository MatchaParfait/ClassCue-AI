import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore,
  type CSSProperties, type MouseEvent, type PointerEvent } from "react";
import { createPortal } from "react-dom";
import { CharacterAccent } from "../CharacterAccent";
import { useReducedMotion } from "../Motion";
import { MascotPlayback, type PlaybackFailure } from "./MascotPlayback";
import { useMascotLook, type MascotLook } from "./preference";
import { HIT_BOX, HIT_OUTLINE, mascotArt } from "./rig";
import { idlePose, MEDIA_HEIGHT, MEDIA_WIDTH, PORTRAIT_HEIGHT, PORTRAIT_WIDTH } from "./scene";
import { useMascotPortrait } from "./useMascotPortrait";
import "./home-mascot.css";

function watchTheme(notify: () => void) {
  const observer = new MutationObserver(notify);
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-ui-theme"] });
  return () => observer.disconnect();
}

export function HomeMascot({ visible, interactive }: { visible: boolean; interactive: boolean }) {
  const characterTheme = useSyncExternalStore(watchTheme, () => document.documentElement.dataset.uiTheme === "character", () => false);
  const look = useMascotLook();
  if (!visible) return null;
  if (!characterTheme) return <CharacterAccent />;
  return <MascotSlot key={look} look={look} interactive={interactive} />;
}

const hitStyle: CSSProperties = {
  left: `${HIT_BOX[0] / MEDIA_WIDTH * 100}%`,
  top: `${HIT_BOX[1] / MEDIA_HEIGHT * 100}%`,
  width: `${HIT_BOX[2] / MEDIA_WIDTH * 100}%`,
  height: `${HIT_BOX[3] / MEDIA_HEIGHT * 100}%`,
};
const outline = `polygon(${HIT_OUTLINE.map(([x, y]) =>
  `${(x - HIT_BOX[0]) / HIT_BOX[2] * 100}% ${(y - HIT_BOX[1]) / HIT_BOX[3] * 100}%`).join(",")})`;

function MascotSlot({ look, interactive }: { look: MascotLook; interactive: boolean }) {
  const art = useMemo(() => mascotArt(look), [look]);
  const reduced = useReducedMotion();
  const guide = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const eye = useRef<HTMLSpanElement>(null);
  const [onScreen, setOnScreen] = useState(() => typeof IntersectionObserver === "undefined");
  const [mode, setMode] = useState<"idle" | "loading" | "playing">("idle");
  const [failure, setFailure] = useState<PlaybackFailure>();
  const [startedAt, setStartedAt] = useState(0);
  const locked = useRef(false);
  const pointer = useRef<{ id: number; x: number; y: number; released: boolean } | null>(null);
  const { ready, center } = useMascotPortrait(art, canvas, eye, interactive && onScreen && !reduced, locked);
  const canPlay = ready && interactive && !reduced && onScreen && failure !== "unsupported";
  const pose = idlePose(art.rig.eye);

  useEffect(() => {
    const marker = guide.current;
    if (!marker || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(([entry]) => setOnScreen(entry.isIntersecting && entry.intersectionRatio >= .18),
      { threshold: [.18] });
    observer.observe(marker);
    return () => observer.disconnect();
  }, []);

  const finish = useCallback((error?: PlaybackFailure) => {
    pointer.current = null;
    locked.current = false;
    center(true);
    setMode("idle");
    if (error) setFailure(error);
  }, [center]);
  const display = useCallback(() => {
    center(true);
    setMode("playing");
  }, [center]);
  useLayoutEffect(() => { if (!canPlay && locked.current) finish(); }, [canPlay, finish]);

  const pointerMoved = (event: PointerEvent<HTMLButtonElement>) => {
    const p = pointer.current;
    if (p && p.id === event.pointerId && Math.hypot(event.clientX - p.x, event.clientY - p.y) > 9) pointer.current = null;
  };
  const play = (event: MouseEvent<HTMLButtonElement>) => {
    const pressed = pointer.current;
    pointer.current = null;
    // Native keyboard/assistive activation has detail 0. Real presses must start
    // and end on the character, rather than on a drag across the hero.
    if (event.detail !== 0 && !pressed?.released) return;
    if (!canPlay || locked.current || document.hidden || document.body.dataset.modalLocked === "true"
      || guide.current?.closest("[inert], [hidden]")) return;
    locked.current = true;
    center(false);
    setFailure(undefined);
    setStartedAt(performance.now());
    setMode("loading");
  };

  return <>
    {!ready && <CharacterAccent />}
    <div className="character-art home-mascot-slot" data-look={look} data-playback={mode} data-ready={ready}>
      <div className="character-profile home-mascot-guide" ref={guide}>
        <div className="home-mascot-portrait" data-visible={ready && mode !== "playing"}
          style={{ left: `${pose.x / PORTRAIT_WIDTH * 100}%`, top: `${pose.y / PORTRAIT_HEIGHT * 100}%`,
            width: `${MEDIA_WIDTH * pose.scale / PORTRAIT_WIDTH * 100}%` }}>
          <canvas ref={canvas} aria-hidden="true" width={MEDIA_WIDTH} height={MEDIA_HEIGHT} />
          <span className="home-mascot-gaze-anchor" aria-hidden="true" ref={eye}
            style={{ left: `${art.rig.eye.x / MEDIA_WIDTH * 100}%`, top: `${art.rig.eye.y / MEDIA_HEIGHT * 100}%` }} />
          {ready && !reduced && interactive && failure !== "unsupported" && <>
            <button className="home-mascot-trigger" type="button" title="点奶蛙，让它笑一场" aria-label="让奶蛙大笑"
              aria-disabled={!canPlay || mode !== "idle" || undefined}
              style={{ ...hitStyle, clipPath: outline }}
              onPointerDown={event => {
                if (event.isPrimary && event.button === 0) pointer.current = { id: event.pointerId, x: event.clientX, y: event.clientY, released: false };
              }}
              onPointerMove={pointerMoved}
              onPointerUp={event => {
                pointerMoved(event);
                if (pointer.current?.id === event.pointerId) pointer.current.released = true;
              }}
              onPointerLeave={() => { if (!pointer.current?.released) pointer.current = null; }}
              onPointerCancel={() => { pointer.current = null; }}
              onClick={play} />
            <span className="home-mascot-focus" aria-hidden="true" style={hitStyle} />
          </>}
        </div>
      </div>
    </div>
    <span className="home-mascot-status" role="status">
      {failure === "unsupported" ? "此浏览器不支持奶蛙的透明动画，已保留静态画风。"
        : failure === "unavailable" ? "奶蛙动画暂未载入，可以再点一次。"
        : mode === "loading" ? "正在载入奶蛙动画。" : ""}
    </span>
    {canPlay && mode !== "idle" && createPortal(
      <MascotPlayback art={art} guide={guide} startedAt={startedAt} onDisplay={display} onFinish={finish} />,
      document.body,
    )}
  </>;
}
