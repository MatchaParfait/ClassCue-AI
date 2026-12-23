import { lazy, Suspense, useRef, useState } from "react";
import { PackageOpen } from "lucide-react";

const BundleDialog = lazy(() => import("./FolderStudyBundleDialog"));

export function FolderStudyBundleButton({ libraryId, folderId, folderName }: {
  libraryId: string; folderId: number; folderName: string;
}) {
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  return <>
    <button ref={button} className="text-button" type="button" aria-haspopup="dialog" onClick={() => setOpen(true)}>
      <PackageOpen size={16} aria-hidden="true" />文件夹学习包
    </button>
    {open && <Suspense fallback={<span role="status">正在打开文件夹学习包…</span>}>
      <BundleDialog libraryId={libraryId} folderId={folderId} folderName={folderName}
        onClose={() => setOpen(false)} returnFocus={button.current} />
    </Suspense>}
  </>;
}
