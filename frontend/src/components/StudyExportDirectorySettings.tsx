import { FolderOpen } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import type { StudyExportAPI, StudyExportDirectory } from "../hooks/useDesktopAPI";
import { useStudyExportHost } from "../hooks/useStudyExport";

export function StudyExportDirectorySettings() {
  const { host } = useStudyExportHost();
  return <section className="settings-section" aria-labelledby="study-export-settings-title">
    <div className="settings-section-heading"><div className="settings-section-title"><h2 id="study-export-settings-title">学习包与 PPT PDF 导出目录</h2></div></div>
    {host.kind === "desktop" ? <NativeDirectory api={host.api} /> : <p className="settings-hint">
      {host.kind === "browser" ? "网页版由浏览器决定下载位置。要为学习包和 PPT PDF 指定固定目录，请在桌面应用中设置。" : host.hint}
    </p>}
  </section>;
}

function NativeDirectory({ api }: { api: StudyExportAPI }) {
  const [location, setLocation] = useState<StudyExportDirectory | null>(null);
  const [busy, setBusy] = useState(true), lock = useRef(false), revision = useRef(0);
  const [error, setError] = useState(""), [notice, setNotice] = useState("");
  const run = useCallback(async (action: "read" | "choose" | "reset") => {
    if (lock.current) return;
    const id = ++revision.current;
    lock.current = true; setBusy(true); setError(""); setNotice("");
    try {
      const value = action === "choose" ? await api.choose_study_export_directory()
        : action === "reset" ? await api.reset_study_export_directory() : await api.get_study_export_directory();
      if (revision.current !== id) return;
      if (typeof value?.directory !== "string" || !value.directory.trim() || typeof value.is_default !== "boolean")
        throw new Error("未能确认当前导出目录。");
      setLocation(value);
      if (action === "choose") setNotice("cancelled" in value && value.cancelled ? "已取消选择，导出目录未更改。" : "导出目录已更改，下次导出时生效。");
      if (action === "reset") setNotice("已恢复默认导出目录。");
    } catch (e) {
      if (revision.current === id) { setLocation(null); setError(e instanceof Error ? e.message : String(e)); }
    } finally {
      if (revision.current === id) { lock.current = false; setBusy(false); }
    }
  }, [api]);
  useEffect(() => {
    setLocation(null); void run("read");
    return () => { ++revision.current; lock.current = false; };
  }, [run]);
  return <div className="storage-directory-fields" aria-busy={busy}>
    <p className="settings-hint">默认使用当前项目数据目录下的 exports 文件夹。单个视频分享包（.studyshare）、文件夹学习包（.studybundle）和导出的 PPT PDF 都保存在这里。更改目录只影响以后的导出，不会移动旧文件或视频库。</p>
    <div className="storage-directory-row"><label className="settings-field grow"><span>当前导出目录{location?.is_default ? "（默认）" : ""}</span>
      <output className="storage-directory-path" aria-label="当前学习包与 PPT PDF 导出目录">
        {location ? <bdi>{location.directory}</bdi> : busy ? "正在读取…" : "暂时无法确认"}
      </output></label></div>
    {location?.is_default && <p className="settings-hint">需要长期保留的学习包或 PPT PDF，彻底卸载前请先复制到项目外。</p>}
    <div className="study-export-settings-actions">
      <button type="button" className="secondary-button compact" disabled={busy} onClick={() => void run("choose")}>
        <FolderOpen size={16} aria-hidden="true" />选择导出目录
      </button>
      <button type="button" className="secondary-button compact" disabled={busy || location?.is_default === true}
        onClick={() => void run("reset")}>恢复默认导出目录</button>
    </div>
    {error && <p className="field-error" role="alert">{error} <button type="button" className="text-button" disabled={busy}
      onClick={() => void run("read")}>重新读取导出目录</button></p>}
    {notice && <p role="status">{notice}</p>}
  </div>;
}
