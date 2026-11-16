import { createContext, useContext, useEffect, useRef, useSyncExternalStore } from "react";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import {
  acknowledgeVideoImport, cancelVideoImport, createVideoImport, getVideoImport, importVideoPath,
  listVideoImports, retryVideoImportCleanup, uploadVideo, type VideoImportResult, type VideoImportState,
} from "../api/client";
import { RecallSelectionScope } from "./useRecallSelection";

const VIDEO_EXTENSION = /\.(mp4|mkv|mov|avi|webm|m4v|ts|flv)$/i;
const MAX_VIDEO_BYTES = 1024 * 1024 * 1024;
export type ImportFile = File & { localPath?: string; importFilename?: string };
export type ImportIssue = { file: ImportFile; message: string; retryable: boolean };
export const VideoImportReady = createContext(true);
class RecoveryDetached extends Error {}
type Progress = { current: number; total: number; name: string; percent?: number; local?: boolean };
type ImportView = {
  progress: Progress | null; summary: string | null; issues: ImportIssue[];
  cancelling: boolean; blocked: "cleanup" | "unknown" | null; checking: boolean; busy: boolean;
  receipt: string[] | null;
};
type ImportBatch = {
  files: ImportFile[]; index: number; imported: number; existing: number; issues: ImportIssue[];
  controller: AbortController; cancelRequested: boolean; operationId?: string;
  recovered?: VideoImportState[]; onImported?: (result: VideoImportResult) => void;
  completedIds: string[];
};

class VideoImportController {
  private listeners = new Set<() => void>();
  private batch: ImportBatch | null = null;
  private recovery: Promise<void> | null = null;
  private onRetried?: (result: VideoImportResult) => void;
  private generation = 0;
  private received = new WeakSet<string[]>();
  private view: ImportView = {
    progress: null, summary: null, issues: [], cancelling: false,
    blocked: null, checking: false, busy: true, receipt: null,
  };

  constructor(private queryClient: QueryClient) {}

  getSnapshot = () => this.view;
  isBusy = () => this.view.busy;
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
      queueMicrotask(() => {
        if (this.listeners.size) return;
        this.generation++;
        this.recovery = null;
        if (this.batch?.recovered) {
          this.batch = null;
          this.update({ busy: true, progress: null, checking: false });
        } else if (this.batch) void this.cancelImport();
      });
    };
  };

  private update(patch: Partial<ImportView>) {
    this.view = { ...this.view, ...patch };
    this.listeners.forEach(listener => listener());
  }

  private refreshLibrary() {
    for (const key of ["videos", "library", "library-status"]) {
      void this.queryClient.invalidateQueries({ queryKey: [key] });
    }
  }

  private addSuccess(batch: ImportBatch, result: VideoImportResult) {
    if (result.existed) batch.existing++;
    else batch.imported++;
    if (result.video.storage_warning) batch.issues.push({
      file: batch.files[batch.index], message: result.video.storage_warning, retryable: false,
    });
    batch.onImported?.(result);
  }

  private finishBatch(batch: ImportBatch) {
    this.batch = null;
    this.refreshLibrary();
    this.update({
      busy: false, progress: null, cancelling: false, blocked: null, issues: batch.issues,
      receipt: batch.completedIds,
      summary: `${batch.recovered ? "已恢复的导入结果：" : ""}已导入 ${batch.imported} 个文件，剩余 ${
        batch.files.length - batch.imported - batch.existing
      } 个文件未导入${batch.existing ? `，${batch.existing} 个文件已在库中` : ""}`,
    });
  }

  acknowledgeDisplayed = (receipt: string[]) => {
    if (!this.listeners.size || this.view.receipt !== receipt || this.received.has(receipt)) return;
    this.received.add(receipt);
    // Only a visible observer's post-render effect calls this. Receipt latency
    // never delays the result, and a failed receipt remains recoverable.
    for (const identity of receipt) void acknowledgeVideoImport(identity).catch(() => {});
  };

  private checkRecovery(generation?: number) {
    if (generation !== undefined && (generation !== this.generation || !this.listeners.size)) throw new RecoveryDetached();
  }

  private async resolveOperation(batch: ImportBatch, initial?: VideoImportState, generation?: number) {
    this.checkRecovery(generation);
    let state = initial ?? await getVideoImport(batch.operationId!);
    this.checkRecovery(generation);
    if (state.status === "ready") state = await cancelVideoImport(batch.operationId!);
    const deadline = Date.now() + 120_000;
    while (state.status === "running" || state.status === "cancelling") {
      if (state.cancel_requested) this.update({ cancelling: true });
      if (Date.now() >= deadline) throw new Error("导入结果待确认，请重新查询");
      await new Promise(resolve => setTimeout(resolve, 150));
      this.checkRecovery(generation);
      state = await getVideoImport(batch.operationId!);
      this.checkRecovery(generation);
    }
    return state;
  }

  private applyOutcome(batch: ImportBatch, state: VideoImportState, error?: unknown) {
    if (state.status === "cleanup_failed") {
      this.update({
        blocked: "cleanup", cancelling: false, progress: null,
        summary: `清理未完成，剩余 ${state.remaining_bytes.toLocaleString()} 字节`,
        issues: state.cleanup_errors.map(item => ({
          file: batch.files[batch.index], message: `${item.filename}：${item.error}`, retryable: false,
        })),
      });
      return false;
    }
    if (state.result) this.addSuccess(batch, state.result);
    else batch.issues.push({
      file: batch.files[batch.index],
      message: (state.status === "cancelled" ? !batch.cancelRequested && error instanceof Error ? error.message : "已取消，未导入"
        : state.error || (error instanceof Error ? error.message : "导入失败"))
        + (batch.recovered ? "；请重新选择文件" : ""),
      retryable: !batch.recovered,
    });
    return true;
  }

  private blockUnknown(batch?: ImportBatch) {
    this.update({
      busy: true, progress: null, cancelling: false, blocked: "unknown",
      summary: batch?.cancelRequested ? "取消结果待确认，请重新查询" : "导入结果待确认，请重新查询",
    });
  }

  private async processBatch(batch: ImportBatch, generation?: number) {
    while (batch.index < batch.files.length) {
      const index = batch.index, file = batch.files[index];
      if (batch.recovered) {
        const known = batch.recovered[index];
        batch.operationId = known.id;
        this.update({ progress: { current: index + 1, total: batch.files.length, name: file.name, local: true } });
        try {
          this.checkRecovery(generation);
          const initial = batch.cancelRequested ? await cancelVideoImport(known.id) : known;
          const state = await this.resolveOperation(batch, initial, generation);
          this.checkRecovery(generation);
          if (!this.applyOutcome(batch, state)) return;
          batch.completedIds.push(known.id);
        } catch (error) {
          if (error instanceof RecoveryDetached) return;
          this.blockUnknown(batch);
          return;
        }
        batch.index++;
        continue;
      }
      if (batch.cancelRequested) {
        batch.issues.push(...batch.files.slice(index).map(file => ({
          file, message: "已取消，尚未开始导入", retryable: true,
        })));
        break;
      }
      let invalid = "";
      if (!VIDEO_EXTENSION.test(file.localPath || file.name)) invalid = "不支持的格式";
      else if (file.size === 0) invalid = "文件为空";
      else if (file.size > MAX_VIDEO_BYTES) invalid = "文件超过 1GB";
      if (invalid) {
        batch.issues.push({ file, message: invalid, retryable: false });
        batch.index++;
        continue;
      }
      this.update({ progress: { current: index + 1, total: batch.files.length, name: file.name, local: Boolean(file.localPath) } });
      batch.operationId = undefined;
      try {
        const operation = await createVideoImport(file.name);
        batch.operationId = operation.id;
        if (batch.cancelRequested) {
          const state = await this.resolveOperation(batch, await cancelVideoImport(operation.id));
          if (!this.applyOutcome(batch, state)) return;
          batch.completedIds.push(operation.id);
          batch.index++;
          continue;
        }
        const result = file.localPath
          ? await importVideoPath(file.localPath, batch.controller.signal, operation.id,
            ...(file.importFilename ? [{ filename: file.importFilename }] : []))
          : await uploadVideo(file, {
            signal: batch.controller.signal, operationId: operation.id,
            onProgress: (loaded, total) => {
              if (!batch.cancelRequested) this.update({
                progress: { current: index + 1, total: batch.files.length, name: file.name,
                  percent: Math.min(100, Math.floor(loaded / Math.max(1, total) * 100)) },
              });
            },
          });
        this.addSuccess(batch, result);
        batch.completedIds.push(operation.id);
      } catch (error) {
        if (batch.operationId) {
          try {
            if (!this.applyOutcome(batch, await this.resolveOperation(batch), error)) return;
            batch.completedIds.push(batch.operationId);
          } catch {
            this.blockUnknown(batch);
            return;
          }
        } else batch.issues.push({
          file, message: error instanceof Error ? error.message : "无法开始导入", retryable: true,
        });
      }
      batch.index++;
    }
    this.finishBatch(batch);
  }

  recover = () => {
    if (this.batch || this.recovery) return this.recovery;
    const generation = this.generation;
    this.update({ busy: true, checking: true });
    this.recovery = (async () => {
      try {
        const states = await listVideoImports();
        this.checkRecovery(generation);
        if (!states.length) {
          this.update({ busy: false, blocked: null, summary: this.view.blocked ? null : this.view.summary });
          return;
        }
        const batch: ImportBatch = {
          files: states.map(state => new File(["recovered"], state.filename || "上次导入的文件")),
          index: 0, imported: 0, existing: 0, issues: [], recovered: states,
          controller: new AbortController(), cancelRequested: false,
          completedIds: [],
        };
        this.batch = batch;
        this.update({ summary: null, issues: [], blocked: null, cancelling: false });
        await this.processBatch(batch, generation);
      } catch (error) {
        if (error instanceof RecoveryDetached) return;
        this.blockUnknown();
      } finally {
        if (generation === this.generation) {
          this.recovery = null;
          this.update({ checking: false });
        }
      }
    })();
    return this.recovery;
  };

  importFiles = async (files: ImportFile[], onImported?: (result: VideoImportResult) => void) => {
    if (this.view.busy) return;
    this.onRetried = onImported;
    this.update({ busy: true, summary: null, issues: [], blocked: null, cancelling: false, receipt: null });
    const batch: ImportBatch = {
      files, index: 0, imported: 0, existing: 0, issues: [], onImported,
      controller: new AbortController(), cancelRequested: false,
      completedIds: [],
    };
    this.batch = batch;
    await this.processBatch(batch);
  };

  cancelImport = async () => {
    const batch = this.batch;
    if (!batch || batch.cancelRequested) return;
    batch.cancelRequested = true;
    this.update({ cancelling: true });
    try {
      if (batch.operationId) await cancelVideoImport(batch.operationId);
    } catch {
      // A separate status query, rather than transport abort, proves cleanup.
    } finally {
      batch.controller.abort();
    }
  };

  checkPending = async () => {
    const batch = this.batch;
    if (!batch?.operationId) { await this.recover(); return; }
    if (this.view.checking) return;
    const generation = batch.recovered ? this.generation : undefined;
    this.update({ checking: true, cancelling: this.view.blocked === "cleanup" || batch.cancelRequested });
    try {
      const initial = this.view.blocked === "cleanup"
        ? await retryVideoImportCleanup(batch.operationId) : await getVideoImport(batch.operationId);
      const state = await this.resolveOperation(batch, initial, generation);
      this.checkRecovery(generation);
      if (this.applyOutcome(batch, state)) {
        batch.completedIds.push(batch.operationId);
        batch.index++;
        this.update({ blocked: null });
        await this.processBatch(batch, generation);
      }
    } catch (error) {
      if (error instanceof RecoveryDetached) return;
      this.blockUnknown(batch);
    } finally {
      if (generation === undefined || generation === this.generation) this.update({ checking: false, cancelling: false });
    }
  };

  retryFailed = () => this.importFiles(this.view.issues.filter(issue => issue.retryable).map(issue => issue.file), this.onRetried);
  dismiss = () => { if (!this.view.busy) this.update({ summary: null, issues: [] }); };
  showIssue = (file: File, message: string) => {
    if (!this.view.busy) this.update({ summary: "未导入视频", issues: [{ file, message, retryable: false }] });
  };
}

const controllers = new WeakMap<QueryClient, Map<string, VideoImportController>>();

export function useVideoImport(active = true) {
  const queryClient = useQueryClient();
  const scope = useContext(RecallSelectionScope);
  const ready = useContext(VideoImportReady);
  let scoped = controllers.get(queryClient);
  if (!scoped) { scoped = new Map(); controllers.set(queryClient, scoped); }
  let controller = scoped.get(scope);
  if (!controller) { controller = new VideoImportController(queryClient); scoped.set(scope, controller); }
  const view = useSyncExternalStore(controller.subscribe, controller.getSnapshot, controller.getSnapshot);
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => { live.current = false; };
  }, []);
  useEffect(() => { if (active && ready) void controller.recover(); }, [active, ready, controller]);
  return {
    ...view, busy: !ready || view.busy, isBusy: () => !ready || controller.isBusy(),
    canAcknowledge: active && ready, acknowledgeDisplayed: controller.acknowledgeDisplayed,
    importFiles: (files: ImportFile[], onImported?: (result: VideoImportResult) => void) =>
      ready ? controller.importFiles(files, result => { if (live.current) onImported?.(result); }) : Promise.resolve(),
    cancelImport: controller.cancelImport, checkPending: controller.checkPending,
    retryFailed: controller.retryFailed, dismiss: controller.dismiss, showIssue: controller.showIssue,
  };
}

export type VideoImportView = ReturnType<typeof useVideoImport>;
