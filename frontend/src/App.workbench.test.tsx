import { act, useState } from "react";
import { createRoot, type Root } from "react-dom/client";
import { Link, useSearchParams } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import App from "./App";
import * as desktop from "./hooks/useDesktopAPI";
import * as api from "./api/client";
import type { Video } from "./types";

const materialFeature = vi.hoisted(() => ({ enabled: false, render: vi.fn() }));
vi.mock("./featureFlags", async importOriginal => ({ ...await importOriginal<typeof import("./featureFlags")>(), get MATERIALS_ENABLED() { return materialFeature.enabled; } }));
vi.mock("./pages/MaterialsPage", () => ({ MaterialsPage: () => {
  materialFeature.render();
  return <div data-materials-page>Materials fixture</div>;
} }));

vi.mock("./api/client", async (importOriginal) => ({
  ...await importOriginal<typeof import("./api/client")>(),
  getVideos: vi.fn(), getLibrary: vi.fn(), getLibraryStatus: vi.fn(),
  getLatestBatch: vi.fn(), getRecentJobs: vi.fn(), getPausedJobs: vi.fn(), getJob: vi.fn(), cancelJob: vi.fn(),
  createLibraryFolder: vi.fn(), moveVideoToFolder: vi.fn(), retryBatch: vi.fn(), resumeJob: vi.fn(),
  getStorageDirectories: vi.fn(), getAsrSelection: vi.fn(), getAsrModelStatus: vi.fn(), getAiSettings: vi.fn(),
  searchSubtitles: vi.fn(),
}));
vi.mock("./components/ProcessPage", () => ({
  ProcessPage: ({ active, onRegistered, onJob, guided = false }: {
    active: boolean; onRegistered: (video: Video) => void; onJob: (id: string) => void;
    guided?: boolean;
  }) => {
    const [draft, setDraft] = useState("");
    const [params] = useSearchParams();
    return <div data-process-active={String(active)} data-guided={String(guided)} className="process-video-section process-options-section"><input aria-label="Process draft" value={draft} onChange={(event) => setDraft(event.target.value)} />
      <span data-video-id>{params.get("videoId") ?? "new"}</span>
      <span data-job-id>{params.get("jobId") ?? "none"}</span>
      <Link to="/settings?section=asr">修改 ASR</Link>
      <button onClick={() => onRegistered({ id: 3 } as Video)}>Register fixture</button>
      <button onClick={() => onJob("running")}>Start fixture</button></div>;
  },
}));
vi.mock("./pages/SettingsPage", () => ({
  SettingsPage: ({ onConfigurationSaved }: { onConfigurationSaved?: () => void }) => {
    const [params] = useSearchParams();
    return <div data-onboarding="asr" className={params.get("section") === "shortcuts" ? "shortcut-settings" : undefined}>
      <input aria-label="API draft" /><button onClick={onConfigurationSaved}>Save fixture</button></div>;
  },
}));
vi.mock("./pages/BatchProcessPage", () => ({
  BatchProcessPage: () => <div>Batch fixture</div>,
}));
vi.mock("./hooks/useStudyData", () => ({
  useStudyData: () => ({ video: { id: 1, status: "review_ready" }, subtitles: [], markers: [], errors: {}, isLoading: false, source: {} }),
  useMarkerStatusMutation: () => ({}), useMarkerJumpTimeMutation: () => ({}), useMarkerImportanceMutation: () => ({}),
  useQuestionEmphasisMutation: () => ({}),
  useCreateManualQuestionMutation: () => ({}), useRenameManualQuestionMutation: () => ({}),
}));
vi.mock("./components/VideoPanel", () => ({ VideoPanel: () => <div>Review fixture</div> }));

let container: HTMLDivElement, root: Root;
let videos: Video[];
const readyModel = { id: "model", name: "Model", engine: "whisper", downloaded: true, selected: true, cache_size_bytes: 0 };
beforeEach(() => {
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  vi.resetAllMocks();
  vi.spyOn(desktop, "useCanImportLocalVideo").mockReturnValue(true);
  materialFeature.enabled = false;
  const storage = new Map<string, string>();
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => storage.set(key, value),
  });
  window.sessionStorage.clear();
  vi.spyOn(window, "scrollTo").mockImplementation(() => {});
  vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: false })));
  videos = [1, 2].map((id) => ({ id, display_name: `Lesson ${id}`, filename: `lesson-${id}.mp4`, video_path: `lesson-${id}.mp4`,
    duration_ms: 10000, folder_id: id === 2 ? 7 : null, status: id === 1 ? "review_ready" : "uploaded" }));
  vi.mocked(api.getVideos).mockImplementation(async () => videos);
  vi.mocked(api.getLibrary).mockImplementation(async (id) => ({
    folder: id ? { id: 7, name: "Course" } : null, parent_id: id ?? null, sort: "manual", order: "asc",
    items: [...(!id ? [{ type: "folder" as const, folder: { id: 7, name: "Course" } }] : []),
      ...videos.filter((video) => video.folder_id === (id ?? null)).map((video) => ({ type: "video" as const, video }))],
  }));
  vi.mocked(api.getLibraryStatus).mockResolvedValue({ data_root: "D:\\Course", database_path: "", temp_audio_dir: "", video_count: 2 });
  vi.mocked(api.getLatestBatch).mockResolvedValue(null);
  vi.mocked(api.getRecentJobs).mockResolvedValue([]);
  vi.mocked(api.getPausedJobs).mockResolvedValue([]);
  window.history.replaceState({}, "", "/");
  container = document.createElement("div"); document.body.append(container); root = createRoot(container);
});
afterEach(() => { act(() => root.unmount()); container.remove(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });
async function mount(path = "/") {
  window.history.replaceState({}, "", path);
  await act(async () => root.render(<App />));
  await settle(() => expect(api.getLibraryStatus).toHaveBeenCalled());
  expect(container.querySelector(".workspace-caption")).toBeNull();
}
async function settle(check: () => void) {
  await vi.waitFor(async () => { await act(async () => { await new Promise((resolve) => setTimeout(resolve, 5)); }); check(); });
}
function button(label: string) { return container.querySelector<HTMLElement>(`button[aria-label="${label}"], a[aria-label="${label}"]`)!; }
function click(element: Element) { act(() => (element as HTMLElement).click()); }
function visibleScreen() { return container.querySelector(".workbench-screen:not([hidden])")!; }
function leavePage() { click(visibleScreen().querySelector(".page-back-row button")!); }
function type(element: HTMLInputElement, value: string) {
  act(() => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(element, value);
    element.dispatchEvent(new Event("input", { bubbles: true })); });
}
async function back() { await act(async () => { window.history.back(); await new Promise((resolve) => setTimeout(resolve, 20)); }); }

it("shows the desktop handoff for both browser import buttons and the empty-library action without navigation", async () => {
  vi.spyOn(desktop, "useCanImportLocalVideo").mockReturnValue(false);
  localStorage.setItem('classroom-onboarding:v1:D:\\Course', JSON.stringify({ dismissed: true }));
  videos.splice(0);
  vi.mocked(api.getLibrary).mockResolvedValue({ folder: null, parent_id: null, sort: "manual", order: "asc", items: [] });
  await mount("/");
  await settle(() => expect(container.querySelector(".empty-library")).not.toBeNull());
  const importButtons = [...container.querySelectorAll(".library-heading-actions button, .empty-library button")];
  expect(importButtons.map(button => button.textContent)).toEqual(["导入视频", "导入文件夹", "导入视频"]);
  for (const entry of importButtons) {
    click(entry);
    expect(container.querySelector(".library-operation-error")?.textContent).toContain("请在 ClassCue-AI 桌面应用中导入视频");
    expect(window.location.pathname).toBe("/");
    click(container.querySelector('[aria-label="关闭错误提示"]')!);
  }
});

it("shows both import links directly and opens complete pages", async () => {
  await mount();
  expect([...container.querySelectorAll('.library-heading-actions a')].map((item) => item.textContent)).toEqual(["导入视频", "导入文件夹"]);
  expect(container.querySelector('a[href="/materials"]')).toBeNull();
  expect(container.querySelector('a[href^="/study-materials"]')).toBeNull();
  expect(container.querySelector('a[href="/demo"]')).toBeNull();
  click(container.querySelector('.library-heading-actions a[href="/process"]')!);
  await settle(() => expect(visibleScreen().querySelector("[data-process-active]")).not.toBeNull());
  expect(window.location.pathname).toBe("/process");
  expect(container.querySelector(".library-page")).not.toBeNull();
  expect(container.querySelector(".library-page")?.closest("[hidden]")).not.toBeNull();
  expect(container.querySelectorAll('[aria-modal="true"]')).toHaveLength(0);
});

it.each([
  "/study-materials", "/study-materials?folder=7#document", "/study-materials?course=course&document=2",
  "/study-materials?course=course&tab=video", "/study-materials?view=unassigned",
])("returns from retired learning materials %s to the video library", async path => {
  const fetch = vi.spyOn(globalThis, "fetch");
  await mount(path);
  await settle(() => {
    expect(window.location.pathname).toBe("/");
    expect(container.querySelector(".library-page")?.closest("[hidden]")).toBeNull();
    expect(container.querySelector(".folder-card-link")).not.toBeNull();
  });
  expect(window.location.search).toBe("");
  expect(window.location.hash).toBe("");
  expect(container.querySelector('.review-tab-link[href^="/study-materials"]')).toBeNull();
  const requestedUrls = fetch.mock.calls.map(([input]) => input instanceof Request ? input.url : String(input));
  expect(requestedUrls.filter(url => /\/api\/(study-(?:courses|documents|questions)|course-questions)\b/.test(url))).toEqual([]);
});

it.each(["/materials", "/materials?collection=saved#question"])("redirects paused materials route %s without mounting it or clearing navigation", async path => {
  const key = "classcue-materials:synthetic";
  const saved = JSON.stringify({ collection: "saved", item: "question" });
  localStorage.setItem(key, saved);
  await mount(path);
  await settle(() => expect(window.location.pathname).toBe("/"));
  expect(window.location.search).toBe("");
  expect(window.location.hash).toBe("");
  expect(container.querySelector("[data-materials-page]")).toBeNull();
  expect(materialFeature.render).not.toHaveBeenCalled();
  expect(localStorage.getItem(key)).toBe(saved);
  expect(container.querySelector(".library-page")?.closest("[hidden]")).toBeNull();
});

it("restores materials navigation and the page when explicitly enabled", async () => {
  materialFeature.enabled = true;
  await mount();
  const entry = container.querySelector('a[href="/materials"]');
  expect(entry?.textContent).toContain("复习资料");
  click(entry!);
  await settle(() => expect(visibleScreen().querySelector("[data-materials-page]")).not.toBeNull());
  expect(window.location.pathname).toBe("/materials");
  expect(materialFeature.render).toHaveBeenCalled();
});

it("resumes model onboarding from home through the actual settings link", async () => {
  localStorage.setItem("classroom-onboarding:v1:D:\\Course", JSON.stringify({ started: true, step: "model", storageConfirmed: true }));
  vi.mocked(api.getStorageDirectories).mockResolvedValue({ library_id: "test", delete_source_after_import: false } as Awaited<ReturnType<typeof api.getStorageDirectories>>);
  vi.mocked(api.getAsrSelection).mockResolvedValue(readyModel);
  vi.mocked(api.getAsrModelStatus).mockResolvedValue(readyModel);
  vi.mocked(api.getAiSettings).mockResolvedValue({ configured: true } as Awaited<ReturnType<typeof api.getAiSettings>>);
  await mount();
  await settle(() => expect(document.querySelector(".onboarding-tip h2")?.textContent).toBe("准备字幕模型"));
  click(button("设置"));
  await settle(() => expect(window.location.pathname).toBe("/settings"));
  expect(document.querySelector("#onboarding-description")?.textContent).toContain("ASR 模型");
});

it("ends onboarding at shortcuts without opening existing videos or changing normal processing", async () => {
  localStorage.setItem("classroom-onboarding:v1:D:\\Course", JSON.stringify({
    started: true, step: "shortcuts", storageConfirmed: true, modelConfirmed: true, aiConfirmed: true,
  }));
  vi.mocked(api.getStorageDirectories).mockResolvedValue({ library_id: "test", delete_source_after_import: false } as Awaited<ReturnType<typeof api.getStorageDirectories>>);
  vi.mocked(api.getAsrSelection).mockResolvedValue(readyModel);
  vi.mocked(api.getAsrModelStatus).mockResolvedValue(readyModel);
  vi.mocked(api.getAiSettings).mockResolvedValue({ configured: true } as Awaited<ReturnType<typeof api.getAiSettings>>);
  await mount("/settings?section=shortcuts");
  await settle(() => expect(document.querySelector(".onboarding-tip")?.textContent).toContain("4 / 4"));
  click([...document.querySelectorAll(".onboarding-tip button")].find(item => item.textContent?.includes("完成引导"))!);
  await settle(() => expect(document.querySelector(".onboarding-tip")).toBeNull());
  expect(window.location.pathname + window.location.search).toBe("/settings?section=shortcuts");
  expect(document.body.style.overflow).not.toBe("hidden");
  leavePage();
  await settle(() => expect(window.location.pathname).toBe("/"));
  click(container.querySelector('.library-heading-actions a[href="/process"]')!);
  await settle(() => expect(visibleScreen().querySelector("[data-guided]")?.getAttribute("data-guided")).toBe("false"));
  expect(document.querySelector(".onboarding-tip")).toBeNull();
});

it("keeps the selected video and draft across settings, save, close and forward navigation", async () => {
  await mount();
  click(container.querySelector(".folder-card-link")!);
  await settle(() => expect(container.querySelector(".folder-window .video-card")).not.toBeNull());
  click(container.querySelector(".folder-window .library-thumbnail-link")!);
  await settle(() => expect(visibleScreen().querySelector("[data-video-id]")?.textContent).toBe("2"));
  type(visibleScreen().querySelector("input")!, "unsaved choice");
  click(visibleScreen().querySelector('a[href="/settings?section=asr"]')!);
  await settle(() => expect(visibleScreen().querySelector('[aria-label="API draft"]')).not.toBeNull());
  click(visibleScreen().querySelector("button")!);
  await settle(() => expect(visibleScreen().querySelector("input")?.value).toBe("unsaved choice"));
  expect(window.location.search).toBe("?videoId=2");
  leavePage();
  await settle(() => expect(window.location.pathname).toBe("/"));
  await act(async () => { window.history.forward(); await new Promise((resolve) => setTimeout(resolve, 20)); });
  await settle(() => expect(visibleScreen().querySelector("input")?.value).toBe("unsaved choice"));
  await back();
  await settle(() => expect(container.querySelector(".folder-window")).not.toBeNull());
});

it("releases the folder focus trap for a processing page and restores the folder", async () => {
  await mount();
  click(container.querySelector(".folder-card-link")!);
  await settle(() => expect(container.querySelector(".folder-window .video-card")).not.toBeNull());
  const content = container.querySelector<HTMLElement>(".folder-window-content")!;
  act(() => { content.scrollTop = 120; content.dispatchEvent(new Event("scroll", { bubbles: true })); });
  click(container.querySelector(".folder-window .library-thumbnail-link")!);
  await settle(() => expect(visibleScreen().querySelector("[data-video-id]")?.textContent).toBe("2"));
  expect(container.querySelector(".folder-window")).toBeNull();
  expect(container.querySelectorAll('[aria-modal="true"]')).toHaveLength(0);
  expect(document.body.style.overflow).not.toBe("hidden");
  leavePage();
  await settle(() => expect(container.querySelector(".folder-window .video-card")).not.toBeNull());
  expect(container.querySelector<HTMLElement>(".folder-window-content")!.scrollTop).toBe(120);
});

it("opens folder subtitle search above the folder and restores its reading position and focus", async () => {
  vi.mocked(api.searchSubtitles).mockResolvedValue({
    query: "分治", library_id: "fixture", total: 0, total_videos: 0,
    offset: 0, limit: 20, has_more: false, items: [],
  });
  await mount();
  click(container.querySelector(".folder-card-link")!);
  await settle(() => expect(container.querySelector(".folder-window .video-card")).not.toBeNull());
  const content = container.querySelector<HTMLElement>(".folder-window-content")!;
  act(() => { content.scrollTop = 120; content.dispatchEvent(new Event("scroll", { bubbles: true })); });
  const trigger = button("搜索文件夹字幕");
  act(() => trigger.focus());
  click(trigger);
  await settle(() => expect(document.activeElement).toBe(container.querySelector('[role="combobox"]')));
  expect(container.querySelector("h2#global-search-title")?.textContent).toBe("文件夹字幕搜索");
  type(container.querySelector<HTMLInputElement>('[role="combobox"]')!, "分治");
  await settle(() => expect(api.searchSubtitles).toHaveBeenCalled());
  expect(vi.mocked(api.searchSubtitles).mock.calls[0][4]).toBe(7);
  click(button("关闭全局搜索"));
  await settle(() => expect(container.querySelector(".global-search-dialog")).toBeNull());
  expect(container.querySelector(".folder-window")).not.toBeNull();
  expect(content.scrollTop).toBe(120);
  expect(document.activeElement).toBe(trigger);
});

it("retains the registration draft when updating the URL for reload recovery", async () => {
  await mount("/process");
  await settle(() => expect(visibleScreen().querySelector("input")).not.toBeNull());
  type(visibleScreen().querySelector("input")!, "selected source");
  click([...visibleScreen().querySelectorAll("button")].find((item) => item.textContent === "Register fixture")!);
  await settle(() => expect(window.location.search).toBe("?videoId=3"));
  expect(visibleScreen().querySelector("input")?.value).toBe("selected source");
  expect(container.querySelectorAll("[data-process-active]")).toHaveLength(1);
});

it("keeps the processing draft when library status and job metadata refresh", async () => {
  await mount("/process");
  await settle(() => expect(visibleScreen().querySelector("input")).not.toBeNull());
  const input = visibleScreen().querySelector<HTMLInputElement>("input")!;
  type(input, "retained across polling");
  vi.mocked(api.getLibraryStatus).mockResolvedValue({
    data_root: "D:\\Course", database_path: "", temp_audio_dir: "", video_count: 3, active_job_id: "running",
  });
  vi.mocked(api.getJob).mockResolvedValue({ id: "running", status: "running", progress: 3 });
  click([...visibleScreen().querySelectorAll("button")].find(item => item.textContent === "Start fixture")!);
  await settle(() => expect(api.getLibraryStatus).toHaveBeenCalledTimes(2));
  expect(visibleScreen().querySelector("input")).toBe(input);
  expect(input.value).toBe("retained across polling");
  expect(window.location.pathname).toBe("/process");
});

it("keeps the registered video's draft without reusing it for a new import", async () => {
  videos.push({ ...videos[1], id: 3, folder_id: null });
  await mount("/process");
  await settle(() => expect(visibleScreen().querySelector("input")).not.toBeNull());
  type(visibleScreen().querySelector("input")!, "registered choices");
  click([...visibleScreen().querySelectorAll("button")].find((item) => item.textContent === "Register fixture")!);
  await settle(() => expect(window.location.search).toBe("?videoId=3"));
  leavePage();
  await settle(() => expect(window.location.pathname).toBe("/"));
  click(container.querySelector('.library-heading-actions a[href="/process"]')!);
  await settle(() => expect(visibleScreen().querySelector("[data-video-id]")?.textContent).toBe("new"));
  expect(visibleScreen().querySelector("input")?.value).toBe("");
  leavePage();
  await settle(() => expect(window.location.pathname).toBe("/"));
  click(container.querySelector('[data-library-key="video-3"] .library-thumbnail-link')!);
  await settle(() => expect(visibleScreen().querySelector("[data-video-id]")?.textContent).toBe("3"));
  expect(visibleScreen().querySelector("input")?.value).toBe("registered choices");
});

it("shows awaiting API separately and only retries on a deliberate action", async () => {
  const waiting = { id: "batch", status: "awaiting_api", job_type: "batch_video_process", progress: 100,
    can_retry: true, batch_summary: { total: 4, completed: 1, skipped: 0, failed: 0, awaiting_ai: 3, pending_asr: 0 } };
  vi.mocked(api.getLatestBatch).mockResolvedValue(waiting);
  vi.mocked(api.getRecentJobs).mockResolvedValue([waiting]);
  const retried = { ...waiting, id: "retry", status: "queued", can_retry: false };
  vi.mocked(api.getJob).mockImplementation(async (id) => id === "retry" ? retried : waiting);
  vi.mocked(api.retryBatch).mockResolvedValue(retried);
  await mount();
  await settle(() => expect(button("查看任务详情").textContent).toContain("等待 AI 恢复"));
  expect(api.retryBatch).not.toHaveBeenCalled();
  click(button("查看任务详情"));
  await settle(() => expect(container.querySelector(".task-summary")?.textContent).toContain("待 AI3"));
  click([...container.querySelectorAll(".task-details button")].find((item) => item.textContent?.includes("重试未完成视频"))!);
  await settle(() => expect(api.retryBatch).toHaveBeenCalledWith("batch"));
  await settle(() => expect(container.querySelector(".task-details h3")?.textContent).toBe("排队中"));
});

it("closing a running task panel never cancels it", async () => {
  vi.mocked(api.getLibraryStatus).mockResolvedValue({ data_root: "D:\\Course", database_path: "", temp_audio_dir: "", video_count: 2, active_job_id: "run" });
  vi.mocked(api.getJob).mockResolvedValue({ id: "run", status: "running", progress: 32, video_id: 1 });
  await mount("/tasks");
  await settle(() => expect(container.querySelector(".task-details h3")?.textContent).toBe("处理中"));
  click(button("关闭面板"));
  expect(api.cancelJob).not.toHaveBeenCalled();
  expect(window.location.pathname).toBe("/");
});

it("opens the chosen queued task and reuses the same video's processing draft when switching tasks", async () => {
  const running = { id: "running-A", video_id: 1, status: "running", job_type: "video_analysis", message: "Analysis A" };
  const queued = { id: "queued-B", video_id: 1, status: "queued", job_type: "video_analysis", message: "Analysis B" };
  vi.mocked(api.getRecentJobs).mockResolvedValue([running, queued]);
  vi.mocked(api.getJob).mockImplementation(async id => id === running.id ? running : queued);
  await mount("/tasks");
  await settle(() => expect(container.querySelectorAll(".task-history-row")).toHaveLength(2));
  click(container.querySelectorAll(".task-history-row")[1]);
  await settle(() => expect(container.querySelector(".task-message")?.textContent).toBe("Analysis B"));
  click([...container.querySelectorAll(".task-details button")].find(button => button.textContent === "打开处理详情")!);
  await settle(() => expect(visibleScreen().querySelector("[data-job-id]")?.textContent).toBe("queued-B"));
  const draft = visibleScreen().querySelector<HTMLInputElement>("input")!;
  type(draft, "retained task options");
  click(button("查看任务详情"));
  await settle(() => expect(container.querySelectorAll(".task-history-row")).toHaveLength(2));
  click(container.querySelectorAll(".task-history-row")[0]);
  await settle(() => expect(container.querySelector(".task-message")?.textContent).toBe("Analysis A"));
  click([...container.querySelectorAll(".task-details button")].find(button => button.textContent === "打开处理详情")!);
  await settle(() => expect(visibleScreen().querySelector("[data-job-id]")?.textContent).toBe("running-A"));
  expect(visibleScreen().querySelector("input")).toBe(draft);
  expect(draft.value).toBe("retained task options");
  expect(container.querySelectorAll("[data-process-active]")).toHaveLength(1);
});

it("defaults to the latest completed single-video task instead of an older batch", async () => {
  const batch = { id: "old-batch", status: "completed", job_type: "batch_video_process", progress: 100 };
  const slides = { id: "new-slides", status: "completed", job_type: "slide_extract", progress: 100,
    video_id: 1, video_name: "Lesson 1", message: "已提取 12 张 PPT" };
  vi.mocked(api.getLatestBatch).mockRejectedValue(new Error("Legacy batch endpoint unavailable"));
  vi.mocked(api.getRecentJobs).mockResolvedValue([slides, batch]);
  vi.mocked(api.getJob).mockImplementation(async id => id === slides.id ? slides : batch);
  await mount("/tasks");
  await settle(() => expect(container.querySelector(".task-details-title")?.textContent).toContain("PPT 提取"));
  expect(container.querySelector(".task-message")?.textContent).toBe("已提取 12 张 PPT");
  const rows = container.querySelectorAll<HTMLButtonElement>(".task-history-row");
  expect(rows).toHaveLength(2);
  expect(rows[0].getAttribute("aria-pressed")).toBe("true");
  click(rows[1]);
  await settle(() => expect(container.querySelector(".task-details-title")?.textContent).toContain("批量处理"));
});

it("does not resurrect an old batch when recent task history is empty", async () => {
  vi.mocked(api.getLatestBatch).mockResolvedValue({ id: "deleted-old", status: "completed", job_type: "batch_video_process" });
  await mount("/tasks");
  await settle(() => expect(container.querySelector(".task-empty")?.textContent).toContain("暂无处理任务"));
  expect(container.querySelector(".task-details")).toBeNull();
});

it("keeps processing blocked by an older paused task while displaying the latest completed task", async () => {
  const completed = { id: "new-completed", status: "completed", job_type: "slide_extract", video_id: 1, progress: 100 };
  const paused = { id: "old-paused", status: "resource_paused", job_type: "video_process", video_id: 2, progress: 45 };
  vi.mocked(api.getRecentJobs).mockResolvedValue([completed, paused]);
  vi.mocked(api.getPausedJobs).mockResolvedValue([paused]);
  vi.mocked(api.getJob).mockImplementation(async id => id === completed.id ? completed : paused);
  await mount();
  await settle(() => expect(button("查看任务详情").textContent).toContain("处理完成"));
  expect(container.querySelector<HTMLButtonElement>('[aria-label="处理视频“Lesson 1”"]')?.disabled).toBe(true);
  expect(container.querySelector<HTMLInputElement>('[aria-label="选择视频“Lesson 1”"]')?.disabled).toBe(true);
  expect(container.querySelector(".library-processing-blocked")?.textContent).toContain("请先完成或停止当前任务");
});

it("keeps full-page navigation accessible and traps only the task drawer", async () => {
  await mount("/process");
  await settle(() => expect(visibleScreen().querySelector("input")).not.toBeNull());
  type(visibleScreen().querySelector("input")!, "retained");
  act(() => button("设置").focus());
  expect(document.activeElement).toBe(button("设置"));
  await act(async () => { document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })); });
  expect(window.location.pathname).toBe("/process");
  click(button("查看任务详情"));
  await settle(() => expect(container.querySelector('[aria-modal="true"]')).not.toBeNull());
  act(() => button("设置").focus());
  expect(document.activeElement).toBe(button("关闭面板"));
  await act(async () => { document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })); });
  await settle(() => expect(window.location.pathname).toBe("/process"));
  expect(visibleScreen().querySelector("input")?.value).toBe("retained");
});

it("restores the single library's folder context on refresh", async () => {
  await mount();
  click(container.querySelector(".folder-card-link")!);
  await settle(() => expect(container.querySelector(".folder-window")).not.toBeNull());
  act(() => root.unmount()); root = createRoot(container);
  await mount();
  await settle(() => expect(container.querySelector(".folder-window")).not.toBeNull());
});
