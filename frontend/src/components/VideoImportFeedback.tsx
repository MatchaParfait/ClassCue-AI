import { AlertCircle, CheckCircle2, LoaderCircle, RotateCcw, X } from "lucide-react";
import { useEffect } from "react";
import type { VideoImportView } from "../hooks/useVideoImport";

export function VideoImportFeedback({ importer }: { importer: VideoImportView }) {
  const { progress, summary, issues, cancelling, blocked, checking, receipt, canAcknowledge, acknowledgeDisplayed } = importer;
  useEffect(() => {
    if (canAcknowledge && summary && receipt && !progress && !blocked) acknowledgeDisplayed(receipt);
  }, [canAcknowledge, summary, receipt, progress, blocked, acknowledgeDisplayed]);
  if (!progress && !summary) return null;
  return <div className={`library-import-feedback${issues.length ? " has-issues" : ""}`}
    role={issues.length ? "alert" : "status"} aria-live="polite" aria-busy={Boolean(progress) || checking}>
    <div className="library-import-status">
      {progress ? <LoaderCircle className="spin" size={18} /> : issues.length ? <AlertCircle size={18} /> : <CheckCircle2 size={18} />}
      <span>{progress ? `正在导入 ${progress.current}/${progress.total}：${progress.name}${
        progress.local ? " · 正在校验入库…" : progress.percent === 100 ? " · 已上传，正在校验入库…"
          : progress.percent !== undefined ? ` · 上传 ${progress.percent}%` : " · 正在连接…"
      }` : summary}</span>
      {progress && <button className="secondary-button compact" type="button" disabled={cancelling}
        aria-busy={cancelling} onClick={() => void importer.cancelImport()}>
        {cancelling ? <LoaderCircle className="spin" size={14} /> : <X size={14} />}
        {cancelling ? "正在取消" : "取消导入"}</button>}
      {blocked && <button className="secondary-button compact" type="button" disabled={checking}
        aria-busy={checking} onClick={() => void importer.checkPending()}>
        {checking ? <LoaderCircle className="spin" size={14} /> : <RotateCcw size={14} />}
        {checking && cancelling ? "正在取消" : blocked === "cleanup" ? "重试清理" : "重新查询"}</button>}
      {!progress && !blocked && issues.some(issue => issue.retryable) && <button className="secondary-button compact" type="button"
        onClick={() => void importer.retryFailed()}><RotateCcw size={14} />重试失败项</button>}
      {!progress && !blocked && <button className="icon-button" type="button" title="关闭导入结果" aria-label="关闭导入结果"
        onClick={importer.dismiss}><X size={16} /></button>}
    </div>
    {issues.length > 0 && <ul className="library-import-issues">{issues.map((issue, index) =>
      <li key={index}>{issue.file.name}：{issue.message}</li>)}</ul>}
  </div>;
}
