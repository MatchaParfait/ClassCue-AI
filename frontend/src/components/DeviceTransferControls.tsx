import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Cable } from "lucide-react";
import { TABLET_TRANSFER_ENABLED } from "../featureFlags";
import { useModalFocus } from "../hooks/useModalFocus";
import { AnimatedOverlay, AnimatedPopup } from "./Motion";
import { openDeviceTransfer, type TransferSelection } from "../api/deviceTransfers";

const TransferDialog = lazy(() => import("./DeviceTransferDialog"));

function TabletDevelopmentNotice({ onClose, returnFocus }: { onClose: () => void; returnFocus: HTMLElement | null }) {
  const dialog = useRef<HTMLDivElement>(null);
  const confirm = useRef<HTMLButtonElement>(null);
  useModalFocus(true, dialog, confirm, onClose, undefined, returnFocus);
  return createPortal(
    <AnimatedOverlay className="modal-backdrop tablet-notice-backdrop" onClick={event => {
      event.stopPropagation();
      if (event.target === event.currentTarget) onClose();
    }}>
      <AnimatedPopup ref={dialog} className="settings-dialog tablet-notice" role="dialog" aria-modal="true"
        aria-labelledby="tablet-notice-title" aria-describedby="tablet-notice-description" tabIndex={-1}>
        <h2 id="tablet-notice-title"><Cable size={21} aria-hidden="true" />平板连接还在开发中</h2>
        <p id="tablet-notice-description">暂时不能向平板传课程或同步考点，不用换线重试。在电脑上看课、复习都不受影响。</p>
        <p>欢迎到项目仓库提问题、参与开发。如果 ClassCue 帮到了你，也欢迎分享给同学。多些人搭把手，平板就有机会早一点连上。</p>
        <button ref={confirm} type="button" className="primary-button" onClick={onClose}>知道了</button>
      </AnimatedPopup>
    </AnimatedOverlay>, document.body,
  );
}

export function DeviceTransferButton({ active, libraryId, selectedVideoIds = [] }: {
  active: boolean; libraryId?: string; selectedVideoIds?: number[];
}) {
  const [open, setOpen] = useState(false);
  const [selection, setSelection] = useState<TransferSelection>();
  const trigger = useRef<HTMLButtonElement>(null);
  const opener = useRef<HTMLElement | null>(null);
  const available = active && (!TABLET_TRANSFER_ENABLED || Boolean(libraryId));
  useEffect(() => {
    if (!available) return;
    const show = (event: Event) => {
      const focused = document.activeElement instanceof HTMLElement ? document.activeElement : null;
      // A menu item unmounts after selection. Restore to its visible menu button, including inside a folder.
      opener.current = focused?.closest(".toolbar-menu")?.querySelector<HTMLButtonElement>('[aria-haspopup="menu"]')
        ?? (focused && focused !== document.body ? focused : trigger.current);
      setSelection((event as CustomEvent<TransferSelection | undefined>).detail);
      setOpen(true);
    };
    window.addEventListener("classcue:device-transfer", show);
    return () => window.removeEventListener("classcue:device-transfer", show);
  }, [available]);
  // The live dialog polls device status on mount. Never mount it in the paused build.
  const close = () => setOpen(false);
  return <>
    <button ref={trigger} type="button" className="text-button" aria-haspopup="dialog" disabled={!available}
      onClick={() => {
        opener.current = trigger.current;
        setSelection(selectedVideoIds.length ? { title: `已选 ${selectedVideoIds.length} 个视频`, videoIds: selectedVideoIds } : undefined);
        setOpen(true);
      }}><Cable size={16} />连接平板</button>
    {open && available && (!TABLET_TRANSFER_ENABLED
      ? <TabletDevelopmentNotice onClose={close} returnFocus={opener.current} />
      : libraryId && <Suspense fallback={<span role="status">正在打开设备连接…</span>}>
      <TransferDialog key={libraryId} libraryId={libraryId} selection={selection}
        returnFocus={opener.current} onClose={close} />
      </Suspense>)}
  </>;
}

export function DeviceTransferSendMenuItem({ selection, disabled }: { selection: TransferSelection; disabled?: boolean }) {
  return <button type="button" role="menuitem" aria-haspopup="dialog" disabled={TABLET_TRANSFER_ENABLED && disabled} onClick={() => openDeviceTransfer(selection)}>
    <Cable size={16} />发送到平板
  </button>;
}
