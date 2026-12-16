// Run via tests/run_validation.cjs --build. Owns only the disposable application.
const assert = require("node:assert/strict");
const { createHash } = require("node:crypto");
const { execFileSync, spawn } = require("node:child_process");
const fs = require("node:fs");
const net = require("node:net");
const path = require("node:path");
const { setTimeout: wait } = require("node:timers/promises");
const root = path.resolve(__dirname, "../../..");
const { run, frontendDist, testPython } = require(path.join(root, "tests/artifacts.cjs"));
const { chromium } = require(path.join(root, "tests/playwright.cjs"));

function freePort(port) {
  const socket = net.createServer();
  return new Promise((resolve, reject) => {
    socket.once("error", reject);
    socket.listen(port, "127.0.0.1", () => {
      const value = socket.address().port;
      socket.close(error => error ? reject(error) : resolve(value));
    });
  });
}

const digest = bytes => createHash("sha256").update(bytes).digest("hex");
const json = async (origin, url, init) => {
  const response = await fetch(origin + url, { signal: AbortSignal.timeout(3500), ...init });
  assert.ok(response.ok, `${url}: HTTP ${response.status}`);
  return response.json();
};

async function main() {
  const args = process.argv.slice(2);
  assert.ok(args.length === 0 || (args.length === 2 && args[0] === "--port"
    && /^\d+$/.test(args[1]) && Number(args[1]) > 1023 && Number(args[1]) < 65536),
  "Usage: verify-search.cjs [--port 1024..65535]");
  const context = run();
  const dist = frontendDist();
  const evidence = context.directory("browser", "visual-verification");
  const scratch = context.directory("scratch", "visual-verification");
  const app = path.join(scratch, "application");
  const fixtureData = path.join(scratch, "workspace");
  const record = {
    feature: "search-review", viewport: [1440, 960], query: "分治",
    motion: process.env.CLASSCUE_MOTION === "normal" ? "no-preference" : "reduce",
    commit: execFileSync("git", ["rev-parse", "HEAD"], { cwd: root, encoding: "utf8" }).trim(),
    trackedChanges: execFileSync("git", ["status", "--porcelain", "--untracked-files=no"],
      { cwd: root, encoding: "utf8", env: { ...process.env, GIT_OPTIONAL_LOCKS: "0" } }).trim() !== "",
    helperSha256: digest(fs.readFileSync(__filename)),
    indexSha256: digest(fs.readFileSync(path.join(dist, "index.html"))),
    steps: [], unexpectedRequests: [], observedWrites: [], pageErrors: [],
  };
  console.log(`Evidence: ${evidence}`);
  let fixture, exited, browser, page, port, interrupted = false;
  function interrupt() {
    interrupted = true;
    if (fixture?.pid && fixture.exitCode === null) fixture.kill();
    if (browser) void browser.close().catch(() => {});
  }
  process.once("SIGINT", interrupt);
  process.once("SIGTERM", interrupt);
  try {
    fs.mkdirSync(app);
    for (const name of ["pyproject.toml", "release_config.json", "uv.lock"])
      fs.copyFileSync(path.join(root, name), path.join(app, name));
    for (const name of ["api", "classcue", "scripts"]) {
      fs.cpSync(path.join(root, name), path.join(app, name), {
        recursive: true, filter: item => fs.statSync(item).isDirectory()
          ? path.basename(item) !== "__pycache__" : item.endsWith(".py"),
      });
    }
    fs.cpSync(dist, path.join(app, "frontend", "dist"), { recursive: true });
    port = await freePort(Number(args[1] || 0)); // Never reuse or stop an existing service.
    const origin = `http://127.0.0.1:${port}`;
    const env = Object.fromEntries(Object.entries(process.env)
      .filter(([key]) => !/(?:_API_KEY|_TOKEN|_PASSWORD|_SECRET)$/i.test(key)
        && !/^(CLASSROOM_|VITE_|PYTHONPATH$)/i.test(key)));
    assert.ok(!interrupted, "Verification interrupted");
    fixture = spawn(testPython(), [path.join(root, "tests/fixtures/workbench_server.py"), scratch, String(port)], {
      cwd: app, windowsHide: true, env: {
        ...env, CLASSROOM_DATA_ROOT: fixtureData, SEARCH_QA: "1", PYTHONUTF8: "1", PYTHONDONTWRITEBYTECODE: "1",
      },
    });
    exited = new Promise(resolve => fixture.once("close", resolve));
    fixture.once("error", error => { record.fixtureError = error.message; });
    const logPath = path.join(evidence, "fixture.log");
    fs.writeFileSync(logPath, `Starting isolated fixture on loopback, PID ${fixture.pid ?? "unavailable"}\n`);
    const log = data => fs.appendFileSync(logPath, data);
    fixture.stdout.on("data", log);
    fixture.stderr.on("data", log);

    // Doctor: health alone is insufficient; insist on the seeded library and this build.
    let health;
    for (let i = 0; i < 200 && !health; i++) {
      assert.ok(!interrupted && !record.fixtureError && fixture.exitCode === null,
        record.fixtureError || "Fixture exited; see fixture.log");
      health = await json(origin, "/api/health", { signal: AbortSignal.timeout(700) }).catch(() => null);
      if (!health) await wait(100);
    }
    assert.equal(health?.service, "classroom-video-study");
    const [library, identity] = await Promise.all([
      json(origin, "/api/library/status"), json(origin, "/__classroom/frontend-identity"),
    ]);
    assert.equal(health.library_id, library.library_id);
    assert.equal(fs.realpathSync(library.data_root), fs.realpathSync(fixtureData));
    assert.equal(library.video_count, 24);
    assert.equal(library.active_job_id, null);
    assert.equal(identity.mode, "static");
    assert.equal(identity.build, record.indexSha256.slice(0, 16));
    const index = await fetch(origin, { signal: AbortSignal.timeout(3500) });
    assert.equal(digest(Buffer.from(await index.arrayBuffer())), record.indexSha256);
    record.doctor = { port, pid: fixture.pid, version: health.version, build: identity.build, videos: library.video_count };
    console.log(`Doctor OK: PID ${fixture.pid}, port ${port}, static build ${identity.build}, 24 synthetic videos`);

    const executablePath = process.env.CLASSROOM_BROWSER_EXECUTABLE || process.env.EDGE_EXECUTABLE;
    browser = await chromium.launch({ ...(executablePath ? { executablePath } : {}), headless: true });
    assert.ok(!interrupted, "Verification interrupted");
    const viewport = { width: record.viewport[0], height: record.viewport[1] };
    const browserContext = await browser.newContext({
      viewport, locale: "zh-CN", reducedMotion: record.motion, serviceWorkers: "block",
      ...(process.env.CLASSCUE_RECORD === "1" ? { recordVideo: { dir: evidence, size: viewport } } : {}),
    });
    await browserContext.route("**/*", route => {
      const request = route.request();
      const target = new URL(request.url());
      const method = request.method();
      if (target.protocol === "data:" || target.protocol === "blob:") return route.continue();
      const pathname = target.pathname;
      const entry = `${method} ${pathname}`;
      const expectedWrite = method === "PUT" && [
        "/api/settings/recall-selection", "/api/videos/13/study-progress",
      ].includes(pathname);
      if (target.origin === origin && (method === "GET" || method === "HEAD" || expectedWrite)) {
        if (expectedWrite) record.observedWrites.push(entry);
        return route.continue();
      }
      record.unexpectedRequests.push(target.origin === origin ? entry : `${method} ${target.origin}`);
      return route.abort();
    });
    page = await browserContext.newPage();
    page.setDefaultTimeout(10000);
    await page.addInitScript(() => {
      // Observe the native seek event before autoplay can advance the sampled time.
      window.__verificationSeeks = [];
      document.addEventListener("seeking", event => {
        if (event.target.matches?.(".video-player")) window.__verificationSeeks.push(event.target.currentTime);
      }, { capture: true });
    });
    page.on("pageerror", error => record.pageErrors.push(error.message));
    const streams = [];
    page.on("response", response => {
      if (new URL(response.url()).pathname === "/api/videos/13/stream") streams.push(response.status());
    });
    const button = name => page.getByRole("button", { name, exact: true });
    const shot = async name => {
      await page.evaluate(() => document.fonts.ready);
      await page.screenshot({ path: path.join(evidence, `${name}.png`) });
      record.steps.push(name);
    };
    const markers = () => json(origin, "/api/videos/13/markers");
    const before = await markers();
    const summary = text => page.locator(".global-search-summary").filter({ hasText: text });

    await page.goto(origin);
    await page.locator('.library-inner [data-library-key="folder-1"] .folder-card-link').waitFor();
    await button("全局搜索字幕").click();
    const all = page.getByRole("combobox", { name: "搜索所有视频的字幕" });
    await all.fill(record.query);
    await summary("75 处字幕 · 3 个视频").waitFor();
    await shot("01-root");

    const prefix = page.getByRole("combobox", { name: "搜索文件夹范围" });
    await prefix.selectOption({ label: "算法课程" });
    const scoped = page.getByRole("combobox", { name: "搜索当前文件夹及子文件夹的字幕" });
    assert.equal(await scoped.inputValue(), record.query);
    await summary("25 处字幕 · 1 个视频").waitFor();
    await scoped.press("ArrowDown");
    assert.match(await scoped.getAttribute("aria-activedescendant"), /^search-hit-13:/);
    await shot("02-folder-scope");
    await scoped.press("Enter");
    await page.waitForURL(/\/review\/13\?start_ms=300(?:&|$)/);
    const video = page.locator(".video-player");
    await page.waitForFunction(() => {
      const video = document.querySelector(".video-player");
      return video?.readyState >= 2 && !video.seeking && video.currentTime > 0 && video.currentTime < 3;
    });
    const jump = await video.evaluate(node => ({
      seconds: node.currentTime, paused: node.paused, seeks: window.__verificationSeeks,
    }));
    assert.equal(new URL(page.url()).searchParams.get("start_ms"), "300");
    assert.ok(jump.seeks.some(value => Math.abs(value - .3) <= .02), JSON.stringify(jump));
    assert.equal(await page.locator(".marker-item.is-selected").count(), 0, "a subtitle jump must not select a marker");
    assert.ok(streams.includes(206), "Use the real MP4 byte-range stream");
    record.jump = { targetMs: 300, seekEventsSeconds: jump.seeks, sampleAfterSeekSeconds: jump.seconds, mediaStatuses: streams };
    await shot("03-review-jump");
    if (jump.paused) await button("播放").click();
    await page.waitForFunction(from => {
      const video = document.querySelector(".video-player");
      return !video.paused && video.currentTime > from + .35;
    }, jump.seconds);
    await button("暂停").click();
    assert.ok(await video.evaluate(node => node.paused));
    assert.deepEqual(await markers(), before, "Search and playback do not mutate marker records");

    await page.getByRole("link", { name: "返回视频库", exact: true }).click();
    await page.locator('.library-inner [data-library-key="folder-1"] .folder-card-link').click();
    const folderTrigger = button("搜索文件夹字幕");
    await folderTrigger.click();
    const fromFolder = page.getByRole("dialog", { name: "文件夹字幕搜索" });
    await fromFolder.getByRole("combobox").fill(record.query);
    await summary("25 处字幕 · 1 个视频").waitFor();
    assert.equal(await prefix.count(), 0);
    await shot("04-folder-entry");
    await page.keyboard.press("Escape");
    await fromFolder.waitFor({ state: "detached" });
    assert.ok(await page.locator(".folder-window").isVisible());
    assert.ok(await folderTrigger.evaluate(node => node === document.activeElement));
    await browserContext.close();
    assert.deepEqual(record.unexpectedRequests, []);
    assert.deepEqual(record.pageErrors, []);
    record.checks = ["root count 75/3", "folder count 25/1", "query kept when changing scope",
      "keyboard seek", "HTTP range playback and pause", "unchanged marker records", "folder focus restored after Escape"];
    record.passed = true;
  } catch (error) {
    record.passed = false;
    record.error = error.message;
    await page?.screenshot({ path: path.join(evidence, "failure.png"), timeout: 3000 }).catch(() => {});
    throw error;
  } finally {
    await browser?.close().catch(error => { record.browserCleanupError = error.message; });
    if (fixture?.pid && fixture.exitCode === null && fixture.signalCode === null) fixture.kill();
    if (exited) await exited;
    try {
      if (port) await freePort(port);
      fs.rmSync(context.contains(scratch), { recursive: true, force: true });
      assert.ok(!fs.existsSync(scratch));
      record.cleaned = true;
    } catch (error) {
      record.cleaned = false;
      record.cleanupError = error.message;
    }
    fs.writeFileSync(path.join(evidence, "checks.json"), JSON.stringify(record, null, 2) + "\n");
    assert.ok(fs.existsSync(path.join(evidence, "checks.json")), "Evidence must survive cleanup");
    for (const step of record.steps) assert.ok(fs.existsSync(path.join(evidence, `${step}.png`)));
    console.log(JSON.stringify({ passed: record.passed, cleaned: record.cleaned, evidence }));
    if (interrupted) process.exitCode = 130;
    else if (!record.cleaned || record.browserCleanupError) process.exitCode = 1;
  }
}

main().catch(error => { console.error(error); process.exitCode ||= 1; });
