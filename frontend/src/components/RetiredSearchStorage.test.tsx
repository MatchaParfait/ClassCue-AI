import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { RetiredSearchStorage } from "./RetiredSearchStorage";

const fixturePlan = { plan_id: "verified-plan", model: { state: "skipped", path: "/legacy/embedding",
  reason: "旧模型保留" },
index: { state: "owned", path: "/library/project.db", chunks: 2, payload_bytes: 5000 },
skipped: [{ path: "/runtime/shared", reason: "共享运行环境保留" }] };

let host: HTMLDivElement, root: Root, client: QueryClient;
let requests: Request[], plan: typeof fixturePlan, availability: () => Response;
beforeEach(() => {
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  host = document.createElement("div"); document.body.append(host);
  root = createRoot(host);
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  requests = [];
  plan = structuredClone(fixturePlan);
  availability = () => Response.json({ available: true });
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    const request = new Request(new URL(path, "http://localhost"), init);
    requests.push(request);
    const endpoint = new URL(request.url).pathname;
    if (endpoint.endsWith("/preview")) return Response.json(plan);
    // Exercise the actual request wrapper and Fetch's inferred Content-Type.
    if (endpoint.endsWith("/clean")) return request.headers.get("Content-Type") === "application/json"
      ? Response.json({ released_bytes: 0, removed_chunks: 2 }) : new Response(null, { status: 422 });
    return availability();
  }));
});
afterEach(() => { act(() => root.unmount()); host.remove(); client.clear(); vi.unstubAllGlobals(); });

async function mount() {
  await act(async () => root.render(<QueryClientProvider client={client}><RetiredSearchStorage active /></QueryClientProvider>));
}
async function eventually(check: () => void) {
  for (let i = 0; i < 25; i++) {
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 10)); });
    try { check(); return; } catch (error) { if (i === 24) throw error; }
  }
}
const button = (label: string) => [...host.querySelectorAll("button")].find(item => item.textContent === label);
function choose(label: string) {
  const control = button(label);
  expect(control).toBeDefined();
  act(() => control!.click());
}
const called = (suffix: string) => requests.filter(request => new URL(request.url).pathname.endsWith(suffix));

it("does not offer installation or cleanup on a fresh install", async () => {
  availability = () => Response.json({ available: false });
  await mount();
  await eventually(() => expect(client.getQueryState(["retired-search-storage"])?.status).toBe("success"));
  expect(host.textContent).toBe("");
  expect(called("/clean")).toHaveLength(0);
});

it("distinguishes a failed status check from no cache and allows retry", async () => {
  availability = () => Response.json({ detail: "临时不可用" }, { status: 503 });
  await mount();
  await eventually(() => expect(host.querySelector('[role="alert"]')?.textContent).toContain("未能读取旧检索缓存状态"));
  expect(button("检查旧检索缓存")).toBeUndefined();
  availability = () => Response.json({ available: false });
  choose("重试检查");
  await eventually(() => expect(host.textContent).toBe(""));
  expect(called("/retired-search")).toHaveLength(2);
  expect(called("/clean")).toHaveLength(0);
});

it("displays legacy model files read-only when there is no owned index", async () => {
  plan.index.state = "absent";
  await mount();
  await eventually(() => expect(button("检查旧检索缓存")).toBeDefined());
  choose("检查旧检索缓存");
  await eventually(() => expect(host.textContent).toContain("旧模型（保留）"));
  expect(host.textContent).toContain("/legacy/embedding");
  expect(button("移除旧向量索引")).toBeUndefined();
  expect(button("仅隔离模型，可恢复")).toBeUndefined();
  expect(called("/clean")).toHaveLength(0);
});

it("only sends a JSON release after final confirmation, and describes the index result", async () => {
  await mount();
  await eventually(() => expect(button("检查旧检索缓存")).toBeDefined());
  choose("检查旧检索缓存");
  await eventually(() => expect(host.textContent).toContain("/legacy/embedding"));
  expect(host.textContent).toContain("/library/project.db");
  expect(host.textContent).toContain("共享运行环境保留");
  expect(host.textContent).toContain("不等于磁盘释放");
  choose("移除旧向量索引");
  expect(called("/clean")).toHaveLength(0);
  choose("取消");
  choose("暂不处理");
  expect(called("/clean")).toHaveLength(0);
  choose("检查旧检索缓存");
  await eventually(() => expect(button("移除旧向量索引")).toBeDefined());
  choose("移除旧向量索引");
  choose("确认移除旧向量索引");
  await eventually(() => expect(host.querySelector('[role="status"]')?.textContent).toContain("已移除 2 个旧向量片段"));
  expect(host.textContent).not.toContain("移除文件 0 B");
  expect(called("/clean")).toHaveLength(1);
  const [release] = called("/clean");
  expect(release.headers.get("Content-Type")).toBe("application/json");
  expect(await release.json()).toEqual({ action: "release", plan_id: plan.plan_id, confirm: true });
});
