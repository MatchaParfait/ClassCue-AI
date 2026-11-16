import { afterEach, expect, it, vi } from "vitest";
import {
  acknowledgeVideoImport, cancelVideoImport, createVideoImport, getVideoImport, importVideoPath,
  listVideoImports, retryVideoImportCleanup,
} from "./client";

afterEach(() => vi.unstubAllGlobals());

it("sends native paths as JSON and preserves duplicate and storage results", async () => {
  const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify({
    video: { id: 3, filename: "camera.mp4", video_path: "videos/camera.mp4", storage_warning: "duplicate" },
    existed: true,
  }), { status: 200 }));
  vi.stubGlobal("fetch", fetch);
  const signal = new AbortController().signal;
  const result = await importVideoPath("D:/synthetic/camera.mp4", signal);
  expect(fetch).toHaveBeenCalledWith("/api/videos/register", expect.objectContaining({
    method: "POST",
    headers: { Accept: "application/json", "Content-Type": "application/json" },
    body: JSON.stringify({ path: "D:/synthetic/camera.mp4" }), signal,
  }));
  expect(result.existed).toBe(true);
  expect(result.video.storage_warning).toBe("duplicate");
});

it("binds an optional operation identity to the native path request", async () => {
  const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify({ video: { id: 3 }, existed: false })));
  vi.stubGlobal("fetch", fetch);
  await importVideoPath("D:/synthetic/camera.mp4", undefined, "synthetic-operation");
  expect(fetch).toHaveBeenCalledWith("/api/videos/register", expect.objectContaining({
    body: JSON.stringify({ path: "D:/synthetic/camera.mp4", operation_id: "synthetic-operation" }),
  }));
});

it.each([
  ["create", "/api/videos/imports", "POST"],
  ["query", "/api/videos/imports/synthetic-operation", undefined],
  ["cancel", "/api/videos/imports/synthetic-operation/cancel", "POST"],
  ["cleanup", "/api/videos/imports/synthetic-operation/cleanup", "POST"],
  ["acknowledge", "/api/videos/imports/synthetic-operation/acknowledge", "POST"],
] as const)("uses the independent import control endpoint (%s)", async (action, path, method) => {
  const state = { id: "synthetic-operation", status: "succeeded", cancel_requested: false,
    result: { video: { id: 3, duration_ms: "1000" }, existed: false },
    error: null, cleanup_errors: [], remaining_bytes: 0 };
  const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify(state)));
  vi.stubGlobal("fetch", fetch);
  const result = action === "create" ? await createVideoImport()
    : action === "query" ? await getVideoImport(state.id)
      : action === "cancel" ? await cancelVideoImport(state.id)
        : action === "acknowledge" ? await acknowledgeVideoImport(state.id) : await retryVideoImportCleanup(state.id);
  expect(fetch).toHaveBeenCalledWith(path, expect.objectContaining({ signal: expect.any(AbortSignal) }));
  expect(fetch.mock.calls[0][1].method).toBe(method);
  expect(result.result?.video.duration_ms).toBe(1000);
});

it("lists recoverable operations and preserves their filename and normalized result", async () => {
  const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify([
    { id: "previous", filename: "saved name.mp4", status: "succeeded",
      result: { video: { id: 9, duration_ms: "1000" }, existed: false } },
  ])));
  vi.stubGlobal("fetch", fetch);
  const states = await listVideoImports();
  expect(fetch).toHaveBeenCalledWith("/api/videos/imports", expect.objectContaining({ signal: expect.any(AbortSignal) }));
  expect(states[0].filename).toBe("saved name.mp4");
  expect(states[0].result?.video.duration_ms).toBe(1000);
});

it("keeps a selected filename in the controlled path request", async () => {
  const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify({ video: { id: 3 }, existed: false })));
  vi.stubGlobal("fetch", fetch);
  await importVideoPath("D:/synthetic/camera.mp4", undefined, "operation", { filename: "chapter.mp4" });
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({
    path: "D:/synthetic/camera.mp4", filename: "chapter.mp4", operation_id: "operation",
  });
});
