import { vi } from "vitest";
import type { CloseBehavior, DesktopAPI, StudyExportAPI } from "../hooks/useDesktopAPI";

// Synthetic paths and package receipts only; never select a machine's real directories.
export function exportBridge() {
  const defaultLocation = { directory: "D:/示例/ClassCue-AI/data/library/exports", is_default: true };
  const selected = { directory: "D:/示例/复习包", is_default: false };
  let current = defaultLocation;
  return {
    describe: vi.fn(async () => ({ name: "fixture", tray: false, dialog: null, hotkey: "", close_behavior: "ask" as CloseBehavior })),
    respond: vi.fn(), retry: vi.fn(), set_hotkey: vi.fn(), set_close_behavior: vi.fn(),
    hide_to_tray: vi.fn(), exit_application: vi.fn(), open_logs: vi.fn(),
    get_study_export_directory: vi.fn(async () => current),
    choose_study_export_directory: vi.fn<StudyExportAPI["choose_study_export_directory"]>(async () => current = selected),
    reset_study_export_directory: vi.fn(async () => current = defaultLocation),
    save_study_export: vi.fn<StudyExportAPI["save_study_export"]>(async spec => ({
      path: current.directory + "/" + spec.filename_stem + " (2)." + ({ single: "studyshare", folder: "studybundle", slide_pdf: "pdf" }[spec.kind]),
      receipt: "receipt-" + spec.request_id,
    })),
    open_study_export_folder: vi.fn<StudyExportAPI["open_study_export_folder"]>(async () => ({ ok: true })),
    cancel_study_export: vi.fn<StudyExportAPI["cancel_study_export"]>(async () => ({ cancelled: true })),
  } satisfies DesktopAPI;
}

export function connectExportBridge(api: DesktopAPI) {
  window.pywebview = { api };
  window.dispatchEvent(new Event("pywebviewready"));
}

export function deferred<T>() {
  let resolve!: (v: T) => void, reject!: (error: Error) => void;
  const promise = new Promise<T>((ok, fail) => { resolve = ok; reject = fail; });
  return { promise, resolve, reject };
}
