import { defaultShortcuts, saveShortcuts, SHORTCUTS_KEY } from "../shortcuts";
import { waitForExit } from "../test/waitForExit";
import { act, createRef } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { SecondaryView, Subtitle, Video } from "../types";
import { VideoPanel } from "./VideoPanel";
import type { SearchSeek } from "../searchNavigation";
import { ReviewTabsProvider } from "./ReviewTabs";
import * as api from "../api/client";
import type { PlayerTimeline } from "./VideoPanel";
import { VideoWatchProgress } from "./VideoWatchProgress";

const video: Video = {
  id: 1, display_name: "Lesson", filename: "lesson.mp4",
  duration_ms: 60000, video_path: "D:\\lesson.mp4", status: "review_ready",
};
const subtitles: Subtitle[] = [
  { id: 1, start_ms: 0, end_ms: 5000, text: "First subtitle" },
  { id: 2, start_ms: 6000, end_ms: 10000, text: "Second subtitle" },
];
let container: HTMLDivElement;
let root: Root;
let videoRef: ReturnType<typeof createRef<HTMLVideoElement>>;
let timelineRef: ReturnType<typeof createRef<PlayerTimeline>>;
let timeUpdate: ReturnType<typeof vi.fn>;
let durationChange: ReturnType<typeof vi.fn>;
let observerCallback: ResizeObserverCallback;

beforeEach(() => {
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  const storage = new Map<string, string>();
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => storage.set(key, String(value)),
    removeItem: (key: string) => storage.delete(key),
    clear: () => storage.clear(),
  });
  vi.stubGlobal("ResizeObserver", class {
    constructor(callback: ResizeObserverCallback) { observerCallback = callback; }
    observe() {}
    disconnect() {}
  });
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(function (this: HTMLElement) {
    return this.classList.contains("video-caption-area") ? 600 : 0;
  });
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockImplementation(function (this: HTMLElement) {
    return this.classList.contains("video-caption-area") ? 240 : 0;
  });
  vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockReturnValue(200);
  vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(40);
  vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => undefined);
  vi.spyOn(api, "getSecondaryView").mockImplementation(() => new Promise(() => undefined));
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  videoRef = createRef<HTMLVideoElement>();
  timelineRef = createRef<PlayerTimeline>();
  timeUpdate = vi.fn();
  durationChange = vi.fn();
});

afterEach(() => {
  act(() => root.unmount());
  vi.useRealTimers();
  container.remove();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function mount(currentTime = 0, items = subtitles, navigationSeek?: SearchSeek, autoPlay = false) {
  act(() => root.render(
    <VideoPanel video={video} subtitles={items} videoId={1} libraryId="test"
      currentTime={currentTime} onTimeUpdate={timeUpdate} onDurationChange={durationChange} videoRef={videoRef} timelineRef={timelineRef} navigationSeek={navigationSeek} autoPlay={autoPlay} />,
  ));
}

it("requests autoplay only after processing completion without resetting saved playback position", () => {
  localStorage.setItem('classroom-study-progress:test:1', '24');
  mount(); expect(videoRef.current!.autoplay).toBe(false);
  mount(0, subtitles, undefined, true);
  expect(videoRef.current!.autoplay).toBe(true);
  loadMetadata();
  expect(videoRef.current!.currentTime).toBe(24);
  expect(button('播放')).not.toBeNull();
});

it("selects a clip on the existing progress bar and seeks the picture without starting playback", () => {
  const change = vi.fn();
  act(() => root.render(<VideoPanel video={video} subtitles={[]} videoId={1} libraryId="test"
    currentTime={0} onTimeUpdate={timeUpdate} onDurationChange={durationChange} videoRef={videoRef}
    clipRange={{ startMs: 10_000, endMs: 30_000 }} onClipRangeChange={change} />));
  expect(container.querySelector('[role="slider"]')).toBeNull();
  loadMetadata();
  const start = container.querySelector<HTMLButtonElement>('[aria-label="片段开始时间"]')!;
  expect(container.querySelector(".player-progress-area .player-progress")).not.toBeNull();
  expect(start.closest(".player-progress-area")).not.toBeNull();
  act(() => start.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true })));
  expect(change).toHaveBeenCalledWith({ startMs: 11_000, endMs: 30_000 });
  expect(videoRef.current!.currentTime).toBe(11);
  expect(timeUpdate).toHaveBeenLastCalledWith(11);
  expect(videoRef.current!.pause).toHaveBeenCalled();
  expect(videoRef.current!.play).not.toHaveBeenCalled();
});

it.each([
  [59.99975, 59_999],
  [70.00075, 60_000],
])("keeps clip selections inside saved and actual durations on a %s second timeline", (seconds, expected) => {
  const change = vi.fn();
  act(() => root.render(<VideoPanel video={video} subtitles={[]} videoId={1} libraryId="test"
    currentTime={0} onTimeUpdate={timeUpdate} onDurationChange={durationChange} videoRef={videoRef}
    clipRange={{ startMs: 10_000, endMs: 30_000 }} onClipRangeChange={change} />));
  loadMetadata(seconds);
  const end = container.querySelector<HTMLButtonElement>('[aria-label="片段结束时间"]')!;
  act(() => end.dispatchEvent(new KeyboardEvent("keydown", { key: "End", bubbles: true })));
  expect(change).toHaveBeenCalledWith({ startMs: 10_000, endMs: expected });
  expect(end.getAttribute("aria-valuemax")).toBe(String(expected));
  expect(container.querySelector<HTMLInputElement>(".player-progress")!.max).toBe(String(seconds));
  expect(videoRef.current!.currentTime).toBe(expected / 1000);
});

it("saves the last position and pauses the detached player when leaving a video", () => {
  mount();
  const element = videoRef.current!;
  Object.defineProperty(element, "readyState", { configurable: true, value: 1 });
  element.currentTime = 27.5;
  act(() => root.render(null));
  expect(localStorage.getItem("classroom-study-progress:test:1")).toBe("27.5");
  expect(element.pause).toHaveBeenCalledOnce();
  mount(); loadMetadata();
  expect(videoRef.current!.currentTime).toBe(27.5);
});

it("saves on page hide, but never overwrites an existing position for an unready player", () => {
  localStorage.setItem("classroom-study-progress:test:1", "24");
  mount();
  act(() => window.dispatchEvent(new Event("pagehide")));
  act(() => root.render(null));
  expect(localStorage.getItem("classroom-study-progress:test:1")).toBe("24");
  mount();
  Object.defineProperty(videoRef.current!, "readyState", { configurable: true, value: 1 });
  videoRef.current!.currentTime = 36;
  act(() => window.dispatchEvent(new Event("pagehide")));
  expect(localStorage.getItem("classroom-study-progress:test:1")).toBe("36");
});

it("publishes the primary watch position to library indicators when playback pauses", () => {
  act(() => root.render(<ReviewTabsProvider>
    <VideoPanel video={video} subtitles={[]} videoId={1} libraryId="test"
      currentTime={0} onTimeUpdate={timeUpdate} onDurationChange={durationChange} videoRef={videoRef} />
    <VideoWatchProgress libraryId="test" videoId={1} durationMs={60_000} />
  </ReviewTabsProvider>));
  loadMetadata();
  videoRef.current!.currentTime = 24;
  act(() => videoRef.current!.dispatchEvent(new Event("pause")));
  const progress = container.querySelector('[role="progressbar"]')!;
  expect(progress.getAttribute("aria-valuenow")).toBe("40");
  expect(progress.getAttribute("title")).toBe("上次看到 0:24 / 1:00");
});

it.each([.5, 59.5])("restores exact in-window tab positions near the start or end: %s", (seconds) => {
  const show = (visible: boolean) => act(() => root.render(
    <ReviewTabsProvider>{visible && <VideoPanel video={video} subtitles={[]} videoId={1} libraryId="test"
      currentTime={0} onTimeUpdate={timeUpdate} onDurationChange={durationChange} videoRef={videoRef} />}</ReviewTabsProvider>,
  ));
  show(true); loadMetadata();
  Object.defineProperty(videoRef.current!, "readyState", { configurable: true, value: 1 });
  videoRef.current!.currentTime = seconds;
  show(false);
  show(true); loadMetadata();
  expect(videoRef.current!.currentTime).toBe(seconds);
  expect(videoRef.current!.autoplay).toBe(false);
});

function button(label: string) {
  return container.querySelector<HTMLButtonElement>(`button[aria-label="${label}"]`)!;
}

function inputValue(input: HTMLInputElement, value: string) {
  act(() => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
  });
}

function loadMetadata(seconds = 60) {
  Object.defineProperty(videoRef.current!, "duration", { configurable: true, value: seconds });
  Object.defineProperty(videoRef.current!, "readyState", { configurable: true, value: 2 });
  act(() => videoRef.current!.dispatchEvent(new Event("loadedmetadata")));
}

it("waits for persistent history before restoring and never replaces it with the initial zero", () => {
  const save = vi.fn();
  const render = (ready: boolean, position?: number) => act(() => root.render(
    <VideoPanel video={video} subtitles={[]} videoId={1} libraryId="test"
      currentTime={0} onTimeUpdate={timeUpdate} onDurationChange={durationChange} videoRef={videoRef}
      studyProgressReady={ready} studyPositionMs={position} studyObservedAt={100} onStudyProgress={save} />,
  ));
  render(false); loadMetadata();
  act(() => window.dispatchEvent(new Event("pagehide")));
  expect(save).not.toHaveBeenCalled();
  render(true, 23_180);
  expect(videoRef.current!.currentTime).toBe(23.18);
  videoRef.current!.currentTime = 25;
  render(true, 40_000);
  expect(videoRef.current!.currentTime).toBe(25);
  act(() => videoRef.current!.dispatchEvent(new Event("pause")));
  expect(save).toHaveBeenLastCalledWith(25, 60);
  act(() => window.dispatchEvent(new Event("pagehide")));
  expect(save).toHaveBeenLastCalledWith(25, 60, true);
});

it("keeps a newer local position when a previous database save failed", () => {
  localStorage.setItem("classroom-study-progress:test:1", "59.8");
  localStorage.setItem("classroom-study-progress:test:1:updated-at", "200");
  act(() => root.render(<VideoPanel video={video} subtitles={[]} videoId={1} libraryId="test"
    currentTime={0} onTimeUpdate={timeUpdate} onDurationChange={durationChange} videoRef={videoRef}
    studyPositionMs={20_000} studyObservedAt={100} />));
  loadMetadata();
  expect(videoRef.current!.currentTime).toBe(59.8);
});

it("saves a periodic progress checkpoint during playback", () => {
  const save = vi.fn();
  act(() => root.render(<VideoPanel video={video} subtitles={[]} videoId={1} libraryId="test"
    currentTime={0} onTimeUpdate={timeUpdate} onDurationChange={durationChange} videoRef={videoRef}
    onStudyProgress={save} />));
  loadMetadata();
  Object.defineProperty(videoRef.current!, "paused", { configurable: true, value: false });
  videoRef.current!.currentTime = 18;
  act(() => videoRef.current!.dispatchEvent(new Event("timeupdate")));
  expect(save).toHaveBeenLastCalledWith(18, 60);
});

function pointer(element: HTMLElement, type: string, x: number, y: number) {
  const event = new MouseEvent(type, { bubbles: true, button: 0, clientX: x, clientY: y });
  Object.defineProperty(event, "pointerId", { value: 1 });
  act(() => element.dispatchEvent(event));
}

describe("video subtitles and player controls", () => {
  it("waits for metadata and gives search timestamps priority over saved playback", () => {
    localStorage.setItem("classroom-study-progress:test:1", "30");
    mount(0, subtitles, { token: "search-1", seconds: 8 });
    expect(videoRef.current!.currentTime).toBe(0);
    loadMetadata();
    expect(videoRef.current!.currentTime).toBe(8);
    videoRef.current!.currentTime = 9;
    loadMetadata();
    expect(videoRef.current!.currentTime).toBe(9);
    mount(9, subtitles, { token: "search-2", seconds: 8 });
    expect(videoRef.current!.currentTime).toBe(8);
    mount(8, subtitles, { token: "search-3", seconds: 0 });
    expect(videoRef.current!.currentTime).toBe(0);
    expect(videoRef.current!.play).toHaveBeenCalledTimes(3);
  });

  it("clamps a stale subtitle timestamp to the available media duration", () => {
    mount(0, subtitles, { token: "search", seconds: 120 });
    loadMetadata();
    expect(videoRef.current!.currentTime).toBe(60);
  });
  it("shows the active subtitle inside the video and hides it during gaps", () => {
    mount();
    expect(container.querySelector(".video-frame .video-caption")?.textContent).toBe("First subtitle");
    mount(5);
    expect(container.querySelector<HTMLElement>(".video-caption")?.style.visibility).toBe("hidden");
    mount(6);
    expect(container.querySelector(".video-caption")?.textContent).toBe("Second subtitle");
    mount(10);
    expect(container.querySelector<HTMLElement>(".video-caption")?.style.visibility).toBe("hidden");
  });

  it("toggles subtitles without changing playback and remembers the preference", () => {
    mount();
    act(() => button("字幕").click());
    expect(button("字幕").getAttribute("aria-pressed")).toBe("false");
    expect(container.querySelector<HTMLElement>(".video-caption")?.style.visibility).toBe("hidden");
    expect(JSON.parse(localStorage.getItem("classroom-player-subtitles")!).enabled).toBe(false);
    expect(videoRef.current?.play).not.toHaveBeenCalled();
    act(() => button("字幕").click());
    expect(container.querySelector(".video-caption")?.textContent).toBe("First subtitle");
  });

  it("adjusts subtitle size, restores saved settings, and closes settings with Escape", async () => {
    localStorage.setItem("classroom-player-subtitles", JSON.stringify({ enabled: true, fontSize: 30 }));
    mount();
    expect(container.querySelector<HTMLElement>(".video-caption")?.style.fontSize).toBe("30px");
    act(() => button("字幕大小").click());
    inputValue(container.querySelector<HTMLInputElement>("#subtitle-font-size")!, "36");
    expect(container.querySelector<HTMLElement>(".video-caption")?.style.fontSize).toBe("36px");
    expect(JSON.parse(localStorage.getItem("classroom-player-subtitles")!).fontSize).toBe(36);
    act(() => document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
    await waitForExit(container, ".subtitle-settings-popover");
    expect(document.activeElement).toBe(button("字幕大小"));
  });

  it("closes subtitle settings on an outside pointer press", () => {
    mount();
    act(() => button("字幕大小").click());
    act(() => document.body.dispatchEvent(new Event("pointerdown", { bubbles: true })));
    expect(button("字幕大小").getAttribute("aria-expanded")).toBe("false");
  });

  it("recovers from malformed preferences and disables subtitle controls when unavailable", () => {
    localStorage.setItem("classroom-player-subtitles", "{broken");
    mount(0, []);
    expect(button("字幕").disabled).toBe(true);
    expect(button("字幕大小").disabled).toBe(true);
    expect(container.querySelector(".video-caption")).toBeNull();
  });

  it("drags subtitles inside their bounds, preserves position across toggles, and resets", () => {
    mount();
    const caption = container.querySelector<HTMLElement>(".video-caption")!;
    caption.setPointerCapture = vi.fn();
    expect(caption.style.left).toBe("200px");
    expect(caption.style.top).toBe("200px");
    pointer(caption, "pointerdown", 200, 200);
    pointer(caption, "pointermove", -1000, -1000);
    expect(caption.style.left).toBe("0px");
    expect(caption.style.top).toBe("0px");
    pointer(caption, "pointermove", 2000, 2000);
    expect(caption.style.left).toBe("400px");
    expect(caption.style.top).toBe("200px");
    pointer(caption, "pointerup", 2000, 2000);
    expect(caption.classList.contains("is-dragging")).toBe(false);
    act(() => button("字幕").click());
    act(() => button("字幕").click());
    expect(caption.style.left).toBe("400px");
    act(() => caption.dispatchEvent(new MouseEvent("dblclick", { bubbles: true })));
    expect(caption.style.left).toBe("200px");
    expect(caption.style.top).toBe("200px");
    expect(videoRef.current?.play).not.toHaveBeenCalled();
  });

  it("ignores retired subtitle movement keys and preserves drag/reset controls", () => {
    localStorage.setItem(SHORTCUTS_KEY, JSON.stringify({
      ...defaultShortcuts(), captionLeft: ["H"], captionRight: ["J"], captionUp: ["U"], captionDown: ["N"],
    }));
    mount();
    const caption = container.querySelector<HTMLElement>(".video-caption")!;
    const original = { left: caption.style.left, top: caption.style.top };
    timeUpdate.mockClear();
    for (const key of ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "h", "j", "u", "n"]) {
      const event = new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true });
      act(() => caption.dispatchEvent(event));
      expect(event.defaultPrevented).toBe(false);
      expect({ left: caption.style.left, top: caption.style.top }).toEqual(original);
    }
    expect(timeUpdate).not.toHaveBeenCalled();
    expect(caption.title).toBe("拖动字幕；双击恢复底部居中。");
    caption.setPointerCapture = vi.fn();
    pointer(caption, "pointerdown", 200, 200);
    pointer(caption, "pointermove", 200, 190);
    pointer(caption, "pointerup", 200, 190);
    expect(caption.style.top).toBe("190px");
    act(() => button("字幕大小").click());
    const reset = container.querySelector<HTMLButtonElement>(".subtitle-settings-popover button")!;
    act(() => reset.click());
    expect(container.querySelector<HTMLElement>(".video-caption")?.style.top).toBe("200px");
  });

  it("recalculates subtitle placement after a resize", () => {
    mount();
    vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockReturnValue(400);
    vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(100);
    act(() => observerCallback([], {} as ResizeObserver));
    expect(container.querySelector<HTMLElement>(".video-caption")?.style.left).toBe("100px");
    expect(container.querySelector<HTMLElement>(".video-caption")?.style.top).toBe("140px");
  });

  it("restores progress and seeks with the custom timeline", () => {
    localStorage.setItem("classroom-study-progress:test:1", "12");
    mount();
    loadMetadata();
    expect(videoRef.current?.currentTime).toBe(12);
    expect(durationChange).toHaveBeenCalledWith(60);
    expect(timeUpdate).toHaveBeenCalledWith(12);
    inputValue(container.querySelector<HTMLInputElement>(".player-progress")!, "25");
    expect(videoRef.current?.currentTime).toBe(25);
    expect(timeUpdate).toHaveBeenCalledWith(25);
    act(() => videoRef.current!.dispatchEvent(new Event("pause")));
    expect(localStorage.getItem("classroom-study-progress:test:1")).toBe("25");
  });

  it("syncs playback state, volume and playback speed with the media element", async () => {
    mount();
    await act(async () => button("播放").click());
    expect(videoRef.current?.play).toHaveBeenCalled();
    Object.defineProperty(videoRef.current!, "paused", { configurable: true, value: false });
    act(() => videoRef.current!.dispatchEvent(new Event("play")));
    act(() => button("暂停").click());
    expect(videoRef.current?.pause).toHaveBeenCalled();
    inputValue(container.querySelector<HTMLInputElement>(".player-volume")!, "0");
    expect(videoRef.current?.muted).toBe(true);
    act(() => button("取消静音").click());
    expect(videoRef.current?.muted).toBe(false);
    expect(videoRef.current?.volume).toBe(0.5);
    act(() => button("播放速度").click());
    const options = [...container.querySelectorAll<HTMLButtonElement>('[role="menuitemradio"]')];
    expect(options.map(option => option.textContent)).toEqual(["0.5x", "0.75x", "1x", "1.25x", "1.5x", "2x", "2.5x", "3x"]);
    act(() => options[4].click());
    expect(videoRef.current?.playbackRate).toBe(1.5);
  });

  it("restores the last slider setting on a different video after temporary mute", () => {
    mount();
    const volumeSlider = () => container.querySelector<HTMLInputElement>(".player-volume")!;
    inputValue(volumeSlider(), "35");
    act(() => button("静音").click());
    expect(volumeSlider().value).toBe("0");
    act(() => root.render(<VideoPanel key={2} video={{ ...video, id: 2 }} subtitles={subtitles} videoId={2} libraryId="test"
      currentTime={0} onTimeUpdate={timeUpdate} onDurationChange={durationChange} videoRef={videoRef} />));
    expect(volumeSlider().value).toBe("35");
    expect(videoRef.current?.volume).toBe(0.35);
    expect(videoRef.current?.muted).toBe(false);
  });

  it("temporarily plays at 3x while the video is held and restores the prior state", async () => {
    vi.useFakeTimers();
    try {
      mount();
      const element = videoRef.current!;
      const pointerDown = new MouseEvent("pointerdown", { bubbles: true, cancelable: true, button: 0 });
      Object.defineProperty(pointerDown, "pointerId", { value: 7 });
      act(() => element.dispatchEvent(pointerDown));
      act(() => vi.advanceTimersByTime(319));
      expect(element.playbackRate).toBe(1);
      act(() => vi.advanceTimersByTime(1));
      expect(element.playbackRate).toBe(3);
      expect(element.play).toHaveBeenCalledOnce();
      expect(container.querySelector(".video-long-press-indicator")?.textContent).toBe("3x");

      const pointerUp = new MouseEvent("pointerup", { bubbles: true, cancelable: true, button: 0 });
      Object.defineProperty(pointerUp, "pointerId", { value: 7 });
      act(() => window.dispatchEvent(pointerUp));
      expect(element.playbackRate).toBe(1);
      expect(element.pause).toHaveBeenCalledOnce();
      expect(container.querySelector(".video-long-press-indicator")).toBeNull();

      const playCalls = vi.mocked(element.play).mock.calls.length;
      act(() => element.dispatchEvent(new MouseEvent("click", { bubbles: true })));
      expect(vi.mocked(element.play).mock.calls.length).toBe(playCalls);
    } finally {
      vi.useRealTimers();
    }
  });

  it("fullscreen targets the whole player including the subtitles and controls", async () => {
    mount();
    const frame = container.querySelector<HTMLDivElement>(".video-frame")!;
    frame.requestFullscreen = vi.fn().mockResolvedValue(undefined);
    await act(async () => button("全屏").click());
    expect(frame.requestFullscreen).toHaveBeenCalled();
    Object.defineProperty(document, "fullscreenElement", { configurable: true, value: frame });
    act(() => document.dispatchEvent(new Event("fullscreenchange")));
    expect(button("退出全屏")).toBeTruthy();
    document.exitFullscreen = vi.fn().mockResolvedValue(undefined);
    await act(async () => button("退出全屏").click());
    expect(document.exitFullscreen).toHaveBeenCalled();
    Object.defineProperty(document, "fullscreenElement", { configurable: true, value: null });
  });

  it("shows playback errors without losing the player controls", async () => {
    mount();
    vi.mocked(videoRef.current!.play).mockRejectedValueOnce(new Error("Unavailable"));
    await act(async () => button("播放").click());
    expect(container.querySelector(".video-playback-error")?.textContent).toContain("视频无法播放");
    expect(button("字幕")).toBeTruthy();
  });
});

describe("secondary camera and primary timeline", () => {
  const secondary = { video_id: 2, filename: "camera.mp4", duration_ms: 120000, offset_ms: 5000 };
  async function mountSecondary(view: SecondaryView = secondary) {
    vi.mocked(api.getSecondaryView).mockResolvedValue(view);
    await act(async () => mount());
    loadMetadata();
    act(() => { videoRef.current!.currentTime = 20; });
  }
  function changeCamera() {
    act(() => button("切换到副视角").click());
    loadMetadata(120);
  }

  it.each([5000, -5000])("borrows main audio on the primary clock with offset %s and syncs rate and mute", async offset => {
    await mountSecondary({ ...secondary, offset_ms: offset, use_primary_audio: true });
    changeCamera();
    const element = videoRef.current!;
    const audio = container.querySelector("audio")!;
    Object.defineProperty(audio, "readyState", { configurable: true, value: 4 });
    act(() => audio.dispatchEvent(new Event("loadedmetadata")));
    expect(element.currentTime).toBe(20 + offset / 1000);
    expect(audio.currentTime).toBe(20);
    expect(element.muted).toBe(true);
    expect(audio.muted).toBe(false);
    expect(audio.getAttribute("src")).toContain("/1/stream");
    act(() => {
      element.playbackRate = 3;
      element.dispatchEvent(new Event("ratechange"));
      timelineRef.current!.seekTo(30);
      element.dispatchEvent(new Event("seeked"));
    });
    expect(audio.playbackRate).toBe(3);
    expect(audio.currentTime).toBe(30);
    act(() => button("静音").click());
    expect(audio.muted).toBe(true);
    act(() => button("取消静音").click());
    expect(audio.muted).toBe(false);
    const slider = container.querySelector<HTMLInputElement>('[aria-label="音量"]')!;
    act(() => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(slider, "0");
      slider.dispatchEvent(new Event("input", { bubbles: true }));
      slider.dispatchEvent(new Event("change", { bubbles: true }));
    });
    expect(audio.volume).toBe(0);
    act(() => button("取消静音").click());
    expect(element.volume).toBe(.5);
    expect(audio.volume).toBe(.5);
    act(() => button("切换到主视角").click());
    loadMetadata();
    expect(element.muted).toBe(false);
    expect(audio.getAttribute("src")).toBeNull();
  });

  it("pauses borrowed audio while the picture is buffering or seeking and resumes it with the picture", async () => {
    await mountSecondary({ ...secondary, use_primary_audio: true });
    changeCamera();
    const element = videoRef.current!;
    const audio = container.querySelector("audio")!;
    let paused = true;
    Object.defineProperty(audio, "paused", { configurable: true, get: () => paused });
    Object.defineProperty(audio, "readyState", { configurable: true, value: 4 });
    Object.defineProperty(element, "paused", { configurable: true, value: false });
    Object.defineProperty(element, "readyState", { configurable: true, value: 4 });
    const play = vi.spyOn(audio, "play").mockImplementation(async () => { paused = false; });
    const pause = vi.spyOn(audio, "pause").mockImplementation(() => { paused = true; });
    await act(async () => element.dispatchEvent(new Event("playing")));
    expect(play).toHaveBeenCalledOnce();
    act(() => element.dispatchEvent(new Event("waiting")));
    expect(pause).toHaveBeenCalledOnce();
    act(() => element.dispatchEvent(new Event("timeupdate")));
    expect(play).toHaveBeenCalledOnce();
    await act(async () => element.dispatchEvent(new Event("playing")));
    expect(play).toHaveBeenCalledTimes(2);
    Object.defineProperty(element, "seeking", { configurable: true, value: true });
    act(() => element.dispatchEvent(new Event("seeking")));
    expect(paused).toBe(true);
    Object.defineProperty(element, "seeking", { configurable: true, value: false });
    element.currentTime = 35;
    await act(async () => element.dispatchEvent(new Event("seeked")));
    expect(audio.currentTime).toBe(30);
    expect(paused).toBe(false);
    Object.defineProperty(element, "paused", { configurable: true, value: true });
    act(() => element.dispatchEvent(new Event("pause")));
    expect(paused).toBe(true);
  });

  async function prepareBorrowedAudioFailure(error: Error) {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval"] });
    await mountSecondary({ ...secondary, use_primary_audio: true });
    changeCamera();
    const element = videoRef.current!;
    const audio = container.querySelector("audio")!;
    Object.defineProperty(element, "paused", { configurable: true, value: false });
    Object.defineProperty(element, "readyState", { configurable: true, value: 4 });
    const play = vi.spyOn(audio, "play").mockRejectedValue(error);
    await act(async () => element.dispatchEvent(new Event("playing")));
    return { element, audio, play };
  }

  it("retries interrupted audio play requests without showing a persistent error", async () => {
    const { audio, play, element } = await prepareBorrowedAudioFailure(new DOMException("Interrupted", "AbortError"));
    expect(container.querySelector(".video-playback-error")).toBeNull();
    play.mockImplementation(async () => {
      Object.defineProperty(audio, "paused", { configurable: true, value: false });
      audio.dispatchEvent(new Event("playing"));
    });
    // The next regular sync retries automatically, without a new user play action.
    await act(async () => {
      element.dispatchEvent(new Event("timeupdate"));
      vi.advanceTimersByTime(1500);
    });
    expect(play).toHaveBeenCalledTimes(2);
    expect(container.querySelector(".video-playback-error")).toBeNull();
  });

  it("suppresses brief audio failures and clears a reported failure when audio recovers", async () => {
    const { audio, element } = await prepareBorrowedAudioFailure(new DOMException("Blocked", "NotAllowedError"));
    expect(container.querySelector(".video-playback-error")).toBeNull();
    act(() => vi.advanceTimersByTime(1000));
    expect(container.querySelector(".video-playback-error")?.textContent).toContain("主视频音频暂时无法播放");
    Object.defineProperty(audio, "paused", { configurable: true, value: false });
    act(() => audio.dispatchEvent(new Event("playing")));
    expect(container.querySelector(".video-playback-error")).toBeNull();
    act(() => audio.dispatchEvent(new Event("error")));
    expect(container.querySelector(".video-playback-error")?.textContent).toContain("主视频音频加载失败");
    act(() => audio.dispatchEvent(new Event("playing")));
    expect(container.querySelector(".video-playback-error")).toBeNull();
    Object.defineProperty(audio, "paused", { configurable: true, value: true });
    await act(async () => element.dispatchEvent(new Event("playing")));
    act(() => button("切换到主视角").click());
    loadMetadata();
    act(() => vi.advanceTimersByTime(1500));
    expect(container.querySelector(".video-playback-error")).toBeNull();
  });

  it("does not report an audio failure that recovers during the grace period", async () => {
    const { audio } = await prepareBorrowedAudioFailure(new Error("Temporary failure"));
    act(() => vi.advanceTimersByTime(500));
    Object.defineProperty(audio, "paused", { configurable: true, value: false });
    act(() => audio.dispatchEvent(new Event("playing")));
    act(() => vi.advanceTimersByTime(1500));
    expect(container.querySelector(".video-playback-error")).toBeNull();
  });

  it.each([1, 3])("corrects small borrowed-audio drift without repeated seeks at %sx", async rate => {
    const clock = vi.spyOn(performance, "now").mockReturnValue(0);
    await mountSecondary({ ...secondary, use_primary_audio: true });
    changeCamera();
    const element = videoRef.current!;
    const audio = container.querySelector("audio")!;
    Object.defineProperty(audio, "readyState", { configurable: true, value: 4 });
    act(() => audio.dispatchEvent(new Event("loadedmetadata")));
    for (const media of [element, audio]) {
      Object.defineProperty(media, "paused", { configurable: true, value: false });
      Object.defineProperty(media, "readyState", { configurable: true, value: 4 });
    }
    clock.mockReturnValue(5000);
    element.playbackRate = rate;
    element.currentTime = 25 + .2 * rate;
    let audioTime = audio.currentTime;
    const position = vi.fn((time: number) => { audioTime = time; });
    Object.defineProperty(audio, "currentTime", {
      configurable: true, get: () => audioTime, set: position,
    });
    act(() => {
      for (let i = 0; i < 10; i++) element.dispatchEvent(new Event("timeupdate"));
    });
    expect(position).not.toHaveBeenCalled();
    expect(audio.playbackRate).toBeCloseTo(rate * 1.02);
    audio.currentTime = element.currentTime - 5;
    act(() => element.dispatchEvent(new Event("timeupdate")));
    expect(audio.playbackRate).toBe(rate);
    audio.currentTime += .2 * rate;
    act(() => element.dispatchEvent(new Event("timeupdate")));
    expect(audio.playbackRate).toBeCloseTo(rate * .98);
  });

  it("limits large drift corrections while audio seeks but aligns explicit video seeks immediately", async () => {
    const clock = vi.spyOn(performance, "now").mockReturnValue(0);
    await mountSecondary({ ...secondary, use_primary_audio: true });
    changeCamera();
    const element = videoRef.current!;
    const audio = container.querySelector("audio")!;
    Object.defineProperty(audio, "readyState", { configurable: true, value: 4 });
    act(() => audio.dispatchEvent(new Event("loadedmetadata")));
    for (const media of [element, audio]) {
      Object.defineProperty(media, "paused", { configurable: true, value: false });
      Object.defineProperty(media, "readyState", { configurable: true, value: 4 });
    }
    clock.mockReturnValue(5000);
    element.playbackRate = 3;
    element.currentTime = 35;
    let audioTime = audio.currentTime;
    const position = vi.fn((time: number) => { audioTime = time; });
    Object.defineProperty(audio, "currentTime", {
      configurable: true, get: () => audioTime, set: position,
    });
    act(() => element.dispatchEvent(new Event("timeupdate")));
    expect(position).toHaveBeenCalledTimes(1);
    expect(position).toHaveBeenLastCalledWith(30);
    element.currentTime = 41;
    act(() => element.dispatchEvent(new Event("timeupdate")));
    expect(position).toHaveBeenCalledTimes(1);
    clock.mockReturnValue(7000);
    Object.defineProperty(audio, "seeking", { configurable: true, value: true });
    act(() => element.dispatchEvent(new Event("timeupdate")));
    expect(position).toHaveBeenCalledTimes(1);
    act(() => element.dispatchEvent(new Event("seeked")));
    expect(position).toHaveBeenLastCalledWith(36);
    expect(audio.playbackRate).toBe(3);
  });

  it("switches at mapped time, preserves playback settings and keeps primary duration", async () => {
    await mountSecondary();
    const element = videoRef.current!;
    element.playbackRate = 1.5; element.volume = .4; element.muted = true;
    Object.defineProperty(element, "paused", { configurable: true, value: false });
    act(() => element.dispatchEvent(new Event("play")));
    changeCamera();
    expect(element.getAttribute("src")).toContain("/2/stream");
    expect(element.currentTime).toBe(25);
    expect([element.playbackRate, element.volume, element.muted]).toEqual([1.5, .4, true]);
    expect(element.play).toHaveBeenCalledOnce();
    expect(durationChange).toHaveBeenLastCalledWith(60);
    element.currentTime = 30;
    act(() => element.dispatchEvent(new Event("timeupdate")));
    expect(timeUpdate).toHaveBeenLastCalledWith(25);
    expect(timelineRef.current!.getCurrentTime()).toBe(25);
    act(() => button("切换到主视角").click());
    loadMetadata();
    expect(element.currentTime).toBe(25);
  });

  it("keeps a pending camera switch paused after adjusting a clip boundary", async () => {
    await mountSecondary();
    const change = vi.fn();
    act(() => root.render(<VideoPanel video={video} subtitles={subtitles} videoId={1} libraryId="test"
      currentTime={20} onTimeUpdate={timeUpdate} onDurationChange={durationChange} videoRef={videoRef}
      clipRange={{ startMs: 10_000, endMs: 30_000 }} onClipRangeChange={change} />));
    const element = videoRef.current!;
    Object.defineProperty(element, "paused", { configurable: true, value: false });
    act(() => element.dispatchEvent(new Event("play")));
    act(() => button("切换到副视角").click());
    expect(element.getAttribute("src")).toContain("/2/stream");
    const start = container.querySelector<HTMLButtonElement>('[aria-label="片段开始时间"]')!;
    act(() => start.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true })));
    expect(change).toHaveBeenCalledWith({ startMs: 11_000, endMs: 30_000 });
    loadMetadata(120);
    expect(element.currentTime).toBe(16);
    expect(timeUpdate).toHaveBeenLastCalledWith(11);
    expect(element.play).not.toHaveBeenCalled();
    expect(button("播放")).not.toBeNull();
  });

  it("queues timestamp jumps made before primary metadata is ready", () => {
    mount();
    expect(timelineRef.current!.isReady()).toBe(false);
    act(() => timelineRef.current!.seekTo(8, true));
    expect(videoRef.current!.currentTime).toBe(0);
    expect(videoRef.current!.play).not.toHaveBeenCalled();
    loadMetadata();
    expect(videoRef.current!.currentTime).toBe(8);
    expect(videoRef.current!.play).toHaveBeenCalledOnce();
    expect(timeUpdate).toHaveBeenLastCalledWith(8);
  });

  it("keeps paused switches paused and maps timestamp and search jumps using the primary clock", async () => {
    await mountSecondary();
    changeCamera();
    expect(videoRef.current!.play).not.toHaveBeenCalled();
    act(() => timelineRef.current!.seekTo(8, true));
    expect(videoRef.current!.currentTime).toBe(13);
    expect(timeUpdate).toHaveBeenLastCalledWith(8);
    mount(8, subtitles, { token: "secondary-search", seconds: 12 });
    expect(videoRef.current!.currentTime).toBe(17);
    act(() => videoRef.current!.dispatchEvent(new Event("pause")));
    expect(localStorage.getItem("classroom-study-progress:test:1")).toBe("12");
    act(() => window.dispatchEvent(new Event("pagehide")));
    expect(localStorage.getItem("classroom-study-progress:test:1")).toBe("12");
  });

  it("changes a saved offset without moving the primary time and removes an active view", async () => {
    await mountSecondary();
    changeCamera();
    vi.spyOn(api, "setSecondaryViewOffset").mockResolvedValue({ ...secondary, offset_ms: -3000 });
    act(() => button("副视角设置").click());
    inputValue(container.querySelector<HTMLInputElement>('[aria-label="副视角时间偏移（秒）"]')!, "-3");
    await act(async () => container.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })));
    expect(api.setSecondaryViewOffset).toHaveBeenCalledWith(1, -3000);
    expect(videoRef.current!.currentTime).toBe(17);
    expect(timelineRef.current!.getCurrentTime()).toBe(20);
    const load = vi.spyOn(videoRef.current!, "load").mockImplementation(() => {});
    vi.spyOn(api, "removeSecondaryView").mockImplementation(async () => {
      expect(videoRef.current!.getAttribute("src")).toContain("/1/stream");
      expect(load).toHaveBeenCalledOnce();
    });
    await act(async () => button("删除副视角").click());
    expect(api.removeSecondaryView).toHaveBeenCalledWith(1);
    loadMetadata();
    expect(videoRef.current!.currentTime).toBe(20);
    expect(button("导入副视角")).not.toBeNull();
  });

  it("falls back to the primary recording for gaps and early endings without changing the timestamp", async () => {
    await mountSecondary({ ...secondary, duration_ms: 30000 });
    act(() => button("切换到副视角").click());
    loadMetadata(30);
    act(() => timelineRef.current!.seekTo(50, true));
    loadMetadata();
    expect(videoRef.current!.currentTime).toBe(50);
    expect(container.querySelector(".video-playback-error")?.textContent).toContain("超出副视角范围");
    act(() => timelineRef.current!.seekTo(20));
    act(() => button("切换到副视角").click());
    loadMetadata(30);
    videoRef.current!.currentTime = 30;
    act(() => videoRef.current!.dispatchEvent(new Event("ended")));
    loadMetadata();
    expect(videoRef.current!.currentTime).toBe(25);
    expect(videoRef.current!.getAttribute("src")).toContain("/1/stream");
  });

  it.each([
    ["keyboard", false], ["keyboard", true], ["pointer", false], ["pointer", true],
  ] as const)("restores the %s hold before fallback metadata arrives (originally paused: %s)", async (input, wasPaused) => {
    vi.useFakeTimers();
    try {
      await mountSecondary({ ...secondary, duration_ms: 30000 });
      act(() => button("切换到副视角").click());
      loadMetadata(30);
      const element = videoRef.current!;
      const frame = container.querySelector<HTMLElement>(".video-frame")!;
      element.playbackRate = 2.5;
      Object.defineProperty(element, "paused", { configurable: true, value: wasPaused });
      if (input === "keyboard") {
        act(() => frame.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true })));
      } else {
        const down = new MouseEvent("pointerdown", { bubbles: true, button: 0 });
        Object.defineProperty(down, "pointerId", { value: 7 });
        act(() => element.dispatchEvent(down));
      }
      act(() => vi.advanceTimersByTime(320));
      expect(element.playbackRate).toBe(3);
      element.currentTime = 30;
      act(() => element.dispatchEvent(new Event("ended")));
      expect(element.getAttribute("src")).toContain("/1/stream");
      if (input === "keyboard") {
        act(() => window.dispatchEvent(new KeyboardEvent("keyup", { key: "ArrowRight" })));
      } else {
        act(() => window.dispatchEvent(new Event("pointerup")));
      }
      expect(element.playbackRate).toBe(2.5);
      vi.mocked(element.play).mockClear();
      loadMetadata();
      expect(element.playbackRate).toBe(2.5);
      expect(element.currentTime).toBe(25);
      expect(element.play).toHaveBeenCalledTimes(wasPaused ? 0 : 1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("retains a timestamp selected during loading and recovers from a missing secondary file", async () => {
    await mountSecondary();
    act(() => button("切换到副视角").click());
    expect(timelineRef.current!.isReady()).toBe(false);
    act(() => timelineRef.current!.seekTo(35, true));
    act(() => videoRef.current!.dispatchEvent(new Event("timeupdate")));
    expect(timeUpdate).toHaveBeenLastCalledWith(35);
    act(() => window.dispatchEvent(new Event("pagehide")));
    expect(localStorage.getItem("classroom-study-progress:test:1")).toBe("35");
    act(() => videoRef.current!.dispatchEvent(new Event("error")));
    loadMetadata();
    expect(videoRef.current!.currentTime).toBe(35);
    expect(container.querySelector(".video-playback-error")?.textContent).toContain("副视角加载失败");
  });

  it("stops a longer secondary view at the primary end without repeatedly seeking", async () => {
    await mountSecondary();
    changeCamera();
    const element = videoRef.current!;
    let mediaTime = 65.25;
    const setTime = vi.fn((value: number) => { mediaTime = value; });
    Object.defineProperty(element, "currentTime", { configurable: true, get: () => mediaTime, set: setTime });
    act(() => element.dispatchEvent(new Event("timeupdate")));
    expect(element.currentTime).toBe(65);
    expect(timeUpdate).toHaveBeenLastCalledWith(60);
    act(() => element.dispatchEvent(new Event("timeupdate")));
    expect(setTime).toHaveBeenCalledOnce();
    expect(localStorage.getItem("classroom-study-progress:test:1")).toBe("60");
  });

  it("opens a single video picker and imports without starting analysis", async () => {
    vi.mocked(api.getSecondaryView).mockResolvedValue(null);
    await act(async () => mount());
    loadMetadata();
    const file = new File(["synthetic camera"], "camera.mp4", { type: "video/mp4" });
    const picker = container.querySelector<HTMLInputElement>('[aria-label="选择副视角视频"]')!;
    const click = vi.spyOn(picker, "click").mockImplementation(() => undefined);
    act(() => button("导入副视角").click());
    expect(click).toHaveBeenCalledOnce();
    vi.spyOn(api, "uploadSecondaryView").mockResolvedValue({ video: { ...video, id: 2 }, secondary_view: secondary });
    vi.spyOn(api, "uploadVideo");
    vi.spyOn(api, "setSecondaryView");
    Object.defineProperty(picker, "files", { configurable: true, value: [file] });
    await act(async () => picker.dispatchEvent(new Event("change", { bubbles: true })));
    expect(api.uploadSecondaryView).toHaveBeenCalledWith(1, file, expect.any(AbortSignal));
    expect(api.uploadVideo).not.toHaveBeenCalled();
    expect(api.setSecondaryView).not.toHaveBeenCalled();
    expect(button("切换到副视角")).not.toBeNull();
  });
});


function playerKey(target: EventTarget, key: string, type = "keydown", options: KeyboardEventInit = {}) {
  const event = new KeyboardEvent(type, { key, bubbles: true, cancelable: true, ...options });
  act(() => { target.dispatchEvent(event); });
  return event;
}

it("controls playback and holds from the page without first focusing the video", () => {
  vi.useFakeTimers();
  try {
    mount(); loadMetadata();
    expect(document.activeElement).not.toBe(container.querySelector(".video-frame"));
    expect(playerKey(document.body, " ").defaultPrevented).toBe(true);
    expect(videoRef.current!.play).toHaveBeenCalledOnce();
    expect(playerKey(document.body, " ", "keydown", { repeat: true }).defaultPrevented).toBe(true);
    expect(videoRef.current!.play).toHaveBeenCalledOnce();
    Object.defineProperty(videoRef.current!, "paused", { configurable: true, value: false });
    playerKey(document.body, " ");
    expect(videoRef.current!.pause).toHaveBeenCalledOnce();
    videoRef.current!.playbackRate = 2;
    playerKey(document.body, "ArrowRight");
    act(() => vi.advanceTimersByTime(320));
    expect(videoRef.current!.playbackRate).toBe(3);
    playerKey(window, "ArrowRight", "keyup");
    expect(videoRef.current!.playbackRate).toBe(2);
    expect(videoRef.current!.currentTime).toBe(0);
    playerKey(document.body, "ArrowRight");
    playerKey(window, "ArrowRight", "keyup");
    expect(videoRef.current!.currentTime).toBe(5);
    playerKey(document.body, "ArrowLeft");
    expect(videoRef.current!.currentTime).toBe(0);
  } finally { vi.useRealTimers(); }
});

it("returns video control after choosing a speed with the mouse, including the unchanged speed", () => {
  vi.useFakeTimers();
  try {
    mount(); loadMetadata();
    for (const label of ["2x", "2x"]) {
      const trigger = button("播放速度");
      act(() => {
        trigger.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true }));
        trigger.dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 1 }));
      });
      const item = [...container.querySelectorAll<HTMLButtonElement>('[role="menuitemradio"]')]
        .find(item => item.textContent === label)!;
      act(() => item.dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 1 })));
      expect(container.querySelector('[role="menu"]')).toBeNull();
      expect(document.activeElement).toBe(container.querySelector(".video-frame"));
      expect(videoRef.current!.playbackRate).toBe(2);
      playerKey(document.activeElement!, "ArrowRight");
      act(() => vi.advanceTimersByTime(320));
      expect(videoRef.current!.playbackRate).toBe(3);
      playerKey(window, "ArrowRight", "keyup");
      expect(videoRef.current!.playbackRate).toBe(2);
      expect(videoRef.current!.currentTime).toBe(0);
    }
  } finally { vi.useRealTimers(); }
});

it("keeps speed menu keyboard navigation local, closes on Escape and Tab, and preserves tab focus", () => {
  mount(); loadMetadata();
  const trigger = button("播放速度");
  playerKey(document.body, "Tab");
  act(() => trigger.focus());
  playerKey(trigger, "ArrowDown");
  expect(document.activeElement?.getAttribute("aria-checked")).toBe("true");
  playerKey(document.activeElement!, "ArrowRight");
  expect(document.activeElement?.textContent).toBe("1.25x");
  playerKey(document.activeElement!, "ArrowDown");
  expect(document.activeElement?.textContent).toBe("2x");
  playerKey(document.activeElement!, "ArrowUp");
  expect(document.activeElement?.textContent).toBe("1.25x");
  expect(videoRef.current!.currentTime).toBe(0);
  expect(videoRef.current!.playbackRate).toBe(1);
  act(() => (document.activeElement as HTMLElement).click());
  expect(videoRef.current!.playbackRate).toBe(1.25);
  expect(document.activeElement).toBe(trigger);
  expect(playerKey(trigger, " ").defaultPrevented).toBe(false);
  expect(videoRef.current!.play).not.toHaveBeenCalled();
  act(() => trigger.click());
  playerKey(document.activeElement!, "Escape");
  expect(container.querySelector('[role="menu"]')).toBeNull();
  expect(document.activeElement).toBe(trigger);
  act(() => trigger.click());
  playerKey(document.activeElement!, "Tab");
  expect(container.querySelector('[role="menu"]')).toBeNull();
  expect(document.activeElement).toBe(trigger);
});

it.each(["selection", "Escape"])("keeps keyboard control after a mouse-opened speed menu closes via %s", closeBy => {
  mount(); loadMetadata();
  const trigger = button("播放速度");
  act(() => {
    trigger.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true }));
    trigger.dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 1 }));
  });
  if (closeBy === "selection") {
    playerKey(document.activeElement!, "ArrowRight");
    playerKey(document.activeElement!, "Enter");
    act(() => (document.activeElement as HTMLElement).click());
    expect(videoRef.current!.playbackRate).toBe(1.25);
  } else {
    playerKey(document.activeElement!, "Escape");
  }
  expect(container.querySelector('[role="menu"]')).toBeNull();
  expect(document.activeElement).toBe(trigger);
  expect(playerKey(trigger, " ").defaultPrevented).toBe(false);
  expect(videoRef.current!.play).not.toHaveBeenCalled();
  act(() => trigger.click());
  expect(container.querySelector('[role="menu"]')).not.toBeNull();
});

it("yields page shortcuts to inputs, menus and dialogs even when the video is playing", () => {
  vi.useFakeTimers();
  try {
    mount(); loadMetadata();
    Object.defineProperty(videoRef.current!, "paused", { configurable: true, value: false });
    for (const markup of [
      '<input aria-label="Search">', '<textarea></textarea>', '<div contenteditable="true"></div>',
      '<div role="dialog" aria-modal="true"><button>Action</button></div>',
      '<div class="audio-channel-popover"><button>Audio</button></div>',
      '<div role="listbox"><div role="option">Option</div></div>',
    ]) {
      const surface = document.createElement("div");
      surface.innerHTML = markup;
      document.body.append(surface);
      const target = surface.querySelector("button, input, textarea, [contenteditable]") ?? document.body;
      expect(playerKey(target, " ").defaultPrevented).toBe(false);
      expect(playerKey(target, "ArrowRight").defaultPrevented).toBe(false);
      act(() => vi.advanceTimersByTime(400));
      playerKey(window, "ArrowRight", "keyup");
      expect(videoRef.current!.playbackRate).toBe(1);
      expect(videoRef.current!.currentTime).toBe(0);
      surface.remove();
    }
    expect(videoRef.current!.pause).not.toHaveBeenCalled();
    act(() => button("播放速度").click());
    expect(playerKey(document.body, " ").defaultPrevented).toBe(false);
    expect(playerKey(document.body, "ArrowRight").defaultPrevented).toBe(false);
  } finally { vi.useRealTimers(); }
});

it("uses video shortcuts after mouse control clicks while preserving deliberate keyboard control focus", () => {
  mount(); loadMetadata();
  const mute = button("静音");
  act(() => {
    mute.focus();
    mute.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true }));
    mute.dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 1 }));
  });
  expect(document.activeElement).toBe(container.querySelector(".video-frame"));
  expect(playerKey(document.activeElement!, " ").defaultPrevented).toBe(true);
  expect(videoRef.current!.play).toHaveBeenCalledOnce();
  playerKey(document.body, "Tab");
  act(() => button("播放").focus());
  expect(playerKey(document.activeElement!, " ").defaultPrevented).toBe(false);
  expect(videoRef.current!.play).toHaveBeenCalledOnce();
});

it("closes the speed menu on outside clicks without stealing input focus", () => {
  mount(); loadMetadata();
  act(() => button("播放速度").click());
  const input = document.createElement("input");
  document.body.append(input);
  try {
    act(() => {
      input.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true }));
      input.focus();
    });
    expect(container.querySelector('[role="menu"]')).toBeNull();
    expect(document.activeElement).toBe(input);
    expect(playerKey(input, " ").defaultPrevented).toBe(false);
    expect(videoRef.current!.play).not.toHaveBeenCalled();
  } finally { input.remove(); }
});

it("keeps shortcuts working on mouse-focused page actions and does not consume IME events", () => {
  mount(); loadMetadata();
  const action = document.createElement("button");
  document.body.append(action);
  try {
    act(() => {
      action.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true }));
      action.focus();
    });
    expect(playerKey(action, " ", "keydown", { isComposing: true }).defaultPrevented).toBe(false);
    expect(playerKey(action, " ").defaultPrevented).toBe(true);
    expect(videoRef.current!.play).toHaveBeenCalledOnce();
    playerKey(document.body, "Tab");
    expect(playerKey(action, " ").defaultPrevented).toBe(false);
    expect(videoRef.current!.play).toHaveBeenCalledOnce();
  } finally { action.remove(); }
});

it("cancels a page hold on input focus and ignores hidden players and already handled events", () => {
  vi.useFakeTimers();
  try {
    mount(); loadMetadata();
    playerKey(document.body, "ArrowRight");
    act(() => vi.advanceTimersByTime(320));
    expect(videoRef.current!.playbackRate).toBe(3);
    const input = document.createElement("input");
    document.body.append(input);
    act(() => input.focus());
    expect(videoRef.current!.playbackRate).toBe(1);
    playerKey(window, "ArrowRight", "keyup");
    expect(videoRef.current!.currentTime).toBe(0);
    input.remove();
    const before = vi.mocked(videoRef.current!.play).mock.calls.length;
    container.hidden = true;
    expect(playerKey(document.body, " ").defaultPrevented).toBe(false);
    container.hidden = false;
    const handled = new KeyboardEvent("keydown", { key: " ", bubbles: true, cancelable: true });
    handled.preventDefault();
    act(() => document.body.dispatchEvent(handled));
    expect(videoRef.current!.play).toHaveBeenCalledTimes(before);
  } finally { vi.useRealTimers(); }
});

it("updates player shortcuts immediately without firing while editing controls or focusing subtitles", () => {
  mount();
  const map = defaultShortcuts(); map.playPause = ["P"]; map.mute = ["Ctrl+J"];
  act(() => saveShortcuts(map));
  const frame = container.querySelector(".video-frame")!;
  const press = (target: Element, key: string, options: KeyboardEventInit = {}) => act(() => {
    target.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true, ...options }));
  });
  vi.mocked(HTMLMediaElement.prototype.play).mockClear();
  press(frame, "k"); press(frame, " ");
  expect(HTMLMediaElement.prototype.play).not.toHaveBeenCalled();
  press(frame, "p"); expect(HTMLMediaElement.prototype.play).toHaveBeenCalledTimes(1);
  press(frame, "j", { ctrlKey: true }); expect(videoRef.current!.muted).toBe(true);
  press(frame, "m"); expect(videoRef.current!.muted).toBe(true);
  press(frame, "p", { isComposing: true }); expect(HTMLMediaElement.prototype.play).toHaveBeenCalledTimes(1);
  press(container.querySelector('input[type="range"]')!, "p"); expect(HTMLMediaElement.prototype.play).toHaveBeenCalledTimes(1);
  const caption = container.querySelector<HTMLElement>(".video-caption")!;
  const before = caption.style.top;
  press(caption, "ArrowUp"); expect(caption.style.top).toBe(before);
  press(caption, "u"); expect(caption.style.top).toBe(before);
  press(caption, "p"); expect(HTMLMediaElement.prototype.play).toHaveBeenCalledTimes(1);
  expect(container.querySelector('[aria-label="播放"]')?.getAttribute("title")).toContain("P");
});

it("defers a short ArrowRight seek until keyup and ignores repeated keydown events", () => {
  vi.useFakeTimers();
  try {
    mount();
    loadMetadata();
    const frame = container.querySelector(".video-frame")!;
    const press = (key: string, options: KeyboardEventInit = {}) => act(() => {
      frame.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true, ...options }));
    });
    press("ArrowRight");
    expect(videoRef.current!.currentTime).toBe(0);
    press("ArrowRight", { repeat: true });
    expect(videoRef.current!.currentTime).toBe(0);
    act(() => frame.dispatchEvent(new KeyboardEvent("keyup", { key: "ArrowRight", bubbles: true, cancelable: true })));
    expect(videoRef.current!.currentTime).toBe(5);
  } finally {
    vi.useRealTimers();
  }
});

it("uses a held ArrowRight for temporary 3x playback without seeking", () => {
  vi.useFakeTimers();
  try {
    mount();
    loadMetadata();
    const frame = container.querySelector(".video-frame")!;
    act(() => frame.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true, cancelable: true })));
    act(() => vi.advanceTimersByTime(320));
    expect(videoRef.current!.currentTime).toBe(0);
    expect(videoRef.current!.playbackRate).toBe(3);
    expect(videoRef.current!.play).toHaveBeenCalledOnce();
    act(() => frame.dispatchEvent(new KeyboardEvent("keyup", { key: "ArrowRight", bubbles: true, cancelable: true })));
    expect(videoRef.current!.currentTime).toBe(0);
    expect(videoRef.current!.playbackRate).toBe(1);
    expect(videoRef.current!.pause).toHaveBeenCalledOnce();
  } finally {
    vi.useRealTimers();
  }
});

it.each(["", "KeyL"])("releases a customized hold after Shift is released first (code: %s)", code => {
  vi.useFakeTimers();
  try {
    mount();
    loadMetadata();
    const map = defaultShortcuts();
    map.seekForward = ["Shift+L"];
    act(() => saveShortcuts(map));
    const element = videoRef.current!;
    const frame = container.querySelector<HTMLElement>(".video-frame")!;
    act(() => frame.dispatchEvent(new KeyboardEvent("keydown", { key: "L", code, shiftKey: true, bubbles: true })));
    act(() => vi.advanceTimersByTime(320));
    expect(element.playbackRate).toBe(3);
    act(() => window.dispatchEvent(new KeyboardEvent("keyup", { key: "Shift", code: "ShiftLeft" })));
    expect(element.playbackRate).toBe(3);
    act(() => window.dispatchEvent(new KeyboardEvent("keyup", { key: "l", code })));
    expect(element.playbackRate).toBe(1);
    expect(element.currentTime).toBe(0);
    expect(container.querySelector(".video-long-press-indicator")).toBeNull();
  } finally {
    vi.useRealTimers();
  }
});

it.each([
  ["keyboard", 160], ["keyboard", 320], ["pointer", 160], ["pointer", 320],
] as const)("keeps %s as the only hold owner when another input starts after %s ms", (first, delay) => {
  vi.useFakeTimers();
  try {
    mount();
    loadMetadata();
    const element = videoRef.current!;
    element.playbackRate = 2.5;
    Object.defineProperty(element, "paused", { configurable: true, value: false });
    const frame = container.querySelector<HTMLElement>(".video-frame")!;
    const keyDown = () => act(() => frame.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true })));
    const pointerDown = () => {
      const down = new MouseEvent("pointerdown", { bubbles: true, button: 0 });
      Object.defineProperty(down, "pointerId", { value: 7 });
      act(() => element.dispatchEvent(down));
    };
    (first === "keyboard" ? keyDown : pointerDown)();
    act(() => vi.advanceTimersByTime(delay));
    (first === "keyboard" ? pointerDown : keyDown)();
    act(() => vi.advanceTimersByTime(320));
    expect(element.playbackRate).toBe(3);
    if (first === "keyboard") {
      act(() => window.dispatchEvent(new Event("pointerup")));
      expect(element.playbackRate).toBe(3);
      act(() => window.dispatchEvent(new KeyboardEvent("keyup", { key: "ArrowRight" })));
    } else {
      act(() => window.dispatchEvent(new Event("pointerup")));
      expect(element.playbackRate).toBe(2.5);
      act(() => window.dispatchEvent(new KeyboardEvent("keyup", { key: "ArrowRight" })));
    }
    expect(element.playbackRate).toBe(2.5);
    expect(element.currentTime).toBe(0);
    expect(container.querySelector(".video-long-press-indicator")).toBeNull();
  } finally {
    vi.useRealTimers();
  }
});

it.each(["click", "pointerup"])("returns focus after progress %s so holding ArrowRight does not move the slider", eventType => {
  vi.useFakeTimers();
  try {
    mount();
    loadMetadata();
    const frame = container.querySelector<HTMLElement>(".video-frame")!;
    const progress = container.querySelector<HTMLInputElement>(".player-progress")!;
    act(() => progress.focus());
    inputValue(progress, "20");
    act(() => progress.dispatchEvent(new MouseEvent(eventType, { bubbles: true, button: 0, detail: 1 })));
    expect(document.activeElement).toBe(frame);

    const down = new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true, cancelable: true });
    act(() => document.activeElement!.dispatchEvent(down));
    expect(down.defaultPrevented).toBe(true);
    expect(videoRef.current!.currentTime).toBe(20);
    act(() => vi.advanceTimersByTime(320));
    expect(videoRef.current!.playbackRate).toBe(3);
    const repeated = new KeyboardEvent("keydown", { key: "ArrowRight", repeat: true, bubbles: true, cancelable: true });
    act(() => document.activeElement!.dispatchEvent(repeated));
    expect(repeated.defaultPrevented).toBe(true);
    expect(videoRef.current!.currentTime).toBe(20);
    act(() => document.activeElement!.dispatchEvent(new KeyboardEvent("keyup", { key: "ArrowRight", bubbles: true })));
    expect(videoRef.current!.playbackRate).toBe(1);
    expect(videoRef.current!.currentTime).toBe(20);
  } finally {
    vi.useRealTimers();
  }
});

it("returns focus from an external timestamp jump and restores the previous speed after holding ArrowRight", () => {
  vi.useFakeTimers();
  try {
    act(() => root.render(<>
      <VideoPanel video={video} subtitles={[]} videoId={1} libraryId="test"
        currentTime={0} onTimeUpdate={timeUpdate} onDurationChange={durationChange}
        videoRef={videoRef} timelineRef={timelineRef} />
      <button className="test-timestamp" onClick={() => timelineRef.current!.seekTo(20, true)}>0:20</button>
    </>));
    loadMetadata();
    const frame = container.querySelector<HTMLElement>(".video-frame")!;
    const timestamp = container.querySelector<HTMLButtonElement>(".test-timestamp")!;
    act(() => {
      timestamp.focus();
      timestamp.click();
    });
    expect(document.activeElement).toBe(frame);
    expect(videoRef.current!.currentTime).toBe(20);
    videoRef.current!.playbackRate = 2.5;
    Object.defineProperty(videoRef.current!, "paused", { configurable: true, value: false });
    act(() => document.activeElement!.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true })));
    act(() => vi.advanceTimersByTime(320));
    expect(videoRef.current!.playbackRate).toBe(3);
    act(() => window.dispatchEvent(new KeyboardEvent("keyup", { key: "ArrowRight" })));
    expect(videoRef.current!.playbackRate).toBe(2.5);
    expect(videoRef.current!.currentTime).toBe(20);
    expect(videoRef.current!.pause).not.toHaveBeenCalled();
  } finally {
    vi.useRealTimers();
  }
});

it("keeps native arrow-key control when the progress slider is deliberately keyboard-focused", () => {
  vi.useFakeTimers();
  try {
    mount();
    loadMetadata();
    const progress = container.querySelector<HTMLInputElement>(".player-progress")!;
    act(() => progress.focus());
    const down = new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true, cancelable: true });
    act(() => document.activeElement!.dispatchEvent(down));
    expect(down.defaultPrevented).toBe(false);
    act(() => vi.advanceTimersByTime(500));
    expect(videoRef.current!.playbackRate).toBe(1);
    expect(document.activeElement).toBe(progress);
  } finally {
    vi.useRealTimers();
  }
});

it.each([false, true])("cancels a keyboard hold on window blur without a short seek (boosted: %s)", boosted => {
  vi.useFakeTimers();
  try {
    mount();
    loadMetadata();
    const frame = container.querySelector<HTMLElement>(".video-frame")!;
    act(() => {
      frame.focus();
      frame.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true }));
    });
    act(() => vi.advanceTimersByTime(boosted ? 320 : 160));
    expect(videoRef.current!.playbackRate).toBe(boosted ? 3 : 1);
    act(() => window.dispatchEvent(new Event("blur")));
    act(() => vi.advanceTimersByTime(500));
    expect(videoRef.current!.playbackRate).toBe(1);
    act(() => window.dispatchEvent(new KeyboardEvent("keyup", { key: "ArrowRight" })));
    expect(videoRef.current!.currentTime).toBe(0);
    expect(container.querySelector(".video-long-press-indicator")).toBeNull();
  } finally {
    vi.useRealTimers();
  }
});

it.each(["focus", "hidden"])("restores playback when an active keyboard hold is interrupted by %s", interruption => {
  vi.useFakeTimers();
  try {
    mount();
    loadMetadata();
    const frame = container.querySelector<HTMLElement>(".video-frame")!;
    act(() => {
      frame.focus();
      frame.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true }));
    });
    act(() => vi.advanceTimersByTime(320));
    expect(videoRef.current!.playbackRate).toBe(3);
    if (interruption === "focus") {
      const outside = container.appendChild(document.createElement("button"));
      act(() => outside.focus());
    } else {
      vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
      act(() => document.dispatchEvent(new Event("visibilitychange")));
    }
    expect(videoRef.current!.playbackRate).toBe(1);
    act(() => window.dispatchEvent(new KeyboardEvent("keyup", { key: "ArrowRight" })));
    expect(videoRef.current!.currentTime).toBe(0);
    expect(container.querySelector(".video-long-press-indicator")).toBeNull();
  } finally {
    vi.useRealTimers();
  }
});
