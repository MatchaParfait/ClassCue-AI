import { request } from "./client";

const BASE = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "");
const PREFIX = "/api/study-bundles";
export interface Scope { library_id: string; folder_id: number }
export type Status = "available" | "omitted" | "ready" | "unmatched" | "already" | "conflict" |
  "metadata_conflict" | "unverified" | "duplicate" | "blocked" | "unsupported" | "invalid" | "importing" | "imported" | "failed";
export interface Entry {
  entry_id: string; group: string[]; name: string; status: Status; reason: string;
  inner_version?: number | null; video_id?: number; video_name?: string; package_hash?: string;
}
export interface ExportPlan extends Scope { plan_hash: string; entries: Entry[] }
export interface InventoryPage {
  total: number; offset: number; page_size: number; items: { video_id: number; name: string; group: string[] }[];
}
export type InventoryKind = "unpaired" | "invalid_registration";
export interface ReceiverInventory {
  unpaired: InventoryPage; invalid_registration: InventoryPage; unverifiable_package_entries: number;
}
export interface ImportPlan extends Scope { token: string; bundle_hash: string; entries: Entry[]; receiver: ReceiverInventory }
const json = (body: object): RequestInit => ({ method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body) });

export const cancelScan = (scope: Scope, scanId: string) =>
  request<{ stopping: boolean }>(PREFIX + "/cancel", { ...json({ ...scope, scan_id: scanId }), keepalive: true });

export const receiverPage = (plan: ImportPlan, kind: InventoryKind, offset: number, signal: AbortSignal) =>
  request<InventoryPage>(PREFIX + "/receiver-page", { ...json({
    library_id: plan.library_id, folder_id: plan.folder_id, token: plan.token, bundle_hash: plan.bundle_hash, kind, offset,
  }), signal });

export const previewExport = (scope: Scope, signal: AbortSignal, scanId: string) =>
  request<ExportPlan>(PREFIX + "/export/preview", { ...json({ ...scope, scan_id: scanId }), signal });

export async function downloadExport(plan: ExportPlan, allowPartial: boolean, folderName: string, signal: AbortSignal, scanId: string) {
  const response = await fetch(BASE + PREFIX + "/export/download", { ...json({
    library_id: plan.library_id, folder_id: plan.folder_id, plan_hash: plan.plan_hash, allow_partial: allowPartial, scan_id: scanId,
  }), signal });
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    throw new Error(error?.detail || `学习包下载失败：HTTP ${response.status}`);
  }
  const blob = await response.blob();
  if (signal.aborted) return;
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = (folderName.replace(/[<>:"/\\|?*\x00-\x1f]/g, "_").slice(0, 120) || "课程") + ".studybundle";
  document.body.append(a);
  try { a.click(); }
  finally { a.remove(); window.setTimeout(() => URL.revokeObjectURL(url), 30_000); }
}

export const previewImport = (scope: Scope, file: File, signal: AbortSignal, scanId: string) =>
  request<ImportPlan>(PREFIX + "/preview?" + new URLSearchParams({
    library_id: scope.library_id, folder_id: String(scope.folder_id), scan_id: scanId,
  }), { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file, signal });

export const applyEntry = (plan: ImportPlan, entry: Entry) =>
  request<{ entry_id: string; video_id: number; status: "imported" | "already" }>(PREFIX + "/import", json({
    library_id: plan.library_id, folder_id: plan.folder_id, token: plan.token, bundle_hash: plan.bundle_hash,
    entry_id: entry.entry_id, video_id: entry.video_id, package_hash: entry.package_hash,
  }));
