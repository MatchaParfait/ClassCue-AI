import { FolderOpen } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { StudyExportResult } from "../hooks/useStudyExport";

export function StudyExportFeedback({ result, summary, menu = false, label = "学习包" }: {
  result: StudyExportResult; summary?: string; menu?: boolean; label?: string;
}) {
  const lock = useRef(false), pathButton = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const button = pathButton.current;
    const scope = button?.closest('[role="menu"], [role="dialog"]');
    if (button && (document.activeElement === document.body || scope?.contains(document.activeElement))) button.focus();
  }, [result]);
  const [opening, setOpening] = useState(false), [error, setError] = useState("");
  const open = async () => {
    if (result.kind !== "saved" || lock.current) return;
    lock.current = true; setOpening(true); setError("");
    try {
      if ((await result.open())?.ok !== true) throw new Error("桌面应用未确认已打开。");
    } catch (e) {
      setError("未能打开所在文件夹：" + (e instanceof Error ? e.message : String(e)));
    } finally { lock.current = false; setOpening(false); }
  };
  return <div className={menu ? "share-menu-feedback" : "study-export-feedback"}>
    <span role="status">{result.kind === "saved" ? `已保存${label}。`
      : result.kind === "download" ? "已向浏览器请求下载。保存位置由浏览器决定，可在下载记录中查看。"
      : "已取消本次导出。"} {result.kind !== "cancelled" && summary}</span>
    {result.kind === "saved" && <><br />打开所在文件夹：
      <button ref={pathButton} className="study-export-path" type="button" role={menu ? "menuitem" : undefined} data-menu-keep-open
        aria-busy={opening} aria-label={`打开导出位置：${result.path}`} onClick={() => void open()}>
        <FolderOpen size={14} aria-hidden="true" /> <bdi>{result.path}</bdi>
      </button>
    </>}
    {error && <span className="field-error" role="alert">{error}</span>}
  </div>;
}
