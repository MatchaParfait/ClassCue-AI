import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { StorageDirectoriesSection } from "./StorageDirectoriesSection";
import { createPicker, getJobStatus, getStorageDirectories, pollPicker, previewStorageMigration, saveStorageDirectories, startStorageMigration } from "../api/client";
import type { DesktopAPI } from "../hooks/useDesktopAPI";
import type { StorageDirectories } from "../types";

vi.mock("../api/client", () => ({
  createPicker: vi.fn(), pollPicker: vi.fn(), saveStorageDirectories: vi.fn(),
  getJobStatus: vi.fn(), getStorageDirectories: vi.fn(), previewStorageMigration: vi.fn(), startStorageMigration: vi.fn(),
}));

const data: StorageDirectories = {
  media_storage_root: "D:\\course", media_storage_bound: false, media_storage_default_root: "D:\\course",
  library_id: "test-library", data_root: "D:\\course", asr_storage_root: "D:\\assets", audio_cache_dir: "D:\\course\\temporary_audio",
  audio_cache_default_dir: "D:\\course\\temporary_audio", log_dir: "D:\\logs",
  video_library_dir: "D:\\course\\videos", video_library_default_dir: "D:\\course\\videos",
  model_dir: "D:\\assets\\models\\asr", runtime_dir: "D:\\assets\\.runtime", package_cache_dir: "D:\\assets\\.runtime\\cache",
  config_dir: "C:\\app\\data", active_asr_storage_root: "D:\\assets", active_log_dir: "D:\\logs",
  restart_required: false, busy: false, has_paused_jobs: false, delete_source_after_import: true,
};
let container: HTMLDivElement, root: Root, client: QueryClient;
const onSuccess = vi.fn(), onError = vi.fn(), onRetry = vi.fn();

function render(value = data, flags = {}) {
  act(() => root.render(<QueryClientProvider client={client}><StorageDirectoriesSection
    data={value} isLoading={false} isError={false} onSuccess={onSuccess} onError={onError} onRetry={onRetry} {...flags}
  /></QueryClientProvider>));
}
const directory = (label: string) => container.querySelector<HTMLOutputElement>(`output[aria-label="${label}"]`)!;
const save = () => [...container.querySelectorAll("button")].find((button) => /保存设置|检查并迁移/.test(button.textContent ?? ""))!;
const plan = { plan_id: "plan", files_total: 2, bytes_total: 1024,
  sections: [{ label: "临时音频与转写缓存", source: data.audio_cache_dir, target: "E:\\cache", files: 2, bytes: 1024 }],
  disks: [{ path: "E:\\", required_bytes: 1024, free_bytes: 4096 }], warnings: ["旧运行环境保留"] };
async function choose(label: string, value: string | null) {
  vi.mocked(createPicker).mockResolvedValue("picker-1");
  vi.mocked(pollPicker).mockResolvedValue(value);
  await act(async () => {
    container.querySelector<HTMLButtonElement>(`[aria-label="选择${label}"]`)!.click();
  });
  await settle(() => expect(container.querySelector(".storage-directory-fields")!.matches(":disabled")).toBe(false));
}
const mode = (value: "copy" | "move") => container.querySelector<HTMLInputElement>(`.storage-import-options input[value="${value}"]`)!;
async function settle(check: () => void) {
  await vi.waitFor(async () => {
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 5)); });
    check();
  });
}

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(previewStorageMigration).mockResolvedValue(plan);
  vi.mocked(startStorageMigration).mockResolvedValue({ job_id: "move-1" });
  vi.mocked(getJobStatus).mockResolvedValue({ id: "move-1", status: "completed", progress: 1, message: "目录迁移完成" });
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  client = new QueryClient({ defaultOptions: { mutations: { retry: false } } });
  render();
});
afterEach(async () => {
  await act(async () => { root.unmount(); client.clear(); });
  container.remove();
  delete window.pywebview;
  vi.unstubAllGlobals();
});

it("shows saved paths and derived directories without changing anything", () => {
  expect(directory("ASR 资源目录").value).toBe(data.asr_storage_root);
  expect(directory("视频与音频存储目录").value).toBe(data.media_storage_root);
  expect(container.querySelector('input[aria-label="视频库目录"]')).toBeNull();
  expect(container.querySelector('input[aria-label="临时音频与转写缓存"]')).toBeNull();
  expect(container.textContent).toContain(data.video_library_dir);
  expect(container.textContent).toContain(data.audio_cache_dir);
  expect(container.textContent).toContain(data.package_cache_dir);
  expect(container.textContent).toContain("下方“应用数据”中迁移");
  expect(save().disabled).toBe(true);
  expect(saveStorageDirectories).not.toHaveBeenCalled();
  for (const label of ["视频与音频存储目录", "ASR 资源目录", "诊断日志目录"]) {
    expect(container.querySelector(`input[aria-label="${label}"]`)).toBeNull();
    directory(label).focus();
    expect(document.activeElement).not.toBe(directory(label));
  }
  expect(container.querySelector('select[aria-label="本机视频导入方式"]')).toBeNull();
  expect(container.querySelectorAll('.storage-import-options input[type="radio"]')).toHaveLength(2);
});

it("explains storage cost and source deletion on the corresponding choices", () => {
  const copy = mode("copy").closest("label")!.textContent;
  const move = mode("move").closest("label")!.textContent;
  expect(copy).toContain("保留原文件");
  expect(copy).toContain("首次导入新视频会产生双倍存储占用，不建议");
  expect(move).toContain("校验成功后删除原文件");
  expect(move).toContain("推荐。视频存入当前设置的视频库，默认在项目数据目录的 videos 文件夹中");
});

it("shows the active library instead of a preview; refreshes it after migration", async () => {
  const current = () => container.querySelector<HTMLElement>('[aria-label="导入视频的位置"]')!;
  expect(current().textContent).toContain(data.video_library_dir);
  expect(current().textContent).toContain("视频原文件");
  await choose("视频与音频存储目录", "E:\\new-media");
  expect(current().textContent).toContain(data.video_library_dir);
  expect(current().textContent).not.toContain("E:\\new-media");
  const nextPath = "E:\\new-media\\videos";
  render({ ...data, video_library_dir: nextPath, delete_source_after_import: false });
  expect(current().querySelector("code")?.textContent).toBe(nextPath);
  expect(current().textContent).toContain("视频副本");
  expect(current().textContent).not.toContain("视频原文件");
  render({ ...data, video_library_dir: "" });
  expect(current().textContent).toContain("暂时无法读取");
  expect(current().querySelector("button")).toBeNull();
});

it("keeps the old folder hidden until the post-migration refresh succeeds, including after failure", async () => {
  let reject!: (error: Error) => void;
  vi.mocked(getStorageDirectories).mockReturnValueOnce(new Promise((_, fail) => { reject = fail; }));
  const current = () => container.querySelector<HTMLElement>('[aria-label="导入视频的位置"]')!;
  const running = { id: "finish-9", status: "running" as const, progress: 0.5, message: "" };
  vi.mocked(getJobStatus).mockResolvedValue({ ...running, status: "completed", progress: 1 });
  render({ ...data, migration_job: running });
  await settle(() => expect(current().textContent).toContain("正在确认迁移后"));
  expect(current().textContent).not.toContain(data.video_library_dir);
  await act(async () => reject(new Error("offline")));
  await settle(() => expect(current().textContent).toContain("重新读取视频库位置"));
  expect(current().querySelector("code,.video-library-path")).toBeNull();
  const next = { ...data, video_library_dir: "/new/gallery/videos" };
  vi.mocked(getStorageDirectories).mockResolvedValue(next);
  onSuccess.mockImplementation(value => render(value));
  await act(async () => current().querySelector("button")!.click());
  await settle(() => expect(current().querySelector("code")?.textContent).toBe(next.video_library_dir));
});

it("does not offer stale locations while a migration is still running", () => {
  vi.mocked(getJobStatus).mockReturnValue(new Promise(() => {}));
  render({ ...data, migration_job: { id: "active-move", status: "running", progress: 0.5, message: "正在复制" } });
  const current = container.querySelector<HTMLElement>('[aria-label="导入视频的位置"]')!;
  expect(current.textContent).toContain("视频库正在迁移");
  expect(current.textContent).not.toContain(data.video_library_dir);
  expect(current.querySelector("button,code")).toBeNull();
  render({ ...data, application_data: { root: null, database_dir: data.data_root, config_dir: data.config_dir,
    database_bytes: 0, config_bytes: 0, migration: { id: "app-move", status: "copying", destination: "new", message: "" } } });
  expect(current.textContent).toContain("视频库正在迁移");
  expect(current.querySelector("button,code")).toBeNull();
});

it("uses an accessible zero-argument native action and reports shell errors", async () => {
  const open = vi.fn().mockResolvedValue({ ok: true });
  vi.mocked(getStorageDirectories).mockResolvedValue(data);
  window.pywebview = { api: { describe: vi.fn(), respond: vi.fn(), retry: vi.fn(), set_hotkey: vi.fn(),
    set_close_behavior: vi.fn(), open_video_library: open } as unknown as DesktopAPI };
  act(() => window.dispatchEvent(new Event("pywebviewready")));
  const button = container.querySelector<HTMLButtonElement>('[aria-label^="在文件资源管理器中打开视频库"]')!;
  expect(button.textContent?.trim()).toBe(data.video_library_dir);
  expect(container.querySelector(".video-library-location")?.textContent).not.toContain("点击路径，在本机打开文件夹");
  render({ ...data, busy: true }); // Looking up a path is safe during an unrelated processing job.
  expect(button.matches(":disabled")).toBe(false);
  button.focus(); expect(document.activeElement).toBe(button);
  await act(async () => button.click());
  expect(open.mock.calls).toEqual([[]]);
  const error = new Error("没有权限打开文件夹");
  open.mockRejectedValue(error);
  await act(async () => button.click());
  expect(onError).toHaveBeenCalledWith(error);
  vi.mocked(getStorageDirectories).mockResolvedValue({ ...data, video_library_dir: "another-active-directory" });
  await act(async () => button.click());
  expect(open).toHaveBeenCalledTimes(2);
  expect(onRetry).toHaveBeenCalled();
});

it("does not offer to open Explorer in a browser; can copy or manually select the saved path", async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { ...window.navigator, clipboard: { writeText } });
  render();
  const current = container.querySelector<HTMLElement>('[aria-label="导入视频的位置"]')!;
  expect(current.textContent).toContain("不能直接打开");
  expect(current.textContent).not.toContain("浏览器上传只在这里存一份副本");
  expect(current.querySelector("button.video-library-path")).toBeNull();
  expect(current.querySelector("code")?.textContent).toBe(data.video_library_dir);
  const copy = current.querySelector<HTMLButtonElement>("button.video-library-copy")!;
  await act(async () => copy.click());
  expect(writeText).toHaveBeenCalledWith(data.video_library_dir);
  expect(current.querySelector('[role="status"]')?.textContent).toContain("已复制路径");
  writeText.mockRejectedValueOnce(new Error("clipboard unavailable"));
  await act(async () => copy.click());
  expect(current.querySelector('[role="status"]')?.textContent).toContain("手动复制");
});

it("previews trimmed paths and starts a reviewed background migration before displaying the persisted result", async () => {
  await choose("视频与音频存储目录", " E:\\cache ");
  expect(save().disabled).toBe(false);
  const result = { ...data, media_storage_root: "E:\\cache", media_storage_bound: true,
    audio_cache_dir: "E:\\cache\\audio", video_library_dir: "E:\\cache\\videos" };
  vi.mocked(getStorageDirectories).mockResolvedValue(result);
  onSuccess.mockImplementation((value) => render(value));
  await act(async () => { save().click(); await new Promise((resolve) => setTimeout(resolve, 20)); });
  await settle(() => expect(container.textContent).toContain("确认迁移范围"));
  expect(startStorageMigration).not.toHaveBeenCalled();
  expect(saveStorageDirectories).not.toHaveBeenCalled();
  await act(async () => { [...container.querySelectorAll("button")].find((button) => button.textContent?.includes("开始迁移"))!.click(); });
  await settle(() => expect(onSuccess).toHaveBeenCalledWith(result));
  expect(startStorageMigration).toHaveBeenCalledWith({
    asr_storage_root: data.asr_storage_root, media_storage_root: "E:\\cache", log_dir: data.log_dir, library_id: data.library_id,
    delete_source_after_import: true,
    plan_id: "plan",
  });
  expect(directory("视频与音频存储目录").value).toBe("E:\\cache");
  expect(save().disabled).toBe(true);
  expect(container.querySelector('[aria-label="目录迁移进度"]')?.textContent).toContain("目录迁移完成");
  // Another window starts a new move; do not keep following this page's completed one.
  vi.mocked(getJobStatus).mockReturnValueOnce(new Promise(() => {}));
  render({ ...result, migration_job: { id: "other-window", status: "running", progress: 0, message: "" } });
  expect(container.querySelector('[aria-label="导入视频的位置"]')?.textContent).toContain("视频库正在迁移");
  expect(container.querySelector(".video-library-path")).toBeNull();
  expect(getJobStatus).toHaveBeenCalledWith("other-window");
  await act(async () => { root.unmount(); });
  root = createRoot(container);
  render({ ...result, migration_job: { id: "move-1", status: "completed", progress: 1, message: "目录迁移完成" } });
  expect(container.querySelector('[aria-label="目录迁移进度"]')).toBeNull();
  expect(directory("视频与音频存储目录").value).toBe("E:\\cache");
  expect(getJobStatus).toHaveBeenCalledTimes(2);
});

it("keeps the edit and reports a failed preflight instead of claiming success", async () => {
  await choose("诊断日志目录", "E:\\logs");
  const error = new Error("Access denied");
  vi.mocked(previewStorageMigration).mockRejectedValue(error);
  await act(async () => { save().click(); await new Promise((resolve) => setTimeout(resolve, 20)); });
  await settle(() => expect(onError).toHaveBeenCalledWith(error));
  expect(onSuccess).not.toHaveBeenCalled();
  expect(directory("诊断日志目录").value).toBe("E:\\logs");
  expect(save().disabled).toBe(false);
});

it("uses the native directory picker but waits for explicit save", async () => {
  vi.mocked(createPicker).mockResolvedValue("picker-1");
  vi.mocked(pollPicker).mockResolvedValue("E:\\assets");
  await act(async () => { container.querySelector<HTMLButtonElement>('[aria-label="选择ASR 资源目录"]')!.click(); });
  await settle(() => expect(directory("ASR 资源目录").value).toBe("E:\\assets"));
  expect(createPicker).toHaveBeenCalledWith("directory");
  expect(pollPicker).toHaveBeenCalledWith("picker-1");
  expect(saveStorageDirectories).not.toHaveBeenCalled();
});

it("one directory picker derives both videos and audio and migrates them together", async () => {
  vi.mocked(createPicker).mockResolvedValue("picker-media");
  vi.mocked(pollPicker).mockResolvedValue("E:\\media");
  await act(async () => { container.querySelector<HTMLButtonElement>('[aria-label="选择视频与音频存储目录"]')!.click(); });
  await settle(() => expect(directory("视频与音频存储目录").value).toBe("E:\\media"));
  expect(container.textContent).toContain("E:\\media\\videos");
  expect(container.textContent).toContain("E:\\media\\audio");
  const result = { ...data, media_storage_root: "E:\\media", media_storage_bound: true,
    video_library_dir: "E:\\media\\videos", audio_cache_dir: "E:\\media\\audio" };
  vi.mocked(getStorageDirectories).mockResolvedValue(result);
  onSuccess.mockImplementation((value) => render(value));
  await act(async () => { save().click(); });
  await settle(() => expect(container.textContent).toContain("确认迁移范围"));
  await act(async () => { [...container.querySelectorAll("button")].find((button) => button.textContent?.includes("开始迁移"))!.click(); });
  await settle(() => expect(onSuccess).toHaveBeenCalledWith(result));
  expect(startStorageMigration).toHaveBeenCalledWith({
    asr_storage_root: data.asr_storage_root, media_storage_root: "E:\\media",
    log_dir: data.log_dir, library_id: data.library_id,
    delete_source_after_import: true,
    plan_id: "plan",
  });
  expect(directory("视频与音频存储目录").value).toBe("E:\\media");
});

it("preserves paths when the directory picker is canceled", async () => {
  vi.mocked(createPicker).mockResolvedValue("picker-1");
  vi.mocked(pollPicker).mockResolvedValue(null);
  await act(async () => { container.querySelector<HTMLButtonElement>('[aria-label="选择ASR 资源目录"]')!.click(); });
  await settle(() => expect(container.querySelector("fieldset")!.disabled).toBe(false));
  expect(directory("ASR 资源目录").value).toBe(data.asr_storage_root);
  expect(save().disabled).toBe(true);
});

it("restores the default parent directory for both videos and audio and can revert", () => {
  render({ ...data, media_storage_root: "E:\\custom", media_storage_bound: true,
    video_library_dir: "E:\\custom\\videos", audio_cache_dir: "E:\\custom\\audio" });
  act(() => container.querySelector<HTMLButtonElement>('[aria-label="恢复默认存储目录"]')!.click());
  expect(directory("视频与音频存储目录").value).toBe(data.media_storage_default_root);
  expect(container.textContent).toContain("D:\\course\\videos");
  expect(container.textContent).toContain("D:\\course\\audio");
  expect(save().disabled).toBe(false);
  act(() => container.querySelector<HTMLButtonElement>('[aria-label="撤销未保存的目录修改"]')!.click());
  expect(directory("视频与音频存储目录").value).toBe("E:\\custom");
  expect(save().disabled).toBe(true);
});

it.each([false, true])("locks changes while jobs are active (paused=%s)", (paused) => {
  render({ ...data, busy: true, has_paused_jobs: paused });
  expect(container.querySelector("fieldset")!.disabled).toBe(true);
  expect(save().disabled).toBe(true);
  expect(container.textContent).toContain("任务未结束");
  if (paused) expect(container.textContent).toContain("暂停的任务仍依赖原缓存");
});

it("shows pending restart paths and keeps drafts during background status refresh", async () => {
  await choose("诊断日志目录", "E:\\draft");
  render({ ...data, restart_required: true, active_asr_storage_root: "C:\\old-assets", busy: true });
  expect(directory("诊断日志目录").value).toBe("E:\\draft");
  expect(container.textContent).toContain("C:\\old-assets");
  render({ ...data, restart_required: true });
  expect(container.textContent).toContain("已保存，待重启生效");
});

it("does not save blank paths and supports retry after loading failure", () => {
  render({ ...data, asr_storage_root: "" });
  expect(save().disabled).toBe(true);
  render(data, { isError: true });
  act(() => container.querySelector<HTMLButtonElement>('[aria-label="重新读取存储目录"]')!.click());
  expect(onRetry).toHaveBeenCalledOnce();
});

it("preserves the saved move preference and can select copy mode", async () => {
  expect(mode("move").checked).toBe(true);
  act(() => mode("copy").click());
  expect(mode("copy").checked).toBe(true);
  expect(mode("move").checked).toBe(false);
  expect(save().disabled).toBe(false);
  const result = { ...data, delete_source_after_import: false };
  vi.mocked(saveStorageDirectories).mockResolvedValue(result);
  onSuccess.mockImplementation((value) => render(value));
  await act(async () => { save().click(); });
  await settle(() => expect(onSuccess).toHaveBeenCalledWith(result));
  expect(saveStorageDirectories).toHaveBeenCalledWith(expect.objectContaining({ delete_source_after_import: false }));
  expect(mode("copy").checked).toBe(true);
  expect(save().disabled).toBe(true);
});

it("preserves copy-only mode when editing directories and reverting drafts", async () => {
  render({ ...data, delete_source_after_import: false });
  await choose("视频与音频存储目录", "E:\\videos");
  expect(mode("copy").checked).toBe(true);
  act(() => mode("move").click());
  expect(mode("move").checked).toBe(true);
  expect(mode("copy").checked).toBe(false);
  act(() => container.querySelector<HTMLButtonElement>('[aria-label="撤销未保存的目录修改"]')!.click());
  expect(mode("copy").checked).toBe(true);
  expect(directory("视频与音频存储目录").value).toBe(data.media_storage_root);
  expect(save().disabled).toBe(true);
});

it("shows move for an unset preference without writing a preference when editing another directory", async () => {
  const { delete_source_after_import: _savedPreference, ...missingPreference } = data;
  render(missingPreference);
  expect(mode("move").checked).toBe(true);
  expect(mode("copy").checked).toBe(false);
  expect(save().disabled).toBe(true);
  expect(saveStorageDirectories).not.toHaveBeenCalled();
  await choose("诊断日志目录", "E:\\new-logs");
  expect(mode("move").checked).toBe(true);
  const result = { ...missingPreference, log_dir: "E:\\new-logs", delete_source_after_import: true };
  vi.mocked(getStorageDirectories).mockResolvedValue(result);
  onSuccess.mockImplementation(value => render(value));
  await act(async () => save().click());
  await settle(() => expect(container.textContent).toContain("确认迁移范围"));
  expect(previewStorageMigration).toHaveBeenCalledWith(expect.objectContaining({
    log_dir: "E:\\new-logs", delete_source_after_import: undefined,
  }));
  await act(async () => [...container.querySelectorAll("button")].find(button => button.textContent?.includes("开始迁移"))!.click());
  await settle(() => expect(onSuccess).toHaveBeenCalledWith(result));
  expect(startStorageMigration).toHaveBeenCalledWith(expect.objectContaining({
    log_dir: "E:\\new-logs", delete_source_after_import: undefined,
  }));
  expect(mode("move").checked).toBe(true);
  expect(save().disabled).toBe(true);
});

it("invalidates the reviewed plan if the destination is edited", async () => {
  await choose("视频与音频存储目录", "E:\\cache");
  await act(async () => { save().click(); });
  await settle(() => expect(container.textContent).toContain("确认迁移范围"));
  await choose("视频与音频存储目录", "F:\\cache");
  expect(container.textContent).not.toContain("确认迁移范围");
  expect(startStorageMigration).not.toHaveBeenCalled();
});

it("recovers running progress after remount and disables editing until it finishes", async () => {
  const migration = { phase: "copying" as const, files_completed: 1, files_total: 2, bytes_completed: 512,
    bytes_total: 1024, warnings: [], current_file: "lesson.wav" };
  vi.mocked(getJobStatus).mockResolvedValue({ id: "running", status: "running", progress: .45, migration });
  render({ ...data, busy: true, migration_job: { id: "running", status: "running", migration } });
  await settle(() => expect(getJobStatus).toHaveBeenCalledWith("running"));
  expect(container.querySelector("fieldset")!.disabled).toBe(true);
  expect(container.textContent).toContain("lesson.wav");
  expect(container.textContent).toContain("1 / 2");
});

it("retains draft and reports a background migration failure", async () => {
  vi.mocked(getJobStatus).mockResolvedValue({ id: "move-1", status: "failed", error_message: "磁盘空间不足" });
  await choose("视频与音频存储目录", "E:\\cache");
  await act(async () => { save().click(); });
  await settle(() => expect(container.textContent).toContain("确认迁移范围"));
  await act(async () => { [...container.querySelectorAll("button")].find((button) => button.textContent?.includes("开始迁移"))!.click(); });
  await settle(() => expect(onError).toHaveBeenCalledWith(expect.objectContaining({ message: "磁盘空间不足" })));
  expect(directory("视频与音频存储目录").value).toBe("E:\\cache");
  expect(onSuccess).not.toHaveBeenCalled();
});

it("hides historical completed migration progress without polling or overwriting fresh edits", async () => {
  render({ ...data, migration_job: { id: "old-move", status: "completed" } });
  expect(container.querySelector('[aria-label="目录迁移进度"]')).toBeNull();
  expect(getJobStatus).not.toHaveBeenCalled();
  await choose("视频与音频存储目录", "E:\\draft");
  expect(getStorageDirectories).not.toHaveBeenCalled();
  expect(directory("视频与音频存储目录").value).toBe("E:\\draft");
});

it.each(["failed", "interrupted"])("keeps historical %s migration errors visible after restarting", (status) => {
  render({ ...data, migration_job: { id: "old-move", status, error_message: "迁移未完成" } });
  expect(container.querySelector('[aria-label="目录迁移进度"]')?.textContent).toContain("迁移未完成");
  expect(getJobStatus).not.toHaveBeenCalled();
  expect(container.querySelector("fieldset")!.disabled).toBe(false);
});

it("keeps legacy split directories until a parent is explicitly selected", async () => {
  render({ ...data, media_storage_root: null, video_library_dir: "E:\\old-videos", audio_cache_dir: "F:\\old-audio" });
  expect(directory("视频与音频存储目录").value).toBe("尚未选择目录");
  expect(container.textContent).toContain("E:\\old-videos");
  expect(container.textContent).toContain("F:\\old-audio");
  expect(save().disabled).toBe(true);
  await choose("视频与音频存储目录", "G:\\media");
  expect(container.textContent).toContain("G:\\media\\videos");
  expect(container.textContent).toContain("G:\\media\\audio");
  expect(save().disabled).toBe(false);
});

it("keeps the selection unchanged when the folder picker returns no path", async () => {
  await choose("视频与音频存储目录", null);
  expect(directory("视频与音频存储目录").value).toBe(data.media_storage_root);
  expect(save().disabled).toBe(true);
  expect(previewStorageMigration).not.toHaveBeenCalled();
  expect(startStorageMigration).not.toHaveBeenCalled();
});
