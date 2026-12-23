import { useEffect, useRef, useState } from "react";
import { readDesktopAPI, useDesktopAPI, type DesktopAPI, type StudyExportAPI, type StudyExportSpec } from "./useDesktopAPI";

export const newStudyRequestId = () => Array.from(crypto.getRandomValues(new Uint8Array(16)),
  b => b.toString(16).padStart(2, "0")).join("");

const methods = ["get_study_export_directory", "choose_study_export_directory", "reset_study_export_directory",
  "save_study_export", "cancel_study_export", "open_study_export_folder"] as const;

function studyExportHost(api: DesktopAPI | null) {
  if (api) {
    if (methods.every(m => typeof api[m] === "function")) return { kind: "desktop" as const, api: api as StudyExportAPI };
    return { kind: "unavailable" as const, hint: "当前桌面版本不支持保存到学习包导出目录。请更新桌面应用后再试。" };
  }
  // In the Windows shell, WebView2 is visible before pywebview finishes injecting its methods.
  if (window.pywebview || (window as Window & { chrome?: { webview?: unknown } }).chrome?.webview)
    return { kind: "connecting" as const, hint: "正在连接桌面应用，连接后即可保存学习包。" };
  return { kind: "browser" as const };
}

export function useStudyExportHost() {
  const api = useDesktopAPI(), sawDesktop = useRef(false);
  const resolve = (current: DesktopAPI | null) => {
    const mode = studyExportHost(current);
    if (mode.kind !== "browser") sawDesktop.current = true;
    if (mode.kind === "browser" && sawDesktop.current) return { kind: "unavailable" as const,
      hint: "桌面连接已断开。请重新打开桌面应用后再导出。" };
    return mode;
  };
  return { host: resolve(api), current: () => resolve(readDesktopAPI()) };
}

export type StudyExportResult = { kind: "saved"; path: string; open: () => Promise<{ ok: true }> }
  | { kind: "download" } | { kind: "cancelled" };

interface ActiveSave {
  cancel: () => Promise<boolean>;
  cancellation?: Promise<boolean>;
}
const requestCancel = (task: ActiveSave) => task.cancellation ??= task.cancel();

export function useStudyExport() {
  const { host, current } = useStudyExportHost();
  const task = useRef<ActiveSave | null>(null);
  const [cancelNotice, setCancelNotice] = useState("");
  useEffect(() => () => {
    const active = task.current;
    task.current = null;
    if (active) void requestCancel(active).catch(() => {});
  }, []);

  const cancel = async () => {
    const active = task.current;
    if (!active || active.cancellation) return;
    setCancelNotice("正在请求取消导出…");
    try {
      const stopped = await requestCancel(active);
      if (task.current === active) setCancelNotice(stopped ? "正在结束已取消的导出…" : "导出可能已完成，正在确认结果…");
    } catch {
      if (task.current === active) setCancelNotice("未能确认取消，请等待本次导出结果。");
    }
  };

  const save = async (spec: StudyExportSpec, download: (signal: AbortSignal) => Promise<void>,
    stopDownload?: () => Promise<unknown>): Promise<StudyExportResult> => {
    if (task.current) throw new Error("上一次导出仍在进行中。");
    // Re-read after any async preflight. Pin this one transport for both save and cancel.
    const target = current();
    if (target.kind !== "desktop" && target.kind !== "browser") throw new Error(target.hint);
    const ctrl = new AbortController();
    const active: ActiveSave = { cancel: async () => {
      if (target.kind === "desktop") return (await target.api.cancel_study_export(spec.request_id)).cancelled === true;
      ctrl.abort();
      if (stopDownload) void stopDownload().catch(() => {});
      return true;
    } };
    task.current = active; setCancelNotice("");
    try {
      if (target.kind === "browser") {
        await download(ctrl.signal);
        return { kind: "download" }; // An anchor was clicked. Only the browser knows where (or if) it saved.
      }
      const result = await target.api.save_study_export(spec);
      if (typeof result?.path !== "string" || !result.path.trim() || typeof result.receipt !== "string" || !result.receipt.trim())
        throw new Error("没有收到完整的保存结果，请先检查导出目录再重试。");
      const { path, receipt } = result;
      return { kind: "saved", path, open: () => target.api.open_study_export_folder(receipt) };
    } catch (error) {
      // A failed RPC alone does not prove cancellation. An actual save receipt always wins a late cancel.
      if (await active.cancellation?.catch(() => false)) return { kind: "cancelled" };
      throw error;
    } finally {
      if (task.current === active) { task.current = null; setCancelNotice(""); }
    }
  };
  return { host, save, cancel, cancelNotice };
}
