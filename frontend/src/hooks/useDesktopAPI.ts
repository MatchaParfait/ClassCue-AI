import { useEffect, useState } from "react";

export type CloseBehavior = "ask" | "background" | "exit";
export type DesktopDialog = { kind: string; message: string; tray?: boolean };
export type StartupLibraryView = { library_id: string; scroll_y: number; anchor: string | null; offset: number };
export type StudyExportDirectory = { directory: string; is_default: boolean };
export type StudyExportSpec = { library_id: string; request_id: string; filename_stem: string } & (
  { kind: "single"; video_id: number; snapshot_id: string; allow_omitting_questions: boolean }
  | { kind: "slide_pdf"; video_id: number; mode: "preferred_pages" | "timeline_states" }
  | { kind: "folder"; folder_id: number; plan_hash: string; allow_partial: boolean });
export interface StudyExportAPI {
  get_study_export_directory(): Promise<StudyExportDirectory>;
  choose_study_export_directory(): Promise<StudyExportDirectory & { cancelled?: boolean }>;
  reset_study_export_directory(): Promise<StudyExportDirectory>;
  save_study_export(spec: StudyExportSpec): Promise<{ path: string; receipt: string }>;
  open_study_export_folder(receipt: string): Promise<{ ok: true }>;
  cancel_study_export(requestId: string): Promise<{ cancelled: boolean }>;
}
export interface DesktopAPI extends Partial<StudyExportAPI> {
  describe(): Promise<{ name: string; tray: boolean; dialog: DesktopDialog | null; hotkey: string; close_behavior?: CloseBehavior }>;
  respond(action: string, remember?: boolean): Promise<unknown>;
  retry(): Promise<unknown>;
  set_hotkey(value: string): Promise<{ hotkey: string }>;
  set_close_behavior(value: CloseBehavior): Promise<{ close_behavior: CloseBehavior }>;
  set_unsaved_changes?(value: boolean): Promise<unknown>;
  get_startup_view?(): Promise<StartupLibraryView | null>;
  clear_startup_view?(): Promise<unknown>;
  hide_to_tray(): Promise<unknown>;
  exit_application(): Promise<unknown>;
  open_logs(): Promise<unknown>;
  open_video_library?(): Promise<{ ok: true }>;
  install_update?(): Promise<unknown>;
  bind_video_drop?(): Promise<string>;
  unbind_video_drop?(token: string): Promise<void>;
}
declare global {
  interface Window {
    pywebview?: { api: DesktopAPI };
    __classroomDesktopProgress?: (message: string, error?: boolean) => void;
    __classroomStartupView?: StartupLibraryView;
  }
}

// Product UI only; this is not an authentication boundary.
export const DESKTOP_VIDEO_IMPORT_HINT = "请在 ClassCue-AI 桌面应用中导入视频";

export function readDesktopAPI(): DesktopAPI | null {
  const bridge = window.pywebview?.api;
  const required = ["describe", "respond", "retry", "set_hotkey", "set_close_behavior"] as const;
  return bridge && required.every(name => typeof bridge[name] === "function") ? bridge : null;
}

export function useDesktopAPI() {
  const [{ api }, setBridge] = useState(() => ({ api: readDesktopAPI() }));
  useEffect(() => {
    const connect = () => {
      const next = readDesktopAPI();
      // pywebview may finish installing methods on the same object before firing ready.
      setBridge(old => !next && !old.api ? old : { api: next });
    };
    window.addEventListener("pywebviewready", connect);
    connect(); // Also handle a bridge installed between render and the listener.
    return () => window.removeEventListener("pywebviewready", connect);
  }, []);
  return api;
}

export function useCanImportLocalVideo() {
  return useDesktopAPI() !== null;
}
