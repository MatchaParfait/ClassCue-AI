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
const video = (name = "lesson.mp4") => new File(["video"], name, { type: "video/mp4" });
const operation = (status: VideoImportState["status"], patch: Partial<VideoImportState> = {}): VideoImportState => ({
  id: "synthetic-operation", status, cancel_requested: false, result: null, error: null,
  cleanup_errors: [], remaining_bytes: 0, ...patch,
});

beforeEach(async () => {
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  vi.resetAllMocks();
  vi.mocked(getStorageDirectories).mockResolvedValue({ delete_source_after_import: true } as Awaited<ReturnType<typeof getStorageDirectories>>);
  vi.mocked(uploadVideo).mockResolvedValue({ video: saved, existed: false });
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
  await settle(() => expect(drag("dragover").transfer.dropEffect).toBe("copy"));
  act(() => window.dispatchEvent(new Event("blur")));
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
  expect(container.textContent).toContain("松开即可导入视频");
  expect(container.textContent).toContain("浏览器上传会保留电脑上的原文件");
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
  let finish!: (result: { video: Video; existed: boolean }) => void;
  vi.mocked(uploadVideo).mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
  const invalidate = vi.spyOn(client, "invalidateQueries");
  drag("drop", [video("one.MP4"), video("two.mkv")]);
  expect(container.querySelector(".library-import-stage")?.textContent).toContain("正在导入 1/2");
  expect(container.querySelector(".library-import-filename")?.textContent).toBe("one.MP4");
  expect(container.querySelector(".library-file-drop-overlay")).toBeNull();
  drag("drop", [video("ignored.mp4")]);
  await settle(() => expect(uploadVideo).toHaveBeenCalledTimes(1));
  await act(async () => finish({ video: saved, existed: false }));
  await settle(() => expect(container.textContent).toContain("已导入 2 个文件，剩余 0 个文件未导入"));
  expect(uploadVideo).toHaveBeenCalledTimes(2);
  expect(invalidate.mock.calls.map(([filter]) => filter?.queryKey)).toEqual([
    ["videos"], ["library"], ["library-status"], ["library-undo-latest"], ["library-redo-latest"],
  ]);
});

it("reports unsupported, empty, oversized files and directories without making requests", async () => {
  const huge = video("huge.mp4");
  Object.defineProperty(huge, "size", { value: 1024 * 1024 * 1024 + 1 });
  drag("drop", [video("notes.txt"), new File([], "empty.mp4"), huge]);
  await settle(() => expect(container.textContent).toContain("已导入 0 个文件，剩余 3 个文件未导入"));
  expectIssue("notes.txt", "不支持的格式");
  expectIssue("empty.mp4", "文件为空");
  expectIssue("huge.mp4", "文件超过 1GB");
  expect(uploadVideo).not.toHaveBeenCalled();
  drag("drop", []);
  expect(container.textContent).toContain("不支持文件夹");
});

it("preserves partial successes and retries only failed files", async () => {
  vi.mocked(uploadVideo)
    .mockResolvedValueOnce({ video: saved, existed: false })
    .mockRejectedValueOnce(new Error("磁盘空间不足"));
  const second = video("second.mp4");
  drag("drop", [video(), second]);
  await settle(() => expectIssue("second.mp4", "磁盘空间不足"));
  expect(container.textContent).toContain("已导入 1 个文件，剩余 1 个文件未导入");
  const retry = [...container.querySelectorAll("button")].find((button) => button.textContent === "重试失败项")!;
  act(() => retry.click());
  await settle(() => expect(uploadVideo).toHaveBeenCalledTimes(3));
  expect(uploadVideo).toHaveBeenLastCalledWith(second, expect.objectContaining({ signal: expect.any(AbortSignal), onProgress: expect.any(Function) }));
  expect(container.querySelector(".library-import-issues")).toBeNull();
});

it("reports existing files, keeps storage warnings visible and allows dismissing results", async () => {
  vi.mocked(uploadVideo).mockResolvedValue({ video: { ...saved, storage_warning: "存储提醒" }, existed: true });
  drag("drop", [video()]);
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

it("shows byte progress separately from server validation", async () => {
  let finish!: (result: { video: Video; existed: boolean }) => void;
  vi.mocked(uploadVideo).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  drag("drop", [video()]);
  expect(container.textContent).toContain("正在连接…");
  await settle(() => expect(uploadVideo).toHaveBeenCalledOnce());
  const options = vi.mocked(uploadVideo).mock.calls[0][1]!;
  act(() => options.onProgress(2, 5));
  expect(container.textContent).toContain("上传 40%");
  act(() => options.onProgress(5, 5));
  expect(container.textContent).toContain("已上传，正在校验入库…");
  await act(async () => finish({ video: saved, existed: false }));
  await settle(() => expect(container.textContent).toContain("已导入 1 个文件"));
  expect(container.textContent).not.toContain("取消导入");
});

it("keeps the cancel spinner and blocks imports until backend cleanup is confirmed", async () => {
  let cleaned!: (state: VideoImportState) => void;
  vi.mocked(getVideoImport).mockImplementationOnce(() => new Promise(resolve => { cleaned = resolve; }));
  vi.mocked(uploadVideo).mockImplementationOnce((_file, options) => new Promise((_resolve, reject) => {
    options!.signal.addEventListener("abort", () => reject(new Error("transport stopped")));
  }));
  const invalidate = vi.spyOn(client, "invalidateQueries");
  drag("drop", [video("first.mp4"), video("queued.mp4")]);
  await settle(() => expect(uploadVideo).toHaveBeenCalledOnce());
  const stop = [...container.querySelectorAll("button")].find(button => button.textContent === "取消导入")!;
  await act(async () => stop.click());
  expect(stop.textContent).toBe("正在取消");
  expect((stop as HTMLButtonElement).disabled).toBe(true);
  expect(stop.querySelector(".spin")).not.toBeNull();
  expect(cancelVideoImport).toHaveBeenCalledWith("synthetic-operation");
  drag("drop", [video("blocked.mp4")]);
  expect(uploadVideo).toHaveBeenCalledTimes(1);
  expect(container.textContent).not.toContain("已导入");
  await act(async () => cleaned(operation("cancelled", { cancel_requested: true })));
  await settle(() => expect(container.textContent).toContain("已导入 0 个文件，剩余 2 个文件未导入"));
  expectIssue("first.mp4", "已取消，未导入");
  expectIssue("queued.mp4", "已取消，尚未开始导入");
  expect(invalidate.mock.calls.map(([filter]) => filter?.queryKey)).toEqual([
    ["videos"], ["library"], ["library-status"], ["library-undo-latest"], ["library-redo-latest"],
  ]);
  drag("drop", [video("new.mp4")]);
  await settle(() => expect(container.textContent).toContain("已导入 1 个文件"));
  expect(uploadVideo).toHaveBeenCalledTimes(2);
});

it("aborts an outstanding upload when the importer unmounts", async () => {
  vi.mocked(uploadVideo).mockImplementationOnce((_file, options) => new Promise((_resolve, reject) => {
    options!.signal.addEventListener("abort", () => reject(new Error("stopped")));
  }));
  drag("drop", [video()]);
  await settle(() => expect(uploadVideo).toHaveBeenCalledOnce());
  const signal = vi.mocked(uploadVideo).mock.calls[0][1]!.signal;
  await act(async () => root.render(null));
  expect(signal.aborted).toBe(true);
  expect(cancelVideoImport).toHaveBeenCalledWith("synthetic-operation");
});

async function nativeImporter() {
  window.pywebview = { api: {
    describe: vi.fn(), respond: vi.fn(), retry: vi.fn(), set_hotkey: vi.fn(), set_close_behavior: vi.fn(),
    bind_video_drop: vi.fn().mockResolvedValue("drop-token"), unbind_video_drop: vi.fn().mockResolvedValue(undefined),
  } as unknown as NonNullable<typeof window.pywebview>["api"] };
  act(() => window.dispatchEvent(new Event("pywebviewready")));
  await settle(() => expect(window.pywebview!.api.bind_video_drop).toHaveBeenCalled());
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
  vi.mocked(uploadVideo).mockImplementationOnce((_file, options) => new Promise((_resolve, reject) => {
    options!.signal.addEventListener("abort", () => reject(new Error("transport stopped")));
  }));
  vi.mocked(getVideoImport).mockResolvedValueOnce(operation("cleanup_failed", {
    cancel_requested: true, remaining_bytes: 4096,
    cleanup_errors: [{ filename: "partial.part", bytes: 4096, error: "文件被占用" }],
  }));
  let complete!: (state: VideoImportState) => void;
  vi.mocked(retryVideoImportCleanup).mockImplementationOnce(() => new Promise(resolve => { complete = resolve; }));
  drag("drop", [video("partial.mp4"), video("queued.mp4")]);
  await settle(() => expect(uploadVideo).toHaveBeenCalledOnce());
  await act(async () => [...container.querySelectorAll("button")].find(button => button.textContent === "取消导入")!.click());
  await settle(() => expect(container.textContent).toContain("清理未完成"));
  expect(container.textContent).toContain("partial.part：文件被占用");
  expect(container.querySelector('[aria-label="关闭导入结果"]')).toBeNull();
  drag("drop", [video("blocked.mp4")]);
  expect(uploadVideo).toHaveBeenCalledOnce();
  const retry = [...container.querySelectorAll("button")].find(button => button.textContent === "重试清理")!;
  await act(async () => retry.click());
  expect(retry.textContent).toBe("正在取消");
  expect((retry as HTMLButtonElement).disabled).toBe(true);
  await act(async () => complete(operation("cancelled", { cancel_requested: true })));
  await settle(() => expect(container.textContent).toContain("已导入 0 个文件，剩余 2 个文件未导入"));
  expect(retryVideoImportCleanup).toHaveBeenCalledWith("synthetic-operation");
});

it("queries an unknown response before enabling retry and preserves an already imported video", async () => {
  vi.mocked(uploadVideo).mockRejectedValueOnce(new Error("connection lost"));
  vi.mocked(getVideoImport).mockRejectedValueOnce(new Error("offline"));
  drag("drop", [video()]);
  await settle(() => expect(container.textContent).toContain("导入结果待确认"));
  expect(container.textContent).not.toContain("重试失败项");
  drag("drop", [video("blocked.mp4")]);
  expect(uploadVideo).toHaveBeenCalledOnce();
  vi.mocked(getVideoImport).mockResolvedValueOnce(operation("succeeded", { result: { video: saved, existed: false } }));
  await act(async () => [...container.querySelectorAll("button")].find(button => button.textContent === "重新查询")!.click());
  await settle(() => expect(container.textContent).toContain("已导入 1 个文件，剩余 0 个文件未导入"));
  expect(uploadVideo).toHaveBeenCalledOnce();
});

it("closes an unused reservation after a rejected upload and preserves the error for a deliberate retry", async () => {
  vi.mocked(uploadVideo).mockRejectedValueOnce(new Error("fixture upload unavailable"));
  vi.mocked(getVideoImport).mockResolvedValueOnce(operation("ready"));
  vi.mocked(cancelVideoImport).mockResolvedValueOnce(operation("cancelled", { cancel_requested: true }));
  drag("drop", [video()]);
  await settle(() => expectIssue("lesson.mp4", "fixture upload unavailable"));
  expect(cancelVideoImport).toHaveBeenCalledWith("synthetic-operation");
  expect(acknowledgeVideoImport).toHaveBeenCalledOnce();
  expect(container.textContent).toContain("重试失败项");
  act(() => [...container.querySelectorAll("button")].find(button => button.textContent === "重试失败项")!.click());
  await settle(() => expect(container.textContent).toContain("已导入 1 个文件，剩余 0 个文件未导入"));
  expect(uploadVideo).toHaveBeenCalledTimes(2);
});

it("counts a committed video as imported even when cancellation wins the browser response", async () => {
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

it("does not claim success when upload reaches 100 percent but validation fails", async () => {
  vi.mocked(uploadVideo).mockImplementationOnce(async (_file, options) => {
    options!.onProgress(5, 5);
    throw new Error("副本校验失败");
  });
  drag("drop", [video()]);
  await settle(() => expect(container.textContent).toContain("副本校验失败"));
  expect(container.textContent).toContain("已导入 0 个文件，剩余 1 个文件未导入");
});

async function freshPage(states: VideoImportState[]) {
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

it("rediscovers a cleanup failure after a full page reload and does not retransmit missing browser files", async () => {
  await freshPage([operation("cleanup_failed", {
    filename: "previous-upload.mp4", cancel_requested: true, remaining_bytes: 4096,
    cleanup_errors: [{ filename: "partial.part", bytes: 4096, error: "locked" }],
  })]);
  await settle(() => expect(container.textContent).toContain("重试清理"));
  drag("drop", [video("blocked.mp4")]);
  expect(uploadVideo).not.toHaveBeenCalled();
  vi.mocked(retryVideoImportCleanup).mockResolvedValueOnce(operation("cancelled", { cancel_requested: true }));
  await act(async () => [...container.querySelectorAll("button")].find(button => button.textContent === "重试清理")!.click());
  await settle(() => expect(container.textContent).toContain("已恢复的导入结果：已导入 0 个文件，剩余 1 个文件未导入"));
  expectIssue("previous-upload.mp4", "已取消，未导入；请重新选择文件");
  expect(container.textContent).not.toContain("重试失败项");
  expect(uploadVideo).not.toHaveBeenCalled();
});

it("recovers an in-flight upload after reload, allows cancellation, and waits until the backend finishes", async () => {
  let finish!: (state: VideoImportState) => void;
  vi.mocked(getVideoImport).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  await freshPage([operation("running", { filename: "partial-upload.mp4" })]);
  await settle(() => expect(container.textContent).toContain("partial-upload.mp4"));
  await act(async () => [...container.querySelectorAll("button")].find(button => button.textContent === "取消导入")!.click());
  expect(container.textContent).toContain("正在取消");
  drag("drop", [video("blocked.mp4")]);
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
  let second!: (result: { video: Video; existed: boolean }) => void;
  vi.mocked(createVideoImport).mockResolvedValueOnce(operation("ready", { id: "first-operation" }))
    .mockResolvedValueOnce(operation("ready", { id: "second-operation" }));
  vi.mocked(uploadVideo).mockResolvedValueOnce({ video: saved, existed: false })
    .mockImplementationOnce(() => new Promise(resolve => { second = resolve; }));
  const receipts: ((state: VideoImportState) => void)[] = [];
  vi.mocked(acknowledgeVideoImport).mockImplementation(() => {
    expect(container.textContent).toContain("已导入 2 个文件，剩余 0 个文件未导入");
    expect(container.textContent).not.toContain("正在导入");
    return new Promise(resolve => { receipts.push(resolve); });
  });
  drag("drop", [video("first.mp4"), video("second.mp4")]);
  await settle(() => expect(uploadVideo).toHaveBeenCalledTimes(2));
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
  resetPage();
  renderImport(false);
  drag("drop", [video()]);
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
