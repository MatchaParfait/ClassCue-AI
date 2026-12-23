import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, useLocation } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import * as api from "../api/client";
import { connectExportBridge, deferred, exportBridge } from "../test/studyExportBridge";
import { StudyShareDialog } from "./StudyShareDialog";
import { StudyShareExportMenuItem } from "./StudyShareControls";
import type { StudyShareExportPlan, StudySharePreview, Video } from "../types";

vi.mock("../api/client");
const plan: StudySharePreview = {
  package_hash: "a".repeat(64), library_id: "library-a", video_id: 7, video_name: "本地课程",
  shared_video_name: "分享课程", duration_ms: 60_000, subtitle_count: 83, marker_count: 12,
  analysis_runs: [{ analysis_mode: "medium_recall", name: "中召回", scheme_revision: 0 }],
  can_import: true, already_imported: false, block_reason: null,
};
const exportPlan: StudyShareExportPlan = {
  library_id: "library-a", video_id: 7, snapshot_id: "b".repeat(64), can_export: true,
  requires_consent: false, question_count: 0, manual_question_count: 0,
  excluded_question_count: 0, attached_question_marker_count: 0, subtitle_count: 2, marker_count: 1, block_reason: null,
};
let root: Root, container: HTMLDivElement, query: QueryClient;
const close = vi.fn();
function Location() { return <output>{useLocation().pathname}</output>; }
beforeEach(() => {
  vi.resetAllMocks();
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  query = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  vi.mocked(api.previewStudyShare).mockResolvedValue(plan);
  vi.mocked(api.previewStudyShareExport).mockResolvedValue(exportPlan);
  vi.mocked(api.importStudyShare).mockResolvedValue({ video: { id: 7 } as Video });
});
afterEach(() => {
  act(() => root.unmount());
  query.clear();
  container.remove(); delete window.pywebview;
  vi.restoreAllMocks();
});
async function mount(child = <StudyShareDialog libraryId="library-a" returnFocus={null} onClose={close} />) {
  await act(async () => root.render(<QueryClientProvider client={query}><MemoryRouter>
    {child}<Location />
  </MemoryRouter></QueryClientProvider>));
}
function button(name: string) {
  return [...document.querySelectorAll<HTMLButtonElement>("button")]
    .find(item => item.textContent === name || item.getAttribute("aria-label") === name)!;
}
async function click(name: string) { await act(async () => button(name).click()); }
async function select(file = new File(["fixture"], "课程.studyshare")) {
  const input = document.querySelector<HTMLInputElement>('input[type="file"]')!;
  Object.defineProperty(input, "files", { configurable: true, value: [file] });
  await act(async () => input.dispatchEvent(new Event("change", { bubbles: true })));
  return file;
}

it("marks the current step without showing confirmation for a blocked preview", async () => {
  vi.mocked(api.previewStudyShare).mockResolvedValueOnce({ ...plan, can_import: false, block_reason: "已有字幕" });
  await mount();
  const stage = () => document.querySelector(".study-share-stages [aria-current=step]")?.textContent;
  expect(stage()).toContain("选择并校验");
  await select();
  expect(stage()).toContain("选择并校验");
  expect(button("导入并复习").disabled).toBe(true);
  await click("重新校验");
  expect(stage()).toContain("确认导入");
  expect(button("导入并复习").disabled).toBe(false);
  expect(api.importStudyShare).not.toHaveBeenCalled();
});

it("previews without importing, then commits the same file and refreshes all relevant caches", async () => {
  const invalidations = vi.spyOn(query, "invalidateQueries");
  await mount();
  expect(document.activeElement).toBe(button("取消"));
  expect(button("导入并复习").disabled).toBe(true);
  const file = await select();
  expect(api.previewStudyShare).toHaveBeenCalledWith(file, expect.any(AbortSignal));
  expect(api.importStudyShare).not.toHaveBeenCalled();
  expect(document.body.textContent).toContain("83 条");
  expect(document.body.textContent).toContain("12 个");
  expect(document.body.textContent).toContain("分享课程");
  await click("导入并复习");
  expect(api.importStudyShare).toHaveBeenCalledWith(file, plan);
  expect(close).toHaveBeenCalledTimes(1);
  expect(container.querySelector("output")?.textContent).toBe("/review/7");
  for (const queryKey of [["videos"], ["library"], ["study", "subtitles", 7], ["settings", "recall-schemes"]])
    expect(invalidations).toHaveBeenCalledWith({ queryKey });
});

it("shows a blocking reason without allowing writes and can explicitly recheck", async () => {
  vi.mocked(api.previewStudyShare).mockResolvedValueOnce({ ...plan, can_import: false, block_reason: "此视频已有字幕" });
  await mount(); await select();
  expect(document.querySelector('[role="alert"]')?.textContent).toContain("已有字幕");
  expect(button("导入并复习").disabled).toBe(true);
  expect(api.importStudyShare).not.toHaveBeenCalled();
  await click("重新校验");
  expect(api.previewStudyShare).toHaveBeenCalledTimes(2);
  expect(button("导入并复习").disabled).toBe(false);
});

it("keeps file and error after a failed import, requires a fresh preview before retry", async () => {
  vi.mocked(api.importStudyShare).mockRejectedValueOnce(new Error("视频文件已变化"));
  await mount(); await select(); await click("导入并复习");
  expect(close).not.toHaveBeenCalled();
  expect(container.querySelector("output")?.textContent).toBe("/");
  expect(document.querySelector('[role="alert"]')?.textContent).toContain("视频文件已变化");
  expect(button("导入并复习").disabled).toBe(true);
  expect(document.body.textContent).toContain("课程.studyshare");
  await click("重新校验"); await click("导入并复习");
  expect(api.previewStudyShare).toHaveBeenCalledTimes(2);
  expect(api.importStudyShare).toHaveBeenCalledTimes(2);
});

it("rejects empty, oversized and wrong-library packages without importing", async () => {
  await mount();
  await select(new File([], "empty.studyshare"));
  expect(document.body.textContent).toContain("分享包为空");
  const huge = new File(["x"], "big.studyshare");
  Object.defineProperty(huge, "size", { value: 32 * 1024 * 1024 + 1 });
  await select(huge);
  expect(document.body.textContent).toContain("超过 32 MB");
  expect(api.previewStudyShare).not.toHaveBeenCalled();
  vi.mocked(api.previewStudyShare).mockResolvedValue({ ...plan, library_id: "other" });
  await select();
  expect(document.body.textContent).toContain("视频库已切换");
  expect(api.importStudyShare).not.toHaveBeenCalled();
});

it("blocks same-tick double submission, escape and closing until import completes", async () => {
  let resolve!: (value: { video: Video }) => void;
  vi.mocked(api.importStudyShare).mockReturnValue(new Promise(done => { resolve = done; }));
  await mount(); await select();
  await act(async () => { button("导入并复习").click(); button("导入并复习").click(); });
  expect(api.importStudyShare).toHaveBeenCalledTimes(1);
  expect(button("取消").disabled).toBe(true);
  expect(button("关闭分享包").disabled).toBe(true);
  await act(async () => document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
  expect(close).not.toHaveBeenCalled();
  await act(async () => resolve({ video: { id: 7 } as Video }));
  expect(close).toHaveBeenCalledTimes(1);
});

it("allows closing during read-only validation and aborts the preview on unmount", async () => {
  vi.mocked(api.previewStudyShare).mockReturnValue(new Promise(() => {}));
  await mount(); await select();
  const signal = vi.mocked(api.previewStudyShare).mock.calls[0][1]!;
  expect(signal.aborted).toBe(false);
  expect(button("取消").disabled).toBe(false);
  await click("取消");
  expect(close).toHaveBeenCalledTimes(1);
  await mount(<span>closed</span>);
  expect(signal.aborted).toBe(true);
  expect(api.importStudyShare).not.toHaveBeenCalled();
});

it("treats an already imported package as an idempotent open action", async () => {
  vi.mocked(api.previewStudyShare).mockResolvedValue({ ...plan, already_imported: true });
  await mount(); await select();
  expect(document.body.textContent).toContain("不会重复添加或覆盖");
  await click("打开复习");
  expect(api.importStudyShare).toHaveBeenCalledTimes(1);
  expect(container.querySelector("output")?.textContent).toBe("/review/7");
});

it("disables exporting incomplete or occupied video and allows an error retry", async () => {
  const video = { id: 7, status: "uploaded", display_name: "课堂" } as Video;
  await mount(<StudyShareExportMenuItem video={video} />);
  expect(button("导出分享包").disabled).toBe(true);
  await mount(<StudyShareExportMenuItem video={{ ...video, status: "review_ready" }} blockReason="任务占用" />);
  expect(button("导出分享包").disabled).toBe(true);
  vi.mocked(api.downloadStudyShare).mockRejectedValueOnce(new Error("校验失败")).mockResolvedValueOnce();
  await mount(<StudyShareExportMenuItem video={{ ...video, status: "review_ready" }} />);
  await click("导出分享包");
  expect(document.querySelector('[role="alert"]')?.textContent).toBe("校验失败");
  await click("重试导出分享包");
  expect(api.downloadStudyShare).toHaveBeenCalledTimes(2);
  expect(document.body.textContent).toContain("已向浏览器请求下载");
  expect(document.body.textContent).not.toContain("已保存学习包");
});


it("opens no file until the user confirms the exact omission, supports cancellation and requires a new preflight after changes", async () => {
  const mixed = { ...exportPlan, requires_consent: true, question_count: 2, manual_question_count: 1, excluded_question_count: 1 };
  vi.mocked(api.previewStudyShareExport).mockResolvedValue(mixed);
  const video = { id: 7, status: "review_ready" } as Video;
  await mount(<StudyShareExportMenuItem video={video} libraryId="library-a" />);
  await click("导出分享包");
  expect(document.body.textContent).toContain("2 个未排除（手动 1、识别 1），另有 1 个已排除");
  expect(document.activeElement).toBe(button("取消导出"));
  expect(api.downloadStudyShare).not.toHaveBeenCalled();
  await click("取消导出");
  expect(api.downloadStudyShare).not.toHaveBeenCalled();
  await click("导出分享包");
  vi.mocked(api.downloadStudyShare).mockRejectedValueOnce(new Error("视频或学习资料已变化，请重新预检"));
  await click("确认只导出字幕和普通考点，不含 3 个题目条目");
  expect(api.downloadStudyShare).toHaveBeenCalledWith(video, mixed, true, expect.any(AbortSignal));
  expect(document.querySelector('[role="alert"]')?.textContent).toContain("重新预检");
  expect(document.body.textContent).not.toContain("确认只导出");
  await click("重试导出分享包");
  expect(api.previewStudyShareExport).toHaveBeenCalledTimes(3);
  expect(api.downloadStudyShare).toHaveBeenCalledTimes(1);
});

it("does not offer confirmation for question-only data, another library, or a dismissed preflight", async () => {
  const video = { id: 7, status: "review_ready" } as Video;
  await mount(<StudyShareExportMenuItem video={video} libraryId="library-a" />);
  vi.mocked(api.previewStudyShareExport).mockResolvedValueOnce({
    ...exportPlan, can_export: false, snapshot_id: null, block_reason: "没有已完成的普通召回方案",
    requires_consent: true, question_count: 1,
  }).mockResolvedValueOnce({ ...exportPlan, library_id: "other" });
  await click("导出分享包");
  expect(document.querySelector('[role="alert"]')?.textContent).toContain("没有已完成的普通召回");
  expect(document.body.textContent).not.toContain("确认只导出");
  await click("重新预检分享包");
  expect(document.querySelector('[role="alert"]')?.textContent).toContain("视频库已切换");
  let finish!: (p: StudyShareExportPlan) => void;
  vi.mocked(api.previewStudyShareExport).mockImplementationOnce(() => new Promise(done => { finish = done; }));
  await click("重试导出分享包");
  const signal = vi.mocked(api.previewStudyShareExport).mock.lastCall![2]!;
  await mount(<span>closed</span>);
  expect(signal.aborted).toBe(true);
  await act(async () => finish(exportPlan));
  expect(api.downloadStudyShare).not.toHaveBeenCalled();
});

it("requires explicit consent for material attached to an ordinary recall point, even with zero question cards", async () => {
  const plan = { ...exportPlan, attached_question_marker_count: 1, requires_consent: true };
  vi.mocked(api.previewStudyShareExport).mockResolvedValue(plan);
  const video = { id: 7, status: "review_ready" } as Video;
  await mount(<StudyShareExportMenuItem video={video} libraryId="library-a" />);
  await click("导出分享包");
  expect(document.body.textContent).toContain("1 个普通考点附带题目资料");
  expect(document.activeElement).toBe(button("取消导出"));
  expect(api.downloadStudyShare).not.toHaveBeenCalled();
  await click("确认只导出字幕和普通考点，不含 1 个普通考点的附加题目资料");
  expect(api.downloadStudyShare).toHaveBeenCalledWith(video, plan, true, expect.any(AbortSignal));
});

const completeVideo = { id: 7, status: "review_ready", display_name: "示例课程" } as Video;
const nativeLink = () => document.querySelector<HTMLButtonElement>('button[aria-label^="打开导出位置："]');

it("chooses the live transport after preflight, saves once, and opens the returned file's original folder", async () => {
  // Started while the bridge was not installed. It is ready by the time preflight returns.
  const preflight = deferred<StudyShareExportPlan>(), native = exportBridge();
  vi.mocked(api.previewStudyShareExport).mockReturnValueOnce(preflight.promise);
  await mount(<StudyShareExportMenuItem video={completeVideo} libraryId="library-a" />);
  await act(async () => { button("导出分享包").click(); button("导出分享包").click(); });
  expect(api.previewStudyShareExport).toHaveBeenCalledTimes(1);
  await act(async () => { connectExportBridge(native); preflight.resolve(exportPlan); });
  const spec = native.save_study_export.mock.calls[0][0];
  expect(spec).toEqual({ kind: "single", request_id: expect.stringMatching(/^[a-f0-9]{32}$/),
    filename_stem: "示例课程", library_id: "library-a", video_id: 7, snapshot_id: exportPlan.snapshot_id, allow_omitting_questions: false });
  expect(native.save_study_export).toHaveBeenCalledTimes(1);
  expect(api.downloadStudyShare).not.toHaveBeenCalled();
  expect(nativeLink()?.textContent?.trim()).toBe("D:/示例/ClassCue-AI/data/library/exports/示例课程 (2).studyshare");
  expect(document.activeElement).toBe(nativeLink());
  // A new default directory must not change an old result.
  await native.choose_study_export_directory();
  native.open_study_export_folder.mockRejectedValueOnce(new Error("原文件夹已移走"));
  await act(async () => nativeLink()!.click());
  expect(document.body.textContent).toContain("未能打开所在文件夹：原文件夹已移走");
  await act(async () => nativeLink()!.click());
  expect(native.open_study_export_folder).toHaveBeenLastCalledWith("receipt-" + spec.request_id);
  expect(native.get_study_export_directory).not.toHaveBeenCalled();
});

it("waits for a confirmed native cancellation, not merely a rejection or a cancel click", async () => {
  const native = exportBridge(), saving = deferred<{ path: string; receipt: string }>(), stopping = deferred<{ cancelled: boolean }>();
  native.save_study_export.mockReturnValueOnce(saving.promise);
  native.cancel_study_export.mockReturnValueOnce(stopping.promise);
  connectExportBridge(native);
  await mount(<StudyShareExportMenuItem video={completeVideo} />);
  await click("导出分享包");
  await act(async () => { button("取消本次导出").click(); button("取消本次导出").click(); });
  const id = native.save_study_export.mock.calls[0][0].request_id;
  expect(native.cancel_study_export.mock.calls).toEqual([[id]]);
  await act(async () => saving.reject(new Error("interrupted")));
  expect(document.body.textContent).not.toContain("已取消本次导出");
  expect(nativeLink()).toBeNull();
  await act(async () => stopping.resolve({ cancelled: true }));
  expect(document.body.textContent).toContain("已取消本次导出");
  expect(document.querySelector('[role="alert"]')).toBeNull();
  expect(api.downloadStudyShare).not.toHaveBeenCalled();
});

it("still requires omission consent natively, and never starts a fallback download or opens a failed save", async () => {
  const native = exportBridge(); connectExportBridge(native);
  vi.mocked(api.previewStudyShareExport).mockResolvedValue({ ...exportPlan, question_count: 1, requires_consent: true });
  native.save_study_export.mockRejectedValueOnce(new Error("该目录无法写入"));
  await mount(<StudyShareExportMenuItem video={completeVideo} />);
  await click("导出分享包");
  expect(native.save_study_export).not.toHaveBeenCalled();
  await click("确认只导出字幕和普通考点，不含 1 个题目条目");
  expect(native.save_study_export.mock.calls[0][0]).toMatchObject({ allow_omitting_questions: true, snapshot_id: exportPlan.snapshot_id });
  expect(document.body.textContent).toContain("该目录无法写入");
  expect(document.body.textContent).not.toContain("已保存学习包");
  expect(nativeLink()).toBeNull();
  expect(api.downloadStudyShare).not.toHaveBeenCalled();
});

it("handles partial or disconnected shells without silently using browser downloads", async () => {
  const native = exportBridge(), partial = { ...native, save_study_export: undefined };
  connectExportBridge(partial);
  await mount(<StudyShareExportMenuItem video={completeVideo} />);
  expect(button("导出分享包").disabled).toBe(true);
  expect(document.body.textContent).toContain("当前桌面版本不支持");
  Object.assign(partial, { save_study_export: native.save_study_export });
  await act(async () => window.dispatchEvent(new Event("pywebviewready")));
  expect(button("导出分享包").disabled).toBe(false);
  const preflight = deferred<StudyShareExportPlan>();
  vi.mocked(api.previewStudyShareExport).mockReturnValueOnce(preflight.promise);
  await click("导出分享包");
  delete window.pywebview; // Removed without a ready event while preflight is running.
  await act(async () => preflight.resolve(exportPlan));
  expect(document.querySelector('[role="alert"]')?.textContent).toContain("连接已断开");
  expect(api.downloadStudyShare).not.toHaveBeenCalled();
  expect(native.save_study_export).not.toHaveBeenCalled();
});
