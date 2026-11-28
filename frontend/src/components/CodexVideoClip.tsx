import { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useQuery } from "@tanstack/react-query";
import { Copy, ExternalLink, LoaderCircle, MessageSquare, Pencil, RotateCcw, X } from "lucide-react";
import { getCodexClipDiscussions, openSavedCodexClip } from "../api/codexBridge";
import { previewClip, shareClip, type ClipPreview } from "../api/clipDiscussion";
import { useDesktopAPI } from "../hooks/useDesktopAPI";
import { useModalFocus } from "../hooks/useModalFocus";
import { formatTime } from "../utils";
import "./CodexVideoClip.css";
import { formatClipTime, type ClipRange } from "./ClipRangeSelector";

function createdTime(value?: string) {
  if (!value) return "";
  const iso = value.replace(" ", "T");
  const date = new Date(/(?:Z|[+-]\d\d:\d\d)$/i.test(iso) ? iso : `${iso}Z`);
  return Number.isFinite(date.getTime()) ? date.toLocaleString("zh-CN", { hour12: false }) : "";
}

export function CodexVideoClip({ videoId, libraryId, title, durationMs, getCurrentTimeMs, range, onRangeChange }: {
  videoId: number; libraryId: string; title: string; durationMs: number; getCurrentTimeMs: () => number;
  range: ClipRange | null; onRangeChange: (range: ClipRange | null) => void;
}) {
  const desktop = useDesktopAPI();
  const [previewing, setPreviewing] = useState(false);
  const limitMs = Number.isFinite(durationMs) ? Math.floor(durationMs) : 0;
  useEffect(() => {
    if (!desktop || !range) return;
    if (limitMs < 1) {
      setPreviewing(false);
      onRangeChange(null);
    } else if (range.endMs > limitMs) {
      onRangeChange({ startMs: Math.min(range.startMs, limitMs - 1), endMs: limitMs });
    }
  }, [desktop, range, limitMs, onRangeChange]);
  if (!desktop) return null;
  return <div className="codex-clip-tools">
    {!range ? <button type="button" className="secondary-button compact" disabled={limitMs < 1} onClick={() => {
      const now = getCurrentTimeMs();
      const endMs = Math.max(1, Math.min(limitMs, Math.round(Number.isFinite(now) && now > 0 ? now : 60_000)));
      onRangeChange({ startMs: Math.max(0, endMs - 60_000), endMs });
    }}><MessageSquare size={15} />讲解片段</button> : <>
      <output className="codex-clip-time" aria-label="已选讲解片段">{formatClipTime(range.startMs)} – {formatClipTime(range.endMs)}</output>
      <button type="button" className="secondary-button compact" aria-haspopup="dialog"
        onClick={() => setPreviewing(true)}><MessageSquare size={15} />预览片段</button>
      <button type="button" className="icon-button" aria-label="取消片段选择" title="取消片段选择"
        onClick={() => { setPreviewing(false); onRangeChange(null); }}><X size={15} /></button>
    </>}
    {range && previewing && <CodexClipDialog key={`${range.startMs}:${range.endMs}`} videoId={videoId} libraryId={libraryId} title={title}
      durationMs={durationMs} range={range} autoPreview onEditRange={() => setPreviewing(false)}
      onClose={() => setPreviewing(false)} />}
  </div>;
}

export function CodexClipDialog({ videoId, libraryId, title, durationMs, range, autoPreview = false, onEditRange, onClose }: {
  videoId: number; libraryId: string; title: string; durationMs: number; range: ClipRange;
  autoPreview?: boolean; onEditRange?: () => void; onClose: () => void;
}) {
  const id = useId();
  const dialog = useRef<HTMLElement>(null);
  const initial = useRef<HTMLButtonElement>(null);
  const busyRef = useRef(false);
  const [operation, setOperation] = useState<"preview" | "copy" | "open" | null>(null);
  const busy = operation !== null;
  const [preview, setPreview] = useState<ClipPreview | null>(null);
  const [selected, setSelected] = useState<number[]>([]);
  const [instruction, setInstruction] = useState("");
  const [copyStatus, setCopyStatus] = useState<"copied" | "manual" | null>(null);
  const [failedImages, setFailedImages] = useState<number[]>([]);
  const [error, setError] = useState("");
  const historyKey = ["codex-video-clips", libraryId, videoId];
  const history = useQuery({ queryKey: historyKey, queryFn: () => getCodexClipDiscussions(videoId), retry: false });
  useModalFocus(true, dialog, initial, () => { if (!busyRef.current) onClose(); });
  const { startMs, endMs } = range;
  const validRange = Number.isInteger(startMs) && Number.isInteger(endMs) && startMs >= 0 && startMs < endMs && endMs <= durationMs;
  const resetInstruction = () => { setInstruction(""); setCopyStatus(null); };
  const run = async (kind: NonNullable<typeof operation>, action: () => Promise<void>) => {
    if (busyRef.current) return;
    busyRef.current = true; setOperation(kind); setError("");
    try { await action(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "片段准备失败，请重试"); }
    finally {
      busyRef.current = false; setOperation(null);
    }
  };
  const selectedImageFailed = selected.some(value => failedImages.includes(value));
  const canCopy = !busy && Boolean(preview) && validRange && selected.length <= 23 && !selectedImageFailed;
  const copy = () => void run("copy", async () => {
    if (!preview) return;
    const text = instruction || (await shareClip({
      video_id: videoId, start_ms: preview.start_ms, end_ms: preview.end_ms,
      fingerprint: preview.fingerprint, slide_ids: selected,
    })).instruction;
    setInstruction(text);
    try {
      await navigator.clipboard.writeText(text);
      setCopyStatus("copied");
    } catch {
      setCopyStatus("manual");
    }
  });
  const operationLabel = operation === "preview" ? "正在读取片段…"
    : operation === "open" ? "正在打开历史讨论…" : "正在准备讲解指令…";
  const readPreview = () => {
    if (!validRange) return;
    void run("preview", async () => {
      setPreview(null); setSelected([]); setFailedImages([]); resetInstruction();
      const value = await previewClip({ video_id: videoId, start_ms: startMs, end_ms: endMs });
      setPreview(value); setSelected(value.images.map(image => image.slide_id));
    });
  };
  useEffect(() => { if (autoPreview) readPreview(); }, []);
  const head = preview?.subtitles.slice(0, Math.min(2, Math.ceil(preview.subtitles.length / 2))) ?? [];
  const tail = preview?.subtitles.slice(-2).filter(item => !head.some(first => first.id === item.id)) ?? [];
  return createPortal(<div className="modal-backdrop codex-clip-backdrop" onClick={event => {
    if (event.target === event.currentTarget && !busyRef.current) onClose();
  }}>
    <section ref={dialog} className="codex-clip-dialog" role="dialog" aria-modal="true" aria-busy={busy} aria-labelledby={`${id}-title`} tabIndex={-1}>
      <header className="dialog-heading">
        <MessageSquare size={20} />
        <div><h2 id={`${id}-title`}>讲解视频片段</h2><p>{title}</p></div>
        <button className="icon-button" type="button" aria-label="关闭片段讲解" title="关闭" disabled={busy} onClick={onClose}><X size={18} /></button>
      </header>
      <div className="codex-clip-content">
        <div className="codex-clip-range">
          <span>原视频时间 · 总长 {formatTime(durationMs)}</span>
          <output aria-label="已选讲解片段">{formatClipTime(startMs)} – {formatClipTime(endMs)}</output>
          {onEditRange && <button type="button" className="text-button compact" disabled={busy}
            onClick={onEditRange}><Pencil size={14} />调整片段</button>}
        </div>
        {!validRange && <p className="field-error" role="alert">片段范围不可用，请返回进度条重新选择。</p>}
        <div className="codex-clip-preview-action">
          <button ref={initial} className="secondary-button compact" type="button" disabled={busy || !validRange} onClick={readPreview}>
            {operation === "preview" ? <LoaderCircle size={15} className="spin" /> : <RotateCcw size={15} />}
            {operation === "preview" ? "正在读取片段…" : "预览片段"}</button>
          {preview && <span>{preview.subtitles.length} 条字幕 · {selected.length} 张精选 PPT</span>}
        </div>
        {busy && <p className="codex-clip-progress" role="status"><LoaderCircle className="spin" size={15} />{operationLabel}</p>}
        {preview && <>
          <section className="codex-clip-subtitles" aria-label="选区两端的教师原话">
            <div><strong>起始 · {formatClipTime(startMs)}</strong>
              {head.map(item => <p key={item.id}>{item.text}</p>)}</div>
            {head.length + tail.length < preview.subtitles.length &&
              <span className="codex-clip-gap" aria-label="已省略中间字幕">…</span>}
            <div><strong>结束 · {formatClipTime(endMs)}</strong>
              {tail.map(item => <p key={item.id}>{item.text}</p>)}</div>
          </section>
          <section className="codex-clip-slides" aria-label="片段精选 PPT">
            <h3>精选 PPT</h3>
            {preview.images.length ? <div className="codex-clip-images">{preview.images.map((image, index) =>
              <label key={image.slide_id}>
                <img src={image.image_url} alt={`精选 PPT ${index + 1}`} loading="lazy"
                  onError={() => setFailedImages(values => values.includes(image.slide_id) ? values : [...values, image.slide_id])} />
                <span><input type="checkbox" checked={selected.includes(image.slide_id)} disabled={busy} onChange={event => {
                  setSelected(values => event.target.checked ? [...values, image.slide_id] : values.filter(value => value !== image.slide_id));
                  resetInstruction();
                }} />图片 {index + 1} · {formatTime(image.time_instances[0].visible_from_ms)}</span>
                {failedImages.includes(image.slide_id) && <span className="field-error">图片读取失败</span>}
              </label>)}</div> : <p>此范围没有精选 PPT，可仅用字幕讲解。</p>}
          </section>
          {selected.length > 23 && <p className="field-error" role="alert">一次最多 23 张 PPT，请取消部分图片。</p>}
          {selectedImageFailed && <p className="field-error" role="alert">所选图片读取失败，请取消选择后继续，或重新预览重试。</p>}
        </>}
        {error && <p className="field-error" role="alert">{error}</p>}
        {copyStatus === "copied" && <p className="codex-clip-result" role="status">
          已复制，粘贴到 Codex 或 DeepSeek Harness 后发送。
        </p>}
        {copyStatus === "manual" && <label className="codex-clip-result">
          未能访问剪贴板，请手动复制下方指令。
          <textarea readOnly value={instruction} onFocus={event => event.currentTarget.select()} />
        </label>}
        {Boolean(history.data?.length) && <details className="codex-clip-history"><summary>片段讨论记录（{history.data!.length}）</summary>
          <ul>{history.data!.map((entry, index) => <li key={entry.request_id}><button className="text-button compact" type="button" disabled={busy}
            aria-label={`打开片段讨论 ${history.data!.length - index}：${formatTime(entry.start_ms ?? 0)} – ${formatTime(entry.end_ms ?? 0)}`}
            onClick={() => void run("open", async () => {
              await openSavedCodexClip(entry.request_id);
            })}>
            <ExternalLink size={14} />讨论 {history.data!.length - index} · {formatTime(entry.start_ms ?? 0)} – {formatTime(entry.end_ms ?? 0)}
          </button><small>{entry.image_count ?? 0} 张 PPT{createdTime(entry.created_at) && ` · ${createdTime(entry.created_at)}`}</small></li>)}</ul>
        </details>}
        {history.isPending && <p className="codex-clip-progress" role="status">正在读取讨论记录…</p>}
        {history.error && <div className="field-error" role="alert">讨论记录读取失败：{history.error.message}
          <button className="text-button compact" type="button" disabled={busy} onClick={() => void history.refetch()}>
            <RotateCcw size={14} />重试读取记录</button></div>}
      </div>
      <footer>
        <button className="primary-button compact" type="button"
          disabled={!canCopy} onClick={copy}>
          {operation === "copy" ? <LoaderCircle size={16} className="spin" /> : <Copy size={16} />}
          复制讲解指令</button>
      </footer>
    </section>
  </div>, document.body);
}
