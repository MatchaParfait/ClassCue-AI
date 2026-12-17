const assert = require("node:assert/strict");

module.exports = async function checkRetiredSearch({ page, origin }) {
  const endpoint = /\/api\/maintenance\/retired-search(?:\/.*)?$/;
  let cleanupRequests = 0;
  let isolated = false;
  const handle = (route) => {
    const pathname = new URL(route.request().url()).pathname;
    let json = { available: true };
    if (pathname.endsWith("/preview")) {
      json = {
        plan_id: "browser-fixture",
        model: { state: isolated ? "isolated" : "owned", can_restore: isolated,
          path: "/fixture/models/old-embedding", files: ["ready.json"], bytes: 2048 },
        index: { state: "owned", path: "/fixture/project.db", chunks: 2, payload_bytes: 256 },
        skipped: [],
      };
    }
    if (pathname.endsWith("/clean")) {
      cleanupRequests++;
      return route.fulfill({ status: 409, json: { detail: "The browser fixture never modifies files." } });
    }
    return route.fulfill({ json });
  };
  const viewport = page.viewportSize();
  await page.route(endpoint, handle);
  try {
    await page.goto(new URL("/settings?section=storage", origin).href);
    const section = page.getByRole("region", { name: "旧课程检索缓存", exact: true });
    const button = (name) => section.getByRole("button", { name, exact: true });
    const examine = button("检查旧检索缓存");
    const visibleInsideSection = async (action) => {
      // Require a painted box, not just a button mounted in the DOM.
      assert.equal(await action.isVisible(), true, await action.textContent());
      const [box, parent] = await Promise.all([action.boundingBox(), section.boundingBox()]);
      assert.ok(box.width > 0 && box.x >= parent.x - 1 && box.x + box.width <= parent.x + parent.width + 1);
    };
    for (const width of [1316, 390]) {
      isolated = width < 500;
      await page.setViewportSize({ ...viewport, width });
      await examine.click();
      await section.getByText("/fixture/models/old-embedding", { exact: true }).waitFor();
      const first = button(isolated ? "将模型恢复原位" : "仅隔离模型，可恢复");
      const release = button("永久释放所列资源");
      const postpone = button("暂不处理");
      for (const action of [first, release, postpone]) await visibleInsideSection(action);
      for (const action of [first, release]) {
        const label = await action.textContent();
        await action.click();
        await visibleInsideSection(button("确认" + label));
        await button("取消").click();
        await visibleInsideSection(action);
      }
      await postpone.click();
      assert.equal(await release.count(), 0);
      assert.equal(cleanupRequests, 0, "cancel or postpone must not call cleanup");
    }
  } finally {
    await page.unroute(endpoint, handle);
    await page.setViewportSize(viewport);
  }
};
