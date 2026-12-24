import { lazy, Suspense, useEffect, useId, useRef, useState } from "react";
import { Download, FileInput, LoaderCircle } from "lucide-react";
import { downloadStudyShare, previewStudyShareExport } from "../api/client";
import type { StudyShareExportPlan, Video } from "../types";
import { newStudyRequestId, useStudyExport, type StudyExportResult } from "../hooks/useStudyExport";
import { StudyExportFeedback } from "./StudyExportFeedback";
import "../study-share-cream.css";

const StudyShareDialog = lazy(() => import("./StudyShareDialog").then(module => ({ default: module.StudyShareDialog })));

export function StudyShareImportButton({ active, libraryId }: { active: boolean; libraryId?: string }) {
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  return <>
    <button ref={trigger} type="button" className="text-button" disabled={!active || !libraryId}
      onClick={() => setOpen(true)}><FileInput size={16} />导入分享包</button>
    {open && active && <Suspense fallback={<span role="status">正在打开分享包…</span>}>
      <StudyShareDialog libraryId={libraryId} returnFocus={trigger.current} onClose={() => setOpen(false)} />
    </Suspense>}
  </>;
}

export function StudyShareExportMenuItem({ video, libraryId, blockReason }: { video: Video; libraryId?: string; blockReason?: string | null }) {
  const [phase, setPhase] = useState<"idle" | "preview" | "download">("idle");
  const [plan, setPlan] = useState<StudyShareExportPlan | null>(null);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const [result, setResult] = useState<StudyExportResult | null>(null);
  const { host, save, cancel, cancelNotice } = useStudyExport();
  const unavailable = host.kind === "connecting" || host.kind === "unavailable";
  const summaryId = useId();
  const pending = useRef<AbortController | null>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const cancelButton = useRef<HTMLButtonElement>(null);
  const blocked = video.status !== "review_ready" || Boolean(blockReason);
  useEffect(() => () => pending.current?.abort(), []);
  useEffect(() => {
    // On keyboard activation, a second Enter cancels rather than silently accepting data loss.
    if (plan?.requires_consent && plan.can_export) cancelButton.current?.focus();
  }, [plan]);
  const counts = (p: StudyShareExportPlan) => `${p.subtitle_count} 条字幕、${p.marker_count} 个普通考点`;
  const omissions = (p: StudyShareExportPlan) => [
    p.question_count + p.excluded_question_count > 0 ? `${p.question_count + p.excluded_question_count} 个题目条目` : "",
    p.attached_question_marker_count > 0 ? `${p.attached_question_marker_count} 个普通考点的附加题目资料` : "",
  ].filter(Boolean).join("、");
  const start = async (confirmed?: StudyShareExportPlan) => {
    if (blocked || pending.current || (confirmed && confirmed !== plan)) return;
    const request = new AbortController();
    pending.current = request;
    setPhase(confirmed ? "download" : "preview");
    setPlan(null); setError(""); setDone(""); setResult(null);
    try {
      const current = confirmed ?? await previewStudyShareExport(video.id, libraryId, request.signal);
      if (request.signal.aborted) return;
      if (current.video_id !== video.id || (libraryId && current.library_id !== libraryId)) {
        throw new Error("当前视频或视频库已切换，请重新预检");
      }
      if (!current.can_export || (current.requires_consent && !confirmed)) {
        setPlan(current);
        return;
      }
      if (!current.snapshot_id) throw new Error("请重新预检并确认导出范围");
      setPhase("download");
      const outcome = await save({ kind: "single", request_id: newStudyRequestId(), library_id: current.library_id,
        video_id: video.id, snapshot_id: current.snapshot_id, filename_stem: video.display_name || video.filename || "课程",
        allow_omitting_questions: Boolean(confirmed) }, signal => downloadStudyShare(video, current, Boolean(confirmed), signal));
      if (!request.signal.aborted) {
        setResult(outcome);
        setDone(`${counts(current)}${omissions(current) ? `；不含 ${omissions(current)}` : ""}。`);
      }
    } catch (reason) {
      if (!request.signal.aborted) setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      pending.current = null;
      if (!request.signal.aborted) setPhase("idle");
    }
  };
  return <>
    <button ref={trigger} className="study-share-export-action" type="button" role="menuitem" data-menu-keep-open
      disabled={phase !== "idle" || blocked || unavailable}
      title={blockReason || (unavailable ? host.hint : "") || (video.status !== "review_ready" ? "视频处理完成后可导出" : host.kind === "desktop"
        ? "核对后保存学习包；导出目录可在「设置 → 存储与导入」更改" : "核对字幕、普通考点及不支持的题目后，通过浏览器下载")}
      onClick={() => void start()}>
      {phase !== "idle" ? <LoaderCircle className="spin" size={16} /> : <Download size={16} />}
      {phase === "preview" ? "正在预检…" : phase === "download" ? "正在生成分享包…" : error ? "重试导出分享包" : plan ? "重新预检分享包" : "导出分享包"}
    </button>
    {unavailable && <span className="share-menu-feedback" role="status">{host.hint}</span>}
    {phase === "download" && <button type="button" role="menuitem" data-menu-keep-open disabled={!!cancelNotice}
      onClick={() => void cancel()}>取消本次导出</button>}
    {cancelNotice && <span className="share-menu-feedback" role="status">{cancelNotice}</span>}
    {plan && <>
      <span id={summaryId} className="share-menu-feedback" role="status">
        {plan.can_export ? "可导出：" : "当前记录："}{counts(plan)}。<br />
        题目条目不作为题卡分享：{plan.question_count} 个未排除（手动 {plan.manual_question_count}、识别 {plan.question_count - plan.manual_question_count}），另有 {plan.excluded_question_count} 个已排除。字幕原文不变。
        {plan.attached_question_marker_count > 0 && <><br />另有 {plan.attached_question_marker_count} 个普通考点附带题目资料；其中的题干、题图或解答不会写入 v1 包。</>}
      </span>
      {!plan.can_export && <span className="share-menu-feedback field-error" role="alert">{plan.block_reason || "无法生成 v1 分享包"}</span>}
      {plan.can_export && plan.requires_consent && <>
        <button ref={cancelButton} type="button" role="menuitem" data-menu-keep-open onClick={() => {
          setPlan(null); setDone("已取消，未导出分享包"); trigger.current?.focus();
        }}>取消导出</button>
        <button type="button" role="menuitem" data-menu-keep-open disabled={blocked || unavailable} aria-describedby={summaryId} onClick={() => void start(plan)}>
          确认只导出字幕和普通考点，不含 {omissions(plan)}
        </button>
      </>}
    </>}
    {result ? <StudyExportFeedback result={result} summary={done} menu />
      : done && <span className="share-menu-feedback" role="status">{done}</span>}
    {error && <span className="share-menu-feedback field-error" role="alert">{error}</span>}
  </>;
}
