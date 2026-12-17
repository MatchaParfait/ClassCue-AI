import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { getLibrary, getVideos } from "../api/client";
import { transferPost, transferStatus, type TransferStatus } from "../api/deviceTransfers";
import DeviceTransferDialog from "./DeviceTransferDialog";

vi.mock("../api/client", () => ({ getLibrary: vi.fn(), getVideos: vi.fn() }));
vi.mock("../api/deviceTransfers", () => ({ transferPost: vi.fn(), transferStatus: vi.fn() }));
let root: Root, container: HTMLDivElement, query: QueryClient;
const onClose = vi.fn();
const fixture: TransferStatus = {
  devices: [{ id: "synthetic-tablet", name: "Synthetic tablet", paired: true, root_available: true, foreground: true }],
  pairings: [], error: "",
  tasks: [{
    id: "synthetic-send", direction: "send", title: "Synthetic course", state: "paused",
    peer_name: "Synthetic tablet", total_bytes: 100, transferred_bytes: 0, video_count: 1, error: "", results: [],
  }],
};
beforeEach(() => {
  vi.resetAllMocks();
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  query = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  vi.mocked(transferStatus).mockResolvedValue(fixture);
  vi.mocked(transferPost).mockResolvedValue({});
  vi.mocked(getLibrary).mockResolvedValue({ folder: null, parent_id: null, sort: "manual", order: "asc", items: [] });
  vi.mocked(getVideos).mockResolvedValue([]);
});
afterEach(() => {
  act(() => root.unmount());
  query.clear();
  container.remove();
  vi.restoreAllMocks();
});
async function mount() {
  await act(async () => root.render(<QueryClientProvider client={query}>
    <DeviceTransferDialog libraryId="synthetic-library" selection={{ title: "Synthetic selection", videoIds: [42] }} returnFocus={null} onClose={onClose} />
  </QueryClientProvider>));
  await vi.waitFor(() => expect(document.body.textContent).toContain("Synthetic course"));
}
function button(text: string) {
  return [...document.querySelectorAll<HTMLButtonElement>("button")].find(element => element.textContent === text)!;
}

it("offers course sending and bidirectional study sync", async () => {
  await mount();
  await act(async () => button("发送到平板").click());
  expect(transferPost).toHaveBeenCalledWith("/send", {
    device_id: "synthetic-tablet", library_id: "synthetic-library", video_ids: [42], folder_id: null,
  });
  await act(async () => button("同步已关联视频").click());
  expect(transferPost).toHaveBeenCalledWith("/sync", {
    device_id: "synthetic-tablet", library_id: "synthetic-library", video_ids: [], folder_id: null,
  });
  await act(async () => button("继续").click());
  expect(transferPost).toHaveBeenCalledWith("/tasks/synthetic-send/resume", { library_id: "synthetic-library" });
});

it("keeps legacy course receives and backups out of the dialog", async () => {
  const legacyStatus = {
    ...fixture,
    tasks: [...fixture.tasks, { ...fixture.tasks[0], id: "legacy-receive", direction: "receive", title: "Legacy incoming course" }],
    snapshots: [{ id: "legacy-backup", video_id: 12, created: 0, restored: 0 }],
  };
  vi.mocked(transferStatus).mockResolvedValue(legacyStatus as unknown as TransferStatus);
  await mount();
  expect(document.body.textContent).not.toContain("Legacy incoming course");
  expect(document.body.textContent).not.toContain("覆盖前的备份");
  expect(button("确认接收")).toBeUndefined();
});

it("lets the dialog keyboard handler close on Escape", async () => {
  await mount();
  await act(async () => document.querySelector('[role="dialog"]')!.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
  expect(onClose).toHaveBeenCalledTimes(1);
});

it("keeps a partial failure distinct from a successful send", async () => {
  const task = { ...fixture.tasks[0], state: "completed",
    results: [{ id: "result", name: "Synthetic video", state: "failed", message: "Storage full" }] };
  vi.mocked(transferStatus).mockResolvedValue({ ...fixture, tasks: [task] });
  await mount();
  expect(document.querySelector(".device-task")?.getAttribute("data-transfer-state")).toBe("partial");
  expect(document.querySelector(".device-task-heading span")?.textContent).toBe("部分完成");
  expect(document.querySelector("summary")?.textContent).toContain("1 项失败");
  expect(button("重新发送失败项")).toBeDefined();
});

it("keeps the final result disclosure in the modal Tab cycle", async () => {
  const task = { ...fixture.tasks[0], state: "completed",
    results: [{ id: "result", name: "Synthetic video", state: "imported", message: "OK" }] };
  vi.mocked(transferStatus).mockResolvedValue({ ...fixture, tasks: [task] });
  await mount();
  expect(button("重新发送失败项")).toBeUndefined();
  const close = document.querySelector<HTMLButtonElement>('[aria-label="关闭设备连接"]')!;
  close.focus();
  close.dispatchEvent(new KeyboardEvent("keydown", { key: "Tab", shiftKey: true, bubbles: true }));
  expect(document.activeElement).toBe(document.querySelector("summary"));
});
