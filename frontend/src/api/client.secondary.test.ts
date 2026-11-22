import { afterEach, expect, it, vi } from "vitest";
import { importSecondaryView, resolveSecondaryViewImport, SecondaryImportExpired, SecondaryImportPending, uploadSecondaryView } from "./client";

afterEach(() => vi.unstubAllGlobals());

it("imports a local secondary by path without uploading file bytes", async () => {
  const secondary = { video_id: 2, filename: "camera.mp4", duration_ms: 1000, offset_ms: 0 };
  const fetch = vi.fn().mockResolvedValueOnce({
    ok: true, json: async () => ({ id: "secondary-operation", status: "ready", result: null }),
  }).mockResolvedValueOnce({
    ok: true, json: async () => ({ video: { id: 2, filename: "camera.mp4" }, secondary_view: secondary }),
  });
  vi.stubGlobal("fetch", fetch);
  const result = await importSecondaryView(1, "D:/synthetic/camera.mp4");
  expect(fetch).toHaveBeenNthCalledWith(1, "/api/videos/imports?filename=camera.mp4&secondary_for=1",
    expect.objectContaining({ method: "POST" }));
  expect(fetch).toHaveBeenNthCalledWith(2, "/api/videos/1/secondary-view/import", expect.objectContaining({
    method: "POST", headers: expect.objectContaining({ "Content-Type": "application/json" }),
    body: JSON.stringify({ path: "D:/synthetic/camera.mp4", operation_id: "secondary-operation" }),
  }));
  expect(result.secondary_view).toEqual(secondary);
  expect(result.video.id).toBe(2);
});

it("uses the reserved operation to recover a lost response without resubmitting", async () => {
  const secondary = { video_id: 2, filename: "camera.mp4", duration_ms: 1000, offset_ms: 0 };
  const fetch = vi.fn()
    .mockResolvedValueOnce({ ok: true, json: async () => ({ id: "secondary-operation", status: "ready", result: null }) })
    .mockRejectedValueOnce(new Error("response lost"))
    .mockResolvedValueOnce({ ok: true, json: async () => ({
      status: "succeeded", result: { video: { id: 2 }, secondary_view: secondary },
    }) });
  vi.stubGlobal("fetch", fetch);
  const result = await importSecondaryView(1, "D:/synthetic/camera.mp4");
  expect(result).toMatchObject({ operationId: "secondary-operation", secondary_view: secondary, recovered: true });
  expect(fetch).toHaveBeenCalledTimes(3);
  expect(fetch).toHaveBeenLastCalledWith("/api/videos/imports/secondary-operation", expect.anything());
});

it("checks a ready reservation without changing it and treats a cancellation 404 as expired", async () => {
  const fetch = vi.fn()
    .mockResolvedValueOnce({ ok: true, json: async () => ({ status: "ready", result: null }) })
    .mockResolvedValueOnce({ ok: false, status: 404, json: async () => ({ detail: "gone" }) });
  vi.stubGlobal("fetch", fetch);
  await expect(resolveSecondaryViewImport("old", { wait: false })).rejects.toBeInstanceOf(SecondaryImportPending);
  expect(fetch).toHaveBeenCalledOnce();
  expect(fetch).toHaveBeenLastCalledWith("/api/videos/imports/old", expect.not.objectContaining({ method: "POST" }));
  await expect(resolveSecondaryViewImport("old", { cancel: true, wait: false })).rejects.toBeInstanceOf(SecondaryImportExpired);
  expect(fetch).toHaveBeenLastCalledWith("/api/videos/imports/old/cancel", expect.objectContaining({ method: "POST" }));
});

it("requests backend cancellation before aborting the browser upload", async () => {
  let uploadSignal!: AbortSignal;
  let acceptCancellation!: () => void;
  const fetch = vi.fn()
    .mockResolvedValueOnce({ ok: true, json: async () => ({ id: "operation", status: "ready", result: null }) })
    .mockImplementationOnce((_url, options) => new Promise((_resolve, reject) => {
      uploadSignal = options.signal;
      uploadSignal.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
    }))
    .mockImplementationOnce(() => new Promise(resolve => {
      acceptCancellation = () => resolve({ ok: true, json: async () => ({ status: "cancelled", result: null }) });
    }));
  vi.stubGlobal("fetch", fetch);
  const controller = new AbortController();
  const settled = expect(uploadSecondaryView(1, new File(["media"], "camera.mp4"), controller.signal))
    .rejects.toThrow("已取消副视角导入");
  await vi.waitFor(() => expect(uploadSignal).toBeDefined());
  controller.abort();
  expect(fetch).toHaveBeenLastCalledWith("/api/videos/imports/operation/cancel", expect.objectContaining({ method: "POST" }));
  expect(uploadSignal.aborted).toBe(false);
  acceptCancellation();
  await settled;
  expect(uploadSignal.aborted).toBe(true);
});
