import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { request } from "../api/client";
import { RetiredSearchStorage } from "./RetiredSearchStorage";

vi.mock("../api/client", () => ({ request: vi.fn() }));

const plan = { plan_id: "verified-plan", model: { state: "owned", path: "/legacy/embedding",
  files: ["config.json", "model.safetensors"], bytes: 2000 },
index: { state: "owned", path: "/library/project.db", chunks: 2, payload_bytes: 5000 },
skipped: [{ path: "/runtime/shared", reason: "共享运行环境保留" }] };

let host: HTMLDivElement, root: Root, client: QueryClient;
beforeEach(() => {
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  host = document.createElement("div"); document.body.append(host);
  root = createRoot(host);
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  vi.mocked(request).mockReset().mockImplementation(async path => (
    path.endsWith("/preview") ? plan : path.endsWith("/clean") ? { released_bytes: 2000, removed_chunks: 2 } : { available: true }
  ) as never);
});
afterEach(() => { act(() => root.unmount()); host.remove(); client.clear(); });

async function mount() {
  await act(async () => root.render(<QueryClientProvider client={client}><RetiredSearchStorage active /></QueryClientProvider>));
}
async function eventually(check: () => void) {
  for (let i = 0; i < 25; i++) {
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 10)); });
    try { check(); return; } catch (error) { if (i === 24) throw error; }
  }
}
function choose(label: string) {
  const button = [...host.querySelectorAll("button")].find(item => item.textContent === label);
  expect(button).toBeDefined();
  act(() => button!.click());
}
const called = (suffix: string) => vi.mocked(request).mock.calls.filter(([path]) => path.endsWith(suffix));

it("does not offer installation or cleanup on a fresh install", async () => {
  vi.mocked(request).mockResolvedValue({ available: false });
  await mount();
  await eventually(() => expect(request).toHaveBeenCalledTimes(1));
  expect(host.textContent).toBe("");
  expect(called("/clean")).toHaveLength(0);
});

it("shows what was recognized and skips unowned files; only final confirmation sends release", async () => {
  await mount();
  await eventually(() => expect(host.textContent).toContain("检查旧检索缓存"));
  choose("检查旧检索缓存");
  await eventually(() => expect(host.textContent).toContain("/legacy/embedding"));
  expect(host.textContent).toContain("/library/project.db");
  expect(host.textContent).toContain("共享运行环境保留");
  expect(host.textContent).toContain("不等于磁盘释放");
  choose("永久释放所列资源");
  expect(called("/clean")).toHaveLength(0);
  choose("取消");
  choose("暂不处理");
  expect(called("/clean")).toHaveLength(0);
  choose("检查旧检索缓存");
  await eventually(() => expect(host.textContent).toContain("永久释放所列资源"));
  choose("永久释放所列资源");
  choose("确认永久释放所列资源");
  await eventually(() => expect(host.textContent).toContain("已移除 2 个旧向量片段"));
  expect(called("/clean")).toHaveLength(1);
  expect(JSON.parse(String(called("/clean")[0][1]?.body))).toEqual({
    action: "release", plan_id: plan.plan_id, confirm: true,
  });
});
