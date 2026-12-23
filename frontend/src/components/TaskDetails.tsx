import { useMutation, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, Ban, CheckCircle2, Clock3, LoaderCircle, PauseCircle, RotateCcw, Settings2 } from "lucide-react";
import { cancelJob, resumeJob, retryBatch } from "../api/client";
import { batchMayImportVideos, isRetiredSearchJob, isTaskTerminal, taskLabel, taskTypeLabel } from "../hooks/useTaskStatus";
import { DESKTOP_VIDEO_IMPORT_HINT, useCanImportLocalVideo } from "../hooks/useDesktopAPI";
import { FireRedResourceStatus } from "./FireRedResourceStatus";
import type { Job } from "../types";
import { hasActivePreparation, ModelPreparationProgress } from "./ModelPreparationProgress";
import { TaskModelDownloadControls } from "./ModelDownloadControls";
import { isCleanupJob, ModelCleanupProgress } from "./ModelCleanupProgress";

export function TaskDetails({ job, loading, error, onRetryLoad, onOpen, onSettings, onJob }: {
  job?: Job; loading: boolean; error: unknown; onRetryLoad: () => void;
  onOpen: (job: Job) => void; onSettings: () => void;
  onJob: (id: string | number) => void;
}) {
  const client = useQueryClient();
  const canImportLocal = useCanImportLocalVideo();
  const command = useMutation({
    mutationFn: async (action: "stop" | "resume" | "retry") => {
      if (!canImportLocal && action !== "stop" && job?.job_type === "batch_video_process"
          && batchMayImportVideos(job, action)) throw new Error(DESKTOP_VIDEO_IMPORT_HINT);
      const id = job!.job_id ?? job!.id;
      const confirmation = job!.retranscription_warning?.confirmation;
      if (confirmation && action === "retry") return retryBatch(id, confirmation);
      if (confirmation && action === "resume") return resumeJob(id, false, confirmation);
      return action === "stop" ? cancelJob(id) : action === "resume" ? resumeJob(id) : retryBatch(id);
    },
    onSuccess: (saved) => {
      client.setQueryData(["jobs", saved.job_id ?? saved.id], saved);
      onJob(saved.job_id ?? saved.id);
      void client.invalidateQueries({ queryKey: ["library-status"] });
      void client.invalidateQueries({ queryKey: ["batch-latest"] });
      void client.invalidateQueries({ queryKey: ["paused-jobs"] });
      void client.invalidateQueries({ queryKey: ["recent-jobs"] });
      void client.invalidateQueries({ queryKey: ["videos"] });
      void client.invalidateQueries({ queryKey: ["library"] });
    },
    onError: (reason) => {
      if (reason.message === DESKTOP_VIDEO_IMPORT_HINT) return;
      void client.invalidateQueries({ queryKey: ["jobs", job?.job_id ?? job?.id] });
      void client.invalidateQueries({ queryKey: ["recent-jobs"] });
    },
  });
  if (error) return <div className="task-load-error" role="alert"><AlertCircle size={18} /><span>任务状态读取失败</span>
    <button className="secondary-button compact" onClick={onRetryLoad}><RotateCcw size={15} />重新读取</button></div>;
  if (!job) return <div className="task-empty"><Clock3 size={28} /><strong>{loading ? "正在读取任务" : "暂无处理任务"}</strong></div>;
  const retired = isRetiredSearchJob(job);
  const running = !retired && !isTaskTerminal(job);
  const cleaning = isCleanupJob(job);
  const migrating = job.job_type === "storage_migration";
  const downloadPaused = job.stage === "download_paused";
  const waiting = ["resource_paused", "awaiting_api"].includes(job.status);
  const preparing = running && ["asr_prepare", "slide_prepare"].includes(job.job_type ?? "");
  const pptResources = ["slide_prepare", "slide_cache_cleanup"].includes(job.job_type ?? "");
  const modelFraction = preparing ? job.preparation?.phase_progress : null;
  const progress = Math.max(0, Math.min(100, modelFraction != null ? modelFraction * 100 : job.progress ?? 0));
  const summary = job.batch_summary;
  const batchPhase = job.batch_phase === "transcript" ? "第一轮 · 字幕和 AI" :
    job.batch_phase === "slides" ? "第二轮 · PPT 提取" : "";
  const pendingPpt: [string, number][] = summary?.pending_ppt === undefined ? [] : [["待提取 PPT", summary.pending_ppt]];
  const commandIcon = command.isPending ? <LoaderCircle className="spin" size={16} /> : <RotateCcw size={16} />;
  return <div className={`task-details task-${job.status}`} data-stage={job.stage}>
    <div className="task-details-title">{running ? <LoaderCircle className="spin" size={22} /> : waiting || downloadPaused ? <PauseCircle size={22} />
      : job.status === "completed" ? <CheckCircle2 size={22} /> : <AlertCircle size={22} />}
      <div><h3>{job.stage === "download_paused" ? "下载已暂停" : job.stage === "pausing" ? "正在暂停下载" : taskLabel(job.status)}</h3><span>{taskTypeLabel(job)}{batchPhase ? ` · ${batchPhase}` : ""}{job.video_name ? ` · ${job.video_name}` : ""}</span></div>
      {!cleaning && !preparing && <output>{Math.round(progress)}%</output>}</div>
    {cleaning ? <ModelCleanupProgress job={job} label={pptResources ? "PPT 资源清理进度" : undefined} />
      : preparing ? <ModelPreparationProgress job={job} label={pptResources ? "PPT GPU 安装进度" : undefined} />
      : <div className="job-progress"><span style={{ width: `${progress}%` }} /></div>}
    <p className="task-message">{job.message}</p>
    {!preparing && !retired && hasActivePreparation(job) && <ModelPreparationProgress job={job} />}
    {summary && <dl className="task-summary">{(job.job_type === "course_sequence" ? [
      ["已完成", summary.completed], ["已跳过", summary.skipped],
      ["失败", summary.failed], ["待处理", summary.pending_asr],
    ] : job.job_type === "course_transcribe" ? [
      ["已转写", summary.completed], ["已跳过", summary.skipped],
      ["失败", summary.failed], ["待转写", summary.pending_asr],
    ] : [
      ["已完成", summary.completed + summary.skipped], ["失败", summary.failed],
      ["待 AI", summary.awaiting_ai], ["尚未转写", summary.pending_asr], ...pendingPpt,
    ]).map(([label, count]) => <div key={label}><dt>{label}</dt><dd>{count}</dd></div>)}</dl>}
    <FireRedResourceStatus resource={job.resource} />
    {job.error_message && <p className="field-error" role="alert">{job.error_message}</p>}
    {command.isError && <p className="field-error" role="alert">{command.error.message}</p>}
    {job.retranscription_warning && <p className="field-error" role="status">{job.retranscription_warning.message}</p>}
    {["asr_prepare", "asr_download_cleanup"].includes(job.job_type ?? "") && <TaskModelDownloadControls job={job} onJob={onJob} />}
    <div className="task-commands">
      {retired ? <button className="secondary-button" onClick={() => onOpen(job)}>查看旧检索缓存</button>
        : job.status === "resource_paused" ? <button className="primary-button" aria-busy={command.isPending} disabled={command.isPending} onClick={() => command.mutate("resume")}>{commandIcon}{job.retranscription_warning ? "确认并继续任务" : "继续任务"}</button>
        : job.can_retry
          ? <button className="primary-button" aria-busy={command.isPending} disabled={command.isPending} onClick={() => command.mutate("retry")}>{commandIcon}{job.retranscription_warning ? "确认并重试" : "重试未完成视频"}</button>
          : <button className="secondary-button" onClick={() => onOpen(job)}>{pptResources ? "打开 PPT 设置" : migrating ? "打开存储设置" : ["course_transcribe", "course_sequence"].includes(job.job_type ?? "") ? "打开视频库" : "打开处理详情"}</button>}
      {!retired && job.status === "awaiting_api" && <button className="secondary-button" onClick={onSettings}><Settings2 size={16} />AI 服务设置</button>}
    </div>
    {!migrating && !retired && (running || job.status === "resource_paused") && <div className="task-danger-zone"><button className="stop-job-button"
      disabled={command.isPending || job.stage === "stopping"} onClick={() => command.mutate("stop")}><Ban size={15} />
      {command.isPending || job.stage === "stopping" ? "正在请求停止…" : "停止任务"}</button>
    </div>}
    {job.batch_entries && <ul className="task-entry-list">{job.batch_entries.map((entry, index) =>
      <li key={`${entry.video_id}:${index}`} data-status={entry.status}><div><strong>{entry.label || `视频 ${entry.video_id ?? index + 1}`}</strong>
        <span>{job.job_type === "course_sequence" && ["pending", "running"].includes(entry.status)
          ? entry.status === "pending" ? "待处理" : "处理中"
          : ({ completed: "已完成", skipped: "已复用", failed: "失败", pending: "尚未转写", running: "转写中", pending_ai: "待 AI", awaiting_api: "待 AI", pending_asr: "尚未转写", pending_ppt: "待提取 PPT", pending_import: "待导入" } as Record<string, string>)[entry.status] ?? entry.status}</span></div>
        {entry.steps && <ul>{entry.steps.map(step => <li key={step.name}>
          {step.name === "transcribe" ? "字幕转写" : ["ai", "analyze"].includes(step.name) ? "AI 分析" : "PPT 提取"}：
          {({ pending: "待处理", running: "处理中", skipped: "已复用", completed: "已完成", failed: "失败" } as Record<string, string>)[step.status] ?? step.status}
          {step.count !== undefined && `（${step.count} ${step.name === "transcribe" ? "段" : ["ai", "analyze"].includes(step.name) ? "条考点" : "张"}）`}
        </li>)}</ul>}
        {entry.error && <p className="field-error">{entry.error}</p>}</li>)}</ul>}
  </div>;
}
