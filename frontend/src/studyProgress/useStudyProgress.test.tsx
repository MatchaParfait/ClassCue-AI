import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import * as bookmarks from "../api/studyBookmarks";
import { useStudyProgress } from "./useStudyProgress";

function row(seconds: number, observedAt: number, videoId = 1): bookmarks.StudyProgress {
  return { video_id: videoId, position_ms: seconds * 1000, duration_ms: 60_000, observed_at: observedAt };
}

const latestRead = () => vi.spyOn(bookmarks, "getStudyProgress").mockResolvedValue(null);
const offline = () => new Error("synthetic connection failure");

let host: HTMLDivElement;
let root: Root;
let client: QueryClient;
let progress: ReturnType<typeof useStudyProgress>;

function Probe({ libraryId, videoId }: { libraryId: string; videoId: number }) {
  progress = useStudyProgress(libraryId, videoId, true);
  return null;
}

async function waitForProgress(assert: () => void) {
  await vi.waitFor(async () => {
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)); });
    assert();
  });
}

async function render(libraryId = "library-a", videoId = 1) {
  await act(async () => root.render(
    <QueryClientProvider client={client}><Probe libraryId={libraryId} videoId={videoId} /></QueryClientProvider>,
  ));
  await waitForProgress(() => expect(progress.ready).toBe(true));
}

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
});

afterEach(() => {
  act(() => root.unmount());
  client.clear();
  host.remove();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it.each([true, false])("resends the original observation when a newer remote one exists = %s", async newerExists => {
  latestRead();
  let stored = row(10, 100);
  const write = vi.spyOn(bookmarks, "saveStudyProgress").mockRejectedValueOnce(offline())
    .mockImplementation(async (_library, videoId, seconds, _duration, observedAt) => {
      if (observedAt >= stored.observed_at) stored = row(seconds, observedAt, videoId);
      return stored;
    });
  const clock = vi.spyOn(Date, "now");
  await render();
  clock.mockReturnValue(200);
  await act(async () => progress.save(20, 60, true));
  expect(progress.error).toBe(true);

  if (newerExists) stored = row(40, 300);
  clock.mockReturnValue(400);
  await act(async () => progress.retry());

  expect(write.mock.calls).toEqual([
    ["library-a", 1, 20, 60, 200, true],
    ["library-a", 1, 20, 60, 200, false],
  ]);
  const winner = newerExists ? row(40, 300) : row(20, 200);
  expect(stored).toEqual(winner);
  expect(client.getQueryData(bookmarks.studyProgressKey("library-a", 1))).toEqual(winner);
  await waitForProgress(() => expect(progress.position).toBe(winner.position_ms));
  expect(progress.error).toBe(false);
});

it("does not let a late retry response overwrite a later observation", async () => {
  latestRead();
  let finishRetry!: (value: bookmarks.StudyProgress) => void;
  const write = vi.spyOn(bookmarks, "saveStudyProgress").mockRejectedValueOnce(offline())
    .mockImplementationOnce(() => new Promise(resolve => { finishRetry = resolve; }))
    .mockResolvedValueOnce(row(45, 500));
  const clock = vi.spyOn(Date, "now");
  await render();
  clock.mockReturnValue(200);
  await act(async () => progress.save(20, 60));
  await act(async () => progress.retry());
  clock.mockReturnValue(500);
  await act(async () => progress.save(45, 60));
  await act(async () => finishRetry(row(20, 200)));

  expect(write.mock.calls.map(call => call[4])).toEqual([200, 200, 500]);
  expect(client.getQueryData(bookmarks.studyProgressKey("library-a", 1))).toEqual(row(45, 500));
  expect(progress.error).toBe(false);
});

it.each([["library-b", 1], ["library-a", 2]])("does not resend a failed write after switching to %s / %s", async (libraryId, videoId) => {
  latestRead();
  const write = vi.spyOn(bookmarks, "saveStudyProgress").mockRejectedValueOnce(offline());
  await render();
  await act(async () => progress.save(20, 60));
  expect(progress.error).toBe(true);

  await render(libraryId, videoId);
  await act(async () => progress.retry());
  expect(write).toHaveBeenCalledTimes(1);
  expect(progress.error).toBe(false);
});

it("retries a failed read even after a previous write has settled", async () => {
  const read = latestRead();
  const write = vi.spyOn(bookmarks, "saveStudyProgress").mockResolvedValueOnce(row(20, 200));
  await render();
  await act(async () => progress.save(20, 60));
  read.mockRejectedValueOnce(offline()).mockResolvedValueOnce(row(40, 300));
  await act(async () => client.refetchQueries({ queryKey: bookmarks.studyProgressKey("library-a", 1) }));
  await waitForProgress(() => expect(progress.error).toBe(true));
  await act(async () => progress.retry());

  await waitForProgress(() => expect(progress.position).toBe(40_000));
  expect(progress.error).toBe(false);
  expect(write).toHaveBeenCalledTimes(1);
});
