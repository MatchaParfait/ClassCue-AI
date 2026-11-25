import { QueryClient, QueryClientProvider, focusManager } from "@tanstack/react-query";
import { act, type ReactNode, type RefObject } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import * as api from "../api/client";
import { ReviewPage } from "./ReviewPage";

const { registerReview } = vi.hoisted(() => ({ registerReview: vi.fn() }));

vi.mock("../api/client", () => ({
  getVideo: vi.fn(), getSubtitles: vi.fn(), getMarkers: vi.fn(), getAnalysisRuns: vi.fn(),
  getApiBaseUrl: () => "test-api",
  updateMarkerImportance: vi.fn(), updateMarkerJumpTime: vi.fn(), updateMarkerStatus: vi.fn(),
  createManualQuestion: vi.fn(), changeSecondarySetting: vi.fn(),
}));
vi.mock("../components/TopBar", () => ({ TopBar: () => null }));
vi.mock("../components/ReviewTabs", () => ({ useReviewTabs: () => ({ register: registerReview }) }));
vi.mock("../components/VideoPanel", () => ({
  VideoPanel: ({ videoRef, navigationSeek, headingAction, onSaveSecondarySetting, replayedSecondary }: {
    videoRef: RefObject<HTMLVideoElement>; navigationSeek?: { seconds: number }; headingAction?: ReactNode;
    onSaveSecondarySetting?: (id: number, change: api.SecondarySetting) => Promise<unknown>;
    replayedSecondary?: { view: { offset_ms: number } };
  }) => <section>{headingAction}<video ref={videoRef} data-seek-seconds={navigationSeek?.seconds}
    data-replayed-offset={replayedSecondary?.view.offset_ms} />
    <button type="button" onClick={() => void onSaveSecondarySetting?.(123, {
      kind: "secondary_offset", previous: 100, next: 200,
    })}>保存副视角偏移</button></section>,
}));
// Existing markers mean the sidebar does not mount RecallAnalysisPanel.
vi.mock("../components/ReviewSidebar", () => ({
  ReviewSidebar: ({ markers, headingAction, editingMarkerId, onEditMarker }: {
    markers: { id: number; title: string }[]; headingAction?: ReactNode;
    editingMarkerId: number | null; onEditMarker: (id: number) => void;
  }) => <aside data-editing-marker={editingMarkerId}>
    {headingAction}{markers.map(marker => <p key={marker.id}>{marker.title}</p>)}<input aria-label="草稿" />
    <button type="button" onClick={() => onEditMarker(markers[0].id)}>编辑跳转时间</button>
  </aside>,
}));

let container: HTMLDivElement, root: Root, client: QueryClient;
let completed: boolean;
const originalVideo = {
  id: 51, display_name: "Lesson", filename: "lesson.mp4", duration_ms: 3600000,
  video_path: "lesson.mp4", library_id: "test-library", status: "failed",
};
const marker = {
  id: 1, video_id: 51, start_ms: 10000, end_ms: 20000, title: "已保存考点",
  note: "note", source_quote: "quote", analysis_mode: "medium_recall" as const,
  review_status: "active" as const,
};

beforeEach(() => {
  localStorage.clear();
  vi.useFakeTimers();
  vi.resetAllMocks();
  focusManager.setFocused(true);
  completed = false;
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  client = new QueryClient({
    defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } },
  });
  vi.mocked(api.getVideo).mockImplementation(async () => ({
    value: { ...originalVideo, status: completed ? "review_ready" : "failed" }, source: "api",
  }));
  vi.mocked(api.getMarkers).mockImplementation(async () => ({
    value: [{ ...marker, title: completed ? "已更新考点" : marker.title }], source: "api",
  }));
  vi.mocked(api.getSubtitles).mockResolvedValue({
    value: [{ id: 1, start_ms: 0, end_ms: 30000, text: "saved subtitles" }], source: "api",
  });
  vi.mocked(api.getAnalysisRuns).mockImplementation(async () => [{
    video_id: 51, analysis_mode: "medium_recall",
    status: completed ? "completed" : "failed", candidate_count: 1,
  }]);
});
afterEach(() => {
  act(() => root.unmount());
  client.clear();
  container.remove();
  focusManager.setFocused(undefined);
  vi.useRealTimers();
  vi.restoreAllMocks();
  localStorage.clear();
});

async function render(path = "/review/51") {
  await act(async () => root.render(<QueryClientProvider client={client}>
    <MemoryRouter initialEntries={[path]}>
      <Routes><Route path="/review/:videoId" element={<ReviewPage />} /></Routes>
    </MemoryRouter>
  </QueryClientProvider>));
  await act(async () => { await vi.advanceTimersByTimeAsync(10); });
}
async function advance(ms: number) {
  await act(async () => { await vi.advanceTimersByTimeAsync(ms); });
}

it("undoes and redoes a saved secondary offset through the review history", async () => {
  vi.mocked(api.changeSecondarySetting).mockImplementation(async (_videoId, _secondaryId, change, undo) => ({
    video_id: 123, filename: "camera.mp4", duration_ms: 3600000, offset_ms: Number(undo ? change.previous : change.next),
  }));
  await render();
  const save = [...container.querySelectorAll("button")].find(button => button.textContent === "保存副视角偏移")!;
  await act(async () => { save.click(); });
  await act(async () => {
    document.body.dispatchEvent(new KeyboardEvent("keydown", { key: "z", code: "KeyZ", ctrlKey: true, bubbles: true }));
  });
  expect(api.changeSecondarySetting).toHaveBeenLastCalledWith(51, 123, expect.objectContaining({
    kind: "secondary_offset", previous: 100, next: 200,
  }), true);
  expect(container.querySelector("video")?.dataset.replayedOffset).toBe("100");
  await act(async () => {
    document.body.dispatchEvent(new KeyboardEvent("keydown", { key: "y", code: "KeyY", ctrlKey: true, bubbles: true }));
  });
  expect(container.querySelector("video")?.dataset.replayedOffset).toBe("200");
});

it.each(["other-library", ""])("blocks a replay link from library %j without displaying or registering another video", async libraryId => {
  await render(`/review/51?start_ms=12345&library_id=${libraryId}`);
  expect(container.querySelector('[role="alert"]')?.textContent).toContain("回放链接与当前视频库不匹配");
  expect(container.querySelector("video")).toBeNull();
  expect(container.querySelector("aside")).toBeNull();
  expect(registerReview).not.toHaveBeenCalled();
  expect(api.getAnalysisRuns).not.toHaveBeenCalled();
});

it("opens a replay link from the matching library with millisecond positioning", async () => {
  await render("/review/51?start_ms=12345&library_id=test-library");
  expect(container.querySelector("video")?.dataset.seekSeconds).toBe("12.345");
  expect(registerReview).toHaveBeenCalledWith(expect.objectContaining({ id: 51, library_id: "test-library" }));
});

it("clears the warning after background completion without reopening the page or player", async () => {
  await render();
  expect(container.textContent).toContain("字幕已保存，AI 重点尚未完成。");
  const player = container.querySelector("video")!;
  player.currentTime = 125;
  completed = true;

  await advance(3000);
  await advance(10);

  expect(container.textContent).not.toContain("字幕已保存，AI 重点尚未完成。");
  expect(container.textContent).toContain("已更新考点");
  expect(container.querySelector("video")).toBe(player);
  expect(player.currentTime).toBe(125);
  expect(api.getAnalysisRuns).toHaveBeenCalledTimes(2);
  const calls = vi.mocked(api.getVideo).mock.calls.length;
  await advance(10000);
  expect(api.getVideo).toHaveBeenCalledTimes(calls);
});

it("refreshes a fresh cached failure when returning to review without restarting the app", async () => {
  client.setQueryData(["study", "video", 51, "api"], { value: originalVideo, source: "api" });
  completed = true;
  await render();
  expect(api.getVideo).toHaveBeenCalledTimes(1);
  expect(container.textContent).not.toContain("字幕已保存，AI 重点尚未完成。");
});

it("keeps genuine failures visible, pauses background polling and refreshes on focus", async () => {
  await render();
  await advance(3000);
  expect(container.textContent).toContain("字幕已保存，AI 重点尚未完成。");
  act(() => focusManager.setFocused(false));
  const calls = vi.mocked(api.getVideo).mock.calls.length;
  completed = true;
  await advance(6000);
  expect(api.getVideo).toHaveBeenCalledTimes(calls);
  await act(async () => focusManager.setFocused(true));
  await advance(10);
  expect(container.textContent).not.toContain("字幕已保存，AI 重点尚未完成。");
});

const sidebarPreference = "classroom-review-sidebar-collapsed";
const toggle = () => container.querySelector<HTMLButtonElement>(".review-sidebar-toggle")!;

it("collapses and restores without remounting the player or losing sidebar state, and transfers focus", async () => {
  await render();
  const sidebar = container.querySelector<HTMLElement>(".study-sidebar")!;
  const sidebarContent = sidebar.querySelector("aside");
  const player = container.querySelector("video")!;
  const draft = container.querySelector<HTMLInputElement>('input[aria-label="草稿"]')!;
  draft.value = "unfinished";
  player.currentTime = 125;
  player.playbackRate = 1.5;
  player.volume = 0.4;
  expect(sidebar.hidden).toBe(false);
  expect(toggle().getAttribute("aria-expanded")).toBe("true");
  expect(toggle().getAttribute("aria-controls")).toBe(sidebar.id);
  for (let index = 0; index < 3; index++) {
    act(() => toggle().click());
    expect(sidebar.hidden).toBe(true);
    expect(container.querySelector(".study-grid")?.classList.contains("is-sidebar-collapsed")).toBe(true);
    expect(toggle().getAttribute("aria-label")).toBe("展开复习侧栏");
    expect(toggle().getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(toggle());
    expect(localStorage.getItem(sidebarPreference)).toBe("true");
    act(() => toggle().click());
    expect(sidebar.hidden).toBe(false);
    expect(toggle().getAttribute("aria-label")).toBe("折叠复习侧栏");
    expect(document.activeElement).toBe(toggle());
    expect(localStorage.getItem(sidebarPreference)).toBe("false");
  }
  expect(container.querySelector("video")).toBe(player);
  expect(container.querySelector("aside")).toBe(sidebarContent);
  expect(container.querySelector('input[aria-label="草稿"]')).toBe(draft);
  expect(draft.value).toBe("unfinished");
  expect(player.currentTime).toBe(125);
  expect(player.playbackRate).toBe(1.5);
  expect(player.volume).toBe(0.4);
});

it.each(["true", "false", "invalid", "null", "1"])("restores only an explicitly collapsed preference (%s)", async saved => {
  localStorage.setItem(sidebarPreference, saved);
  await render();
  expect(container.querySelector<HTMLElement>(".study-sidebar")!.hidden).toBe(saved === "true");
});

it("works when preference reads and writes are denied", async () => {
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("denied"); });
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("denied"); });
  await render();
  expect(container.querySelector<HTMLElement>(".study-sidebar")!.hidden).toBe(false);
  act(() => toggle().click());
  expect(container.querySelector<HTMLElement>(".study-sidebar")!.hidden).toBe(true);
  act(() => toggle().click());
  expect(container.querySelector<HTMLElement>(".study-sidebar")!.hidden).toBe(false);
});

it.each(["Enter", " "])("keeps toggle activation (%s) away from global player shortcuts", async key => {
  await render();
  const globalKey = vi.fn();
  document.addEventListener("keydown", globalKey);
  try {
    act(() => toggle().dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true })));
    expect(globalKey).not.toHaveBeenCalled();
  } finally {
    document.removeEventListener("keydown", globalKey);
  }
});

it("preserves the time editor while allowing review shortcuts when it is hidden", async () => {
  vi.mocked(api.createManualQuestion).mockResolvedValue({
    ...marker, id: 2, analysis_mode: "question_extraction", title: "手动题目 · 2:05",
    trigger_phrase: "MANUAL-question:test",
  });
  await render();
  container.querySelector("video")!.currentTime = 125;
  const edit = [...container.querySelectorAll("button")].find(button => button.textContent === "编辑跳转时间")!;
  act(() => edit.click());
  act(() => document.dispatchEvent(new KeyboardEvent("keydown", { key: "w", bubbles: true })));
  expect(api.createManualQuestion).not.toHaveBeenCalled();
  act(() => toggle().click());
  act(() => toggle().click());
  expect(container.querySelector("aside")?.getAttribute("data-editing-marker")).toBe("1");
  act(() => toggle().click());
  await act(async () => document.dispatchEvent(new KeyboardEvent("keydown", { key: "w", bubbles: true })));
  expect(api.createManualQuestion).toHaveBeenCalledWith(51, 125000);
  expect(container.querySelector<HTMLElement>(".study-sidebar")!.hidden).toBe(true);
});
