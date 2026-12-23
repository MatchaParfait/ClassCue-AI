import { FolderOpen } from "lucide-react";
import { useState } from "react";
import { getStorageDirectories } from "../api/client";
import { useDesktopAPI } from "../hooks/useDesktopAPI";

export function VideoLibraryLocation({ path, libraryId, move, migrating, refreshing, retry, onReload, onError }: {
  path: string; libraryId: string; move: boolean; migrating: boolean; refreshing: boolean;
  retry?: () => void; onReload: () => void; onError: (error: unknown) => void;
}) {
  const desktop = useDesktopAPI();
  const [opening, setOpening] = useState(false);
  const [copyStatus, setCopyStatus] = useState<{ path: string; message: string } | null>(null);
  const native = typeof desktop?.open_video_library === "function";
  const stillCurrent = async () => {
    const latest = await getStorageDirectories();
    if (latest.library_id === libraryId && latest.video_library_dir === path
        && !["queued", "running"].includes(latest.migration_job?.status ?? "")
        && !["pending", "copying", "committed"].includes(latest.application_data?.migration?.status ?? "")) return true;
    onReload();
    onError(new Error("视频库位置已变化或正在迁移，请确认最新位置后重试。"));
    return false;
  };
  const openFolder = async () => {
    if (!desktop?.open_video_library || opening) return;
    setOpening(true);
    try {
      // The native side resolves the active folder. Never send a browser-supplied path.
      if (await stillCurrent()) await desktop.open_video_library();
    } catch (err) { onError(err); }
    finally { setOpening(false); }
  };
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(path);
      setCopyStatus({ path, message: "已复制路径。" });
    } catch {
      setCopyStatus({ path, message: "未能复制。请选中上面的路径手动复制。" });
    }
  };
  return <aside className="video-library-location" aria-label="导入视频的位置">
    <strong>当前视频库</strong>
    {migrating ? <p>视频库正在迁移，完成后这里会更新为生效的位置。</p>
      : refreshing ? <p>{retry ? <>暂时无法确认迁移后的位置。<button type="button" className="video-library-copy" onClick={retry}>重新读取视频库位置</button></>
        : "正在确认迁移后的视频库位置…"}</p>
      : !path?.trim() ? <p>暂时无法读取视频库位置。</p>
      : <>
        <p>本机{move ? "移动" : "复制"}导入后，你可以在 {native
          ? <button type="button" className="video-library-path" title="在文件资源管理器中打开视频库"
              aria-label={`在文件资源管理器中打开视频库：${path}`} disabled={opening}
              onClick={() => void openFolder()}><FolderOpen size={14} aria-hidden="true" /> <bdi>{path}</bdi></button>
          : <code className="video-library-path"><bdi>{path}</bdi></code>} 文件夹中找到导入的{move ? "视频原文件。" : "视频副本；原文件保留在原位置。"}</p>
        <small>浏览器上传只在这里存一份副本，不删除上传端原文件。</small>
        {native ? <small>点击路径，在本机打开文件夹。</small>
          : <small>当前页面不能直接打开本机文件夹。{typeof navigator.clipboard?.writeText === "function"
            ? <>可<button type="button" className="video-library-copy" onClick={() => void copy()}>复制路径</button>后在本机打开。</>
            : "可选中路径手动复制。"}</small>}
        {copyStatus?.path === path && !native && <small role="status">{copyStatus.message}</small>}
      </>}
  </aside>;
}
