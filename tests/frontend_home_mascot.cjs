// Use a mounted ClassCue application and a non-empty disposable library.
// Isolate both browser contexts from writes, including first-open migration of
// a new library's default recall choice. Visual preferences stay browser-local.
const { chromium } = require("./playwright.cjs");
const assert = require("node:assert/strict");
const origin = process.env.FRONTEND_URL || "http://127.0.0.1:5175";
const KEY = "classroom.home-mascot.look.v1";
const SUBTITLES = "classroom.experimental.subtitle-space.v1";
const selector = { overlay: ".home-mascot-overlay", slot: ".home-mascot-slot", canvas: ".home-mascot-portrait canvas" };
const target = page => page.getByRole("button", { name: "让奶蛙大笑", exact: true });
const ready = (page, look = "flat") => page.locator(`${selector.slot}[data-ready=true][data-look=${look}]`).waitFor();
const started = page => page.locator(`${selector.overlay}[data-visible=true]`).waitFor();
const ended = page => page.locator(selector.overlay).waitFor({ state: "detached", timeout: 7500 });
const checkLight = async (page, state) => {
  const lights = await page.locator(".library-page > .warm-atmosphere > span").evaluateAll(nodes => nodes.map(node => {
    const css = getComputedStyle(node);
    return {
      state: css.animationName === "none" ? "none" : css.animationPlayState,
      visible: node.checkVisibility({ opacityProperty: true, visibilityProperty: true }) && css.backgroundImage !== "none",
    };
  }));
  assert.deepEqual(lights, [{ state, visible: true }, { state, visible: true }]);
};
const geometry = page => page.evaluate(() => {
  const r = document.querySelector(".library-heading").getBoundingClientRect();
  return { x: r.x, y: r.y, width: r.width, height: r.height, scrollWidth: document.documentElement.scrollWidth };
});
const digest = page => page.locator(selector.canvas).evaluate(canvas => {
  const ctx = canvas.getContext("2d");
  const hash = (x, y, w, h) => {
    let n = 2166136261;
    for (const b of ctx.getImageData(x, y, w, h).data) n = Math.imul(n ^ b, 16777619);
    return n >>> 0;
  };
  return [hash(0, 0, 480, 576), hash(166, 77, 31, 28), hash(147, 70, 17, 24), hash(160, 170, 128, 70)];
});

async function readOnlyLibrary(context, writes) {
  await context.route("**/api/**", async route => {
    const request = route.request();
    const { pathname } = new URL(request.url());
    if (!["GET", "HEAD", "OPTIONS"].includes(request.method())) {
      writes.push([request.method(), pathname]);
      return route.abort();
    }
    if (request.method() === "GET" && pathname === "/api/settings/recall-selection") {
      const response = await route.fetch();
      if (response.ok()) {
        const selection = await response.json();
        if (selection.initialized === false) {
          return route.fulfill({ response, json: { ...selection, initialized: true } });
        }
      }
      return route.fulfill({ response });
    }
    return route.continue();
  });
}

async function armMetrics(page) {
  await page.evaluate(() => {
    // Observable painted frames and onset/cleanup, no body-movie pixel reads
    // while measuring decoder quality.
    window.__frogRun = {};
    const bind = (event) => {
      if (!event.target.closest(".home-mascot-trigger")) return;
      document.removeEventListener("click", bind, true);
      const result = window.__frogRun;
      result.clickAt = performance.now();
      const mutation = new MutationObserver(() => {
        const overlay = document.querySelector(".home-mascot-overlay");
        const player = overlay?.querySelector("video");
        if (overlay?.dataset.visible !== "true" || !player) return;
        mutation.disconnect();
        result.firstVisibleMs = Math.round(performance.now() - result.clickAt);
        player.addEventListener("ended", () => {
          const q = player.getVideoPlaybackQuality();
          result.frames = q.totalVideoFrames;
          result.dropped = q.droppedVideoFrames;
          result.corrupt = q.corruptedVideoFrames;
          result.duration = player.duration;
          result.asset = new URL(player.currentSrc).search;
        }, { once: true });
      });
      mutation.observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ["data-visible"] });
    };
    document.addEventListener("click", bind, true);
  });
}

async function playbackProof(page, how, label) {
  await armMetrics(page);
  await how();
  await started(page);
  await checkLight(page, "paused");
  await page.waitForFunction(() => document.querySelector(".home-mascot-movie video")?.currentTime > .55);
  const valid = await page.evaluate(() => {
    const overlay = document.querySelector(".home-mascot-overlay"), video = overlay.querySelector("video");
    const frame = video.getBoundingClientRect(), hero = document.querySelector(".library-heading").getBoundingClientRect();
    const topbar = [...document.querySelectorAll(".workbench-topbar-tools > :is(button,a)")];
    return {
      overhang: window.innerWidth > 760 ? hero.top - (frame.y + frame.height * 50 / 576) : 1,
      pointerThrough: topbar.map(el => {
        const r = el.getBoundingClientRect();
        return el.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
      }),
      muted: video.muted, paused: video.paused, dimensions: [video.videoWidth, video.videoHeight],
    };
  });
  assert.ok(valid.overhang > 0, JSON.stringify(valid));
  assert.ok(valid.pointerThrough.length >= 4 && valid.pointerThrough.every(Boolean), JSON.stringify(valid));
  assert.equal(valid.muted, true); assert.equal(valid.paused, false);
  assert.deepEqual(valid.dimensions, [480, 576]);
  await ended(page);
  await checkLight(page, "running");
  const metrics = await page.evaluate(() => window.__frogRun);
  assert.equal(metrics.duration, 4); assert.equal(metrics.corrupt, 0);
  assert.equal(metrics.asset, "?v=60");
  assert.ok(metrics.frames >= 230, `${label}: ${JSON.stringify(metrics)}`);
  assert.ok(metrics.firstVisibleMs < 2000, `${label}: ${JSON.stringify(metrics)}`);
  assert.equal(await target(page).getAttribute("aria-disabled"), null);
  return metrics;
}

// Sample the fast turn separately from real-time playback. Reporting 60 fps
// on a file with duplicated 30 fps poses would not pass this silhouette check.
async function checkSourceMotion(page, look) {
  const changes = await page.evaluate(async look => {
    const movie = document.createElement("video");
    const canvas = document.createElement("canvas");
    canvas.width = 480; canvas.height = 576;
    const ctx = canvas.getContext("2d", { willReadFrequently: true });
    const wait = event => new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error("Timed out: " + event)), 5000);
      movie.addEventListener(event, () => { clearTimeout(timer); resolve(); }, { once: true });
    });
    const loaded = wait("loadeddata");
    movie.muted = true; movie.preload = "auto";
    movie.src = `/art/naiwa/naiwa-${look}-laugh.webm?v=60`;
    await loaded;
    const samples = [];
    let last;
    for (let i = 95; i <= 102; i++) {
      const seek = wait("seeked");
      movie.currentTime = (i + 0.25) / 60;
      await seek;
      ctx.clearRect(0, 0, 480, 576);
      ctx.drawImage(movie, 0, 0);
      const pixels = ctx.getImageData(0, 0, 480, 576).data;
      if (last) {
        let count = 0;
        for (let k = 3; k < pixels.length; k += 4) if ((last[k] >= 128) !== (pixels[k] >= 128)) count++;
        samples.push(count);
      }
      last = pixels;
    }
    movie.removeAttribute("src"); movie.load();
    return samples;
  }, look);
  assert.ok(changes.every(count => count > 300), `${look} has duplicated poses: ${changes}`);
}

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.BROWSER_EXECUTABLE
      || (process.platform === "win32" ? "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe" : undefined),
    headless: true, args: ["--disable-dev-shm-usage"],
  });
  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: "zh-CN" });
    const page = await context.newPage();
    const requests = [], writes = [], errors = [];
    await readOnlyLibrary(context, writes);
    page.on("pageerror", err => errors.push(err.message));
    page.on("request", request => {
      if (request.url().includes("/art/naiwa/")) requests.push(new URL(request.url()).pathname.split("/").at(-1));
    });
    await page.goto(origin);
    await ready(page);
    await page.locator(".library-inner .video-card").first().waitFor();
    assert.deepEqual(requests, ["naiwa-flat-idle.png"]);
    const initial = await geometry(page);
    const idle = await digest(page);
    for (const [x, y] of [[120, 120], [1410, 100]]) {
      await page.mouse.move(x, y); await page.waitForTimeout(220);
      const gaze = await digest(page);
      assert.notEqual(gaze[1], idle[1]); assert.notEqual(gaze[2], idle[2]);
      assert.equal(gaze[3], idle[3]);
    }
    assert.ok(requests.includes("naiwa-flat-eye-base.png") && requests.includes("naiwa-flat-eyes.png"));
    assert.ok(requests.every(name => !name.endsWith(".webm") && !name.includes("matte")));
    const box = await target(page).boundingBox();
    await page.mouse.click(box.x + 2, box.y + 2); // Transparent rectangle corner.
    assert.equal(await page.locator(selector.overlay).count(), 0);
    await page.mouse.move(box.x + box.width*.53, box.y + box.height*.43);
    await page.mouse.down(); await page.mouse.move(box.x + box.width*.71, box.y + box.height*.49, { steps: 6 }); await page.mouse.up();
    assert.equal(await page.locator(selector.overlay).count(), 0);

    const focusBefore = await page.locator(".home-mascot-guide").evaluate(guide => ({
      y: guide.querySelector("canvas").getBoundingClientRect().y, scroll: guide.scrollTop,
      heroScroll: guide.closest(".library-heading").scrollTop,
    }));
    await page.getByRole("link", { name: "导入文件夹", exact: true }).focus();
    await page.keyboard.press("Tab");
    assert.equal(await target(page).evaluate(el => document.activeElement === el), true);
    assert.deepEqual(await page.locator(".home-mascot-guide").evaluate(guide => ({
      y: guide.querySelector("canvas").getBoundingClientRect().y, scroll: guide.scrollTop,
      heroScroll: guide.closest(".library-heading").scrollTop,
    })), focusBefore, "Tab focus must not move or scroll the idle portrait");
    const flat = await playbackProof(page, async () => {
      await page.keyboard.press("Enter"); await started(page);
      const only = await page.locator(selector.overlay).elementHandle();
      await page.keyboard.press("Space");
      assert.equal(await page.locator(selector.overlay).count(), 1);
      assert.ok(await only.evaluate(node => node === document.querySelector(".home-mascot-overlay")));
      assert.deepEqual(await geometry(page), initial);
    }, "flat keyboard");
    assert.deepEqual(await digest(page), idle);
    const replay = await playbackProof(page, async () => page.keyboard.press("Space"), "flat immediate replay");
    assert.deepEqual(await digest(page), idle);
    await checkSourceMotion(page, "flat");

    await target(page).click(); await started(page);
    await page.getByRole("link", { name: "设置", exact: true }).click();
    await ended(page);
    const visualSettings = page.getByRole("button", { name: "视觉效果", exact: true });
    await visualSettings.focus();
    await page.keyboard.press("Enter");
    await page.waitForURL(url => url.searchParams.get("section") === "experimental");
    assert.ok(await page.getByRole("heading", { name: "首页奶蛙" }).isVisible());
    assert.ok(await page.getByRole("switch", { name: "启用字幕空间" }).isVisible());
    const subtitleBefore = await page.evaluate(k => localStorage.getItem(k), SUBTITLES);
    const flatRadio = page.getByRole("radio", { name: /平涂 2D/ });
    const matteRadio = page.getByRole("radio", { name: /哑光 3D/ });
    assert.equal(await flatRadio.isChecked(), true);
    await flatRadio.focus(); await page.keyboard.press("ArrowRight");
    assert.equal(await matteRadio.isChecked(), true);
    await page.reload(); await matteRadio.waitFor();
    assert.equal(await matteRadio.isChecked(), true);
    assert.equal(await page.evaluate(k => localStorage.getItem(k), SUBTITLES), subtitleBefore);
    assert.equal(await page.evaluate(k => localStorage.getItem(k), KEY), "matte");
    assert.ok(!requests.some(name => name.includes("matte")), "hidden library must not load matte");
    await page.getByRole("button", {name: "返回视频库", exact: true}).click();
    await ready(page, "matte");
    await page.evaluate(() => document.documentElement.dispatchEvent(new PointerEvent("pointerleave")));
    await page.waitForTimeout(180);
    const matteIdle = await digest(page);
    assert.notDeepEqual(matteIdle, idle);
    const matteStartup = requests.filter(name => name.includes("matte"));
    assert.ok(matteStartup.includes("naiwa-matte-idle.png") && matteStartup.every(name => name.endsWith(".png")),
      JSON.stringify(matteStartup));
    const matte = await playbackProof(page, () => target(page).click(), "matte mouse");
    assert.deepEqual(await digest(page), matteIdle);
    await checkSourceMotion(page, "matte");

    await target(page).click(); await started(page);
    await page.emulateMedia({ reducedMotion: "reduce" }); await ended(page);
    assert.equal(await target(page).count(), 0);
    assert.deepEqual(await digest(page), matteIdle);
    await checkLight(page, "none");
    await page.emulateMedia({ reducedMotion: "no-preference" });
    await target(page).click(); await started(page);
    await page.evaluate((key) => {
      localStorage.setItem(key, "flat");
      window.dispatchEvent(new StorageEvent("storage", { key }));
    }, KEY);
    await ended(page); await ready(page);
    await checkLight(page, "running");
    assert.deepEqual(await digest(page), idle);

    // Hold the first request of this play without racing a fast local decode.
    let releaseLoad;
    const holdLoad = new Promise(resolve => { releaseLoad = resolve; });
    await page.route("**/art/naiwa/*-laugh.webm*", async route => {
      await holdLoad;
      await route.continue();
    }, { times: 1 });
    await target(page).click();
    try {
      await page.locator(`${selector.slot}[data-playback=loading]`).waitFor();
      await checkLight(page, "paused");
    } finally { releaseLoad(); }
    await started(page);

    // Returning to the library must not strand the light or restart playback.
    await page.evaluate(() => {
      Object.defineProperty(document, "hidden", { configurable: true, value: true });
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await ended(page);
    await page.evaluate(() => {
      delete document.hidden;
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await page.locator(".library-page > .warm-atmosphere[data-moving=true]").waitFor();
    await checkLight(page, "running");
    assert.equal(await page.locator(selector.overlay).count(), 0);

    for (const [control, dialog] of [
      [page.getByRole("button", { name: "全局搜索字幕", exact: true }), "全局字幕搜索"],
      [page.getByRole("button", { name: "公告", exact: true }), "项目公告"],
      [page.getByRole("button", { name: "查看任务详情", exact: true }), "任务详情"],
    ]) {
      await target(page).click(); await started(page);
      await control.click();
      const modal = page.getByRole("dialog", { name: dialog });
      await modal.waitFor();
      await ended(page);
      await page.keyboard.press("Escape");
      await modal.waitFor({ state: "hidden" });
    }

    await target(page).click(); await started(page);
    await page.setViewportSize({ width: 1440, height: 420 });
    await page.evaluate(() => scrollTo(0, document.documentElement.scrollHeight));
    await ended(page);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.evaluate(() => scrollTo(0, 0));
    let blocked = true;
    await page.route("**/art/naiwa/*-laugh.webm*", route => blocked ? route.abort() : route.continue());
    await target(page).click();
    await page.getByRole("status").filter({ hasText: "奶蛙动画暂未载入" }).waitFor();
    await ended(page);
    await checkLight(page, "running");
    assert.deepEqual(await digest(page), idle);
    blocked = false;
    await target(page).click(); await started(page);
    await page.evaluate(() => document.documentElement.dataset.uiTheme = "square");
    await ended(page);
    assert.equal(await page.locator(selector.slot).count(), 0);
    assert.equal(await target(page).count(), 0);
    assert.deepEqual(writes, []);
    assert.deepEqual(errors, []);
    await context.close();

    const mobile = await browser.newPage({ viewport: { width: 320, height: 390 }, isMobile: true, hasTouch: true, locale: "zh-CN" });
    await readOnlyLibrary(mobile.context(), writes);
    const mobileRequests = [];
    mobile.on("request", req => { if (req.url().includes("/art/naiwa/")) mobileRequests.push(req.url()); });
    await mobile.goto(origin); await ready(mobile);
    const mobileGeometry = await geometry(mobile);
    const touch = await playbackProof(mobile, () => target(mobile).tap(), "320px touch");
    assert.deepEqual(await geometry(mobile), mobileGeometry);
    assert.ok(!mobileRequests.some(name => name.includes("eye-base") || name.endsWith("-eyes.png") || name.includes("matte")));
    await mobile.emulateMedia({ reducedMotion: "reduce" });
    assert.equal(await target(mobile).count(), 0);
    assert.deepEqual(writes, []);
    console.log(JSON.stringify({ flat, replay, matte, touch, flatAndMatteReturnPixelExact: true,
      checks: ["transparent-corner/drag guard", "gaze bounds", "native settings and persistence",
        "no eager video or unselected assets", "topbar pass-through", "route/dialog/style/reduced/scroll cleanup",
        "load failure recovery", "warm light pause/resume and hidden-tab cleanup", "square theme", "no application writes"] }, null, 2));
    await mobile.close();
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
