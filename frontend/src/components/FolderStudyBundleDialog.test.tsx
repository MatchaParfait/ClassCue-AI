import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import * as api from "../api/studyBundles";
import type { Entry } from "../api/studyBundles";
import { connectExportBridge, deferred, exportBridge } from "../test/studyExportBridge";
import FolderStudyBundleDialog from "./FolderStudyBundleDialog";

vi.mock("../api/studyBundles");
const scope = { library_id: "receiver", folder_id: 5 };
const ready = (id: number): Entry => ({ entry_id: "v" + id, group: ["一章"], name: "第" + id + "讲", reason: "",
  status: "ready", inner_version: 1, video_id: id, video_name: "改名的原片", package_hash: "h" + id });
const emptyPage = { total:0, offset:0, page_size:50, items:[] };
const receive = (entries: Entry[]) => ({ ...scope, token: "token", bundle_hash: "hash", entries,
  receiver: { unpaired:emptyPage, invalid_registration:emptyPage, unverifiable_package_entries:0 } });
const file = new File(["ordinary fixture"], "课程.studybundle");
let root: Root, host: HTMLDivElement, client: QueryClient;
const close = vi.fn();
beforeEach(async () => {
  vi.resetAllMocks();
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  host = document.createElement("div"); document.body.append(host);
  root = createRoot(host);
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  await act(async () => root.render(<QueryClientProvider client={client}><MemoryRouter>
    <FolderStudyBundleDialog folderId={scope.folder_id} libraryId={scope.library_id} folderName="课程夹"
      returnFocus={null} onClose={close} />
  </MemoryRouter></QueryClientProvider>));
});
afterEach(() => { act(() => root.unmount()); client.clear(); host.remove(); delete window.pywebview; });
const button = (name: string) => [...document.querySelectorAll<HTMLButtonElement>("button")].find(b => b.textContent === name)!;
const click = async (name: string) => { await act(async () => button(name).click()); };
async function pick(selected = file) {
  const input = document.querySelector<HTMLInputElement>('input[type="file"]')!;
  Object.defineProperty(input, "files", { configurable:true, value:[selected] });
  await act(async () => input.dispatchEvent(new Event("change", { bubbles:true })));
}

it("defaults to no partial export and a new prescan requires fresh consent", async () => {
  const plan = { ...scope, plan_hash:"f", entries: [
    { ...ready(1), status:"available" as const }, { ...ready(2), status:"omitted" as const, reason:"含手动题，已跳过整条视频" }] };
  vi.mocked(api.previewExport).mockResolvedValue(plan);
  expect(button("下载学习包").disabled).toBe(true);
  await click("预检导出");
  expect(document.body.textContent).toContain("可导出 1 · 不可导出 1");
  expect(document.body.textContent).toContain("含手动题");
  expect(button("下载学习包").disabled).toBe(true);
  await act(async () => document.querySelector<HTMLInputElement>('input[type="checkbox"]')!.click());
  await click("下载学习包");
  expect(api.downloadExport).toHaveBeenCalledWith(plan, true, "课程夹", expect.any(AbortSignal), expect.any(String));
  await click("预检导出");
  expect(button("下载学习包").disabled).toBe(true);
});

it("presents exact matches, conflicts and unsupported entries without writing during preview", async () => {
  vi.mocked(api.previewImport).mockResolvedValue(receive([
    ready(1), { ...ready(2), status:"conflict", reason:"原有字幕" },
    { ...ready(3), status:"unmatched" }, { ...ready(4), status:"unsupported", inner_version:2 }]));
  await click("导入到本文件夹"); await pick();
  expect(api.previewImport).toHaveBeenCalledWith(scope, file, expect.any(AbortSignal), expect.any(String));
  expect(api.applyEntry).not.toHaveBeenCalled();
  expect(document.body.textContent).toContain("未匹配 1");
  expect(document.body.textContent).toContain("内包 v2");
  expect(document.querySelector('a[href="/batch-process"]')).toBeNull();
  expect(document.body.textContent).toContain("请在 ClassCue-AI 桌面应用中打开「导入文件夹」");
  expect(document.body.textContent).toContain("仅导入");
  vi.mocked(api.applyEntry).mockResolvedValue({ entry_id:"v1", video_id:1, status:"imported" });
  await click("导入已匹配项");
  expect(api.applyEntry).toHaveBeenCalledTimes(1);
  expect(document.body.textContent).toContain("导入成功 1");
});

it("keeps the registered-media picker in browsers and enables the new-media shortcut only in the desktop app", async () => {
  await click("导入到本文件夹");
  expect(document.querySelector('input[type="file"][accept*=".studybundle"]')).not.toBeNull();
  expect(document.querySelector('a[href="/batch-process"]')).toBeNull();
  try {
    vi.stubGlobal("pywebview", { api: Object.fromEntries(
      ["describe", "respond", "retry", "set_hotkey", "set_close_behavior"].map(name => [name, vi.fn()])
    ) });
    await act(async () => window.dispatchEvent(new Event("pywebviewready")));
    expect(document.querySelector('a[href="/batch-process"]')?.textContent).toBe("前往导入文件夹");
  } finally {
    vi.unstubAllGlobals();
  }
});

it("stops after the in-flight entry then resumes using the exact original file", async () => {
  vi.mocked(api.previewImport).mockResolvedValueOnce(receive([ready(1), ready(2)])).mockResolvedValueOnce(
    receive([{ ...ready(1), status:"already" }, ready(2)]));
  await click("导入到本文件夹"); await pick();
  let resolve!: (v: Awaited<ReturnType<typeof api.applyEntry>>) => void;
  vi.mocked(api.applyEntry).mockImplementationOnce(() => new Promise(done => { resolve = done; }));
  await click("导入已匹配项");
  expect(document.body.textContent).toContain("正在导入 1");
  await click("取消剩余条目");
  expect(document.body.textContent).toContain("这一条可能完成");
  await act(async () => resolve({ entry_id:"v1", video_id:1, status:"imported" }));
  expect(api.applyEntry).toHaveBeenCalledTimes(1);
  expect(document.body.textContent).toContain("已停止后续导入");
  await click("重新扫描");
  expect(document.body.textContent).toContain("已导入 1");
  vi.mocked(api.applyEntry).mockResolvedValueOnce({ entry_id:"v2", video_id:2, status:"imported" });
  await click("导入已匹配项");
  expect(vi.mocked(api.applyEntry).mock.calls.map(c => c[1].entry_id)).toEqual(["v1","v2"]);
});

it("keeps rows independent if one changed since preview", async () => {
  vi.mocked(api.previewImport).mockResolvedValue(receive([ready(1), ready(2)]));
  vi.mocked(api.applyEntry).mockRejectedValueOnce(new Error("视频库已变化"))
    .mockResolvedValueOnce({ entry_id:"v2", video_id:2, status:"imported" });
  await click("导入到本文件夹"); await pick(); await click("导入已匹配项");
  expect(document.body.textContent).toContain("视频库已变化");
  expect(document.body.textContent).toContain("需重新扫描 1");
  expect(document.body.textContent).toContain("导入成功 1");
  expect(button("导入已匹配项").disabled).toBe(true);
});

it("does not apply a stale library or folder response or send empty files", async () => {
  await click("导入到本文件夹"); await pick(new File([], "empty.studybundle"));
  expect(api.previewImport).not.toHaveBeenCalled();
  vi.mocked(api.previewImport).mockResolvedValueOnce({ ...receive([ready(1)]), folder_id:42 });
  await pick();
  expect(document.body.textContent).toContain("文件夹已改变");
  expect(button("导入已匹配项").disabled).toBe(true);
});

it("separates receiver-only registrations, pages the entire list and never infers identity for omitted items", async () => {
  const plan = { ...receive([{ ...ready(1), name:"同名课程", status:"unmatched" as const }, { ...ready(2), status:"omitted" as const }]),
    receiver: {
      unpaired:{ total:3, offset:0, page_size:2, items:[{video_id:3, group:["另一章"], name:"同名课程"},
        {video_id:4, group:["另一章"], name:"本地课二"}] },
      invalid_registration:{ total:1, offset:0, page_size:2, items:[{video_id:7,group:[],name:"旧记录"}] },
      unverifiable_package_entries:1,
    } };
  vi.mocked(api.previewImport).mockResolvedValue(plan);
  vi.mocked(api.receiverPage).mockResolvedValue({total:3,offset:2,page_size:2,items:[{video_id:5,group:["子章"],name:"本地课三"}]});
  await click("导入到本文件夹"); await pick();
  expect(document.body.textContent).toContain("包内未匹配 1 · 接收夹未配对 3");
  expect(document.body.textContent).toContain("不按名称猜测");
  expect(document.body.textContent).toContain("接收夹登记指纹无效（1）");
  const missing = [...document.querySelectorAll("details")].find(d => d.querySelector("summary")!.textContent === "包内找不到目标的条目（1）")!;
  const extra = [...document.querySelectorAll("details")].find(d => d.querySelector("summary")!.textContent === "接收夹未配对的已登记原片（3）")!;
  await act(async () => { missing.querySelector("summary")!.click(); extra.querySelector("summary")!.click(); });
  expect(missing.open && extra.open).toBe(true);
  expect(missing.textContent).toContain("一章 › 同名课程");
  expect(extra.textContent).toContain("另一章 › 同名课程");
  await click("下一页");
  expect(api.receiverPage).toHaveBeenCalledWith(plan,"unpaired",2,expect.any(AbortSignal));
  expect(document.body.textContent).toContain("子章 › 本地课三");
  expect(button("上一页").disabled).toBe(false);
  expect(api.applyEntry).not.toHaveBeenCalled();
});

it("labels verified metadata conflicts, unverified files and repeated entries separately from missing matches", async () => {
  vi.mocked(api.previewImport).mockResolvedValue(receive([
    { ...ready(1),status:"metadata_conflict",reason:"整文件 SHA-256 相同，登记时长不同" },
    { ...ready(2),status:"unverified",reason:"未能验证原片" }, { ...ready(3),status:"duplicate" },
  ]));
  await click("导入到本文件夹"); await pick();
  expect(document.body.textContent).toContain("元数据冲突 1");
  expect(document.body.textContent).toContain("原片未能验证 1");
  expect(document.body.textContent).toContain("包内重复 1");
  expect(document.body.textContent).toContain("包内未匹配 0 · 接收夹未配对 0");
  expect(button("导入已匹配项").disabled).toBe(true);
});

it("cancels a pending prescan by exact scope and token, aborts the HTTP request, and retries with a fresh token", async () => {
  vi.mocked(api.previewExport).mockImplementationOnce((_scope,signal) => new Promise((_resolve,reject) =>
    signal.addEventListener("abort",() => reject(new Error("aborted")))));
  vi.mocked(api.cancelScan).mockResolvedValue({ stopping:true });
  await click("预检导出");
  const [, signal, first] = vi.mocked(api.previewExport).mock.calls[0];
  await click("取消本次校验");
  expect(api.cancelScan).toHaveBeenCalledWith(scope,first);
  expect(signal.aborted).toBe(true);
  expect(document.body.textContent).toContain("服务器可能仍在完成当前一条读取");
  vi.mocked(api.previewExport).mockResolvedValueOnce({ ...scope,plan_hash:"h",entries:[] });
  await click("预检导出");
  expect(vi.mocked(api.previewExport).mock.calls[1][2]).not.toBe(first);
});

it("also requests the server stop when the dialog closes during receiver verification", async () => {
  vi.mocked(api.previewImport).mockImplementationOnce((_scope,_file,signal) => new Promise((_resolve,reject) =>
    signal.addEventListener("abort",() => reject(new Error("aborted")))));
  vi.mocked(api.cancelScan).mockResolvedValue({ stopping:true });
  await click("导入到本文件夹"); await pick(); await click("关闭");
  const [, , signal, id] = vi.mocked(api.previewImport).mock.calls[0];
  expect(api.cancelScan).toHaveBeenCalledWith(scope,id); expect(signal.aborted).toBe(true);
  expect(close).toHaveBeenCalledTimes(1); expect(api.applyEntry).not.toHaveBeenCalled();
});

const folderPlan = { ...scope, plan_hash: "p".repeat(64), entries: [
  { ...ready(1), status: "available" as const }, { ...ready(2), status: "omitted" as const, reason: "有题目" }] };

it("saves the consented folder once; a late cancel keeps the actual receipt rather than reporting cancellation", async () => {
  const native = exportBridge(), saving = deferred<{ path: string; receipt: string }>(), stop = deferred<{ cancelled: boolean }>();
  native.save_study_export.mockReturnValueOnce(saving.promise);
  native.cancel_study_export.mockReturnValueOnce(stop.promise);
  await act(async () => connectExportBridge(native));
  vi.mocked(api.previewExport).mockResolvedValue(folderPlan);
  await click("预检导出");
  expect(button("保存学习包").disabled).toBe(true);
  await act(async () => document.querySelector<HTMLInputElement>("input[type=checkbox]")!.click());
  await act(async () => { button("保存学习包").click(); button("保存学习包").click(); });
  const spec = native.save_study_export.mock.calls[0][0], previewId = vi.mocked(api.previewExport).mock.calls[0][2];
  expect(native.save_study_export).toHaveBeenCalledTimes(1);
  expect(spec).toEqual({ kind: "folder", ...scope, request_id: expect.stringMatching(/^[a-f0-9]{32}$/),
    filename_stem: "课程夹", plan_hash: folderPlan.plan_hash, allow_partial: true });
  expect(spec.request_id).not.toBe(previewId);
  await click("取消本次导出");
  await act(async () => document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
  expect(close).not.toHaveBeenCalled();
  expect(native.cancel_study_export.mock.calls).toEqual([[spec.request_id]]);
  expect(api.cancelScan).not.toHaveBeenCalled();
  await act(async () => stop.resolve({ cancelled: false }));
  expect(document.body.textContent).toContain("正在确认结果");
  expect(button("保存学习包").disabled).toBe(true);
  const path = "E:/示例/课程夹 (3).studybundle";
  await act(async () => saving.resolve({ path, receipt: "receipt-final" }));
  const link = document.querySelector<HTMLButtonElement>('button[aria-label^="打开导出位置："]')!;
  expect(link.textContent?.trim()).toBe(path);
  await act(async () => link.click());
  expect(native.open_study_export_folder.mock.calls).toEqual([["receipt-final"]]);
  expect(api.downloadExport).not.toHaveBeenCalled();
  expect(document.body.textContent).not.toContain("已取消本次导出");
});

it("shows an error, never a success link, if a desktop bundle save fails or returns no receipt", async () => {
  const native = exportBridge();
  native.save_study_export.mockRejectedValueOnce(new Error("空间不足")).mockResolvedValueOnce({path:"D:/示例/包.studybundle",receipt:""});
  await act(async () => connectExportBridge(native));
  vi.mocked(api.previewExport).mockResolvedValue({ ...folderPlan, entries: [folderPlan.entries[0]] });
  await click("预检导出"); await click("保存学习包");
  expect(document.body.textContent).toContain("空间不足");
  expect(button("保存学习包").disabled).toBe(true);
  await click("预检导出"); await click("保存学习包");
  expect(document.body.textContent).toContain("没有收到完整的保存结果");
  expect(document.querySelector('[aria-label^="打开导出位置："]')).toBeNull();
  expect(api.downloadExport).not.toHaveBeenCalled();
});

it("aborts a browser download by its own scan ID and issues no desktop receipt", async () => {
  vi.mocked(api.previewExport).mockResolvedValue({ ...folderPlan, entries: [folderPlan.entries[0]] });
  vi.mocked(api.downloadExport).mockImplementationOnce((_p,_a,_n,signal) => new Promise((_ok,fail) =>
    signal.addEventListener("abort", () => fail(new Error("aborted")))));
  vi.mocked(api.cancelScan).mockResolvedValue({ stopping: true });
  await click("预检导出"); await click("下载学习包"); await click("取消本次导出");
  const [, , , signal, id] = vi.mocked(api.downloadExport).mock.calls[0];
  expect(signal.aborted).toBe(true);
  expect(vi.mocked(api.cancelScan).mock.calls).toEqual([[scope, id]]);
  expect(document.body.textContent).toContain("已取消本次导出");
  expect(document.body.textContent).not.toContain("已向浏览器请求下载");
  expect(document.querySelector('[aria-label^="打开导出位置："]')).toBeNull();
});

it("repeated browser exports request two downloads with the same suggested name, never an invented numbered path", async () => {
  const original = await vi.importActual<typeof api>("../api/studyBundles");
  vi.mocked(api.downloadExport).mockImplementation(original.downloadExport);
  vi.mocked(api.previewExport).mockResolvedValue({ ...folderPlan, entries: [folderPlan.entries[0]] });
  const blob = new Blob(["sample package"]), names: string[] = [];
  const makeUrl = vi.fn(() => "blob:fixture");
  const fetch = vi.fn().mockResolvedValue({ ok: true, blob: async () => blob });
  vi.stubGlobal("fetch", fetch);
  vi.stubGlobal("URL", class extends URL { static createObjectURL = makeUrl; static revokeObjectURL = vi.fn(); });
  const anchor = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    names.push(this.download);
  });
  try {
    await click("预检导出"); await click("下载学习包"); await click("下载学习包");
    expect(names).toEqual(["课程夹.studybundle", "课程夹.studybundle"]);
    expect(makeUrl.mock.calls).toEqual([[blob], [blob]]);
    const ids = fetch.mock.calls.map(([, init]) => JSON.parse(init.body).scan_id);
    expect(ids[0]).not.toBe(ids[1]);
    expect(document.body.textContent).toContain("保存位置由浏览器决定");
    expect(document.body.textContent).not.toContain("已保存学习包");
    expect(document.querySelector('[aria-label^="打开导出位置："]')).toBeNull();
  } finally { anchor.mockRestore(); vi.unstubAllGlobals(); }
});
