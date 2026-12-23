import { LoaderCircle, Upload } from "lucide-react";
import { useEffect, useRef, useState, type DragEvent, type ReactNode } from "react";
import { DESKTOP_VIDEO_IMPORT_HINT, useDesktopAPI } from "../hooks/useDesktopAPI";
import { useVideoImport } from "../hooks/useVideoImport";
import { LocalImportNotice } from "./LocalImportNotice";
import { VideoImportFeedback } from "./VideoImportFeedback";

function hasFiles(event: DragEvent) {
  return Array.from(event.dataTransfer.types ?? []).includes("Files");
}

export function LibraryFileImport({ enabled, children }: { enabled: boolean; children: ReactNode }) {
  const desktop = useDesktopAPI();
  const importer = useVideoImport(enabled);
  const current = useRef(importer);
  current.current = importer;
  const nativeDrop = useRef<string | null>(null);
  const enabledRef = useRef(enabled);
  enabledRef.current = enabled;
  const [hovered, setHovered] = useState(false);
  const [webDropNotice, setWebDropNotice] = useState(false);

  useEffect(() => {
    if (!enabled) { setHovered(false); setWebDropNotice(false); }
    const reset = () => setHovered(false);
    window.addEventListener("dragend", reset);
    window.addEventListener("drop", reset);
    window.addEventListener("blur", reset);
    return () => {
      window.removeEventListener("dragend", reset);
      window.removeEventListener("drop", reset);
      window.removeEventListener("blur", reset);
    };
  }, [enabled]);

  useEffect(() => {
    if (!desktop?.bind_video_drop) return;
    setWebDropNotice(false);
    let disposed = false;
    let binding: string | null = null;
    const receive = (event: Event) => {
      const detail = (event as CustomEvent<{ token: string; files: { name: string; path?: string }[] }>).detail;
      if (!enabledRef.current || disposed || detail.token !== nativeDrop.current || current.current.isBusy()) return;
      setHovered(false);
      const files = detail.files.filter((file): file is { name: string; path: string } => Boolean(file.path));
      if (!files.length || files.length !== detail.files.length) {
        current.current.showIssue("拖入的项目", "未取得本机文件路径，请使用本机视频导入入口");
        return;
      }
      void current.current.importSources(files.map(file => ({ kind: "local", path: file.path, name: file.name })));
    };
    window.addEventListener("classcue-video-drop", receive);
    void desktop.bind_video_drop().then(token => {
      binding = token;
      if (disposed) void desktop.unbind_video_drop?.(token).catch(() => {});
      else nativeDrop.current = token;
    }).catch(() => { nativeDrop.current = null; });
    return () => {
      disposed = true;
      nativeDrop.current = null;
      window.removeEventListener("classcue-video-drop", receive);
      if (binding) void desktop.unbind_video_drop?.(binding).catch(() => {});
    };
  }, [desktop]);

  const acceptDrag = (event: DragEvent<HTMLDivElement>) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    event.stopPropagation();
    event.dataTransfer.dropEffect = enabled && !importer.isBusy() ? "copy" : "none";
    setHovered(enabled);
  };

  return <div id="classcue-video-import" className={`library-file-import${hovered ? " is-file-hovered" : ""}`}
    onDragEnterCapture={acceptDrag} onDragOverCapture={acceptDrag}
    onDragLeaveCapture={event => {
      if (event.relatedTarget instanceof Node && event.currentTarget.contains(event.relatedTarget)) return;
      setHovered(false);
    }}
    onDropCapture={event => {
      if (!hasFiles(event)) return;
      event.preventDefault();
      if (desktop) {
        setHovered(false);
        if (enabled && !importer.isBusy() && !nativeDrop.current) {
          importer.showIssue("拖入的项目", "本机拖入尚未就绪，请稍后重试");
        }
        return;
      }
      event.stopPropagation();
      setHovered(false);
      if (enabled) setWebDropNotice(true);
    }}>
    {enabled && desktop && <VideoImportFeedback importer={importer} />}
    {enabled && !desktop && webDropNotice && <div className="library-import-feedback" role="status">{DESKTOP_VIDEO_IMPORT_HINT}</div>}
    {children}
    {enabled && hovered && <div className="library-file-drop-overlay" role="status">
      {importer.busy ? <LoaderCircle className="spin" size={36} /> : <Upload size={36} />}
      <strong>{!desktop ? DESKTOP_VIDEO_IMPORT_HINT : importer.busy ? "正在导入，请稍候" : "松开即可导入视频"}</strong>
      {desktop && !importer.busy && <LocalImportNotice />}
    </div>}
  </div>;
}
