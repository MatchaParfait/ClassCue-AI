import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import * as api from "../api/client";
import type { AiSettings, AsrModel, StorageDirectories } from "../types";
import { connectExportBridge, deferred, exportBridge } from "../test/studyExportBridge";
import { UnsavedChangesProvider } from "../components/UnsavedChanges";
import { SettingsPage } from "./SettingsPage";

vi.mock("../api/client");
let host: HTMLDivElement, root: Root, client: QueryClient, router: ReturnType<typeof createMemoryRouter>;
let ai: AiSettings, models: AsrModel[], storage: StorageDirectories;
const onSaved = vi.fn();
beforeEach(() => {
  vi.resetAllMocks();
  sessionStorage.clear();
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  vi.spyOn(window, "scrollTo").mockImplementation(() => {});
  HTMLElement.prototype.scrollIntoView = vi.fn();
  ai = { provider: "openai_compatible", connection_id: "first", connection_name: "测试连接",
    base_url: "https://fixture.test/v1", model: "saved-model", output_tokens: 16384,
    token_parameter: "max_tokens", json_mode: false, timeout_seconds: 120, max_retries: 5, has_api_key: true,
    connections: [{ id: "first", name: "测试连接", model: "saved-model", base_url: "https://fixture.test/v1", has_api_key: true }] };
  models = [
    { id: "paraformer-large", name: "Paraformer", engine: "paraformer", selected: true, device: "gpu",
      cpu_runtime_ready: true, gpu_available: true, downloaded: true, cache_size_bytes: 100 },
    { id: "dolphin-small-cn", name: "Dolphin", engine: "dolphin", selected: false, device: "gpu",
      cpu_runtime_ready: true, gpu_available: true, downloaded: true, cache_size_bytes: 100 },
  ];
  storage = { library_id: "fixture", data_root: "D:/course", asr_storage_root: "D:/assets",
    media_storage_root: "D:/course", media_storage_bound: true, video_library_dir: "D:/course/videos",
    audio_cache_dir: "D:/course/audio", audio_cache_default_dir: "D:/course/audio", log_dir: "D:/logs",
    video_library_default_dir: "D:/course/videos", model_dir: "D:/assets/models", runtime_dir: "D:/assets/runtime",
    package_cache_dir: "D:/assets/cache", config_dir: "D:/config", active_asr_storage_root: "D:/assets",
    active_log_dir: "D:/logs", restart_required: false, busy: false, has_paused_jobs: false,
    delete_source_after_import: true, application_data: { root: null, database_dir: "D:/course", config_dir: "D:/config",
      database_bytes: 100, config_bytes: 100, migration: null } };
  vi.mocked(api.getAiSettings).mockImplementation(async () => ai);
  vi.mocked(api.saveAiSettings).mockImplementation(async settings => { ai = { ...settings, has_api_key: true }; return ai; });
  vi.mocked(api.getAsrModels).mockImplementation(async () => models);
  vi.mocked(api.getAsrModelStatus).mockImplementation(async id => models.find(model => model.id === id)!);
  vi.mocked(api.selectAsrModel).mockImplementation(async (id, _fireRed, paraformer, _qwen, dolphin) => {
    models = models.map(model => ({ ...model, selected: model.id === id,
      device: model.id === id ? paraformer ?? dolphin ?? model.device : model.device }));
  });
  vi.mocked(api.getStorageDirectories).mockImplementation(async () => storage);
  vi.mocked(api.saveStorageDirectories).mockImplementation(async values => { storage = { ...storage, ...values }; return storage; });
  vi.mocked(api.previewStorageMigration).mockResolvedValue({ plan_id: "storage-plan", files_total: 1, bytes_total: 100,
    sections: [], disks: [], warnings: [] });
  vi.mocked(api.previewApplicationData).mockResolvedValue({ plan_id: "app-plan", destination: "E:/new",
    database_dir: "E:/new/library", config_dir: "E:/new/config", files_total: 2, bytes_total: 200, free_bytes: 10000 });
  host = document.createElement("div"); document.body.append(host); root = createRoot(host);
  client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
});
afterEach(async () => {
  await act(async () => { root.unmount(); client.clear(); router.dispose(); });
  host.remove(); delete window.pywebview; sessionStorage.clear(); vi.restoreAllMocks();
});
async function mount(section: string) {
  router = createMemoryRouter([{ path: "*", element: <QueryClientProvider client={client}><UnsavedChangesProvider>
    <SettingsPage onConfigurationSaved={onSaved} />
  </UnsavedChangesProvider></QueryClientProvider> }], { initialEntries: [`/settings?section=${section}`] });
  await act(async () => root.render(<RouterProvider router={router} />));
  await settle(() => expect(host.querySelector(".settings-loading")).toBeNull());
}
async function settle(check: () => void) {
  await vi.waitFor(async () => { await act(async () => { await new Promise(resolve => setTimeout(resolve, 5)); }); check(); });
}
async function click(text: string) {
  const scope = document.querySelector(".unsaved-dialog") ?? document;
  const button = [...scope.querySelectorAll<HTMLButtonElement>("button")].find(item => item.textContent?.trim() === text)!;
  expect(button, text).toBeDefined(); await act(async () => button.click());
}
function input(label: string) {
  return host.querySelector<HTMLInputElement>(`input[aria-label="${label}"]`)
    ?? [...host.querySelectorAll("label")].find(item => item.textContent === label)!.querySelector<HTMLInputElement>("input")!;
}
const directory = (label: string) => host.querySelector<HTMLOutputElement>(`output[aria-label="${label}"]`)!;
async function change(label: string, value: string) {
  await act(async () => {
    const field = input(label);
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(field, value);
    field.dispatchEvent(new Event("input", { bubbles: true }));
  });
}
async function chooseDirectory(label: string, path: string) {
  vi.mocked(api.createPicker).mockResolvedValue("picker-settings");
  vi.mocked(api.pollPicker).mockResolvedValue(path);
  await act(async () => {
    host.querySelector<HTMLButtonElement>(`[aria-label="选择${label}"]`)!.click();
  });
  await settle(() => expect(directory(label).value).toBe(path));
}
async function leaveSettings() {
  await act(async () => { await router.navigate("/"); });
}
async function openSettings(section: string) {
  await act(async () => { await router.navigate(`/settings?section=${section}`); });
}
const paraformerCpu = () => host.querySelector<HTMLInputElement>('[data-model-id="paraformer-large"] input[value="cpu"]');
async function chooseParaformerCpu() {
  await settle(() => expect(paraformerCpu()?.disabled).toBe(false));
  await act(async () => paraformerCpu()!.click());
}
it("retains the AI draft across categories and retries a failed save only when leaving settings", async () => {
  await mount("ai"); await change("模型名称", "draft-model"); await change("API Key", "fixture-secret");
  await click("快捷键");
  expect(router.state.location.search).toBe("?section=shortcuts");
  expect(document.querySelector(".unsaved-dialog")).toBeNull();
  await click("AI 服务");
  expect(input("模型名称").value).toBe("draft-model");
  expect(input("API Key").value).toBe("fixture-secret");
  await click("快捷键"); await leaveSettings();
  vi.mocked(api.saveAiSettings).mockRejectedValueOnce(new Error("fixture save failure"));
  await click("保存并离开");
  expect(document.querySelector('.unsaved-dialog [role="alert"]')?.textContent).toContain("fixture save failure");
  expect(input("模型名称").value).toBe("draft-model"); expect(input("API Key").value).toBe("fixture-secret");
  await click("保存并离开");
  expect(router.state.location.pathname).toBe("/");
  expect(api.saveAiSettings).toHaveBeenLastCalledWith(expect.objectContaining({ model: "draft-model" }), { api_key: "fixture-secret" });
  expect(api.saveAiSettings).toHaveBeenCalledTimes(2); expect(onSaved).not.toHaveBeenCalled();
  await openSettings("ai"); expect(document.querySelector(".unsaved-dialog")).toBeNull();
});
it("discards AI edits without saving, including a newly created connection", async () => {
  await mount("ai"); await change("模型名称", "unsaved"); await click("存储与导入");
  expect(document.querySelector(".unsaved-dialog")).toBeNull();
  await leaveSettings(); await click("放弃修改");
  expect(router.state.location.pathname).toBe("/");
  expect(document.querySelector(".unsaved-dialog")).toBeNull();
  await openSettings("ai");
  expect(router.state.location.pathname).toBe("/settings");
  expect(router.state.location.search).toBe("?section=ai");
  expect(document.querySelector(".unsaved-dialog")).toBeNull();
  expect(input("模型名称").value).toBe("saved-model");
  await click("新增"); await click("快捷键");
  expect(document.querySelector(".unsaved-dialog")).toBeNull();
  await leaveSettings(); await click("放弃修改"); await openSettings("ai");
  expect(input("模型名称").value).toBe("saved-model");
  expect(api.saveAiSettings).not.toHaveBeenCalled(); expect(api.createAiConnection).not.toHaveBeenCalled();
});
it("guards ASR device changes and does not prompt again after saving", async () => {
  await mount("asr");
  await chooseParaformerCpu(); await click("快捷键");
  expect(document.querySelector(".unsaved-dialog")).toBeNull();
  await click("ASR 模型"); expect(paraformerCpu()?.checked).toBe(true);
  await click("快捷键"); await leaveSettings(); await click("放弃修改"); await openSettings("asr");
  expect(paraformerCpu()?.checked).toBe(false); expect(api.selectAsrModel).not.toHaveBeenCalled();
  await chooseParaformerCpu(); await click("快捷键"); await leaveSettings(); await click("保存并离开");
  expect(api.selectAsrModel).toHaveBeenCalledWith("paraformer-large", undefined, "cpu");
  expect(router.state.location.pathname).toBe("/"); expect(onSaved).not.toHaveBeenCalled();
  await openSettings("asr"); await leaveSettings(); expect(document.querySelector(".unsaved-dialog")).toBeNull();
});
it("saves ordinary storage preferences but requires a separate confirmation for moving files", async () => {
  await mount("storage"); await act(async () => {
    host.querySelector<HTMLInputElement>('.storage-import-options input[value="copy"]')!.click();
  });
  await click("ASR 模型");
  expect(document.querySelector(".unsaved-dialog")).toBeNull();
  await click("存储与导入");
  expect(host.querySelector<HTMLInputElement>('.storage-import-options input[value="copy"]')!.checked).toBe(true);
  await click("ASR 模型"); await leaveSettings(); await click("保存并离开");
  expect(api.saveStorageDirectories).toHaveBeenCalledWith(expect.objectContaining({ delete_source_after_import: false }));
  await openSettings("storage"); await chooseDirectory("视频与音频存储目录", "E:/new");
  await click("ASR 模型"); await leaveSettings(); await click("保存并离开");
  await settle(() => expect(router.state.location.search).toBe("?section=storage"));
  expect(host.querySelector('[aria-label="迁移确认"]')).not.toBeNull();
  expect(api.previewStorageMigration).toHaveBeenCalledTimes(1); expect(api.startStorageMigration).not.toHaveBeenCalled();
  expect(host.querySelector('[aria-label="迁移确认"]')!.closest("[hidden]")).toBeNull();
  await click("快捷键"); await leaveSettings(); await click("放弃修改"); await openSettings("storage");
  expect(directory("视频与音频存储目录").value).toBe("D:/course");
});
it("keeps the application data restart confirmation before any migration can begin", async () => {
  await mount("storage"); await chooseDirectory("应用数据目录", "E:/new");
  await click("ASR 模型"); await leaveSettings(); await click("保存并离开");
  await settle(() => expect(router.state.location.search).toBe("?section=storage"));
  await settle(() => expect(document.querySelector('[aria-labelledby="application-data-confirm-title"]')).not.toBeNull());
  expect(api.migrateApplicationData).not.toHaveBeenCalled();
  await click("取消"); await click("快捷键"); await leaveSettings(); await click("放弃修改"); await openSettings("storage");
  expect(directory("应用数据目录").value).toBe("尚未选择目录");
});
it("saves drafts from several categories together when leaving the settings page", async () => {
  await mount("storage");
  await act(async () => host.querySelector<HTMLInputElement>('.storage-import-options input[value="copy"]')!.click());
  await click("AI 服务"); await settle(() => expect(input("模型名称").value).toBe("saved-model"));
  await change("模型名称", "combined-model");
  await click("ASR 模型");
  await chooseParaformerCpu();
  await click("快捷键");
  expect(document.querySelector(".unsaved-dialog")).toBeNull();
  expect(api.saveStorageDirectories).not.toHaveBeenCalled();
  expect(api.saveAiSettings).not.toHaveBeenCalled();
  expect(api.selectAsrModel).not.toHaveBeenCalled();
  await leaveSettings();
  const description = document.querySelector("#unsaved-description")!.textContent;
  expect(description).toContain("存储与导入");
  expect(description).toContain("AI 服务连接");
  expect(description).toContain("ASR 模型与设备");
  await click("保存并离开");
  expect(router.state.location.pathname).toBe("/");
  expect(api.saveStorageDirectories).toHaveBeenCalledWith(expect.objectContaining({ delete_source_after_import: false }));
  expect(api.saveAiSettings).toHaveBeenCalledWith(expect.objectContaining({ model: "combined-model" }), undefined);
  expect(api.selectAsrModel).toHaveBeenCalledWith("paraformer-large", undefined, "cpu");
  expect(onSaved).not.toHaveBeenCalled();
});
it("returns to the responsible category when continuing to edit after a hidden draft fails validation", async () => {
  await mount("ai"); await change("模型名称", "draft-model");
  await click("快捷键"); await leaveSettings();
  vi.mocked(api.saveAiSettings).mockRejectedValueOnce(new Error("请检查 AI 连接"));
  await click("保存并离开");
  expect(router.state.location.search).toBe("?section=shortcuts");
  expect(document.querySelector(".unsaved-dialog")).not.toBeNull();
  await click("继续编辑");
  await settle(() => expect(router.state.location.search).toBe("?section=ai"));
  expect(input("模型名称").value).toBe("draft-model");
});
it.each(["direct", "leaving"] as const)("protects other category drafts before an application data restart through %s confirmation", async entry => {
  await mount("storage"); await chooseDirectory("应用数据目录", "E:/new");
  await click("ASR 模型");
  await chooseParaformerCpu();
  await click("AI 服务"); await settle(() => expect(input("模型名称").value).toBe("saved-model"));
  await change("模型名称", "draft-model");
  if (entry === "leaving") {
    await leaveSettings(); await click("保存并离开");
    await settle(() => expect(router.state.location.search).toBe("?section=storage"));
  } else {
    await click("存储与导入"); await click("检查迁移范围");
  }
  await settle(() => expect(document.querySelector('[aria-labelledby="application-data-confirm-title"]')).not.toBeNull());
  await click("迁移并立即重启");
  expect(document.querySelector("#unsaved-description")!.textContent).toContain("AI 服务连接");
  expect(document.querySelector("#unsaved-description")!.textContent).toContain("ASR 模型与设备");
  expect(document.querySelector("#unsaved-description")!.textContent).not.toContain("应用数据目录");
  expect(api.migrateApplicationData).not.toHaveBeenCalled();
  vi.mocked(api.previewApplicationData).mockResolvedValue({ plan_id: "refreshed-plan", destination: "E:/new",
    database_dir: "E:/new/library", config_dir: "E:/new/config", files_total: 3, bytes_total: 300, free_bytes: 10000 });
  await click("保存并离开");
  await settle(() => expect(api.previewApplicationData).toHaveBeenCalledTimes(2));
  expect(api.selectAsrModel).toHaveBeenCalledWith("paraformer-large", undefined, "cpu");
  expect(api.saveAiSettings).toHaveBeenCalledWith(expect.objectContaining({ model: "draft-model" }), undefined);
  expect(api.migrateApplicationData).not.toHaveBeenCalled();
  expect(document.querySelector(".unsaved-dialog")).toBeNull();
  await settle(() => expect(document.querySelector('[aria-labelledby="application-data-confirm-title"]')).not.toBeNull());
  vi.mocked(api.migrateApplicationData).mockResolvedValue({ id: "app-migration", status: "restarting" });
  await click("迁移并立即重启");
  await settle(() => expect(api.migrateApplicationData).toHaveBeenCalledWith({
    destination: "E:/new", library_id: "fixture", plan_id: "refreshed-plan",
  }));
  expect(document.querySelector(".unsaved-dialog")).toBeNull();
});
it("allows canceling or discarding other drafts while preserving the application data destination", async () => {
  await mount("storage"); await chooseDirectory("应用数据目录", "E:/new");
  await click("AI 服务"); await settle(() => expect(input("模型名称").value).toBe("saved-model"));
  await change("模型名称", "unsaved-model"); await click("存储与导入"); await click("检查迁移范围");
  await settle(() => expect(document.querySelector('[aria-labelledby="application-data-confirm-title"]')).not.toBeNull());
  await click("迁移并立即重启"); await click("继续编辑");
  expect(api.migrateApplicationData).not.toHaveBeenCalled();
  expect(api.saveAiSettings).not.toHaveBeenCalled();
  expect(input("模型名称").value).toBe("unsaved-model");
  expect(directory("应用数据目录").value).toBe("E:/new");
  await click("检查迁移范围");
  await settle(() => expect(document.querySelector('[aria-labelledby="application-data-confirm-title"]')).not.toBeNull());
  await click("迁移并立即重启"); await click("放弃修改");
  await settle(() => expect(api.previewApplicationData).toHaveBeenCalledTimes(3));
  expect(input("模型名称").value).toBe("saved-model");
  expect(directory("应用数据目录").value).toBe("E:/new");
  expect(api.saveAiSettings).not.toHaveBeenCalled();
  expect(api.migrateApplicationData).not.toHaveBeenCalled();
  expect(document.querySelector(".unsaved-dialog")).toBeNull();
  await settle(() => expect(document.querySelector('[aria-labelledby="application-data-confirm-title"]')).not.toBeNull());
});
it("prevents application data migration when another category fails to save", async () => {
  await mount("storage"); await chooseDirectory("应用数据目录", "E:/new");
  await click("AI 服务"); await settle(() => expect(input("模型名称").value).toBe("saved-model"));
  await change("模型名称", "draft-model"); await click("存储与导入"); await click("检查迁移范围");
  await settle(() => expect(document.querySelector('[aria-labelledby="application-data-confirm-title"]')).not.toBeNull());
  await click("迁移并立即重启");
  vi.mocked(api.saveAiSettings).mockRejectedValueOnce(new Error("fixture save failure"));
  await click("保存并离开");
  expect(document.querySelector('.unsaved-dialog [role="alert"]')?.textContent).toContain("fixture save failure");
  expect(api.migrateApplicationData).not.toHaveBeenCalled();
  expect(api.previewApplicationData).toHaveBeenCalledTimes(1);
  await click("继续编辑");
  await settle(() => expect(router.state.location.search).toBe("?section=ai"));
  await settle(() => expect(document.querySelector('[aria-labelledby="application-data-confirm-title"]')).toBeNull());
  expect(input("模型名称").value).toBe("draft-model");
});
it("requires other directory migration confirmation before restarting for application data", async () => {
  await mount("storage"); await chooseDirectory("应用数据目录", "E:/new");
  await chooseDirectory("视频与音频存储目录", "E:/media");
  await click("检查迁移范围");
  await settle(() => expect(document.querySelector('[aria-labelledby="application-data-confirm-title"]')).not.toBeNull());
  await click("迁移并立即重启"); await click("保存并离开");
  await settle(() => expect(document.querySelector(".unsaved-dialog")).toBeNull());
  await settle(() => expect(document.querySelector('[aria-labelledby="application-data-confirm-title"]')).toBeNull());
  expect(host.querySelector('[aria-label="迁移确认"]')).not.toBeNull();
  expect(api.previewStorageMigration).toHaveBeenCalledTimes(1);
  expect(api.startStorageMigration).not.toHaveBeenCalled();
  expect(api.migrateApplicationData).not.toHaveBeenCalled();
  expect(directory("应用数据目录").value).toBe("E:/new");
});

it("sets and restores the study package directory independently of storage migration, and reloads it on return", async () => {
  const native = exportBridge(); connectExportBridge(native);
  await mount("asr"); expect(native.get_study_export_directory).not.toHaveBeenCalled();
  await click("存储与导入");
  expect(host.textContent).toContain("默认使用当前项目数据目录下的 exports 文件夹");
  expect(host.textContent).toContain("彻底卸载前请先复制到项目外");
  expect(directory("当前学习包与 PPT PDF 导出目录").textContent?.trim()).toBe("D:/示例/ClassCue-AI/data/library/exports");
  await click("选择导出目录");
  expect(host.textContent).not.toContain("彻底卸载前请先复制到项目外");
  expect(directory("当前学习包与 PPT PDF 导出目录").textContent?.trim()).toBe("D:/示例/复习包");
  await click("ASR 模型"); await click("存储与导入");
  expect(directory("当前学习包与 PPT PDF 导出目录").textContent?.trim()).toBe("D:/示例/复习包");
  native.choose_study_export_directory.mockResolvedValueOnce({directory:"D:/示例/复习包", is_default:false, cancelled:true});
  await click("选择导出目录");
  expect(host.textContent).toContain("已取消选择，导出目录未更改");
  await click("恢复默认导出目录");
  expect(directory("当前学习包与 PPT PDF 导出目录").textContent?.trim()).toBe("D:/示例/ClassCue-AI/data/library/exports");
  expect(native.reset_study_export_directory).toHaveBeenCalledTimes(1);
  expect(api.saveStorageDirectories).not.toHaveBeenCalled();
  expect(api.startStorageMigration).not.toHaveBeenCalled();
});

it("keeps the browser honest, waits for the desktop bridge, and recovers from a failed directory read", async () => {
  await mount("storage");
  expect(host.textContent).toContain("网页版由浏览器决定下载位置");
  const choose = () => [...host.querySelectorAll<HTMLButtonElement>("button")].find(b => b.textContent?.trim() === "选择导出目录");
  expect(choose()).toBeUndefined();
  const native = exportBridge(), reading = deferred<{ directory: string; is_default: boolean }>();
  native.get_study_export_directory.mockReturnValueOnce(reading.promise);
  await act(async () => connectExportBridge(native));
  expect(choose()?.disabled).toBe(true);
  await act(async () => reading.reject(new Error("读取失败")));
  expect(host.querySelector("section[aria-labelledby=study-export-settings-title] [role=alert]")?.textContent).toContain("读取失败");
  await click("重新读取导出目录");
  expect(directory("当前学习包与 PPT PDF 导出目录").textContent?.trim()).toBe("D:/示例/ClassCue-AI/data/library/exports");
  expect(choose()?.disabled).toBe(false);
});
