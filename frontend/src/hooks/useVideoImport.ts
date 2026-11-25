import { createContext, useContext, useEffect, useRef, useSyncExternalStore } from "react";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import {
  acknowledgeVideoImport, cancelVideoImport, createVideoImport, getVideoImport, importVideoPath,
  listVideoImports, retryVideoImportCleanup, uploadVideo, type VideoImportResult, type VideoImportState,
} from "../api/client";
const VIDEO_EXTENSION = /\.(mp4|mkv|mov|avi|webm|m4v|ts|flv)$/i;
const MAX_VIDEO_BYTES = 1024 * 1024 * 1024;
export type ImportSource =
  | { kind: "local"; path: string; name: string; filename?: string }
  | { kind: "browser"; file: File };
type ImportItem = ImportSource | { kind: "recovered"; state: VideoImportState };
type ImportIssue = { name: string; message: string; retrySource?: ImportSource };
export const VideoImportReady = createContext(true);
class RecoveryDetached extends Error {}

function sourceName(item: ImportItem) {
  if (item.kind === "local") return item.name;
  if (item.kind === "browser") return item.file.name;
  return item.state.filename || "上次导入的文件";
}

type Progress = { current: number; total: number; name: string; percent?: number; local?: boolean };
type ImportView = {
  progress: Progress | null; summary: string | null; issues: ImportIssue[];
  cancelling: boolean; blocked: "cleanup" | "unknown" | null; checking: boolean; busy: boolean;
  receipt: string[] | null;
};
type ImportBatch = {
  items: ImportItem[]; index: number; imported: number; existing: number; issues: ImportIssue[];
  controller: AbortController; cancelRequested: boolean; operationId?: string;
  recovered?: boolean; onImported?: (result: VideoImportResult) => void;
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
    for (const key of ["videos", "library", "library-status", "library-undo-latest", "library-redo-latest"]) {
      void this.queryClient.invalidateQueries({ queryKey: [key] });
    }
  }

  private addSuccess(batch: ImportBatch, result: VideoImportResult) {
    if (result.existed) batch.existing++;
    else batch.imported++;
    if (result.video.storage_warning) batch.issues.push({
      name: sourceName(batch.items[batch.index]), message: result.video.storage_warning,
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
        batch.items.length - batch.imported - batch.existing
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
    const item = batch.items[batch.index];
    if (state.status === "cleanup_failed") {
      this.update({
        blocked: "cleanup", cancelling: false, progress: null,
        summary: `清理未完成，剩余 ${state.remaining_bytes.toLocaleString()} 字节`,
        issues: state.cleanup_errors.map(cleanup => ({
          name: sourceName(item), message: `${cleanup.filename}：${cleanup.error}`,
        })),
      });
      return false;
    }
    if (state.result) this.addSuccess(batch, state.result);
    else batch.issues.push({
      name: sourceName(item),
      message: (state.status === "cancelled" ? !batch.cancelRequested && error instanceof Error ? error.message : "已取消，未导入"
        : state.error || (error instanceof Error ? error.message : "导入失败"))
        + (batch.recovered ? "；请重新选择文件" : ""),
      retrySource: item.kind === "recovered" ? undefined : item,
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
    while (batch.index < batch.items.length) {
      const index = batch.index, item = batch.items[index];
      const name = sourceName(item);
      if (item.kind === "recovered") {
        const known = item.state;
        batch.operationId = known.id;
        this.update({ progress: { current: index + 1, total: batch.items.length, name, local: true } });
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
        batch.issues.push(...batch.items.slice(index).map(source => ({
          name: sourceName(source), message: "已取消，尚未开始导入",
          retrySource: source.kind === "recovered" ? undefined : source,
        })));
        break;
      }
      let invalid = "";
      if (!VIDEO_EXTENSION.test(item.kind === "local" ? item.path : name)) invalid = "不支持的格式";
      else if (item.kind === "browser" && item.file.size === 0) invalid = "文件为空";
      else if (item.kind === "browser" && item.file.size > MAX_VIDEO_BYTES) invalid = "文件超过 1GB";
      if (invalid) {
        batch.issues.push({ name, message: invalid });
        batch.index++;
        continue;
      }
      this.update({ progress: { current: index + 1, total: batch.items.length, name, local: item.kind === "local" } });
      batch.operationId = undefined;
      try {
        const operation = await createVideoImport(name);
        batch.operationId = operation.id;
        if (batch.cancelRequested) {
          const state = await this.resolveOperation(batch, await cancelVideoImport(operation.id));
          if (!this.applyOutcome(batch, state)) return;
          batch.completedIds.push(operation.id);
          batch.index++;
          continue;
        }
        const result = item.kind === "local"
          ? await importVideoPath(item.path, batch.controller.signal, operation.id,
            ...(item.filename ? [{ filename: item.filename }] : []))
          : await uploadVideo(item.file, {
            signal: batch.controller.signal, operationId: operation.id,
            onProgress: (loaded, total) => {
              if (!batch.cancelRequested) this.update({
                progress: { current: index + 1, total: batch.items.length, name,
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
          name, message: error instanceof Error ? error.message : "无法开始导入", retrySource: item,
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
          items: states.map(state => ({ kind: "recovered", state })),
          index: 0, imported: 0, existing: 0, issues: [], recovered: true,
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

  importSources = async (sources: ImportSource[], onImported?: (result: VideoImportResult) => void) => {
    if (this.view.busy) return;
    this.onRetried = onImported;
    this.update({ busy: true, summary: null, issues: [], blocked: null, cancelling: false, receipt: null });
    const batch: ImportBatch = {
      items: sources, index: 0, imported: 0, existing: 0, issues: [], onImported,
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

  retryFailed = () => this.importSources(
    this.view.issues.flatMap(issue => issue.retrySource ? [issue.retrySource] : []), this.onRetried,
  );
  dismiss = () => { if (!this.view.busy) this.update({ summary: null, issues: [] }); };
  showIssue = (name: string, message: string) => {
    if (!this.view.busy) this.update({ summary: "未导入视频", issues: [{ name, message }] });
  };
}

const controllers = new WeakMap<QueryClient, VideoImportController>();

export function useVideoImport(active = true) {
  const queryClient = useQueryClient();
  const ready = useContext(VideoImportReady);
  let controller = controllers.get(queryClient);
  if (!controller) {
    controller = new VideoImportController(queryClient);
    controllers.set(queryClient, controller);
  }
  const view = useSyncExternalStore(controller.subscribe, controller.getSnapshot, controller.getSnapshot);
  const live = useRef<object | null>(null);
  useEffect(() => {
    live.current = {};
    return () => { live.current = null; };
  }, [controller]);
  useEffect(() => { if (active && ready) void controller.recover(); }, [active, ready, controller]);
  return {
    ...view, busy: !ready || view.busy, isBusy: () => !ready || controller.isBusy(),
    canAcknowledge: active && ready, acknowledgeDisplayed: controller.acknowledgeDisplayed,
    importSources: (sources: ImportSource[], onImported?: (result: VideoImportResult) => void) => {
      if (!ready) return Promise.resolve();
      const observer = live.current;
      return controller.importSources(sources, result => {
        if (observer && live.current === observer) onImported?.(result);
      });
    },
    cancelImport: controller.cancelImport, checkPending: controller.checkPending,
    retryFailed: () => ready ? controller.retryFailed() : Promise.resolve(),
    dismiss: controller.dismiss, showIssue: controller.showIssue,
  };
}

export type VideoImportView = ReturnType<typeof useVideoImport>;
