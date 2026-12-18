import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, ArrowUpFromLine, Cable, Check, CheckCircle2, LoaderCircle, Pause, Play, RefreshCw, RotateCcw, Send, ShieldCheck, X } from "lucide-react";
import { getLibrary, getVideos } from "../api/client";
import { transferPost, transferStatus, type TransferSelection } from "../api/deviceTransfers";
import { useModalFocus } from "../hooks/useModalFocus";
import { AnimatedOverlay, AnimatedPopup } from "./Motion";
import { DeviceStudySyncTask } from "./DeviceStudySync";
import "../device-transfers.css";
import "../device-transfer-cream.css";

const stateLabels: Record<string, string> = {
  preparing: "正在准备", awaiting_confirmation: "等待接收确认", sending: "正在发送", paused: "已暂停",
  completed: "已完成", cancelled: "已取消", failed: "需要处理",
  partial: "部分完成",
};
function bytes(value: number) {
  return value < 1024 ** 2 ? `${Math.round(value / 1024)} KB` : `${(value / 1024 ** 2).toFixed(1)} MB`;
}
async function folderOptions() {
  const result: Array<{ id: number; label: string }> = [];
  const queue: Array<{ id?: number; prefix: string }> = [{ prefix: "" }];
  while (queue.length && result.length < 10000) {
    const next = queue.shift()!;
    const page = await getLibrary(next.id);
    for (const item of page.items) {
      if (item.type !== "folder" || !item.folder) continue;
      const label = `${next.prefix}${item.folder.name}`;
      result.push({ id: item.folder.id, label });
      queue.push({ id: item.folder.id, prefix: `${label} / ` });
    }
  }
  return result;
}

export default function DeviceTransferDialog({ libraryId, selection, returnFocus, onClose }: {
  libraryId: string; selection?: TransferSelection; returnFocus: HTMLElement | null; onClose: () => void;
}) {
  const dialog = useRef<HTMLDivElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  const submitting = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [deviceId, setDeviceId] = useState("");
  const [source, setSource] = useState("");
  const queryClient = useQueryClient();
  const status = useQuery({ queryKey: ["device-transfers", libraryId], queryFn: transferStatus, refetchInterval: 2000 });
  const folders = useQuery({ queryKey: ["device-transfer-folders", libraryId], queryFn: folderOptions });
  const videos = useQuery({ queryKey: ["device-transfer-videos", libraryId], queryFn: getVideos });
  const data = status.data;
  const selectedDevice = data?.devices.find(device => device.id === deviceId) ?? data?.devices[0];
  const close = () => { if (!submitting.current) onClose(); };
  useModalFocus(true, dialog, closeButton, close, undefined, returnFocus);
  const sendTasks = (data?.tasks ?? []).filter(task => task.direction === "send");
  const completed = (data?.sync_tasks ?? []).filter(task => task.state === "completed").map(task => task.id).join(",");
  useEffect(() => {
    if (!completed) return;
    for (const key of ["videos", "library", "library-status", "study", "settings", "device-transfer-folders", "device-transfer-videos"]) {
      void queryClient.invalidateQueries({ queryKey: [key] });
    }
  }, [completed, queryClient]);
  const act = async (operation: () => Promise<unknown>) => {
    if (submitting.current) return;
    submitting.current = true;
    setBusy(true);
    setError("");
    try { await operation(); await status.refetch(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : String(reason)); }
    finally { submitting.current = false; setBusy(false); }
  };
  const send = () => {
    if (!selectedDevice) return;
    const [kind, value] = source.split(":");
    const chosen = selection ?? (kind === "folder" ? { title: "", folderId: Number(value) } : { title: "", videoIds: [Number(value)] });
    void act(() => transferPost("/send", {
      device_id: selectedDevice.id, library_id: libraryId, folder_id: chosen.folderId ?? null, video_ids: chosen.videoIds ?? [],
    }));
  };
  const sync = (selected: boolean) => {
    if (!selectedDevice) return;
    const [kind, value] = source.split(":");
    const chosen = selected ? selection ?? (kind === "folder" ? { folderId: Number(value) } : { videoIds: [Number(value)] }) : undefined;
    void act(() => transferPost("/sync", {
      device_id: selectedDevice.id, library_id: libraryId, video_ids: chosen?.videoIds ?? [], folder_id: chosen?.folderId ?? null,
    }));
  };
  return createPortal(<AnimatedOverlay className="modal-backdrop device-transfer-backdrop"
    onClick={event => { event.stopPropagation(); if (event.target === event.currentTarget) close(); }}>
    <AnimatedPopup ref={dialog} className="device-transfer-dialog" role="dialog" aria-modal="true"
      aria-labelledby="device-transfer-title" tabIndex={-1}>
      <header className="device-transfer-heading"><Cable size={21} /><div><h2 id="device-transfer-title">连接平板</h2>
        <p>发送课程到平板，双向同步学习修改</p></div>
        <button ref={closeButton} className="icon-button" type="button" title="关闭" aria-label="关闭设备连接" disabled={busy} onClick={close}><X size={19} /></button>
      </header>
      <div className="device-transfer-content">
        <section className="device-connection">
          <div className="device-section-title"><h3>已连接设备</h3>
            <button className="text-button" disabled={busy} onClick={() => void act(() => transferPost("/discover"))}>
              <RefreshCw size={15} />刷新</button></div>
          {status.isLoading && <p className="device-note"><LoaderCircle size={16} className="spin" />正在查找设备…</p>}
          {data?.devices.length === 0 && <p className="device-note">连接数据线，在平板打开“连接电脑”，并将 USB 用途选为“文件传输”。</p>}
          {!!data?.devices.length && <div className="device-connection-row">
            <select aria-label="连接的平板" value={selectedDevice?.id ?? ""} disabled={busy} onChange={event => setDeviceId(event.target.value)}>
              {data.devices.map(device => <option key={device.id} value={device.id}>{device.name}</option>)}
            </select>
            {selectedDevice?.paired ? <><span className="device-paired"><ShieldCheck size={16} />已配对</span>
              <button className="text-button" disabled={busy || !selectedDevice.root_available}
                onClick={() => void act(() => transferPost("/pairings", { device_id: selectedDevice.id }))}>
                <RefreshCw size={14} />重新配对</button></>
              : <button className="secondary-button compact" disabled={busy || !selectedDevice?.root_available}
                onClick={() => void act(() => transferPost("/pairings", { device_id: selectedDevice?.id }))}><Cable size={15} />配对</button>}
          </div>}
          {selectedDevice?.message && <p className="device-note">{selectedDevice.message}</p>}
          {data?.pairings.map(pair => <div className="device-pairing" key={pair.id}>
            <div><strong>{pair.name}</strong><span>核对两端配对码</span></div><output>{pair.code}</output>
            <button className="secondary-button compact" disabled={busy || pair.confirmed}
              onClick={() => void act(() => transferPost(`/pairings/${pair.id}/confirm`))}>
              <Check size={15} />{pair.confirmed ? "等待平板确认" : "配对码一致"}</button>
          </div>)}
        </section>
        <section className="device-send-section">
          <div className="device-section-title"><h3>发送课程</h3><ArrowUpFromLine size={17} /></div>
          <div className="device-send-row">
            {selection ? <strong>{selection.title}</strong> : <select aria-label="要发送的课程" value={source} disabled={busy}
              onChange={event => setSource(event.target.value)}>
              <option value="">选择文件夹或视频</option>
              {!!folders.data?.length && <optgroup label="课程文件夹">{folders.data.map(folder =>
                <option key={folder.id} value={`folder:${folder.id}`}>{folder.label}</option>)}</optgroup>}
              {!!videos.data?.length && <optgroup label="单个视频">{videos.data.map(video =>
                <option key={video.id} value={`video:${video.id}`}>{video.display_name || video.filename}</option>)}</optgroup>}
            </select>}
            <button className="primary-button compact" disabled={busy || !selectedDevice?.paired || !selectedDevice.foreground || (!selection && !source)}
              onClick={send}>{busy ? <LoaderCircle className="spin" size={15} /> : <Send size={15} />}发送到平板</button>
          </div>
        </section>
        <section aria-label="学习修改同步">
          <div className="device-section-title"><h3>学习修改同步</h3>
            <button className="text-button" disabled={busy || !selectedDevice?.paired || !selectedDevice.foreground}
              onClick={() => sync(false)}><RefreshCw size={15} />同步已关联视频</button></div>
          <div className="device-send-row"><span className="device-note">考点与考题</span>
            <button className="secondary-button compact"
              disabled={busy || !selectedDevice?.paired || !selectedDevice.foreground || (!selection && !source)}
              onClick={() => sync(true)}><RefreshCw size={15} />关联并同步所选</button></div>
          {!data?.sync_tasks?.length && <p className="device-note">尚无同步记录</p>}
          {data?.sync_tasks?.map(task => <DeviceStudySyncTask key={`${task.id}:${JSON.stringify(task.preview)}`} task={task} busy={busy}
            execute={(id, action, choices) => void act(() => transferPost(`/sync/${id}/${action}`, { library_id: libraryId, ...(choices ? { choices } : {}) }))} />)}
        </section>
        {(error || status.error || folders.error || videos.error || data?.error) && <p className="field-error device-note" role="alert"><AlertCircle size={16} />
          {error || (status.error ?? folders.error ?? videos.error)?.message || data?.error}</p>}
        <section className="device-tasks">
          <div className="device-section-title"><h3>发送记录</h3><ArrowUpFromLine size={17} /></div>
          {data && !sendTasks.length && <p className="device-note">尚无发送记录</p>}
          {sendTasks.map(task => {
            const terminal = ["completed", "partial", "cancelled", "failed"].includes(task.state);
            const progress = Math.min(100, task.transferred_bytes / Math.max(1, task.total_bytes) * 100);
            const failedCount = task.results.filter(result => result.state === "failed").length;
            const displayState = task.state === "completed" && failedCount ? "partial" : task.state;
            return <article className="device-task" key={task.id} data-transfer-state={displayState}>
              <div className="device-task-heading"><div><ArrowUpFromLine size={16} />
                <strong>{task.title}</strong></div><span>{stateLabels[displayState] ?? displayState}</span></div>
              <p className="device-task-meta">{task.peer_name} · {task.video_count} 个视频 · {terminal
                ? `已传送 ${bytes(task.transferred_bytes)} 视频`
                : `${bytes(task.transferred_bytes)} / ${bytes(task.total_bytes)}`}</p>
              {!terminal && <progress max={100} value={progress} aria-label={`${task.title}传输进度`} />}
              {task.error && <p className="device-note">{task.error}</p>}
              {!!task.results.length && <details className="device-results">
                {/* Register the native disclosure with useModalFocus, including when it is the last control. */}
                <summary tabIndex={0}>{task.results.length} 项结果{failedCount ? ` · ${failedCount} 项失败` : ""}</summary>
                {task.results.map(result => <p key={result.id} className={result.state === "failed" ? "field-error" : ""}>
                  {result.state === "failed" ? <AlertCircle size={14} /> : <CheckCircle2 size={14} />}{result.name}：{result.message}
                </p>)}</details>}
              {!terminal && <div className="device-task-actions">
                {task.state === "sending" && <button className="text-button" disabled={busy}
                  onClick={() => void act(() => transferPost(`/tasks/${task.id}/pause`, { library_id: libraryId }))}><Pause size={14} />暂停</button>}
                {task.state === "paused" && <button className="text-button" disabled={busy}
                  onClick={() => void act(() => transferPost(`/tasks/${task.id}/resume`, { library_id: libraryId }))}><Play size={14} />继续</button>}
                <button className="text-button" disabled={busy} onClick={() => void act(() => transferPost(`/tasks/${task.id}/cancel`, { library_id: libraryId }))}><X size={14} />取消传输</button>
              </div>}
              {(failedCount > 0 || task.state === "failed") && <div className="device-task-actions">
                <button className="text-button" disabled={busy} onClick={() => void act(() => transferPost(`/tasks/${task.id}/retry`, { library_id: libraryId }))}>
                  <RotateCcw size={14} />重新发送失败项
                </button>
              </div>}
            </article>;
          })}
        </section>
      </div>
    </AnimatedPopup>
  </AnimatedOverlay>, document.body);
}
