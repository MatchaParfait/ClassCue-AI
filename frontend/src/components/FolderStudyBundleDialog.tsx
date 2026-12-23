import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Link } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { PackageOpen, X } from "lucide-react";
import { applyEntry, cancelScan, downloadExport, previewExport, previewImport, type Entry, type ExportPlan, type ImportPlan,
  type Scope, type Status } from "../api/studyBundles";
import { useCanImportLocalVideo } from "../hooks/useDesktopAPI";
import { newStudyRequestId, useStudyExport, type StudyExportResult } from "../hooks/useStudyExport";
import { StudyExportFeedback } from "./StudyExportFeedback";
import { useModalFocus } from "../hooks/useModalFocus";
import { AnimatedOverlay, AnimatedPopup } from "./Motion";
import { BundleReceiverInventory } from "./BundleReceiverInventory";
import "../study-share-cream.css";
import "../folder-bundle.css";

const labels: Record<Status, string> = {
  available: "可导出", omitted: "发送方未导出", ready: "待导入", imported: "导入成功", already: "已导入",
  unmatched: "未匹配", conflict: "已有个人结果", blocked: "任务占用", unsupported: "不支持", invalid: "损坏或不支持",
  metadata_conflict: "元数据冲突", unverified: "原片未能验证", duplicate: "包内重复",
  importing: "正在导入", failed: "需重新扫描",
};
type ActiveScan = { id: string; ctrl: AbortController; scope: Scope };
const newScan = (scope: Scope): ActiveScan => ({
  id: newStudyRequestId(),
  ctrl: new AbortController(), scope,
});
function abortScan(ref: { current: ActiveScan | undefined }) {
  const scan = ref.current;
  if (!scan) return;
  ref.current = undefined;
  // Best effort HTTP stop in addition to the disconnected-request watcher in the server.
  void Promise.resolve(cancelScan(scan.scope, scan.id)).catch(() => {});
  scan.ctrl.abort();
}
const message = (e: unknown) => e instanceof Error ? e.message : String(e);

export default function FolderStudyBundleDialog({ libraryId, folderId, folderName, returnFocus, onClose }: {
  libraryId: string; folderId: number; folderName: string; returnFocus: HTMLElement | null; onClose: () => void;
}) {
  const scope = { library_id: libraryId, folder_id: folderId };
  const ref = useRef<HTMLDivElement>(null), closeRef = useRef<HTMLButtonElement>(null), picker = useRef<HTMLInputElement>(null);
  const alive = useRef(true), busy = useRef(false), stopping = useRef(false), importing = useRef(false);
  const request = useRef<ActiveScan>(), saving = useRef(false);
  const { host, save, cancel, cancelNotice } = useStudyExport();
  const unavailable = host.kind === "connecting" || host.kind === "unavailable";
  const [exportResult, setExportResult] = useState<StudyExportResult | null>(null);
  const client = useQueryClient();
  const desktop = useCanImportLocalVideo();
  const [mode, setMode] = useState<"export" | "import">("export");
  const [phase, setPhase] = useState("idle");
  const [file, setFile] = useState<File | null>(null);
  const [out, setOut] = useState<ExportPlan | null>(null), [incoming, setIncoming] = useState<ImportPlan | null>(null);
  const [entries, setEntries] = useState<Entry[]>([]);
  const [partial, setPartial] = useState(false);
  const [error, setError] = useState(""), [notice, setNotice] = useState("");
  const stop = () => { stopping.current = true; setNotice("将停止后续条目。正在导入的这一条可能完成，已成功的条目会保留。"); };
  const stopScan = () => {
    abortScan(request);
    setNotice("已请求取消这次校验，不会开始导入。服务器可能仍在完成当前一条读取；待它结束后再试。");
  };
  const close = () => {
    if (saving.current) return; // Keep the receipt visible if a cancellation races with the final write.
    if (importing.current) stop(); else { abortScan(request); onClose(); }
  };
  useModalFocus(true, ref, closeRef, close, undefined, returnFocus);
  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; stopping.current = true; abortScan(request); };
  }, []);
  const reset = () => { setExportResult(null); setOut(null); setIncoming(null); setEntries([]); setPartial(false); setError(""); setNotice(""); };
  const finish = () => { busy.current = false; if (alive.current) setPhase("idle"); };
  const scan = async (selected?: File) => {
    if (busy.current) return;
    reset();
    if (mode === "import" && (!selected || !selected.size || selected.size > 96 * 1024 * 1024)) {
      setError("请选择非空且不超过 96 MiB 的 .studybundle 文件"); return;
    }
    busy.current = true;
    const task = newScan(scope); request.current = task; const { ctrl } = task;
    setPhase("scan");
    try {
      const result = mode === "export" ? await previewExport(scope, ctrl.signal, task.id) : await previewImport(scope, selected!, ctrl.signal, task.id);
      if (!alive.current || ctrl.signal.aborted) return;
      if (result.library_id !== libraryId || result.folder_id !== folderId) throw new Error("当前视频库或文件夹已改变，请重新打开");
      if ("plan_hash" in result) setOut(result); else setIncoming(result);
      setEntries(result.entries);
      if (!result.entries.length) setNotice("本文件夹及子文件夹没有可分享的视频。");
    } catch (e) { if (alive.current && !ctrl.signal.aborted) setError(message(e)); }
    finally { if (request.current === task) request.current = undefined; finish(); }
  };
  const omitted = entries.some(e => e.status === "omitted");
  const send = async () => {
    if (!out || busy.current || (omitted && !partial) || !entries.some(e => e.status === "available")) return;
    busy.current = true; saving.current = true; setPhase("download"); setError(""); setNotice(""); setExportResult(null);
    const id = newStudyRequestId();
    try {
      const result = await save({ kind: "folder", request_id: id, library_id: out.library_id, folder_id: out.folder_id,
        plan_hash: out.plan_hash, allow_partial: partial, filename_stem: folderName || "课程" },
        signal => downloadExport(out, partial, folderName, signal, id), () => cancelScan(scope, id));
      if (alive.current) setExportResult(result);
    } catch (e) {
      if (alive.current) { setError(message(e)); setOut(null); setPartial(false); }
    } finally { saving.current = false; finish(); }
  };
  const patchRow = (id: string, patch: Partial<Entry>) => {
    if (alive.current) setEntries(old => old.map(row => row.entry_id === id ? { ...row, ...patch } : row));
  };
  const receive = async () => {
    if (!incoming || busy.current) return;
    busy.current = true; importing.current = true; stopping.current = false;
    setPhase("import"); setNotice(""); setError("");
    let done = 0, failed = 0;
    try {
      for (const row of entries.filter(e => e.status === "ready")) {
        if (stopping.current || !alive.current) break;
        patchRow(row.entry_id, { status: "importing" });
        try {
          const result = await applyEntry(incoming, row);
          patchRow(row.entry_id, { status: result.status, reason: "" });
          done++;
          for (const key of [["study", "video"], ["study", "subtitles"], ["study", "markers"], ["study", "analysis-runs"],
            ["process", "options"], ["process", "video"]]) void client.invalidateQueries({ queryKey: [...key, result.video_id] });
        } catch (e) {
          failed++;
          patchRow(row.entry_id, { status: "failed", reason: message(e) + "；请重新扫描确认实际状态。" });
        }
      }
    } finally {
      if (done || failed) for (const queryKey of [["videos"], ["library"], ["library-status"], ["settings", "recall-schemes"]]) {
        void client.invalidateQueries({ queryKey });
      }
      if (alive.current) setNotice(`${stopping.current ? "已停止后续导入" : "本轮结束"}：${done} 条已确认，${failed} 条需重新扫描。已成功的条目不会回滚。`);
      importing.current = false; finish();
    }
  };
  const working = phase !== "idle";
  const statusLabel = (status: Status) => mode === "export" && status === "omitted" ? "不可导出" : labels[status];
  const counts = new Map<Status, number>();
  for (const row of entries) counts.set(row.status, (counts.get(row.status) || 0) + 1);
  return createPortal(<AnimatedOverlay className="modal-backdrop study-share-backdrop bundle-backdrop" onClick={e => {
    if (e.target === e.currentTarget) close();
  }}>
    <AnimatedPopup ref={ref} className="study-share-dialog bundle-dialog" role="dialog" aria-modal="true" aria-labelledby="bundle-title" tabIndex={-1}>
      <div className="study-share-heading"><PackageOpen size={22} /><h2 id="bundle-title">文件夹学习包</h2>
        <button ref={closeRef} className="icon-button" type="button" aria-label="关闭文件夹学习包" disabled={phase === "download"} onClick={close}><X size={18} /></button>
      </div>
      <div className="bundle-body">
        <p>所选文件夹：<strong>{folderName}</strong>（含子文件夹）</p>
        <div className="bundle-modes" role="group" aria-label="学习包操作">
          {([["export", "导出本文件夹"], ["import", "导入到本文件夹"]] as const).map(([value, name]) =>
            <button type="button" key={value} className="secondary-button compact" aria-pressed={value === mode} disabled={working}
              onClick={() => { if (value !== mode) { reset(); setMode(value); } }}>{name}</button>)}
        </div>
        {mode === "export" ? <>
          <p>只分享已完成的字幕和考点。不含视频、PPT、题目、书签或学习进度；含题目的视频会整条列为不可导出，包括在普通考点上另加了题干、题图或解答的视频。</p>
          {host.kind === "desktop" && <p>保存位置可在「设置 → 存储与导入 → 学习包导出目录」更改。</p>}
          <button className="secondary-button compact" type="button" disabled={working} onClick={() => void scan()}>预检导出</button>
        </> : <>
          <p>只在此文件夹内按原片完整内容（SHA-256）配对；改名也能匹配，同名不代表同一视频。不会覆盖个人结果。</p>
          <button type="button" className="secondary-button compact" disabled={working} onClick={() => picker.current?.click()}>选择文件夹学习包</button>{" "}
          <span>{file?.name}</span>
          <input ref={picker} type="file" accept=".studybundle" hidden aria-label="文件夹学习包文件" onChange={e => {
            const value = e.currentTarget.files?.[0]; e.currentTarget.value = "";
            if (value) { setFile(value); void scan(value); }
          }} />
          <p>原片尚未登记？{!desktop ? "请在 ClassCue-AI 桌面应用中打开「导入文件夹」" : working ? "导入文件夹" : <Link to="/batch-process" onClick={onClose}>前往导入文件夹</Link>}，选择「仅导入」（不运行 ASR 或 AI），再从相应的库文件夹重新扫描。是否保留磁盘原文件取决于设置中的「本机视频导入方式」。原片若已在其他库文件夹，重复导入不会搬移它；请改选它所在的文件夹，或手动移入目标文件夹后再扫描。</p>
        </>}
        {phase === "scan" && <p role="status">正在校验学习包和本地原片，请稍候…</p>}
        {phase === "download" && <p role="status">正在复验并生成学习包…</p>}
        {entries.length > 0 && <p className="bundle-totals" aria-label="状态汇总">共 {entries.length} 条 · {
          [...counts].map(([state, count]) => `${statusLabel(state)} ${count}`).join(" · ")
        }</p>}
        {incoming && <BundleReceiverInventory key={incoming.token} plan={incoming} />}
        {entries.length > 0 && <ul className="bundle-entries" aria-label="逐条学习包结果">
          {entries.map(row => <li key={row.entry_id}>
            <div><strong>{[...row.group, row.name].join(" › ")}</strong><span className="bundle-badge">{statusLabel(row.status)}</span></div>
            {row.video_name && <small>本地视频：{row.video_name}</small>}
            {row.inner_version != null && <small>内包 v{row.inner_version}</small>}
            {row.reason && <p>{row.reason}</p>}
          </li>)}
        </ul>}
        {out && omitted && <label className="bundle-consent"><input type="checkbox" checked={partial} disabled={working}
          onChange={e => setPartial(e.target.checked)} />仅导出可用项（跳过项及原因会写入清单）</label>}
        {mode === "export" && unavailable && <p role="status">{host.hint}</p>}
        {cancelNotice && <p role="status">{cancelNotice}</p>}
        {exportResult && <StudyExportFeedback result={exportResult} />}
        {error && <p role="alert" className="field-error">{error}</p>}
        {notice && <p role="status">{notice}</p>}
      </div>
      <div className="study-share-actions">
        {phase === "download" && <button type="button" className="secondary-button" disabled={!!cancelNotice} onClick={() => void cancel()}>取消本次导出</button>}
        {phase === "scan" && <button type="button" className="secondary-button" onClick={stopScan}>取消本次校验</button>}
        {phase === "import" ? <button type="button" className="secondary-button" onClick={stop}>取消剩余条目</button>
          : <button type="button" className="secondary-button" disabled={phase === "download"} onClick={close}>关闭</button>}
        {mode === "export" ? <button type="button" className="primary-button"
          disabled={working || unavailable || !out || !entries.some(e => e.status === "available") || (omitted && !partial)} onClick={() => void send()}>{host.kind === "browser" ? "下载学习包" : "保存学习包"}</button>
          : <>{file && <button className="secondary-button" type="button" disabled={working} onClick={() => void scan(file)}>重新扫描</button>}
            <button type="button" className="primary-button" disabled={working || !incoming || !entries.some(e => e.status === "ready")}
              onClick={() => void receive()}>导入已匹配项</button></>}
      </div>
    </AnimatedPopup>
  </AnimatedOverlay>, document.body);
}
