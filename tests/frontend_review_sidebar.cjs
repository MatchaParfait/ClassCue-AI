// Run after the frontend build. All media and API writes use a disposable fixture.
const { chromium } = require("./playwright.cjs");
const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const http = require("node:http");
const net = require("node:net");
const path = require("node:path");

const root = path.resolve(__dirname, "..");
const output = path.join(root, ".runtime", `review-sidebar-qa-${Date.now()}`);
const preference = "classroom-review-sidebar-collapsed";
let fixture, browser, server, page, logs = "";

async function main() {
  const application = path.join(output, "application");
  fs.mkdirSync(application, { recursive: true });
  for (const name of ["api", "classcue", "scripts"]) fs.cpSync(path.join(root, name), path.join(application, name), {
    recursive: true, filter: file => fs.statSync(file).isDirectory() ? !file.includes("__pycache__") : file.endsWith(".py"),
  });
  for (const name of ["pyproject.toml", "release_config.json", "uv.lock"])
    fs.copyFileSync(path.join(root, name), path.join(application, name));
  const socket = net.createServer();
  await new Promise(resolve => socket.listen(0, "127.0.0.1", resolve));
  const port = socket.address().port;
  await new Promise(resolve => socket.close(resolve));
  const base = `http://127.0.0.1:${port}`;
  fixture = spawn(process.env.CLASSROOM_TEST_PYTHON || path.join(root, ".runtime/review-venv/Scripts/python.exe"),
    [path.join(__dirname, "fixtures/workbench_server.py"), output, String(port)],
    { cwd: application, windowsHide: true, env: { ...process.env, PYTHONUTF8: "1" } });
  for (const stream of [fixture.stdout, fixture.stderr])
    stream.on("data", data => { logs = (logs + data).slice(-6000); });
  fixture.on("error", error => { logs += error.message; });
  let ready = false;
  for (let attempt = 0; attempt < 300; attempt++) {
    if (fixture.exitCode !== null) throw new Error(logs);
    try { if ((await fetch(`${base}/api/health`)).ok) { ready = true; break; } } catch {}
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  assert.ok(ready, `Fixture did not start: ${logs}`);
  const dist = path.join(root, "frontend/dist");
  server = http.createServer((request, response) => {
    const pathname = decodeURIComponent(new URL(request.url, "http://127.0.0.1").pathname);
    const candidate = path.resolve(dist, `.${pathname}`);
    if (!candidate.startsWith(`${dist}${path.sep}`) && candidate !== dist) {
      response.writeHead(404).end(); return;
    }
    const file = fs.existsSync(candidate) && fs.statSync(candidate).isFile() ? candidate : path.join(dist, "index.html");
    const types = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".png": "image/png",
      ".webp": "image/webp", ".woff": "font/woff", ".woff2": "font/woff2" };
    response.writeHead(200, { "Content-Type": types[path.extname(file)] || "application/octet-stream" });
    fs.createReadStream(file).pipe(response);
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const origin = `http://127.0.0.1:${server.address().port}`;
  browser = await chromium.launch({
    executablePath: process.env.EDGE_EXECUTABLE || "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", headless: true,
  });
  page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  page.setDefaultTimeout(15000);
  const errors = [], requests = [], geometry = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/api/**", async route => {
    const request = route.request(), url = new URL(request.url()), endpoint = url.pathname;
    requests.push(`${request.method()} ${endpoint}`);
    const json = value => route.fulfill({ contentType: "application/json", body: JSON.stringify(value) });
    if (endpoint === "/api/jobs/recent" || endpoint === "/api/jobs/paused") return json([]);
    if (endpoint === "/api/batch/latest") return json(null);
    if (endpoint === "/api/updates") return json({ announcements: [], preferences: {} });
    if (endpoint.startsWith("/api/asr/") || (endpoint.startsWith("/api/settings/") && !endpoint.endsWith("recall-selection")))
      return json(endpoint.endsWith("recall-schemes") ? [] : {});
    if (endpoint.includes("/codex/")) return json({ items: [] });
    assert.ok(!/\/(process|prepare|verify|analyze|check)$/.test(endpoint), `No model or paid calls: ${endpoint}`);
    const response = await route.fetch({ url: `${base}${endpoint}${url.search}`,
      headers: { ...request.headers(), origin: base, referer: `${base}/` } });
    if (/^\/api\/videos\/\d+$/.test(endpoint)) return json({
      ...await response.json(), display_name: "合成课程_线性回归与最小二乘法_课堂复习_用于验证很长的视频标题和展开按钮始终不会发生重叠_2026",
    });
    if (/\/markers$/.test(endpoint) && request.method() === "GET") {
      const markers = await response.json();
      return json([...markers, ...Array.from({ length: 15 }, (_, index) => ({
        ...markers[0], id: 1000 + index, title: `合成考点 ${index + 1}`,
      }))]);
    }
    return route.fulfill({ response });
  });
  const collapse = () => page.getByRole("button", { name: "折叠复习侧栏", exact: true });
  const expand = () => page.getByRole("button", { name: "展开复习侧栏", exact: true });
  const sidebar = () => page.locator(".study-sidebar");
  const player = () => page.locator(".video-player");
  const playerReady = async () => {
    await player().waitFor();
    await page.waitForFunction(() => document.querySelector(".video-player")?.readyState >= 2);
  };
  const focused = () => page.locator(".review-sidebar-toggle").evaluate(button => button === document.activeElement);
  const collapsed = async value => {
    assert.equal(await sidebar().isVisible(), !value);
    assert.equal(await page.locator(".review-sidebar-toggle").getAttribute("aria-expanded"), String(!value));
    assert.equal(await page.locator(".review-sidebar-toggle").getAttribute("aria-controls"), await sidebar().getAttribute("id"));
    assert.equal(await page.evaluate(key => localStorage.getItem(key), preference), String(value));
  };
  const measure = () => page.evaluate(() => {
    const rect = selector => document.querySelector(selector).getBoundingClientRect().toJSON();
    return { player: rect(".video-frame"), main: rect(".study-main"), grid: rect(".study-grid"),
      title: rect(".video-section h1"), actions: rect(".video-heading-actions"), toggle: rect(".review-sidebar-toggle"),
      overflow: document.documentElement.scrollWidth > innerWidth,
      gap: getComputedStyle(document.querySelector(".study-grid")).columnGap };
  });
  await page.goto(`${origin}/review/1`);
  await playerReady();
  await player().evaluate(async video => {
    video.muted = true; await video.play();
    await new Promise(resolve => video.requestVideoFrameCallback(resolve));
    video.pause(); video.currentTime = 0;
  });
  assert.equal(await sidebar().isVisible(), true, "first visit defaults to expanded");
  for (const [width, height] of [[1280, 900], [1440, 900], [1920, 1080], [760, 900]]) {
    await page.setViewportSize({ width, height });
    const before = await measure();
    await page.screenshot({ path: path.join(output, `${width}-expanded.png`), animations: "disabled" });
    await collapse().click();
    await collapsed(true);
    assert.ok(await focused(), "focus follows the restore button");
    const after = await measure();
    assert.ok(after.player.width > before.player.width + 200 || width === 760, `${width}: player gains sidebar space`);
    assert.ok(Math.abs(after.main.width - after.grid.width) < 1, "no reserved sidebar width");
    assert.equal(after.gap, "0px");
    assert.equal(after.overflow, false, `${width}: no horizontal overflow`);
    assert.ok(after.title.right <= after.actions.left + 1, "long title cannot collide with actions");
    assert.ok(after.toggle.right <= width && after.toggle.left >= 0, "restore remains in viewport");
    assert.ok(Math.abs(after.player.width / after.player.height - 16 / 9) < .01);
    geometry.push({ width, expanded: before.player.width, collapsed: after.player.width });
    await page.screenshot({ path: path.join(output, `${width}-collapsed.png`), animations: "disabled" });
    await expand().click();
    await collapsed(false);
    assert.ok(await focused(), "focus returns to the collapse button");
  }
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.evaluate(() => { window.__sidebarPlayer = document.querySelector(".video-player"); });
  await player().evaluate(async video => {
    video.currentTime = 1; video.playbackRate = 1.5; video.volume = .35; await video.play();
  });
  await collapse().click();
  await page.waitForFunction(() => document.querySelector(".video-player").currentTime > 1.3);
  assert.ok(await player().evaluate(video => video === window.__sidebarPlayer && !video.paused));
  await expand().click();
  await player().evaluate(video => { video.pause(); video.currentTime = 2; });
  await collapse().focus();
  await page.keyboard.press("Enter");
  await collapsed(true);
  await page.keyboard.press("Space");
  await collapsed(false);
  assert.deepEqual(await player().evaluate(video => ({
    same: video === window.__sidebarPlayer, paused: video.paused, time: video.currentTime, rate: video.playbackRate, volume: video.volume,
  })), { same: true, paused: true, time: 2, rate: 1.5, volume: .35 }, "keyboard toggle preserves playback");

  const row = page.locator(".marker-item").first();
  await row.locator(".marker-main").click();
  await player().evaluate(video => video.pause());
  await page.getByRole("tab", { name: "已看", exact: true }).click();
  await row.locator(".quote-toggle").click();
  await collapse().click(); await expand().click();
  assert.equal(await page.getByRole("tab", { name: "已看", exact: true }).getAttribute("aria-selected"), "true");
  assert.equal(await row.locator(".quote-toggle").getAttribute("aria-expanded"), "true");
  assert.ok(await row.evaluate(node => node.classList.contains("is-selected")));
  await page.getByRole("tab", { name: "全部", exact: true }).click();
  await page.locator(".marker-list").evaluate(list => { list.scrollTop = 260; });
  const scroll = await page.locator(".marker-list").evaluate(list => list.scrollTop);
  assert.ok(scroll > 0);
  await collapse().click(); await expand().click();
  assert.equal(await page.locator(".marker-list").evaluate(list => list.scrollTop), scroll);

  await page.locator(".marker-edit-time").first().click();
  await page.getByRole("button", { name: "保存当前播放位置", exact: true }).waitFor();
  await collapse().click(); await expand().click();
  await page.getByRole("button", { name: "保存当前播放位置", exact: true }).waitFor();
  await collapse().click();
  await page.keyboard.press("w");
  await page.getByRole("status").filter({ hasText: "已新增手动题目" }).waitFor();
  await collapsed(true);
  await page.keyboard.press("Tab");
  assert.equal(await page.evaluate(() => Boolean(document.activeElement.closest(".study-sidebar"))), false);
  await expand().click();
  assert.equal(await page.getByRole("tab", { name: /^题目提取/ }).getAttribute("aria-selected"), "true");
  await page.locator(".is-manual-question .marker-main").click();
  const draft = page.getByRole("textbox", { name: "题目名称", exact: true });
  await draft.fill("未保存的合成题目名称");
  await collapse().click(); await expand().click();
  assert.equal(await draft.inputValue(), "未保存的合成题目名称");
  await page.getByRole("button", { name: "取消修改名称", exact: true }).click();
  await collapse().click();
  await page.reload(); await playerReady(); await collapsed(true);
  await page.goto(`${origin}/review/6`); await playerReady(); await collapsed(true);
  await page.getByRole("link", { name: "返回视频库", exact: true }).click();
  await page.locator(".library-inner").waitFor();
  await page.locator('.library-inner [data-library-key="video-1"] .library-thumbnail-link').click();
  await playerReady(); await collapsed(true);
  await page.locator('.review-tab-link[href="/review/6"]').click();
  await playerReady(); await collapsed(true);
  await page.locator('.review-tab-link[href="/review/1"]').click();
  await playerReady(); await collapsed(true);
  await expand().click(); await page.reload(); await playerReady(); await collapsed(false);
  await page.emulateMedia({ reducedMotion: "reduce" });
  await collapse().click(); await expand().click();
  await page.evaluate(() => document.documentElement.setAttribute("data-ui-theme", "square"));
  await collapse().click();
  const square = await measure();
  assert.ok(Math.abs(square.main.width - square.grid.width) < 1 && !square.overflow, "square theme releases the column");
  await expand().click();
  await page.screenshot({ path: path.join(output, "square-expanded.png"), animations: "disabled" });
  assert.deepEqual(errors, [], "no uncaught browser errors");
  fs.writeFileSync(path.join(output, "results.json"), JSON.stringify({ geometry, errors, requests }, null, 2));
  console.log(JSON.stringify({ passed: true, geometry, evidence: output }));
}

main().catch(async error => {
  if (page) await page.screenshot({ path: path.join(output, "failure.png"), animations: "disabled" }).catch(() => {});
  console.error(error); process.exitCode = 1;
}).finally(async () => {
  await browser?.close();
  if (server) await new Promise(resolve => server.close(resolve));
  if (fixture && fixture.exitCode === null) {
    const exited = new Promise(resolve => fixture.once("exit", resolve));
    fixture.kill(); await exited;
  }
});
