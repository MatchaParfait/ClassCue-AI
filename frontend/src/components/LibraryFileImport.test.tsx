import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { LibraryFileImport } from "./LibraryFileImport";
import { VideoImportReady } from "../hooks/useVideoImport";
import {
  acknowledgeVideoImport, cancelVideoImport, createVideoImport, getVideoImport, importVideoPath, listVideoImports,
  getStorageDirectories, retryVideoImportCleanup, uploadVideo, type VideoImportState,
} from "../api/client";
import type { Video } from "../types";

vi.mock("../api/client", () => ({
  getStorageDirectories: vi.fn(), uploadVideo: vi.fn(), importVideoPath: vi.fn(), createVideoImport: vi.fn(),
  getVideoImport: vi.fn(), cancelVideoImport: vi.fn(), retryVideoImportCleanup: vi.fn(),
  listVideoImports: vi.fn(), acknowledgeVideoImport: vi.fn(),
}));
let container: HTMLDivElement, root: Root, client: QueryClient;
const saved = { id: 3, filename: "lesson.mp4", video_path: "videos/lesson.mp4" } as Video;
const browserHint = "请在 ClassCue-AI 桌面应用中导入视频";
const video = (name = "lesson.mp4") => new File(["video"], name, { type: "video/mp4" });
const operation = (status: VideoImportState["status"], patch: Partial<VideoImportState> = {}): VideoImportState => ({
  id: "synthetic-operation", status, cancel_requested: false, result: null, error: null,
  cleanup_errors: [], remaining_bytes: 0, ...patch,
});

beforeEach(() => {
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  vi.resetAllMocks();
  vi.mocked(getStorageDirectories).mockResolvedValue({ delete_source_after_import: true } as Awaited<ReturnType<typeof getStorageDirectories>>);
  vi.mocked(importVideoPath).mockResolvedValue({ video: saved, existed: false });
  vi.mocked(createVideoImport).mockResolvedValue(operation("ready"));
  vi.mocked(getVideoImport).mockResolvedValue(operation("failed"));
  vi.mocked(cancelVideoImport).mockResolvedValue(operation("cancelling", { cancel_requested: true }));
  vi.mocked(listVideoImports).mockResolvedValue([]);
  vi.mocked(acknowledgeVideoImport).mockResolvedValue(operation("succeeded"));
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render();
});
afterEach(() => { act(() => root.unmount()); container.remove(); client.clear(); delete window.pywebview; });

function render(enabled = true) {
  act(() => root.render(<QueryClientProvider client={client}><LibraryFileImport enabled={enabled}>
    <div className="empty-library"><strong>Empty</strong><button>Import</button></div>
  </LibraryFileImport></QueryClientProvider>));
}
function drag(type: string, files: File[] = [], target = container.querySelector(".empty-library")!, types = ["Files"], relatedTarget: Node | null = null) {
  const event = new MouseEvent(type, { bubbles: true, cancelable: true, relatedTarget });
  const transfer = { types, files, dropEffect: "none" };
  Object.defineProperty(event, "dataTransfer", { value: transfer });
  act(() => target.dispatchEvent(event));
  return { event, transfer };
}
async function settle(check: () => void) {
  await vi.waitFor(async () => { await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); }); check(); });
}
function expectIssue(filename: string, message: string) {
  const issue = [...container.querySelectorAll(".library-import-issues li")]
    .find(row => row.querySelector("strong")?.textContent === filename);
  expect(issue?.querySelector("span")?.textContent).toBe(message);
}

it("highlights external files, keeps nested transitions stable, and clears on leaving or cancel", () => {
  expect(drag("dragenter").transfer.dropEffect).toBe("copy");
  expect(container.querySelector('.library-file-drop-overlay[role="status"]')?.textContent).toBe(browserHint);
  expect(container.textContent).not.toContain("松开即可导入视频");
  expect(getStorageDirectories).not.toHaveBeenCalled();
  drag("dragleave", [], container.querySelector("strong")!, ["Files"], container.querySelector("button")!);
  expect(container.querySelector(".library-file-drop-overlay")).not.toBeNull();
  drag("dragleave");
  expect(container.querySelector(".library-file-drop-overlay")).toBeNull();
  drag("dragover");
  act(() => window.dispatchEvent(new Event("blur")));
  expect(container.querySelector(".library-file-drop-overlay")).toBeNull();
});

it("ignores internal card and text drags", () => {
  expect(drag("dragover", [], undefined, []).event.defaultPrevented).toBe(false);
  expect(drag("drop", [], undefined, ["text/plain"]).event.defaultPrevented).toBe(false);
  expect(container.querySelector(".library-file-drop-overlay")).toBeNull();
  expect(uploadVideo).not.toHaveBeenCalled();
});

it("imports multiple files sequentially, blocks overlapping drops, and refreshes library data", async () => {
  await nativeImporter();
  let finish!: (result: { video: Video; existed: boolean }) => void;
  vi.mocked(importVideoPath).mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
  const invalidate = vi.spyOn(client, "invalidateQueries");
  dropLocal("one.MP4", "two.mkv");
  expect(container.querySelector(".library-import-stage")?.textContent).toContain("正在导入 1/2");
  expect(container.querySelector(".library-import-filename")?.textContent).toBe("one.MP4");
  expect(container.querySelector(".library-file-drop-overlay")).toBeNull();
  dropLocal("ignored.mp4");
  await settle(() => expect(importVideoPath).toHaveBeenCalledTimes(1));
  await act(async () => finish({ video: saved, existed: false }));
  await settle(() => expect(container.textContent).toContain("已导入 2 个文件，剩余 0 个文件未导入"));
  expect(importVideoPath).toHaveBeenCalledTimes(2);
  expect(invalidate.mock.calls.map(([filter]) => filter?.queryKey)).toEqual([
    ["videos"], ["library"], ["library-status"], ["library-undo-latest"], ["library-redo-latest"],
  ]);
});

it("blocks a browser drop before reading file data or touching any import or recovery operation", () => {
  const files = vi.fn(() => [video()]);
  const items = vi.fn(() => []);
  for (const type of ["dragenter", "dragover", "drop"]) {
    const event = new MouseEvent(type, { bubbles: true, cancelable: true });
    Object.defineProperty(event, "dataTransfer", { value: Object.defineProperties(
      { types: ["Files"], dropEffect: "none" }, { files: { get: files }, items: { get: items } },
    ) });
    act(() => container.querySelector(".empty-library")!.dispatchEvent(event));
    expect(event.defaultPrevented).toBe(true);
  }
  expect(container.querySelector('.library-import-feedback[role="status"]')?.textContent).toBe(browserHint);
  expect(files).not.toHaveBeenCalled();
  expect(items).not.toHaveBeenCalled();
  for (const operation of [createVideoImport, uploadVideo, importVideoPath, listVideoImports,
    getVideoImport, cancelVideoImport, acknowledgeVideoImport, retryVideoImportCleanup]) {
    expect(operation).not.toHaveBeenCalled();
  }
});

it("rejects unsupported native filenames before reserving an import", async () => {
  await nativeImporter();
  dropLocal("notes.txt");
  await settle(() => expectIssue("notes.txt", "不支持的格式"));
  expect(createVideoImport).not.toHaveBeenCalled();
  expect(importVideoPath).not.toHaveBeenCalled();
});

it("preserves partial successes and retries only failed files", async () => {
  await nativeImporter();
  vi.mocked(importVideoPath)
    .mockResolvedValueOnce({ video: saved, existed: false })
    .mockRejectedValueOnce(new Error("磁盘空间不足"));
  dropLocal("lesson.mp4", "second.mp4");
  await settle(() => expectIssue("second.mp4", "磁盘空间不足"));
  expect(container.textContent).toContain("已导入 1 个文件，剩余 1 个文件未导入");
  const retry = [...container.querySelectorAll("button")].find((button) => button.textContent === "重试失败项")!;
  act(() => retry.click());
  await settle(() => expect(importVideoPath).toHaveBeenCalledTimes(3));
  expect(importVideoPath).toHaveBeenLastCalledWith("D:/synthetic/second.mp4", expect.any(AbortSignal), "synthetic-operation");
  expect(container.querySelector(".library-import-issues")).toBeNull();
});

it("reports existing files, keeps storage warnings visible and allows dismissing results", async () => {
  await nativeImporter();
  vi.mocked(importVideoPath).mockResolvedValue({ video: { ...saved, storage_warning: "存储提醒" }, existed: true });
  dropLocal("lesson.mp4");
  await settle(() => expect(container.textContent).toContain("1 个文件已在库中"));
  expect(container.textContent).toContain("存储提醒");
  act(() => container.querySelector<HTMLButtonElement>('[aria-label="关闭导入结果"]')!.click());
  expect(container.querySelector(".library-import-feedback")).toBeNull();
});

it("rejects file drops while hidden or behind a modal", () => {
  drag("dragover");
  render(false);
  expect(container.querySelector(".library-file-drop-overlay")).toBeNull();
  expect(drag("dragover").transfer.dropEffect).toBe("none");
  expect(drag("drop", [video()]).event.defaultPrevented).toBe(true);
  expect(uploadVideo).not.toHaveBeenCalled();
});

it("reports native file verification without claiming upload progress or success", async () => {
  await nativeImporter();
  let finish!: (result: { video: Video; existed: boolean }) => void;
  vi.mocked(importVideoPath).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  dropLocal("lesson.mp4");
  await settle(() => expect(importVideoPath).toHaveBeenCalledOnce());
  expect(container.querySelector(".library-import-stage")?.textContent).toContain("正在校验入库");
  expect(container.textContent).not.toContain("已导入");
  expect(uploadVideo).not.toHaveBeenCalled();
  await act(async () => finish({ video: saved, existed: false }));
  await settle(() => expect(container.textContent).toContain("已导入 1 个文件"));
  expect(container.textContent).not.toContain("取消导入");
});

it("keeps the cancel spinner and blocks imports until backend cleanup is confirmed", async () => {
  await nativeImporter();
  let cleaned!: (state: VideoImportState) => void;
  vi.mocked(getVideoImport).mockImplementationOnce(() => new Promise(resolve => { cleaned = resolve; }));
  vi.mocked(importVideoPath).mockImplementationOnce((_path, signal) => new Promise((_resolve, reject) => {
    signal!.addEventListener("abort", () => reject(new Error("transport stopped")));
  }));
  const invalidate = vi.spyOn(client, "invalidateQueries");
  dropLocal("first.mp4", "queued.mp4");
  await settle(() => expect(importVideoPath).toHaveBeenCalledOnce());
  const stop = [...container.querySelectorAll("button")].find(button => button.textContent === "取消导入")!;
  await act(async () => stop.click());
  expect(stop.textContent).toBe("正在取消");
  expect((stop as HTMLButtonElement).disabled).toBe(true);
  expect(stop.querySelector(".spin")).not.toBeNull();
  expect(cancelVideoImport).toHaveBeenCalledWith("synthetic-operation");
  dropLocal("blocked.mp4");
  expect(importVideoPath).toHaveBeenCalledTimes(1);
  expect(container.textContent).not.toContain("已导入");
  await act(async () => cleaned(operation("cancelled", { cancel_requested: true })));
  await settle(() => expect(container.textContent).toContain("已导入 0 个文件，剩余 2 个文件未导入"));
  expectIssue("first.mp4", "已取消，未导入");
  expectIssue("queued.mp4", "已取消，尚未开始导入");
  expect(invalidate.mock.calls.map(([filter]) => filter?.queryKey)).toEqual([
    ["videos"], ["library"], ["library-status"], ["library-undo-latest"], ["library-redo-latest"],
  ]);
  dropLocal("new.mp4");
  await settle(() => expect(container.textContent).toContain("已导入 1 个文件"));
  expect(importVideoPath).toHaveBeenCalledTimes(2);
});

it("aborts an outstanding native import when the importer unmounts", async () => {
  await nativeImporter();
  vi.mocked(importVideoPath).mockImplementationOnce((_path, signal) => new Promise((_resolve, reject) => {
    signal!.addEventListener("abort", () => reject(new Error("stopped")));
  }));
  dropLocal("lesson.mp4");
  await settle(() => expect(importVideoPath).toHaveBeenCalledOnce());
  const signal = vi.mocked(importVideoPath).mock.calls[0][1]!;
  await act(async () => root.render(null));
  expect(signal.aborted).toBe(true);
  expect(cancelVideoImport).toHaveBeenCalledWith("synthetic-operation");
});

function dropLocal(...names: string[]) {
  nativeDrop(names.map(name => ({ name, path: `D:/synthetic/${name}` })));
}

async function nativeImporter() {
  window.pywebview = { api: {
    describe: vi.fn(), respond: vi.fn(), retry: vi.fn(), set_hotkey: vi.fn(), set_close_behavior: vi.fn(),
    bind_video_drop: vi.fn().mockResolvedValue("drop-token"), unbind_video_drop: vi.fn().mockResolvedValue(undefined),
  } as unknown as NonNullable<typeof window.pywebview>["api"] };
  act(() => window.dispatchEvent(new Event("pywebviewready")));
  await settle(() => {
    expect(window.pywebview!.api.bind_video_drop).toHaveBeenCalled();
    expect(listVideoImports).toHaveBeenCalled();
  });
}
function nativeDrop(files: { name: string; path?: string }[]) {
  act(() => window.dispatchEvent(new CustomEvent("classcue-video-drop", {
    detail: { token: "drop-token", files },
  })));
}
it("imports native drop paths in order without uploading browser copies and retains duplicate notices", async () => {
  await nativeImporter();
  drag("dragenter");
  await settle(() => expect(container.textContent).toContain("校验入库后会删除原文件"));
  vi.mocked(importVideoPath).mockResolvedValueOnce({ video: saved, existed: false })
    .mockResolvedValueOnce({ video: { ...saved, storage_warning: "重复视频已复用，来源已保留" }, existed: true });
  expect(drag("drop", [video()]).event.defaultPrevented).toBe(true);
  expect(uploadVideo).not.toHaveBeenCalled();
  nativeDrop([{ name: "first.mp4", path: "D:/synthetic/first.mp4" }, { name: "second.mp4", path: "D:/synthetic/second.mp4" }]);
  await settle(() => expect(container.textContent).toContain("1 个文件已在库中"));
  expect(vi.mocked(importVideoPath).mock.calls.map(call => call[0])).toEqual(["D:/synthetic/first.mp4", "D:/synthetic/second.mp4"]);
  expect(uploadVideo).not.toHaveBeenCalled();
  expect(container.textContent).toContain("来源已保留");
});
it("does not touch desktop receipts while browsing; the real bridge-ready event enables recovery later", async () => {
  vi.mocked(listVideoImports).mockResolvedValueOnce([operation("succeeded", { result: { video: saved, existed: false } })]);
  drag("drop", [video()]);
  expect(container.textContent).toContain(browserHint);
  expect(listVideoImports).not.toHaveBeenCalled();
  expect(acknowledgeVideoImport).not.toHaveBeenCalled();
  await nativeImporter();
  await settle(() => expect(acknowledgeVideoImport).toHaveBeenCalledWith("synthetic-operation"));
  expect(container.textContent).not.toContain(browserHint);
  expect(createVideoImport).not.toHaveBeenCalled();
});

it("rejects missing native paths and disabled native drops without silently uploading", async () => {
  await nativeImporter();
  nativeDrop([{ name: "lesson.mp4" }]);
  expect(container.textContent).toContain("未取得本机文件路径");
  expect(importVideoPath).not.toHaveBeenCalled();
  expect(uploadVideo).not.toHaveBeenCalled();
  render(false);
  nativeDrop([{ name: "lesson.mp4", path: "D:/synthetic/lesson.mp4" }]);
  expect(importVideoPath).not.toHaveBeenCalled();
});
it("keeps native file paths when retrying a failed import", async () => {
  await nativeImporter();
  vi.mocked(importVideoPath).mockRejectedValueOnce(new Error("磁盘空间不足"))
    .mockResolvedValueOnce({ video: saved, existed: false });
  nativeDrop([{ name: "lesson.mp4", path: "D:/synthetic/lesson.mp4" }]);
  await settle(() => expect(container.textContent).toContain("磁盘空间不足"));
  act(() => [...container.querySelectorAll("button")].find(button => button.textContent === "重试失败项")!.click());
  await settle(() => expect(container.textContent).toContain("已导入 1 个文件"));
  expect(importVideoPath).toHaveBeenCalledTimes(2);
  expect(importVideoPath).toHaveBeenLastCalledWith("D:/synthetic/lesson.mp4", expect.any(AbortSignal), "synthetic-operation");
  expect(uploadVideo).not.toHaveBeenCalled();
});

it("retains a cleanup failure, retries cleanup and then releases the import queue", async () => {
  await nativeImporter();
  vi.mocked(importVideoPath).mockImplementationOnce((_path, signal) => new Promise((_resolve, reject) => {
    signal!.addEventListener("abort", () => reject(new Error("transport stopped")));
  }));
  vi.mocked(getVideoImport).mockResolvedValueOnce(operation("cleanup_failed", {
    cancel_requested: true, remaining_bytes: 4096,
    cleanup_errors: [{ filename: "partial.part", bytes: 4096, error: "文件被占用" }],
  }));
  let complete!: (state: VideoImportState) => void;
  vi.mocked(retryVideoImportCleanup).mockImplementationOnce(() => new Promise(resolve => { complete = resolve; }));
  dropLocal("partial.mp4", "queued.mp4");
  await settle(() => expect(importVideoPath).toHaveBeenCalledOnce());
  await act(async () => [...container.querySelectorAll("button")].find(button => button.textContent === "取消导入")!.click());
  await settle(() => expect(container.textContent).toContain("清理未完成"));
  expect(container.textContent).toContain("partial.part：文件被占用");
  expect(container.querySelector('[aria-label="关闭导入结果"]')).toBeNull();
  dropLocal("blocked.mp4");
  expect(importVideoPath).toHaveBeenCalledOnce();
  const retry = [...container.querySelectorAll("button")].find(button => button.textContent === "重试清理")!;
  await act(async () => retry.click());
  expect(retry.textContent).toBe("正在取消");
  expect((retry as HTMLButtonElement).disabled).toBe(true);
  await act(async () => complete(operation("cancelled", { cancel_requested: true })));
  await settle(() => expect(container.textContent).toContain("已导入 0 个文件，剩余 2 个文件未导入"));
  expect(retryVideoImportCleanup).toHaveBeenCalledWith("synthetic-operation");
});

it("queries an unknown response before enabling retry and preserves an already imported video", async () => {
  await nativeImporter();
  vi.mocked(importVideoPath).mockRejectedValueOnce(new Error("connection lost"));
  vi.mocked(getVideoImport).mockRejectedValueOnce(new Error("offline"));
  dropLocal("lesson.mp4");
  await settle(() => expect(container.textContent).toContain("导入结果待确认"));
  expect(container.textContent).not.toContain("重试失败项");
  dropLocal("blocked.mp4");
  expect(importVideoPath).toHaveBeenCalledOnce();
  vi.mocked(getVideoImport).mockResolvedValueOnce(operation("succeeded", { result: { video: saved, existed: false } }));
  await act(async () => [...container.querySelectorAll("button")].find(button => button.textContent === "重新查询")!.click());
  await settle(() => expect(container.textContent).toContain("已导入 1 个文件，剩余 0 个文件未导入"));
  expect(importVideoPath).toHaveBeenCalledOnce();
});

it("closes an unused reservation after a rejected import and preserves the error for a deliberate retry", async () => {
  await nativeImporter();
  vi.mocked(importVideoPath).mockRejectedValueOnce(new Error("fixture import unavailable"));
  vi.mocked(getVideoImport).mockResolvedValueOnce(operation("ready"));
  vi.mocked(cancelVideoImport).mockResolvedValueOnce(operation("cancelled", { cancel_requested: true }));
  dropLocal("lesson.mp4");
  await settle(() => expectIssue("lesson.mp4", "fixture import unavailable"));
  expect(cancelVideoImport).toHaveBeenCalledWith("synthetic-operation");
  expect(acknowledgeVideoImport).toHaveBeenCalledOnce();
  expect(container.textContent).toContain("重试失败项");
  act(() => [...container.querySelectorAll("button")].find(button => button.textContent === "重试失败项")!.click());
  await settle(() => expect(container.textContent).toContain("已导入 1 个文件，剩余 0 个文件未导入"));
  expect(importVideoPath).toHaveBeenCalledTimes(2);
});

it("counts a committed video as imported even when cancellation wins the registration response", async () => {
  vi.mocked(importVideoPath).mockImplementationOnce((_path, signal) => new Promise((_resolve, reject) => {
    signal!.addEventListener("abort", () => reject(new Error("transport stopped")));
  }));
  vi.mocked(getVideoImport).mockResolvedValueOnce(operation("succeeded", {
    cancel_requested: true, result: { video: saved, existed: false },
  }));
  await nativeImporter();
  nativeDrop([{ name: "first.mp4", path: "D:/synthetic/first.mp4" }, { name: "queued.mp4", path: "D:/synthetic/queued.mp4" }]);
  await settle(() => expect(importVideoPath).toHaveBeenCalledOnce());
  await act(async () => [...container.querySelectorAll("button")].find(button => button.textContent === "取消导入")!.click());
  await settle(() => expect(container.textContent).toContain("已导入 1 个文件，剩余 1 个文件未导入"));
  expect(importVideoPath).toHaveBeenCalledOnce();
  expect(uploadVideo).not.toHaveBeenCalled();
});

it("does not claim success when native verification fails", async () => {
  await nativeImporter();
  vi.mocked(importVideoPath).mockRejectedValueOnce(new Error("副本校验失败"));
  dropLocal("lesson.mp4");
  await settle(() => expect(container.textContent).toContain("副本校验失败"));
  expect(container.textContent).toContain("已导入 0 个文件，剩余 1 个文件未导入");
});

async function freshPage(states: VideoImportState[]) {
  await nativeImporter();
  act(() => root.unmount());
  client.clear();
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  root = createRoot(container);
  vi.mocked(listVideoImports).mockResolvedValueOnce(states);
  await act(async () => {
    render();
    await Promise.resolve();
  });
}

it("rediscovers a cleanup failure after a full desktop page reload and does not reimport missing sources", async () => {
  await freshPage([operation("cleanup_failed", {
    filename: "previous-upload.mp4", cancel_requested: true, remaining_bytes: 4096,
    cleanup_errors: [{ filename: "partial.part", bytes: 4096, error: "locked" }],
  })]);
  await settle(() => expect(container.textContent).toContain("重试清理"));
  dropLocal("blocked.mp4");
  expect(importVideoPath).not.toHaveBeenCalled();
  expect(uploadVideo).not.toHaveBeenCalled();
  vi.mocked(retryVideoImportCleanup).mockResolvedValueOnce(operation("cancelled", { cancel_requested: true }));
  await act(async () => [...container.querySelectorAll("button")].find(button => button.textContent === "重试清理")!.click());
  await settle(() => expect(container.textContent).toContain("已恢复的导入结果：已导入 0 个文件，剩余 1 个文件未导入"));
  expectIssue("previous-upload.mp4", "已取消，未导入；请重新选择文件");
  expect(container.textContent).not.toContain("重试失败项");
  expect(uploadVideo).not.toHaveBeenCalled();
});

it("recovers an in-flight import after a desktop reload, allows cancellation, and waits until the backend finishes", async () => {
  let finish!: (state: VideoImportState) => void;
  vi.mocked(getVideoImport).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  await freshPage([operation("running", { filename: "partial-upload.mp4" })]);
  await settle(() => expect(container.textContent).toContain("partial-upload.mp4"));
  await act(async () => [...container.querySelectorAll("button")].find(button => button.textContent === "取消导入")!.click());
  expect(container.textContent).toContain("正在取消");
  dropLocal("blocked.mp4");
  expect(importVideoPath).not.toHaveBeenCalled();
  expect(uploadVideo).not.toHaveBeenCalled();
  await settle(() => expect(getVideoImport).toHaveBeenCalled());
  await act(async () => finish(operation("cancelled", { cancel_requested: true })));
  await settle(() => expect(container.textContent).toContain("已恢复的导入结果：已导入 0 个文件，剩余 1 个文件未导入"));
  expect(acknowledgeVideoImport).toHaveBeenCalledWith("synthetic-operation");
  expect(uploadVideo).not.toHaveBeenCalled();
});

it("recovers the completed result of an unknown response after reload without another upload", async () => {
  await freshPage([operation("succeeded", { filename: "lost-response.mp4", result: { video: saved, existed: false } })]);
  await settle(() => expect(container.textContent).toContain("已恢复的导入结果：已导入 1 个文件，剩余 0 个文件未导入"));
  expect(uploadVideo).not.toHaveBeenCalled();
  expect(importVideoPath).not.toHaveBeenCalled();
  expect(acknowledgeVideoImport).toHaveBeenCalledOnce();
});

it("shares recovery across two mounted entry surfaces and acknowledges each result only once", async () => {
  await nativeImporter();
  act(() => root.unmount());
  client.clear();
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  root = createRoot(container);
  vi.mocked(listVideoImports).mockClear().mockResolvedValueOnce([
    operation("succeeded", { result: { video: saved, existed: false } }),
  ]);
  act(() => root.render(<QueryClientProvider client={client}>
    <LibraryFileImport enabled={true}><div>first</div></LibraryFileImport>
    <LibraryFileImport enabled={true}><div>second</div></LibraryFileImport>
  </QueryClientProvider>));
  await settle(() => expect(container.textContent).toContain("已恢复的导入结果：已导入 1 个文件，剩余 0 个文件未导入"));
  expect(listVideoImports).toHaveBeenCalledOnce();
  expect(acknowledgeVideoImport).toHaveBeenCalledOnce();
  expect(cancelVideoImport).not.toHaveBeenCalled();
});

it("publishes the whole batch before acknowledging any completed file, without waiting for acknowledgement responses", async () => {
  await nativeImporter();
  let second!: (result: { video: Video; existed: boolean }) => void;
  vi.mocked(createVideoImport).mockResolvedValueOnce(operation("ready", { id: "first-operation" }))
    .mockResolvedValueOnce(operation("ready", { id: "second-operation" }));
  vi.mocked(importVideoPath).mockResolvedValueOnce({ video: saved, existed: false })
    .mockImplementationOnce(() => new Promise(resolve => { second = resolve; }));
  const receipts: ((state: VideoImportState) => void)[] = [];
  vi.mocked(acknowledgeVideoImport).mockImplementation(() => {
    expect(container.textContent).toContain("已导入 2 个文件，剩余 0 个文件未导入");
    expect(container.textContent).not.toContain("正在导入");
    return new Promise(resolve => { receipts.push(resolve); });
  });
  dropLocal("first.mp4", "second.mp4");
  await settle(() => expect(importVideoPath).toHaveBeenCalledTimes(2));
  expect(acknowledgeVideoImport).not.toHaveBeenCalled();
  await act(async () => second({ video: saved, existed: false }));
  await settle(() => expect(acknowledgeVideoImport).toHaveBeenCalledTimes(2));
  expect(container.textContent).toContain("已导入 2 个文件，剩余 0 个文件未导入");
  await act(async () => receipts.forEach(resolve => resolve(operation("succeeded"))));
});

it("renders a recovered summary before a delayed acknowledgement and keeps it readable while that response is pending", async () => {
  let receipt!: (state: VideoImportState) => void;
  vi.mocked(acknowledgeVideoImport).mockImplementationOnce(() => {
    expect(container.textContent).toContain("已恢复的导入结果：已导入 1 个文件，剩余 0 个文件未导入");
    return new Promise(resolve => { receipt = resolve; });
  });
  await freshPage([operation("succeeded", { result: { video: saved, existed: false } })]);
  await settle(() => expect(acknowledgeVideoImport).toHaveBeenCalledOnce());
  expect(container.textContent).not.toContain("正在导入");
  await act(async () => receipt(operation("succeeded")));
});

function renderImport(ready: boolean, mounted = true) {
  act(() => root.render(<QueryClientProvider client={client}>
    <VideoImportReady.Provider value={ready}>
      {mounted && <LibraryFileImport enabled={true}><div className="empty-library">library</div></LibraryFileImport>}
    </VideoImportReady.Provider>
  </QueryClientProvider>));
}

function resetPage() {
  act(() => root.unmount());
  client.clear();
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  root = createRoot(container);
  vi.mocked(listVideoImports).mockClear();
}

it("waits for the video library to be ready before querying recovery or accepting a dropped file", async () => {
  await nativeImporter();
  resetPage();
  renderImport(false);
  await act(async () => {});
  dropLocal("lesson.mp4");
  expect(listVideoImports).not.toHaveBeenCalled();
  expect(createVideoImport).not.toHaveBeenCalled();
  vi.mocked(listVideoImports).mockResolvedValueOnce([operation("succeeded", { result: { video: saved, existed: false } })]);
  renderImport(true);
  await settle(() => expect(container.textContent).toContain("已恢复的导入结果：已导入 1 个文件，剩余 0 个文件未导入"));
  expect(listVideoImports).toHaveBeenCalledOnce();
  expect(acknowledgeVideoImport).toHaveBeenCalledOnce();
  expect(cancelVideoImport).not.toHaveBeenCalled();
});

it("does not acknowledge a late recovery response after the last observer leaves", async () => {
  await nativeImporter();
  resetPage();
  let previous!: (states: VideoImportState[]) => void;
  vi.mocked(listVideoImports).mockImplementationOnce(() => new Promise(resolve => { previous = resolve; }))
    .mockResolvedValueOnce([]);
  renderImport(true);
  await settle(() => expect(listVideoImports).toHaveBeenCalledOnce());
  renderImport(true, false);
  await act(async () => {});
  renderImport(true);
  await settle(() => expect(listVideoImports).toHaveBeenCalledTimes(2));
  await act(async () => previous([operation("succeeded", { result: { video: saved, existed: false } })]));
  expect(acknowledgeVideoImport).not.toHaveBeenCalled();
  expect(cancelVideoImport).not.toHaveBeenCalled();
  expect(container.textContent).not.toContain("已导入 1 个文件");
});

it("does not cancel a recovered active operation when the last observer leaves", async () => {
  await nativeImporter();
  resetPage();
  let previous!: (state: VideoImportState) => void;
  vi.mocked(listVideoImports).mockResolvedValueOnce([operation("running")]).mockResolvedValueOnce([]);
  vi.mocked(getVideoImport).mockImplementationOnce(() => new Promise(resolve => { previous = resolve; }));
  renderImport(true);
  await settle(() => expect(getVideoImport).toHaveBeenCalledOnce());
  renderImport(true, false);
  await act(async () => {});
  renderImport(true);
  await settle(() => expect(listVideoImports).toHaveBeenCalledTimes(2));
  expect(cancelVideoImport).not.toHaveBeenCalled();
  await act(async () => previous(operation("succeeded", { result: { video: saved, existed: false } })));
  expect(acknowledgeVideoImport).not.toHaveBeenCalled();
  expect(cancelVideoImport).not.toHaveBeenCalled();
  expect(container.textContent).not.toContain("已导入 1 个文件");
});
