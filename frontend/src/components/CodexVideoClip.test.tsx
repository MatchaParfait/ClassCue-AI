import { act, useState } from "react";
import { createRoot, type Root } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { CodexClipDialog, CodexVideoClip } from "./CodexVideoClip";
import type { ClipRange } from "./ClipRangeSelector";
import * as legacy from "../api/codexBridge";
import * as api from "../api/clipDiscussion";

const desktop = vi.hoisted(() => ({ enabled: true }));
vi.mock("../hooks/useDesktopAPI", () => ({ useDesktopAPI: () => desktop.enabled ? {} : null }));
vi.mock("../api/codexBridge", () => ({ getCodexClipDiscussions: vi.fn(), openSavedCodexClip: vi.fn() }));
vi.mock("../api/clipDiscussion", () => ({ previewClip: vi.fn(), shareClip: vi.fn() }));
const discussion: legacy.CodexDiscussion = {
  request_id: "r", question_id: "clip-q", content_version: 1, thread_id: "t", status: "ready",
  source_path: "source", course_path: "course", context_file: "context.json", title: "合成片段",
  native_transfer: { status: "pasted" },
};
const preview: api.ClipPreview = {
  video_id: 9, start_ms: 60_000, end_ms: 120_000, video_title: "合成课堂", fingerprint: "a".repeat(64),
  subtitles: [{ id: 1, start_ms: 60_000, end_ms: 90_000, text: "教师合成原话" }],
  images: [1, 2].map(id => ({ slide_id: id, image_hash: `hash-${id}`, image_url: `/synthetic-${id}.png`,
    time_instances: [{ visible_from_ms: 60_000, visible_until_ms: 120_000, representative_ms: 70_000 }] })),
};
let root: Root, host: HTMLDivElement, cache: QueryClient;
const close = vi.fn();
const writeText = vi.fn(async (_text: string) => {});
const instruction = { clip_id: "clip_test", instruction: "请调用 read_clip 读取 clip_test" };
beforeEach(() => {
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  vi.clearAllMocks(); desktop.enabled = true;
  vi.mocked(api.previewClip).mockResolvedValue(preview);
  vi.mocked(api.shareClip).mockResolvedValue(instruction);
  vi.mocked(legacy.getCodexClipDiscussions).mockResolvedValue([]);
  vi.mocked(legacy.openSavedCodexClip).mockResolvedValue({ opened: true });
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
  host = document.createElement("div"); document.body.append(host); root = createRoot(host);
  cache = new QueryClient({ defaultOptions: { queries: { retry: false } } });
});
afterEach(async () => {
  await act(async () => root.unmount()); host.remove(); cache.clear();
});
const props = { videoId: 9, libraryId: "synthetic", title: "合成课堂", durationMs: 300_000, getCurrentTimeMs: () => 150_000 };
async function mount(child = <CodexClipDialog {...props} range={{ startMs: 60_000, endMs: 120_000 }} onClose={close} />) {
  await act(async () => root.render(<QueryClientProvider client={cache}>
    <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>{child}</MemoryRouter>
  </QueryClientProvider>));
}
const button = (label: string) => [...document.querySelectorAll<HTMLButtonElement>("button")].find(
  item => item.textContent?.trim() === label || item.getAttribute("aria-label") === label)!;
async function click(label: string) {
  await act(async () => button(label).click());
}
it("shares only selected images and copies a reusable instruction", async () => {
  await mount(); await click("预览片段");
  expect(api.previewClip).toHaveBeenCalledWith({ video_id: 9, start_ms: 60_000, end_ms: 120_000 });
  const checkboxes = document.querySelectorAll<HTMLInputElement>('input[type="checkbox"]');
  expect(checkboxes).toHaveLength(2);
  await act(async () => checkboxes[1].click());
  await click("复制讲解指令");
  expect(api.shareClip).toHaveBeenCalledWith({
    video_id: 9, start_ms: 60_000, end_ms: 120_000, fingerprint: preview.fingerprint,
    slide_ids: [1],
  });
  expect(writeText).toHaveBeenCalledWith(instruction.instruction);
  expect(document.body.textContent).toContain("已复制");
  await click("复制讲解指令");
  expect(api.shareClip).toHaveBeenCalledTimes(1);
});
it("previews only start and end excerpts and avoids repeating short subtitles", async () => {
  vi.mocked(api.previewClip).mockResolvedValueOnce({ ...preview, subtitles: [1, 2, 3, 4, 5].map(id =>
    ({ id, start_ms: 60_000 + id, end_ms: 90_000, text: `合成字幕${id}` })) });
  await mount(); await click("预览片段");
  const boundary = () => document.querySelector(".codex-clip-subtitles")?.textContent;
  expect(boundary()).toMatch(/起始 · 1:00.*合成字幕1.*合成字幕2.*….*结束 · 2:00.*合成字幕4.*合成字幕5/);
  expect(boundary()).not.toContain("合成字幕3");
  await click("预览片段");
  expect(boundary()?.match(/教师合成原话/g)).toHaveLength(1);
});
it.each([
  { startMs: 60_000, endMs: 20_000 }, { startMs: 60_000, endMs: 360_000 },
  { startMs: -1, endMs: 20_000 }, { startMs: NaN, endMs: 20_000 },
  { startMs: 1000.5, endMs: 20_000 }, { startMs: 1000, endMs: 20_000.5 },
])("rejects an invalid selected range before reading materials: %o", async range => {
  await mount(<CodexClipDialog {...props} range={range} onClose={close} />);
  expect(button("预览片段").disabled).toBe(true);
  expect(button("复制讲解指令").disabled).toBe(true);
  expect(api.previewClip).not.toHaveBeenCalled();
});
function ClipTools({ now = 120_000, durationMs = props.durationMs }: { now?: number; durationMs?: number }) {
  const [range, setRange] = useState<ClipRange | null>(null);
  return <>
    <CodexVideoClip {...props} durationMs={durationMs} getCurrentTimeMs={() => now} range={range} onRangeChange={setRange} />
    {range && <button onClick={() => setRange({ startMs: 90_000, endMs: 150_000 })}>模拟拖动进度条</button>}
  </>;
}
it("selects on the player first, previews automatically, and discards old materials after adjusting the range", async () => {
  await mount(<ClipTools />);
  await click("讲解片段");
  expect(document.querySelector('[role="dialog"]')).toBeNull();
  expect(api.previewClip).not.toHaveBeenCalled();
  expect(document.querySelector("output")?.textContent).toBe("1:00 – 2:00");
  await click("预览片段");
  expect(api.previewClip).toHaveBeenLastCalledWith({ video_id: 9, start_ms: 60_000, end_ms: 120_000 });
  expect(document.querySelector('input[type="text"]')).toBeNull();
  await click("调整片段");
  expect(document.querySelector('[role="dialog"]')).toBeNull();
  await click("模拟拖动进度条");
  await click("预览片段");
  expect(api.previewClip).toHaveBeenLastCalledWith({ video_id: 9, start_ms: 90_000, end_ms: 150_000 });
  await click("关闭片段讲解");
  await click("取消片段选择");
  expect(document.querySelector("output")).toBeNull();
  expect(button("讲解片段")).toBeDefined();
});
it.each([
  [0, 300_000, "0:00 – 1:00"], [500, 300_000, "0:00 – 0:00.500"],
  [900_000, 300_000, "4:00 – 5:00"], [0, 20_000, "0:00 – 0:20"],
  [.2, 300_000, "0:00 – 0:00.001"], [0, 20_000.8, "0:00 – 0:20"],
  [20_000.8, 20_000.8, "0:00 – 0:20"],
])("bounds the initial selection to the video at %s ms", async (now, durationMs, label) => {
  await mount(<ClipTools now={now} durationMs={durationMs} />);
  await click("讲解片段");
  expect(document.querySelector("output")?.textContent).toBe(label);
});
it.each([0, .5, NaN, Infinity])("disables selection when the duration has no valid millisecond range: %s", async durationMs => {
  await mount(<ClipTools durationMs={durationMs} />);
  expect(button("讲解片段").disabled).toBe(true);
  expect(document.querySelector("output")).toBeNull();
});
it("clamps an existing selection and refreshes its preview when loaded media shortens the timeline", async () => {
  await mount(<ClipTools now={299_000} />);
  await click("讲解片段");
  await click("预览片段");
  expect(api.previewClip).toHaveBeenLastCalledWith({ video_id: 9, start_ms: 239_000, end_ms: 299_000 });
  await mount(<ClipTools now={299_000} durationMs={20_000.8} />);
  expect(document.querySelector("output")?.textContent).toBe("0:19.999 – 0:20");
  expect(api.previewClip).toHaveBeenLastCalledWith({ video_id: 9, start_ms: 19_999, end_ms: 20_000 });
});
it("supports subtitle-only excerpts and shows actionable failures without a success claim", async () => {
  vi.mocked(api.previewClip).mockResolvedValue({ ...preview, images: [] });
  vi.mocked(api.shareClip).mockRejectedValue(new Error("字幕或 PPT 已更新，请重新预览"));
  await mount(); await click("预览片段");
  expect(document.body.textContent).toContain("没有精选 PPT");
  await click("复制讲解指令");
  expect(document.body.textContent).toContain("请重新预览");
  expect(document.querySelector(".codex-clip-result")).toBeNull();
});
it("shows manual copying on clipboard failure and reuses the share on retry", async () => {
  writeText.mockRejectedValueOnce(new Error("permission denied"));
  await mount(); await click("预览片段"); await click("复制讲解指令");
  expect(document.querySelector("textarea")?.value).toBe(instruction.instruction);
  await click("复制讲解指令");
  expect(document.querySelector("textarea")).toBeNull();
  expect(api.shareClip).toHaveBeenCalledTimes(1);
});
it("does not show the desktop entry or fetch history in a browser", async () => {
  desktop.enabled = false;
  await mount(<ClipTools />);
  expect(host.textContent).toBe("");
  expect(legacy.getCodexClipDiscussions).not.toHaveBeenCalled();
});
it("locks duplicate requests and keeps Escape from closing during preparation", async () => {
  let resolve: (value: typeof instruction) => void = () => {};
  vi.mocked(api.shareClip).mockReturnValue(new Promise(done => { resolve = done; }));
  await mount(); await click("预览片段"); await click("复制讲解指令");
  expect(button("复制讲解指令").disabled).toBe(true);
  await click("复制讲解指令");
  expect(close).not.toHaveBeenCalled();
  await act(async () => document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
  expect(close).not.toHaveBeenCalled();
  await act(async () => resolve(instruction));
  await act(async () => document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
  expect(close).toHaveBeenCalledTimes(1);
});

it("opening a historical discussion does not disable preparation of the current excerpt", async () => {
  vi.mocked(legacy.getCodexClipDiscussions).mockResolvedValue([{ ...discussion, start_ms: 0, end_ms: 30_000 }]);
  vi.mocked(legacy.openSavedCodexClip).mockResolvedValue({ opened: true });
  await mount(); await click("预览片段");
  await click("打开片段讨论 1：0:00 – 0:30");
  expect(legacy.openSavedCodexClip).toHaveBeenCalledWith("r");
  expect(button("复制讲解指令").disabled).toBe(false);
  await click("复制讲解指令");
  expect(api.shareClip).toHaveBeenCalledWith(expect.objectContaining({ start_ms: 60_000, end_ms: 120_000 }));
});

it("explains failed image loading and allows continuing after deselecting the failed image", async () => {
  await mount(); await click("预览片段");
  await act(async () => document.querySelector("img")!.dispatchEvent(new Event("error")));
  expect(document.body.textContent).toContain("所选图片读取失败");
  expect(button("复制讲解指令").disabled).toBe(true);
  await act(async () => document.querySelector<HTMLInputElement>('input[type="checkbox"]')!.click());
  expect(button("复制讲解指令").disabled).toBe(false);
  await click("复制讲解指令");
  expect(api.shareClip).toHaveBeenCalledWith(expect.objectContaining({ slide_ids: [2] }));
});

it("labels a slow preview as reading and discards stale preview content if reloading fails", async () => {
  await mount(); await click("预览片段");
  let reject: (reason: Error) => void = () => {};
  vi.mocked(api.previewClip).mockReturnValueOnce(new Promise((_, fail) => { reject = fail; }));
  await click("预览片段");
  expect(button("正在读取片段…").disabled).toBe(true);
  expect(document.querySelector(".codex-clip-subtitles")).toBeNull();
  expect(document.querySelector('[role="dialog"]')?.getAttribute("aria-busy")).toBe("true");
  await act(async () => reject(new Error("读取失败")));
  expect(button("复制讲解指令").disabled).toBe(true);
  expect(document.body.textContent).toContain("读取失败");
});

it("retries failed history loading and distinguishes its material counts", async () => {
  vi.mocked(legacy.getCodexClipDiscussions).mockRejectedValueOnce(new Error("临时读取失败"))
    .mockResolvedValue([{ ...discussion, start_ms: 0, end_ms: 30_000,
      image_count: 2, created_at: "2026-11-07 10:00:00" }]);
  await mount();
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 20)); });
  expect(document.body.textContent).toContain("讨论记录读取失败");
  await click("重试读取记录");
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 20)); });
  expect(legacy.getCodexClipDiscussions).toHaveBeenCalledTimes(2);
  expect(button("打开片段讨论 1：0:00 – 0:30")).toBeDefined();
  expect(document.querySelector(".codex-clip-history")?.textContent).toContain("2 张 PPT");
  expect(document.querySelector(".codex-clip-history")?.textContent).not.toContain("Invalid Date");
});
