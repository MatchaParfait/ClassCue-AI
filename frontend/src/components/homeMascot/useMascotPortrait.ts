import { useCallback, useEffect, useLayoutEffect, useRef, useState, type RefObject } from "react";
import { usePointerGaze } from "../usePointerGaze";
import { EYE_BOX, type mascotArt } from "./rig";
import type { Point } from "./scene";

type Art = ReturnType<typeof mascotArt>;
const ZERO: Point = { x: 0, y: 0 };

/** Paint the pose once, then update only the small iris region on pointer changes. */
export function useMascotPortrait(art: Art, canvas: RefObject<HTMLCanvasElement>, eye: RefObject<HTMLSpanElement>,
  allowGaze: boolean, locked: RefObject<boolean>) {
  const [ready, setReady] = useState(false);
  const layer = useRef<{ ctx: CanvasRenderingContext2D; idle: HTMLImageElement; base?: HTMLImageElement; sheet?: HTMLImageElement }>();
  const requestEyes = useRef<() => void>();
  const frame = useRef<number | null>(null);
  const current = useRef<Point>(ZERO);
  const goal = useRef<Point>(ZERO);
  const clips = useRef<Path2D[]>([]);

  const draw = useCallback(({ x, y }: Point) => {
    const paint = layer.current;
    if (!paint) return;
    const [left, top, width, height] = EYE_BOX;
    const { ctx, idle, base, sheet } = paint;
    ctx.clearRect(left, top, width, height);
    if (x === 0 && y === 0 || !base || !sheet) {
      ctx.drawImage(idle, left, top, width, height, left, top, width, height);
      return;
    }
    ctx.drawImage(base, left, top);
    art.irises.forEach((iris, index) => {
      const [sx, sy, sw, sh] = iris.spriteRect;
      const [cx, cy, cw, ch] = iris.cropRect;
      const [tx, ty] = iris.safeTravelPx;
      ctx.save();
      ctx.clip(clips.current[index]);
      ctx.drawImage(sheet, sx, sy, sw, sh, cx + tx * x, cy + ty * y, cw, ch);
      ctx.restore();
    });
  }, [art]);

  const schedule = useCallback(() => {
    if (frame.current !== null || !layer.current) return;
    let last = performance.now();
    const tick = (time: number) => {
      frame.current = null;
      const old = current.current, to = goal.current;
      const t = 1 - Math.exp(-Math.max(1, time - last) / 26);
      const x = old.x + (to.x - old.x) * t, y = old.y + (to.y - old.y) * t;
      const done = Math.abs(x - to.x) + Math.abs(y - to.y) < .008;
      current.current = done ? to : { x, y };
      draw(current.current);
      if (!done) frame.current = requestAnimationFrame(tick);
      last = time;
    };
    frame.current = requestAnimationFrame(tick);
  }, [draw]);

  const center = useCallback((immediate: boolean) => {
    goal.current = ZERO;
    if (!immediate) { schedule(); return; }
    if (frame.current !== null) cancelAnimationFrame(frame.current);
    frame.current = null;
    current.current = ZERO;
    draw(ZERO);
  }, [draw, schedule]);

  useEffect(() => {
    const ctx = canvas.current?.getContext("2d");
    if (!ctx) return;
    let disposed = false;
    let base: HTMLImageElement | undefined;
    let sheet: HTMLImageElement | undefined;
    const idle = new Image();
    idle.decoding = "async";
    idle.onload = () => {
      if (disposed) return;
      layer.current = { ctx, idle };
      ctx.clearRect(0, 0, idle.naturalWidth, idle.naturalHeight);
      ctx.drawImage(idle, 0, 0);
      setReady(true);
    };
    idle.src = art.idle;

    // Reduced-motion and touch-only sessions never need the tiny gaze plates.
    requestEyes.current = () => {
      if (base || typeof Path2D === "undefined" || !layer.current) return;
      base = new Image();
      sheet = new Image();
      const onReady = () => {
        const paint = layer.current;
        if (!disposed && paint && base?.naturalWidth && sheet?.naturalWidth) {
          clips.current = art.irises.map(({ clipPolygonPx: points }) => {
            const path = new Path2D();
            points.forEach(([x, y], i) => i ? path.lineTo(x, y) : path.moveTo(x, y));
            path.closePath();
            return path;
          });
          paint.base = base;
          paint.sheet = sheet;
          if (!locked.current) draw(current.current);
        }
      };
      base.onload = sheet.onload = onReady;
      base.src = art.eyeBase;
      sheet.src = art.eyeSheet;
    };

    return () => {
      disposed = true;
      requestEyes.current = undefined;
      if (frame.current !== null) cancelAnimationFrame(frame.current);
      frame.current = null;
      current.current = goal.current = ZERO;
      layer.current = undefined;
      for (const img of [idle, base, sheet]) {
        if (!img) continue;
        img.onload = null;
        img.removeAttribute("src");
      }
    };
  }, [art, canvas, draw, locked]);

  usePointerGaze(eye, (x, y) => {
    if (!allowGaze || locked.current || !layer.current) return;
    if (x || y) requestEyes.current?.();
    const old = goal.current;
    if (old.x === x && old.y === y) return;
    goal.current = { x, y };
    schedule();
  });
  useLayoutEffect(() => { if (!allowGaze) center(true); }, [allowGaze, center]);
  return { ready, center };
}
