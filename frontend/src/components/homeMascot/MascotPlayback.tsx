import { useEffect, useRef, type RefObject } from "react";
import { VIDEO_TYPE, type mascotArt } from "./rig";
import { frameInViewport, MEDIA_HEIGHT, MEDIA_WIDTH, VISUAL_END, VISUAL_START } from "./scene";

export type PlaybackFailure = "unsupported" | "unavailable";
type Props = {
  art: ReturnType<typeof mascotArt>;
  guide: RefObject<HTMLDivElement>;
  startedAt: number;
  onDisplay: () => void;
  onFinish: (error?: PlaybackFailure) => void;
};
const GAZE_SETTLE_MS = 115;
const LOAD_DEADLINE_MS = 6000;

function alphaWorks(video: HTMLVideoElement) {
  try {
    const probe = document.createElement("canvas");
    probe.width = probe.height = 1;
    const ctx = probe.getContext("2d", { willReadFrequently: true });
    if (!ctx || video.videoWidth !== MEDIA_WIDTH || video.videoHeight !== MEDIA_HEIGHT) return false;
    ctx.drawImage(video, 8, 8, 1, 1, 0, 0, 1, 1);
    return ctx.getImageData(0, 0, 1, 1).data[3] < 16;
  } catch { return false; }
}

/** Only the running artwork escapes the hero's crop. The real button stays in the hero. */
export function MascotPlayback({ art, guide, startedAt, onDisplay, onFinish }: Props) {
  const overlay = useRef<HTMLDivElement>(null);
  const frame = useRef<HTMLDivElement>(null);
  const media = useRef<HTMLVideoElement>(null);

  useEffect(() => {
    const player = media.current, mask = overlay.current, movie = frame.current, anchor = guide.current;
    const card = anchor?.closest(".library-heading");
    if (!player || !mask || !movie || !anchor || !card) { onFinish(); return; }

    let disposed = false, finished = false, decoding = false;
    let animation: number | null = null, settle: number | undefined;
    let lastTransform = "", lastClip = "", lastLayer = "";
    let bounds = anchor.getBoundingClientRect(), hero = card.getBoundingClientRect();
    let viewport = { width: document.documentElement.clientWidth, height: window.innerHeight };

    const drawable = () => !document.hidden && anchor.isConnected
      && document.body.dataset.modalLocked !== "true" && !anchor.closest("[inert], [hidden]");

    const finish = (error?: PlaybackFailure) => {
      if (finished || disposed) return;
      finished = true;
      onFinish(error);
    };
    const paint = (time: number) => {
      const pose = frameInViewport(bounds, hero, viewport, art.rig, time);
      if (!pose) return false;
      const { x, y, scale, clip } = pose;
      const transform = `translate3d(${x}px,${y}px,0) scale(${scale})`;
      const cut = `inset(${clip.top}px ${clip.right}px ${clip.bottom}px ${clip.left}px)`;
      const layer = String(time >= VISUAL_START && time < VISUAL_END);
      if (lastTransform !== transform) movie.style.transform = lastTransform = transform;
      if (lastClip !== cut) mask.style.clipPath = lastClip = cut;
      if (lastLayer !== layer) mask.dataset.video = lastLayer = layer;
      return true;
    };
    const refresh = () => {
      bounds = anchor.getBoundingClientRect();
      hero = card.getBoundingClientRect();
      viewport = { width: document.documentElement.clientWidth, height: window.innerHeight };
      if (!drawable() || !paint(player.currentTime)) finish();
    };
    const tick = () => {
      if (disposed || finished) return;
      if (!drawable() || !paint(player.currentTime)) { finish(); return; }
      animation = requestAnimationFrame(tick);
    };

    const watchdog = window.setTimeout(() => finish("unavailable"), LOAD_DEADLINE_MS);
    let stall: number | undefined;
    const onWaiting = () => { window.clearTimeout(stall); stall = window.setTimeout(() => finish("unavailable"), LOAD_DEADLINE_MS); };
    const onPlaying = () => window.clearTimeout(stall);
    const reveal = () => {
      if (disposed || finished || !drawable()) { finish(); return; }
      refresh();
      if (finished) return;
      player.play().then(() => {
        if (disposed || finished) return;
        window.clearTimeout(watchdog);
        if (!drawable() || !paint(player.currentTime)) { finish(); return; }
        mask.dataset.visible = "true";
        onDisplay();
        animation = requestAnimationFrame(tick);
      }).catch(() => finish("unavailable"));
    };
    const onData = () => {
      if (decoding || disposed || finished) return;
      decoding = true;
      if (!alphaWorks(player)) { finish("unsupported"); return; }
      settle = window.setTimeout(reveal, Math.max(0, GAZE_SETTLE_MS - (performance.now() - startedAt)));
    };
    const onError = () => finish("unavailable");
    const onEnded = () => finish();
    const onVisibility = () => { if (document.hidden) finish(); };
    const geometry = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(refresh);
    geometry?.observe(anchor);
    geometry?.observe(card);
    window.addEventListener("scroll", refresh, { capture: true, passive: true });
    window.addEventListener("resize", refresh, { passive: true });
    document.addEventListener("visibilitychange", onVisibility);
    player.addEventListener("loadeddata", onData);
    player.addEventListener("ended", onEnded);
    player.addEventListener("error", onError);
    player.addEventListener("waiting", onWaiting);
    player.addEventListener("playing", onPlaying);

    if (!player.canPlayType(VIDEO_TYPE)) finish("unsupported");
    else { player.defaultMuted = true; player.muted = true; player.src = art.video; }
    return () => {
      disposed = true;
      window.clearTimeout(watchdog); window.clearTimeout(settle); window.clearTimeout(stall);
      if (animation !== null) cancelAnimationFrame(animation);
      geometry?.disconnect();
      window.removeEventListener("scroll", refresh, true);
      window.removeEventListener("resize", refresh);
      document.removeEventListener("visibilitychange", onVisibility);
      player.removeEventListener("loadeddata", onData);
      player.removeEventListener("ended", onEnded);
      player.removeEventListener("error", onError);
      player.removeEventListener("waiting", onWaiting);
      player.removeEventListener("playing", onPlaying);
      if (player.hasAttribute("src")) {
        player.pause();
        player.removeAttribute("src");
        player.load();
      }
    };
  }, [art, guide, startedAt, onDisplay, onFinish]);

  return <div className="home-mascot-overlay" ref={overlay} aria-hidden="true">
    <div className="home-mascot-movie" ref={frame} style={{ width: MEDIA_WIDTH, height: MEDIA_HEIGHT }}>
      <video ref={media} preload="auto" muted playsInline disablePictureInPicture disableRemotePlayback tabIndex={-1} />
      <img src={art.idle} alt="" draggable={false} />
    </div>
  </div>;
}
