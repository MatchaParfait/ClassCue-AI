// RETIRED_SEARCH_QA=1 node tests/frontend_workbench.cjs — real API against an isolated v0.3.x fixture.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

module.exports = async function checkRetiredSearch({ page, origin, fixture, requests, base }) {
  const endpoint = "/api/maintenance/retired-search";
  const statusUrl = new URL(endpoint, origin).href;
  const viewport = page.viewportSize();
  let failStatus = true;
  const handle = route => {
    if (route.request().method() !== "GET" || !failStatus) return route.fallback();
    failStatus = false;
    // Only the initial read is simulated. All previews and writes go to the real disposable API.
    return route.fulfill({ status: 503, json: { detail: "Synthetic temporary failure." } });
  };
  const cleanCalls = () => requests.filter(entry => entry.startsWith(`POST ${endpoint}/clean`)).length;
  const waitFor = (suffix, method) => page.waitForResponse(reply =>
    new URL(reply.url()).pathname === `${endpoint}${suffix}` && reply.request().method() === method);
  const model = path.join(fixture, "models", "embeddings", "qwen3-embedding-0.6b");
  const index = path.join(path.dirname(fixture), "workspace", "project.db");
  const modelFiles = () => fs.readdirSync(model).sort().map(name => [name, fs.readFileSync(path.join(model, name))]);
  const originalModel = modelFiles();
  const readSubtitles = async () => {
    const url = new URL("/api/library/search", base);
    url.searchParams.set("q", "分治算法");
    const response = await fetch(url);
    assert.equal(response.status, 200);
    return response.json();
  };
  const originalSubtitles = await readSubtitles();
  assert.ok(originalSubtitles.items.length > 0);

  await page.route(statusUrl, handle);
  try {
    await page.goto(new URL("/settings?section=storage", origin).href);
    const section = page.getByRole("region", { name: "旧课程检索缓存", exact: true });
    const button = (name) => section.getByRole("button", { name, exact: true });
    const examine = button("检查旧检索缓存");
    await section.getByRole("alert").filter({ hasText: /^未能读取旧检索缓存状态，请重试。$/ }).waitFor();
    const [checked] = await Promise.all([waitFor("", "GET"), button("重试检查").click()]);
    assert.equal(checked.status(), 200, await checked.text());
    assert.deepEqual(await checked.json(), { available: true });
    await examine.waitFor();

    const inspect = async () => {
      const [reply] = await Promise.all([waitFor("/preview", "POST"), examine.click()]);
      assert.equal(reply.status(), 200, await reply.text());
      const plan = await reply.json();
      // Never send a destructive request if either resource points out of the test run.
      assert.equal(path.resolve(plan.model.path), model);
      assert.equal(path.resolve(plan.index.path), index);
      assert.equal(plan.model.state, "skipped");
      await section.getByText(plan.model.path, { exact: true }).waitFor();
      return plan;
    };
    const visibleInsideSection = async (action) => {
      // Require a painted box, not just a button mounted in the DOM.
      assert.equal(await action.isVisible(), true, await action.textContent());
      const [box, parent] = await Promise.all([action.boundingBox(), section.boundingBox()]);
      assert.ok(box.width > 0 && box.x >= parent.x - 1 && box.x + box.width <= parent.x + parent.width + 1);
    };
    const release = button("移除旧向量索引");
    const confirm = button("确认移除旧向量索引");
    const postpone = button("暂不处理");
    for (const width of [1316, 390]) {
      await page.setViewportSize({ ...viewport, width });
      assert.equal((await inspect()).index.state, "owned");
      assert.equal(await button("仅隔离模型，可恢复").count(), 0);
      await visibleInsideSection(release);
      await visibleInsideSection(postpone);
      await release.click();
      await visibleInsideSection(confirm);
      assert.equal(cleanCalls(), 0, "opening confirmation must not call cleanup");
      await button("取消").click();
      await visibleInsideSection(release);
      await postpone.click();
      assert.equal(await release.count(), 0);
      assert.equal(cleanCalls(), 0, "cancel or postpone must not call cleanup");
    }

    const plan = await inspect();
    assert.equal(plan.index.chunks, 1);
    await release.click();
    const [removed] = await Promise.all([waitFor("/clean", "POST"), confirm.click()]);
    assert.match(removed.request().headers()["content-type"] ?? "", /^application\/json/i);
    assert.deepEqual(removed.request().postDataJSON(), { action: "release", plan_id: plan.plan_id, confirm: true });
    assert.equal(removed.status(), 200, await removed.text());
    const result = await removed.json();
    assert.equal(result.removed_chunks, 1);
    assert.equal(result.released_bytes, 0);
    await section.getByRole("status").filter({ hasText: /^已移除 1 个旧向量片段，数据库内部空间可复用。$/ }).waitFor();

    assert.equal((await inspect()).index.state, "absent");
    assert.equal(await release.count(), 0, "a retained model alone must not offer cleanup");
    assert.equal(cleanCalls(), 1);
    assert.deepEqual(modelFiles(), originalModel);
    assert.ok(fs.statSync(index).isFile());
    assert.deepEqual(await readSubtitles(), originalSubtitles);
  } finally {
    await page.unroute(statusUrl, handle);
    await page.setViewportSize(viewport);
  }
};
