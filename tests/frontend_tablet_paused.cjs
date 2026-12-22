// Only synthetic course metadata; no actual devices, courses or model calls.
const assert = require("node:assert/strict");
const { chromium } = require("./playwright.cjs");
const fs = require("node:fs/promises");
const path = require("node:path");
const output = require("./artifacts.cjs").artifactDir("browser", "tablet-paused");
const origin = process.env.FRONTEND_URL || "http://127.0.0.1:5176";

async function main() {
  const folders = [{ id: 7, name: "示例文件夹", parent_id: null, video_count: 1 },
    { id: 8, name: "空文件夹", parent_id: null, video_count: 0 }];
  const videos = [null, 7].map((folder_id, i) => ({
    id: i + 1, display_name: "示例课程" + (i + 1), filename: "lesson" + i + ".mp4",
    video_path: "lesson" + i + ".mp4", duration_ms: 60000, status: "review_ready", folder_id,
  }));
  const browser = await chromium.launch(process.env.CLASSROOM_BROWSER_EXECUTABLE
    ? { executablePath: process.env.CLASSROOM_BROWSER_EXECUTABLE, headless: true }
    : { channel: process.env.CLASSROOM_BROWSER_CHANNEL || "msedge", headless: true });
  const errors = [], deviceRequests = [], checked = [];
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, reducedMotion: "reduce" });
    page.setDefaultTimeout(10000);
    page.on("pageerror", error => errors.push(error.message));
    await page.addInitScript(() => {
      for (const scope of ["default", "tablet-qa"]) localStorage.setItem("classroom-onboarding:v1:" + scope, '{"dismissed":true}');
    });
    await page.route("**/api/**", async route => {
      const url = new URL(route.request().url()), p = url.pathname;
      const json = value => route.fulfill({ json: value });
      if (p.startsWith("/api/device-transfers")) {
        deviceRequests.push(route.request().method() + " " + p);
        return route.fulfill({ status: 503, body: "No device operations allowed" });
      }
      if (p === "/api/library/status") return json({ library_id: "tablet-qa", library_scope: "tablet-qa", data_root: "tablet-qa", video_count: 2 });
      if (p === "/api/library") {
        const id = url.searchParams.has("folder_id") ? Number(url.searchParams.get("folder_id")) : null;
        return json({ folder: folders.find(f => f.id === id) ?? null, parent_id: id, sort: "manual", order: "asc",
          items: [...folders.filter(f => f.parent_id === id).map(folder => ({ type: "folder", folder })),
            ...videos.filter(v => v.folder_id === id).map(video => ({ type: "video", video }))] });
      }
      if (p === "/api/videos/imports") return json([]);
      if (p === "/api/videos") return json(videos);
      if (p === "/api/videos/1") return json(videos[0]);
      if (p === "/api/settings/recall-selection") return json({ library_id: "tablet-qa", initialized: true, revision: 1, analysis_modes: ["medium_recall"] });
      if (p === "/api/study-navigation") return json({ videos: [], folders: [], latest: null });
      if (p === "/api/jobs/paused" || p === "/api/jobs/recent" || p === "/api/study-bookmarks"
        || /\/(markers|subtitles|questions|analysis-runs)$/.test(p)) return json([]);
      if (p.endsWith("/latest") || p.endsWith("/study-progress")) return json(null);
      return json({});
    });
    const btn = name => page.getByRole("button", { name, exact: true });
    const dialog = page.getByRole("dialog", { name: "平板连接还在开发中", exact: true });
    const confirm = dialog.getByRole("button", { name: "知道了" });
    async function verify(name, open, back, keyboard = false) {
      await open();
      await dialog.getByText(/暂时不能向平板传课程或同步考点/).waitFor();
      await dialog.getByText(/参与开发.*分享给同学/).waitFor();
      assert.equal(await confirm.evaluate(el => el === document.activeElement), true, name + " focus");
      assert.equal(await dialog.getByRole("button").count(), 1, name + ": no device or sync controls");
      if (!checked.length) {
        await page.keyboard.press("Tab");
        assert.equal(await confirm.evaluate(el => el === document.activeElement), true);
        await fs.mkdir(output, { recursive: true });
        await page.evaluate(() => document.fonts.ready);
        await page.screenshot({ path: path.join(output, "desktop-tablet-notice.png"), animations: "disabled" });
        await page.waitForTimeout(2100); // longer than the real dialog's status poll interval
      }
      if (keyboard) await page.keyboard.press("Escape"); else await confirm.click();
      await dialog.waitFor({ state: "detached" });
      assert.equal(await back.evaluate(el => el === document.activeElement), true, name + " return focus");
      assert.deepEqual(deviceRequests, [], name + ": no status, discovery, transmission or sync request");
      checked.push(name);
    }
    await page.goto(origin);
    const top = btn("连接平板"), folder = btn("发送文件夹“示例文件夹”到平板"), empty = btn("发送文件夹“空文件夹”到平板");
    await verify("toolbar", () => top.click(), top, true);
    await verify("folder", () => folder.click(), folder);
    await verify("empty folder", () => empty.click(), empty);
    const menu = btn("管理视频“示例课程1”");
    await verify("video menu", async () => {
      await menu.click();
      assert.equal(await page.getByRole("menuitem", { name: "导出分享包", exact: true }).isEnabled(), true);
      await page.getByRole("menuitem", { name: "发送到平板", exact: true }).click();
    }, menu);
    await verify("window event", async () => {
      await top.focus();
      await page.evaluate(() => window.dispatchEvent(new CustomEvent("classcue:device-transfer", { detail: { title: "QA", videoIds: [1] } })));
    }, top);
    await btn("打开文件夹“示例文件夹”").click();
    const nestedMenu = btn("管理视频“示例课程2”");
    await verify("video menu inside folder", async () => {
      await nestedMenu.click();
      await page.getByRole("menuitem", { name: "发送到平板", exact: true }).click();
    }, nestedMenu, true);
    await page.keyboard.press("Escape");
    await page.locator(".folder-window").waitFor({ state: "detached" });
    await btn("导入分享包").click();
    const sharing = page.getByRole("dialog", { name: "导入分享包", exact: true });
    await sharing.getByLabel("分享包文件").waitFor({ state: "attached" });
    await page.keyboard.press("Escape");
    await sharing.waitFor({ state: "detached" });
    await btn("打开视频“示例课程1”").click();
    await page.waitForURL("**/review/1");
    assert.deepEqual(errors, []);
    assert.deepEqual(deviceRequests, []);
    const report = { checked, deviceRequests, errors, localExportMenuEnabled: true, localImportOpens: true, localReviewOpens: true };
    await fs.writeFile(path.join(output, "result.json"), JSON.stringify(report, null, 2));
    console.log(JSON.stringify(report));
  } finally {
    await browser.close();
  }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
