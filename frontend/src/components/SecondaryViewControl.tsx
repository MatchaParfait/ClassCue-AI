import { useEffect, useId, useRef, useState, type ComponentProps } from "react";
import { ArrowLeftRight, Check, LoaderCircle, SlidersHorizontal, Trash2, Undo2 } from "lucide-react";
import {
  acknowledgeVideoImport, createPicker, getSecondaryView, importSecondaryView, listVideoImports,
  pollPicker, removeSecondaryView, resolveSecondaryViewImport, SecondaryImportExpired, SecondaryImportFailed, SecondaryImportPending,
  setSecondaryViewAudio, setSecondaryViewOffset, startSecondaryAlignment, uploadSecondaryView,
  type SecondarySetting, type VideoImportState,
} from "../api/client";
import { localImportNotice, useLocalImportMode } from "./LocalImportNotice";
import { useDesktopAPI } from "../hooks/useDesktopAPI";
import { readAutoAlignSecondary } from "../secondaryViewPreferences";
import type { SecondaryView } from "../types";
import { AnimatePresence, AnimatedPopup } from "./Motion";
import { SecondaryAlignmentControl, useSecondaryAlignment } from "./SecondaryAlignmentControl";

interface Props {
  videoId: number;
  demo: boolean;
  secondary: SecondaryView | null;
  active: boolean;
  switching: boolean;
  onChange: (view: SecondaryView | null) => void;
  onSwitch: () => void;
  onBeforeRemove?: () => void;
  onRemoved?: () => void;
  onSaveSetting?: (id: number, change: SecondarySetting) => Promise<SecondaryView>;
}

export function SecondaryViewControl({ videoId, demo, secondary, active, switching, onChange, onSwitch,
  onBeforeRemove, onRemoved, onSaveSetting }: Props) {
  const id = useId();
  const desktop = useDesktopAPI();
  const localPicker = !demo && !secondary && Boolean(desktop);
  const SwitchButton = localPicker ? LocalSecondaryImportButton : "button";
  const containerRef = useRef<HTMLDivElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const alive = useRef(false);
  const videoIdRef = useRef(videoId);
  videoIdRef.current = videoId;
  const onChangeRef = useRef(onChange);
  onChangeRef.current = onChange;
  const busyRef = useRef(false);
  const [transfer, setTransfer] = useState<{ videoId: number; controller: AbortController; cancelling: boolean } | null>(null);
  const [pending, setPending] = useState<SecondaryImportPending | null>(null);
  const [receipts, setReceipts] = useState<{ videoId: number; ids: string[] } | null>(null);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(!demo);
  const [open, setOpen] = useState(false);
  const [offset, setOffset] = useState("0");
  const [error, setError] = useState<string | null>(null);
  const alignment = useSecondaryAlignment({ videoId, secondary, onChange });

  useEffect(() => {
    alive.current = true;
    let cancelled = false;
    setPending(null);
    setReceipts(null);
    setError(null);
    setLoading(!demo);
    if (!demo) {
      void (async () => {
        const initialView = getSecondaryView(videoId).then(view => {
          if (!cancelled) onChangeRef.current(view);
          return true;
        }).catch(failure => {
          if (!cancelled) setError(message(failure));
          return false;
        });
        const states = await listVideoImports(videoId);
        const loaded = await initialView;
        if (cancelled) return;
        const { recovery, terminal } = secondaryImportRecovery(states);
        setPending(recovery);
        if (recovery) {
          setError(recovery.message);
          setOpen(true);
        }
        if (terminal.length) {
          try {
            // A recovered receipt describes the binding at import time. Read it again after listing.
            const view = await getSecondaryView(videoId);
            if (cancelled) return;
            onChangeRef.current(view);
          } catch (failure) {
            if (!cancelled) {
              setPending(recovery ?? new SecondaryImportPending(terminal[0].id, false));
              setOpen(true);
            }
            throw failure;
          }
          setReceipts({ videoId, ids: terminal.map(state => state.id) });
          const notice = secondaryImportNotice(recovery, terminal);
          if (notice || !loaded) {
            setError(notice);
            if (notice) setOpen(true);
          }
        }
      })().catch(failure => {
        if (!cancelled) setError(message(failure));
      }).finally(() => { if (!cancelled) setLoading(false); });
    }
    return () => { cancelled = true; alive.current = false; };
  }, [videoId, demo]);

  useEffect(() => {
    if (!demo && receipts?.videoId === videoId) {
      for (const id of receipts.ids) void acknowledgeVideoImport(id).catch(() => {});
    }
  }, [receipts, videoId, demo]);

  useEffect(() => { setOffset(String((secondary?.offset_ms ?? 0) / 1000)); }, [secondary?.offset_ms]);
  useEffect(() => {
    if (!open) return;
    const outside = (event: PointerEvent) => {
      if (!containerRef.current?.contains(event.target as Node)) setOpen(false);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") { setOpen(false); buttonRef.current?.focus(); }
    };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);

  const run = async (operation: () => Promise<void>) => {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError(null);
    try { await operation(); }
    catch (failure) {
      if (alive.current && videoIdRef.current === videoId) {
        if (failure instanceof SecondaryImportPending) setPending(failure);
        if (failure instanceof SecondaryImportFailed) {
          setPending(null);
          setReceipts({ videoId, ids: [failure.operationId] });
        }
        if (failure instanceof SecondaryImportExpired) {
          const view = await getSecondaryView(videoId).then(view => ({ view })).catch(() => null);
          if (!alive.current || videoIdRef.current !== videoId) return;
          setPending(view ? null : new SecondaryImportPending(failure.operationId, false));
          if (view) onChangeRef.current(view.view);
        }
        setError(message(failure));
        setOpen(true);
      }
    }
    finally { busyRef.current = false; if (alive.current) setBusy(false); }
  };
  const offsetMs = Math.round(Number(offset) * 1000);
  const validOffset = offset.trim() !== "" && Number.isSafeInteger(offsetMs);
  const offsetChanged = !validOffset || offsetMs !== (secondary?.offset_ms ?? 0);
  const label = secondary ? active ? "切换到主视角" : "切换到副视角" : "导入副视角";
  const showImported = async (imported: Awaited<ReturnType<typeof importSecondaryView>>) => {
    const isCurrent = () => alive.current && videoIdRef.current === videoId;
    let view: SecondaryView | null = imported.secondary_view;
    if (imported.recovered && imported.operationId) {
      try {
        view = await getSecondaryView(videoId);
      } catch {
        throw new SecondaryImportPending(imported.operationId, false);
      }
    }
    if (isCurrent()) {
      onChangeRef.current(view);
      setOpen(true);
      setPending(null);
      if (imported.operationId) setReceipts({ videoId, ids: [imported.operationId] });
      if (imported.video.storage_warning) setError(imported.video.storage_warning);
    }
    if (view?.video_id !== imported.secondary_view.video_id || !readAutoAlignSecondary()) return;
    try {
      const started = await startSecondaryAlignment(videoId, view);
      if (isCurrent()) {
        onChangeRef.current({ ...view, alignment_job_id: started.job_id });
      }
    } catch (failure) {
      if (isCurrent()) {
        setError([imported.video.storage_warning, `副视角已导入，自动对齐未启动：${message(failure)}`].filter(Boolean).join("；"));
      }
    }
  };

  const importSource = async (submit: (signal: AbortSignal) => ReturnType<typeof importSecondaryView>) => {
    const controller = new AbortController();
    setTransfer({ videoId, controller, cancelling: false });
    try {
      await showImported(await submit(controller.signal));
    } finally {
      if (alive.current) setTransfer(current => current?.controller === controller ? null : current);
    }
  };

  const checkPendingImport = async (cancel = false) => {
    if (!pending) return;
    const isCurrent = () => alive.current && videoIdRef.current === videoId;
    let notice: string | null = null;
    let expired = false;
    try {
      await resolveSecondaryViewImport(pending.operationId, {
        cleanup: pending.cleanup, cancel, wait: false,
      });
    } catch (failure) {
      if (!(failure instanceof SecondaryImportExpired || failure instanceof SecondaryImportFailed)) throw failure;
      expired = failure instanceof SecondaryImportExpired;
      notice = failure.message;
    }
    const states = await listVideoImports(videoId);
    const view = await getSecondaryView(videoId);
    if (isCurrent()) {
      const { recovery, terminal } = secondaryImportRecovery(states.filter(state => state.id !== pending.operationId));
      onChangeRef.current(view);
      setPending(recovery);
      const ids = terminal.map(state => state.id);
      if (!expired) ids.push(pending.operationId);
      setReceipts({ videoId, ids });
      setError(secondaryImportNotice(recovery, terminal, notice));
    }
  };

  const canImport = !demo && !loading && !busy && !switching && !secondary && !pending;
  return <div ref={containerRef} className="secondary-view-control">
    <input ref={fileRef} type="file" hidden accept=".mp4,.mov,.mkv,.avi" aria-label="选择副视角视频"
      onChange={event => {
        const file = event.currentTarget.files?.[0];
        event.currentTarget.value = "";
        if (!file || !canImport) return;
        void run(async () => {
          await importSource(signal => uploadSecondaryView(videoId, file, signal));
        });
      }} />
    <SwitchButton className={`secondary-view-button secondary-view-switch${active ? " is-active" : ""}`} type="button"
      aria-label={label} aria-pressed={active} aria-description={!demo && !secondary && !desktop ? "浏览器上传会保留电脑上的原文件。" : undefined}
      title={demo ? "演示模式暂不支持导入副视角" : secondary ? label : "浏览器上传会保留电脑上的原文件。"}
      disabled={demo || loading || busy || switching || (!secondary && pending !== null)}
      onClick={() => {
        setError(null);
        if (secondary) onSwitch();
        else if (desktop) void run(async () => {
          const path = await pollPicker(await createPicker("file"), 15 * 60_000);
          if (path && alive.current && videoIdRef.current === videoId) {
            await importSource(signal => importSecondaryView(videoId, path, signal));
          }
        });
        else fileRef.current?.click();
      }}>
      {busy || loading || switching ? <LoaderCircle className="spin" size={13} /> : <ArrowLeftRight size={14} />}
      {!localPicker && <span>{secondary ? "切换视角" : demo ? "添加副视角" : "添加副视角 · 保留原片"}</span>}
    </SwitchButton>
    {transfer?.videoId === videoId && <button className="secondary-view-button" type="button" disabled={transfer.cancelling} onClick={() => {
      setTransfer({ ...transfer, cancelling: true });
      transfer.controller.abort();
    }}>{transfer.cancelling ? "正在取消" : "取消副视角导入"}</button>}
    {(secondary || error || pending) && <button ref={buttonRef} className={`secondary-view-button secondary-view-settings${open ? " is-active" : ""}`}
      type="button" title="副视角设置" aria-label="副视角设置" aria-expanded={open} aria-controls={id}
      onClick={() => setOpen(value => !value)}><SlidersHorizontal size={13} /></button>}
    <AnimatePresence>{open && <AnimatedPopup id={id} className="secondary-view-popover" role="group" aria-label="副视角设置">
      {secondary && <>
        <strong className="secondary-view-filename" title={secondary.filename}>{secondary.filename}</strong>
        <div className="secondary-view-sync">
          <form onSubmit={event => {
            event.preventDefault();
            if (!validOffset || busy || switching) return;
            void run(async () => {
              const view = await (onSaveSetting
                ? onSaveSetting(secondary.video_id, { kind: "secondary_offset", previous: secondary.offset_ms, next: offsetMs })
                : setSecondaryViewOffset(videoId, offsetMs));
              if (alive.current) onChangeRef.current(view);
            });
          }}>
            <div className="secondary-view-offset-heading">
              <label htmlFor={`${id}-offset`}>时间偏移（秒）</label>
              {offsetChanged && <span id={`${id}-offset-draft`}>未保存</span>}
            </div>
            <div className="secondary-view-offset">
              <input id={`${id}-offset`} type="number" step="0.1" value={offset} aria-label="副视角时间偏移（秒）"
                aria-describedby={offsetChanged ? `${id}-offset-draft ${id}-offset-saved` : `${id}-offset-saved`}
                disabled={busy || switching} onChange={event => setOffset(event.target.value)} />
              <button className="secondary-view-button secondary-view-save" type="submit" aria-label="保存时间偏移" title="保存时间偏移"
                disabled={!validOffset || busy || switching || !offsetChanged}><Check size={15} /></button>
              {offsetChanged && <button type="button" className="secondary-view-button secondary-view-save"
                aria-label="恢复未保存的时间偏移" title="恢复未保存的时间偏移" disabled={busy || switching}
                onClick={() => setOffset(String(secondary.offset_ms / 1000))}><Undo2 size={14} /></button>}
            </div>
          </form>
          <div className="secondary-view-saved-offset" id={`${id}-offset-saved`}>
            <strong>已保存偏移</strong>
            <span className="secondary-view-mapping">副视角时间 = 主视频时间 {secondary.offset_ms < 0 ? "-" : "+"} {Math.abs(secondary.offset_ms) / 1000} 秒</span>
          </div>
          <SecondaryAlignmentControl alignment={alignment}
            disabled={demo || busy || switching || loading || !validOffset || offsetChanged}
            onStart={() => setError(null)}
          />
        </div>
        <label className="secondary-view-audio-option">
          <input type="checkbox" checked={Boolean(secondary.use_primary_audio)} disabled={busy || switching}
            onChange={event => {
              const enabled = event.target.checked;
              void run(async () => {
                const view = await (onSaveSetting
                  ? onSaveSetting(secondary.video_id, { kind: "secondary_audio",
                    previous: Boolean(secondary.use_primary_audio), next: enabled })
                  : setSecondaryViewAudio(videoId, enabled));
                if (alive.current && videoIdRef.current === videoId) onChangeRef.current(view);
              });
            }} />
          <span>使用主视频音频</span>
        </label>
        <button className="secondary-view-remove" type="button" aria-label="删除副视角" title="回收专属副视角，共享或普通视频仅解除关联"
          disabled={busy || switching} onClick={() => void run(async () => {
            onBeforeRemove?.();
            await removeSecondaryView(videoId);
            onRemoved?.();
            if (alive.current) { onChangeRef.current(null); setOpen(false); }
          })}><Trash2 size={15} />删除副视角</button>
      </>}
      {pending && <>
        <button className="secondary-view-button" type="button" disabled={busy}
          onClick={() => void run(() => checkPendingImport())}>{pending.cleanup ? "重试清理" : "重新查询"}</button>
        {!pending.cleanup && <button className="secondary-view-button" type="button" disabled={busy}
          onClick={() => void run(() => checkPendingImport(true))}>取消副视角导入</button>}
      </>}
      {error && <span className="secondary-view-error" role="alert">{error}</span>}
    </AnimatedPopup>}</AnimatePresence>
  </div>;
}

function LocalSecondaryImportButton({ children, ...props }: ComponentProps<"button">) {
  const move = useLocalImportMode(true);
  const notice = localImportNotice(move);
  return <button {...props} title={notice} aria-description={notice}>
    {children}<span>添加副视角 · {move === true ? "移动原片" : move === false ? "保留原片" : "可能移动原片"}</span>
  </button>;
}

function message(failure: unknown) {
  return failure instanceof Error ? failure.message : "副视角保存失败，请重试";
}

function secondaryImportRecovery(states: VideoImportState[]) {
  const cleanup = states.find(state => state.status === "cleanup_failed");
  const unfinished = cleanup ?? states.find(state => ["ready", "running", "cancelling"].includes(state.status));
  return {
    recovery: unfinished ? new SecondaryImportPending(unfinished.id, Boolean(cleanup)) : null,
    terminal: states.filter(state => ["succeeded", "failed", "cancelled"].includes(state.status)),
  };
}

function secondaryImportNotice(recovery: SecondaryImportPending | null, terminal: VideoImportState[], notice?: string | null) {
  const errors = terminal.filter(state => state.status === "failed").map(state => state.error);
  return Array.from(new Set([recovery?.message, notice, ...errors].filter(Boolean))).join("；") || null;
}
