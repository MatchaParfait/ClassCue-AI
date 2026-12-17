// All API traffic is intercepted. This test never starts ASR, calls AI or touches user media.
const { chromium } = require("./playwright.cjs");
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const { pathToFileURL } = require('node:url');
const { execFileSync } = require('node:child_process');
const origin = process.env.FRONTEND_URL || 'http://127.0.0.1:5175';
const output = require("./artifacts.cjs").artifactDir("browser", "cyberspace");
const narrowOnly = process.argv.includes('--narrow-only');
const resultHeadingOnly = process.argv.includes('--result-heading-only');
const processingOnly = narrowOnly || resultHeadingOnly || process.argv.includes('--processing-only');
const key = 'classroom.experimental.subtitle-space.v1';

(async () => {
  fs.mkdirSync(output, { recursive: true });
  const media = path.join(output, 'mock-video.mp4');
  execFileSync(require("./artifacts.cjs").testPython(), ['-c', `
import av, numpy as np, sys
with av.open(sys.argv[1], 'w') as container:
    stream = container.add_stream('libx264', rate=10)
    stream.width, stream.height, stream.pix_fmt = 320, 180, 'yuv420p'
    for i in range(100):
        pixels = np.full((180, 320, 3), (25, 70 + i, 100), dtype=np.uint8)
        for packet in stream.encode(av.VideoFrame.from_ndarray(pixels, format='rgb24')):
            container.mux(packet)
    for packet in stream.encode(): container.mux(packet)
`, media], { windowsHide: true });
  const { fixture } = await import(pathToFileURL(path.resolve(__dirname, '../frontend/src/cyberspace/scenes/fixture.js')));
  const browser = await chromium.launch({
    executablePath: process.env.BROWSER_EXECUTABLE
      || (process.platform === 'win32' ? 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe' : undefined),
    headless: true,
  });
  const page = await browser.newPage({ viewport: { width: 1540, height: 949 } });
  const errors = [], writes = [], snapshots = [], requests = [];
  const video = { id: 7, filename: '分治算法与时间复杂度 · 第三讲 · 长课程名称与窄屏控件回归测试.mp4', display_name: '临时测试课程', status: 'processing', duration_ms: 100000,
    library_id: 'visual-test', video_path: 'X:/test-only/video.mp4', has_transcript: false };
  let job = { id: 'space-job', job_id: 'space-job', video_id: 7, job_type: 'video_process', status: 'running', stage: 'transcribing', progress: 20, analysis_modes: ['medium_recall'] };
  let noResults = false, started = false, liveCount = 0, completedChunks = 0;
  job.message = 'FireRedASR2-AED 转写 390/1406 · BS6';
  job.resource = { engine: 'firered', initial_batch_size: 6, current_batch_size: 6, completed_segments: 390, total_segments: 1406 };
  const asr = { id: 'whisper-turbo', name: 'Test ASR', engine: 'whisper', selected: true, downloaded: true };
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (message) => { if (message.type() === 'error') errors.push(message.text()); });
  page.on('request', (request) => requests.push(request.url()));
  await page.route('**/api/**', async (route) => {
    const url = new URL(route.request().url()), p = url.pathname;
    if (!p.startsWith('/api/')) return route.continue();
    const json = (data, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(data) });
    if (route.request().method() !== 'GET') {
      writes.push(p);
      if (p === '/api/videos/7/process') { started = true; return json(job); }
      if (p === '/api/videos/7/retry') { job = { ...job, id: 'restarted-job', job_id: 'restarted-job', status: 'running', stage: 'transcribing', error_message: null }; return json(job); }
      if (p.endsWith('/cancel')) { job = { ...job, status: 'interrupted', stage: 'interrupted', error_message: '用户已请求停止处理' }; return json(job); }
      if (p === '/api/videos/7/study-progress' && route.request().method() === 'PUT') {
        return json({ ...route.request().postDataJSON(), video_id: 7 });
      }
      errors.push(`Unexpected API write: ${route.request().method()} ${p}`);
      return json({ detail: 'Unexpected write' }, 500);
    }
    if (p === '/api/library/status') return json({ library_id: 'visual-test', data_root: 'X:/test-only', database_path: 'X:/test-only/test.db', temp_audio_dir: 'X:/test-only/audio', video_count: 1, active_job_id: ['running','queued'].includes(job.status) ? job.id : null });
    if (p === '/api/library') return json({ folder: null, parent_id: null, sort: 'custom', order: 'asc', items: [{ type: 'video', video }] });
    if (p === '/api/videos') return json([video]);
    if (p === '/api/videos/7') return json({ ...video, status: job.status === 'completed' ? 'review_ready' : video.status });
    if (p === '/api/videos/7/study-progress') return json(null);
    if (p === '/api/study-bookmarks') return json([]);
    if (p.endsWith('/analysis-runs') || p.endsWith('/slides')) return json([]);
    if (p === '/api/videos/7/processing-options') return json({ asr_model: asr, active_job: started ? job : null });
    if (p.endsWith('/subtitles')) return json(['transcribing','starting'].includes(job.stage) ? [] : fixture.subtitles);
    if (p.endsWith('/markers')) return json(noResults ? [] : fixture.markers.map((m, i) => ({ ...m, id: i + 1, video_id: 7, analysis_mode: 'medium_recall', review_status: 'active', importance: 'standard' })));
    if (p === '/api/jobs/paused' || p === '/api/jobs/recent') return json([]);
    if (p.endsWith('/transcript')) return json({ video_id: 7, revision: liveCount, settled_until_ms: 10000, subtitles: fixture.subtitles.slice(0, liveCount) });
    if (p.endsWith('/analysis-preview')) return json({ video_id: 7, revision: completedChunks, active_mode: 'medium_recall', modes: completedChunks ? {
      medium_recall: { completed_chunks: completedChunks, total_chunks: 3, current_chunk: completedChunks < 3 ? completedChunks + 1 : null,
        candidate_count: completedChunks, truncated: false, markers: fixture.markers.slice(0, completedChunks).map((m, i) => ({
          ...m, id: -i - 1, video_id: 7, analysis_mode: 'medium_recall', review_status: 'active', preview: true,
        })) },
    } : {} });
    if (p.startsWith('/api/jobs/')) return json(job);
    if (p === '/api/batch/latest') return json(null);
    if (p === '/api/asr/selection' || p.startsWith('/api/asr/models/')) return json(asr);
    if (p === '/api/asr/models') return json([asr]);
    if (p === '/api/settings/ai') return json({
      provider: 'openai_compatible', model: 'mock-model', has_api_key: true, configured: true,
    });
    if (p === '/api/settings/recall-schemes') return json([]);
    if (p === '/api/settings/recall-selection') return json({
      library_id: video.library_id, analysis_modes: ['medium_recall'], initialized: true, revision: 1,
    });
    if (p === '/api/updates') return json({
      announcements: [],
      preferences: { auto_check: false, auto_download: false, show_announcements: false },
    });
    if (p.endsWith('/stream')) return route.fulfill({ contentType: 'video/mp4', path: media });
    if (p.endsWith('/thumbnail')) return route.fulfill({ status: 204 });
    return json({});
  });
  const waitCanvas = () => page.waitForFunction(() => Number(document.querySelector('.task-space canvas')?.dataset.frames) > 0);
  const frames = () => page.locator('.task-space canvas').getAttribute('data-frames').then(Number);
  async function checkNarrowTools(phase) {
    const before = page.viewportSize();
    for (const width of [390, 320]) {
      await page.setViewportSize({ width, height: 844 });
      const fits = await page.locator('.task-space').evaluate(host => {
        const tools = [...host.querySelectorAll('.task-space-tools button, .task-space-footer button')];
        return document.documentElement.scrollWidth <= innerWidth && tools.length >= 4
          && tools.every(tool => {
            const r = tool.getBoundingClientRect();
            return r.left >= 0 && r.right <= innerWidth && r.width > 0;
          });
      });
      assert.ok(fits, `A long filename must leave the toolbar and Stop in bounds: ${phase} at ${width}px`);
    }
    await page.setViewportSize(before);
  }
  const resultHeading = () => page.locator('.task-space-result-heading');
  async function resultHeadingGeometry() {
    return resultHeading().evaluate(row => {
      const title = row.querySelector('h2');
      const close = row.querySelector('button');
      const box = row.getBoundingClientRect();
      const button = close.getBoundingClientRect();
      const text = title.firstChild;
      const range = document.createRange();
      const lines = () => {
        range.selectNodeContents(title);
        return [...range.getClientRects()].filter(rect => rect.width > 0);
      };
      const inset = lines()[0].left - box.left;
      const closeInset = box.right - button.right;
      const original = text.data;
      let fitsLong, wrapped;
      try {
        // Stress the actual rendered layout with a longer/localized header.
        text.data = '课堂分析考点回源与验证 ' + 'SourceEvidencePreview'.repeat(3) + ' ';
        const titleBox = title.getBoundingClientRect();
        const closeBox = close.getBoundingClientRect();
        const rects = lines();
        fitsLong = rects.every(rect => rect.left >= titleBox.left - 1 && rect.right <= closeBox.left - 7);
        wrapped = titleBox.height > parseFloat(getComputedStyle(title).lineHeight) * 1.5;
      } finally {
        text.data = original;
      }
      return { inset, closeInset, fitsLong, wrapped, width: innerWidth, closeWidth: button.width,
        pageFits: document.documentElement.scrollWidth <= innerWidth,
        rowFits: box.left >= 0 && box.right <= innerWidth };
    });
  }
  function assertResultHeading(layout) {
    const details = JSON.stringify(layout);
    if (layout.width >= 701) {
      assert.ok(layout.inset >= 10 && layout.closeInset >= 10 && Math.abs(layout.inset - layout.closeInset) < 1,
        'Sticky result heading needs balanced left and right gutters: ' + details);
    }
    assert.ok(layout.rowFits && layout.pageFits && layout.fitsLong && layout.wrapped && layout.closeWidth >= 34, details);
  }
  async function exerciseView(label) {
    const point = await page.evaluate(() => {
      const canvas = document.querySelector('.task-space canvas'), rect = canvas.getBoundingClientRect();
      for (const y of [.4, .5, .3, .6]) for (const x of [.65, .55, .45, .35]) {
        const p = { x: rect.x + rect.width * x, y: rect.y + rect.height * y };
        if (document.elementFromPoint(p.x, p.y) === canvas) return p;
      }
    });
    assert.ok(point, `Scene has an interactive exposed region ${label}`);
    const scroll = await page.evaluate(() => scrollY);
    // On the open sky the dossier itself covers the whole stage. Its centre
    // is the exposed camera, so exercise the actual scrollable settings here.
    const telemetry = await page.locator('.task-space[data-loading-sky]').count()
      ? page.locator('.task-space-source dl')
      : page.locator('.asr-flight-telemetry, .task-space-dossier').first();
    const panel = await telemetry.boundingBox();
    await page.mouse.move(point.x, point.y); await page.mouse.wheel(0, -120);
    await page.waitForFunction(() => Number(document.querySelector('.task-space canvas').dataset.viewZoom) > 1.15);
    await page.waitForTimeout(700);
    const view = await page.locator('.task-space canvas').evaluate(el => ({ zoom: +el.dataset.viewZoom, yaw: +el.dataset.viewYaw, pitch: +el.dataset.viewPitch }));
    assert.ok(Math.abs(view.yaw) + Math.abs(view.pitch) > .001, `Pointer changes the scene angle ${label}`);
    assert.ok(Math.abs(view.yaw) < .053 && Math.abs(view.pitch) < .036, 'Tilt stays subtle');
    assert.equal(await page.evaluate(() => scrollY), scroll, 'Scene wheel does not scroll the page');
    assert.deepEqual(await telemetry.boundingBox(), panel, 'UI does not scale with the scene');
    await page.screenshot({ path: path.join(output, `view-zoom-tilt-${label}.png`) });
    await page.mouse.wheel(0, 120);
    await page.waitForFunction(() => Math.abs(Number(document.querySelector('.task-space canvas').dataset.viewZoom) - 1) < .001);
    await telemetry.hover(); await page.mouse.wheel(0, 150); await page.waitForTimeout(1200);
    assert.equal(await page.locator('.task-space canvas').getAttribute('data-view-zoom'), '1.0000', 'Panel scrolling does not zoom');
    assert.equal(await page.locator('.task-space canvas').getAttribute('data-view-yaw'), '0.0000', 'Leaving the scene restores angle');
    await telemetry.evaluate(el => { el.scrollTop = 0; });
    await page.getByRole('button', { name: '重置视角', exact: true }).click();
    await page.mouse.move(2, 2);
  }
  // Screenshot pixels are sampled through a 2D image, so production needs no preserved WebGL buffer.
  async function pixels(name, clip) {
    // The scene now runs behind the UI; exclude foreground labels and cards
    // from pixel assertions about mapped green characters.
    const isolate = await page.addStyleTag({ content: `
      .task-space :is(.task-space-visual, .task-space-dossier, .asr-prologue, .sky-horizon, .star-chart),
      .task-space :is(.task-space-visual, .task-space-dossier, .asr-prologue, .sky-horizon, .star-chart) * {
        visibility: hidden !important;
      }` });
    let png;
    try {
      const file = path.join(output, `${name}.png`);
      png = clip ? await page.screenshot({ path: file, clip })
        : await page.locator('.task-space canvas').screenshot({ path: file });
    }
    finally { await isolate.evaluate(el => el.remove()); }
    return page.evaluate(async (src) => {
      const image = new Image(); image.src = src; await image.decode();
      const canvas = document.createElement('canvas'); canvas.width = 480; canvas.height = 320;
      const ctx = canvas.getContext('2d'); ctx.drawImage(image, 0, 0, 480, 320);
      const data = ctx.getImageData(0, 0, 480, 320).data;
      let red = 0, green = 0, cyan = 0, silver = 0, hash = 0, glyphHash = 0;
      const points = [];
      for (let i = 0; i < data.length; i += 4) {
        const [r,g,b] = data.slice(i,i+3);
        if (r > 30 && r > g * 1.5 && r > b * 1.3) red++;
        if (g > 30 && g > r * 1.5 && g > b * 1.3) {
          green++;
          if (green % 4 === 0 && points.length < 200) points.push({ x: (i / 4 % 480 + .5) / 480, y: (Math.floor(i / 4 / 480) + .5) / 320 });
        }
        if (g > 85 && g > r * 1.5 && b > r * 1.5) {
          cyan++;
        }
        if (Math.min(r, g, b) > 75 && Math.max(r, g, b) < Math.min(r, g, b) * 1.45) {
          silver++; glyphHash = (glyphHash * 31 + i + r + g + b) >>> 0;
        }
        hash = (hash * 31 + r + 3*g + 7*b) >>> 0;
      }
      return {red,green,cyan,silver,hash,glyphHash,points};
    }, `data:image/png;base64,${png.toString('base64')}`);
  }
  try {
    await page.goto(`${origin}/settings?section=experimental`);
    const toggle = page.getByRole('switch', { name: '启用字幕空间' });
    await toggle.waitFor(); assert.equal(await toggle.isChecked(), false);
    assert.equal(requests.some((u) => u.includes('/cyberspace/runtime') || u.includes('/deps/three')), false, 'Default off does not load the renderer');
    const themes = page.getByRole('group', { name: '动画主题' });
    const variants = await themes.getByRole('radio').evaluateAll(inputs => inputs.map(input => input.value));
    assert.deepEqual(variants, ['auto', 'gpt', 'dafeiyu-rice', 'dafeiyu31', 'dafeiyu', 'nailong', 'gravity']);
    if (resultHeadingOnly) {
      await toggle.check();
      started = true; completedChunks = 1;
      job = { ...job, stage: 'analyzing', progress: 65, resource: null, message: '课堂字幕分析' };
      const layouts = [];
      for (const theme of ['dafeiyu', ...variants.slice(1).filter(value => value !== 'dafeiyu')]) {
        await page.setViewportSize({ width: 1920, height: 980 });
        await page.evaluate(value => localStorage.setItem('classroom.experimental.subtitle-space.variant.v1', value), theme);
        await page.goto(`${origin}/process?videoId=7`);
        const sky = page.locator(`.task-space[data-loading-sky][data-analysis-variant="${theme}"]`);
        await sky.getByRole('button', { name: /^查看新考点/ }).click();
        await resultHeading().getByRole('heading', { name: '考点预览 1', exact: true }).waitFor();
        for (const reducedMotion of ['no-preference', 'reduce']) {
          await page.emulateMedia({ reducedMotion });
          await sky.and(page.locator(`[data-panel-motion="${reducedMotion === 'no-preference'}"]`)).waitFor();
          for (const width of [1920, 856, 390, 320]) {
            await page.setViewportSize({ width, height: width > 700 ? 980 : 844 });
            if (theme === 'dafeiyu' && reducedMotion === 'no-preference' && width !== 856) {
              await page.locator('.task-space-results').screenshot({ path: path.join(output, `result-heading-${width}.png`) });
            }
            const layout = await resultHeadingGeometry();
            assertResultHeading(layout);
            layouts.push({ theme, reducedMotion, ...layout });
          }
        }
        await resultHeading().getByRole('button', { name: '关闭考点结果' }).click();
        await resultHeading().waitFor({ state: 'detached' });
        const trigger = sky.getByRole('button', { name: '本次考点预览' });
        assert.ok(await trigger.evaluate(el => el === document.activeElement), 'Close returns focus to the preview button');
        await page.emulateMedia({ reducedMotion: 'no-preference' });
      }
      assert.deepEqual(errors, []);
      assert.deepEqual(writes, []);
      fs.writeFileSync(path.join(output, 'result-heading-layout.json'), JSON.stringify(layouts, null, 2));
      console.log(JSON.stringify({ output, passed: true, resultHeadingLayouts: layouts.length }));
      return;
    }
    // The pixel and camera checks below use the original black-hole scene.
    await themes.getByRole('radio', { name: '黑洞原版' }).check();
    async function exerciseSettingsDemo() {
      const watch = page.getByRole('button', { name: '观看演示', exact: true });
      await watch.click();
      await page.waitForFunction(() => Number(document.querySelector('.subtitle-demo-scene canvas')?.dataset.characters) > 0);
      const demoCanvas = page.locator('.subtitle-demo-scene canvas');
      await page.getByRole('button', { name: '暂停演示', exact: true }).click();
      await page.waitForFunction(() => document.querySelector('.subtitle-demo-scene canvas')?.dataset.pending === '0');
      await page.waitForTimeout(1000);
      const pausedFrames = await demoCanvas.getAttribute('data-frames');
      await page.waitForTimeout(600); assert.equal(await demoCanvas.getAttribute('data-frames'), pausedFrames, 'Paused preview parks its renderer');
      assert.equal(await toggle.isChecked(), false, 'Watching does not enable the experiment');
      await page.getByRole('button', { name: '继续演示', exact: true }).click();
      const demoBefore = await demoCanvas.screenshot(); await page.waitForTimeout(700);
      assert.notDeepEqual(await demoCanvas.screenshot(), demoBefore, 'Preview contains live animation, not a poster');
      for (const width of [856, 1316, 1540, 1920]) {
        await page.setViewportSize({ width, height: 949 });
        await page.getByRole('group', { name: '演示阶段' }).getByRole('button', { name: /字幕形成/ }).click();
        await page.waitForFunction(() => Number(document.querySelector('.subtitle-demo-scene canvas')?.dataset.characters) > 0);
        await page.waitForTimeout(1800);
        await page.screenshot({ path: path.join(output, `settings-demo-asr-${width}.png`) });
        const demo = page.locator('.subtitle-demo-scene');
        assert.equal(await demo.locator('.asr-flight-art').count(), 1, 'The ASR stage owns the orbit artwork');
        assert.equal(await demo.locator('.sky-horizon').count(), 0, 'No analysis controls during ASR');
        const fits = await page.getByRole('dialog').evaluate(el => {
          const r = el.getBoundingClientRect();
          return r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight && el.scrollWidth <= el.clientWidth;
        });
        assert.ok(fits, `Demo fits PC window ${width}`);
        await page.getByRole('group', { name: '演示阶段' }).getByRole('button', { name: /考点命中/ }).click();
        await page.waitForFunction(() => Number(document.querySelector('.subtitle-demo-scene canvas')?.dataset.highlighted) > 0);
        await page.waitForTimeout(1800);
        await page.locator('.subtitle-demo-results > button').first().click();
        assert.ok(await page.locator('.subtitle-demo-detail blockquote').innerText());
        await page.screenshot({ path: path.join(output, `settings-demo-hits-${width}.png`) });
        assert.equal(await demo.locator('.asr-flight-art').count(), 0);
        assert.equal(await demo.locator('.sky-horizon').count(), 1, 'The analysis stage replaces rather than covers the ASR scene');
      }
      await page.getByRole('button', { name: '重播演示', exact: true }).click();
      // The demo slows down after 12 seconds, so a full replay takes about 50 seconds.
      await page.getByText('演示结束', { exact: true }).waitFor({ timeout: 65000 });
      assert.equal(await page.locator('.subtitle-demo-results > button').count(), fixture.markers.length, 'Full demo reaches all example results');
      await page.keyboard.press('Escape');
      assert.equal(await page.getByRole('dialog').count(), 0);
      assert.ok(await watch.evaluate(el => el === document.activeElement), 'Demo returns focus to settings');
      assert.deepEqual(writes, [], 'Demo never submits processing or settings mutations');
      assert.equal(requests.filter(url => /\/api\/jobs\/[^/]+\/(transcript|analysis-preview)/.test(url)).length, 0, 'Demo never polls real task previews');
      await page.emulateMedia({ reducedMotion: 'reduce' });
      await watch.click();
      await page.getByRole('group', { name: '演示阶段' }).getByRole('button', { name: /考点命中/ }).click();
      await page.waitForFunction(() => Number(document.querySelector('.subtitle-demo-scene canvas')?.dataset.highlighted) > 0);
      assert.equal(await page.locator('.subtitle-demo-results > button').count(), fixture.markers.length);
      assert.ok(await page.getByRole('button', { name: '暂停演示', exact: true }).isDisabled());
      await page.getByRole('button', { name: '关闭演示', exact: true }).click();
      await page.emulateMedia({ reducedMotion: 'no-preference' });
    }
    if (!processingOnly) await exerciseSettingsDemo();
    await toggle.check(); await page.reload(); await toggle.waitFor(); assert.equal(await toggle.isChecked(), true);
    assert.ok(await themes.getByRole('radio', { name: '黑洞原版' }).isChecked(), 'Theme selection survives a reload');
    await page.screenshot({ path: path.join(output, 'settings.png') });
    await page.goto(`${origin}/process?videoId=7`);
    await page.getByRole('button', { name: '开始处理', exact: true }).waitFor();
    assert.equal(await page.locator('.is-space-cooling').count(), 0);
    await page.screenshot({ path: path.join(output, 'before-start-warm.png') });
    if (narrowOnly) {
      await page.emulateMedia({ reducedMotion: 'reduce' });
      liveCount = 24;
      await page.getByRole('button', { name: '开始处理', exact: true }).click();
      await page.locator('.task-space[data-phase="transcribing"] .task-space-transcript-window').waitFor();
      await checkNarrowTools('transcribing');
      job = { ...job, stage: 'analyzing', progress: 65 };
      completedChunks = 1;
      await page.locator('.task-space[data-phase="analyzing"] .task-space-evidence').waitFor();
      await checkNarrowTools('analyzing');
      assert.deepEqual(errors, []);
      console.log(JSON.stringify({ passed: true, widths: [390, 320], phases: ['transcribing', 'analyzing'] }));
      return;
    }
    await page.evaluate(() => {
      window.__entrySamples = [];
      window.__entryTimer = setInterval(() => {
        const root = document.querySelector('.task-space:has(.asr-prologue)'); if (!root) return;
        const surface = selector => { const style = getComputedStyle(root.querySelector(selector));
          return { visibility: style.visibility, opacity: Number(style.opacity), transform: style.transform }; };
        const canvas = root.querySelector('canvas');
        window.__entrySamples.push({ time: performance.now(),
          scale: Number(canvas.dataset.entranceScale ?? 0),
          preparationOpacity: Number(canvas.dataset.preparationOpacity ?? 0),
          telemetry: surface('.asr-flight-telemetry'), chapter: surface('.asr-chapter-title'), captions: surface('.asr-caption-float') });
      }, 30);
    });
    const opacity = () => page.locator('.workbench-screen:not([hidden])').evaluate(el => Number(getComputedStyle(el, '::before').opacity));
    // Sample the warm baseline before clicking; a slow renderer can otherwise
    // finish the page transition before the first post-click DOM inspection.
    const initialOpacity = await opacity();
    await page.getByRole('button', { name: '开始处理', exact: true }).click();
    await page.waitForSelector('.is-space-cooling');
    assert.ok(await page.getByRole('button', { name: '停止处理', exact: true }).isVisible(), 'Stop is available throughout entry');
    assert.ok(await page.getByRole('button', { name: '停止处理', exact: true }).evaluate(el => {
      const r = el.getBoundingClientRect(); return el.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
    }), 'The submitted-task toast does not cover the stop button');
    await waitCanvas();
    await page.screenshot({ path: path.join(output, 'transition-start.png') });
    await page.waitForTimeout(650);
    await page.screenshot({ path: path.join(output, 'entrance-stage-rail.png') });
    await page.waitForTimeout(500);
    await page.screenshot({ path: path.join(output, 'entrance-chapter-and-captions.png') });
    await page.waitForFunction(() => document.querySelector('.task-space')?.dataset.entrance === 'done');
    const entry = await page.evaluate(() => { clearInterval(window.__entryTimer); return window.__entrySamples; });
    fs.writeFileSync(path.join(output, 'entrance-sequence.json'), JSON.stringify(entry, null, 2));
    assert.ok(entry.some(sample => sample.preparationOpacity > 0 && sample.scale === 1),
      'The preparation scene uses normal framing when no transcript is available');
    assert.equal(entry.at(-1).scale, 1, 'The scene settles at its normal framing');
    assert.ok(entry.length > 2, 'The loading entrance is observable');
    assert.ok(entry.every(sample => sample.telemetry.visibility === 'visible' && sample.telemetry.opacity === 1),
      'Live task state and progress remain legible from the first frame');
    assert.ok(entry.some(sample => sample.chapter.transform !== 'none' || sample.captions.transform !== 'none'),
      'The chapter or captions arrive using a composited transform');
    for (const region of ['chapter', 'captions']) {
      assert.ok(entry.every(sample => sample[region].opacity >= .6),
        `${region} never hides meaningful status while animating`);
    }
    await page.screenshot({ path: path.join(output, 'entrance-settled.png') });
    assert.ok((await opacity()) > initialOpacity, 'Warm page crossfades into cool page');
    await waitCanvas();
    assert.equal(await page.locator('.process-status-section').count(), 0, 'No separate status card');
    assert.equal(await page.locator('.task-space-telemetry [role="progressbar"]').getAttribute('aria-valuenow'), '20');
    assert.ok(await page.locator('.task-space-telemetry').getByText('已保存 390/1406 个片段').isVisible());
    await page.waitForTimeout(4600);
    assert.equal(await page.locator('.task-space canvas').getAttribute('data-characters'), '0', 'No example subtitles used for ASR');
    liveCount = 48;
    await page.waitForFunction(() => Number(document.querySelector('.task-space canvas')?.dataset.characters) > 0);
    assert.ok(await page.getByText('本次转写片段', { exact: true }).isVisible());
    assert.equal(await page.locator('.task-space').getAttribute('data-entrance'), 'done', 'New subtitles do not replay entry');
    await page.waitForSelector('.task-space-transcript li[data-reveal="active"]');
    // Seek only the finite text animations for reproducible particle/reveal evidence.
    const reveal = await page.evaluate(() => {
      const row = document.querySelector('.task-space-transcript li:last-child');
      const animations = row.getAnimations({ subtree: true });
      for (const animation of animations) { animation.pause(); animation.currentTime = 220; }
      const glyphs = [...row.querySelectorAll('.task-space-reveal-glyph')];
      return { first: Number(getComputedStyle(glyphs[0].firstElementChild).opacity),
        last: Number(getComputedStyle(glyphs.at(-1).firstElementChild).opacity),
        particles: glyphs.some(g => Number(getComputedStyle(g, '::before').opacity) > .1),
        flight: getComputedStyle(glyphs[0].firstElementChild).animationName,
        sharedOrigin: glyphs.every(g => Math.abs(g.offsetLeft + parseFloat(g.style.getPropertyValue('--asr-x'))) < 1
          && Math.abs(g.offsetTop + parseFloat(g.style.getPropertyValue('--asr-y'))) < 1) };
    });
    assert.ok(reveal.first > .5 && reveal.last === 0 && reveal.particles, 'Per-character reveal leaves the ungenerated right side blank, with local particles');
    assert.ok(reveal.flight === 'asr-note' && reveal.sharedOrigin,
      'Characters including wrapped glyphs converge from the timecode, not just an in-place fade');
    await page.screenshot({ path: path.join(output, 'subtitle-gathering.png') });
    await page.evaluate(() => { for (const a of document.querySelector('.task-space-transcript').getAnimations({ subtree: true })) a.play(); });
    await page.waitForFunction(() => document.querySelector('.task-space-transcript-window')?.dataset.feedPhase === 'idle');
    await page.evaluate(() => {
      window.__retainedGlyph = document.querySelector('.task-space-transcript li:last-child .task-space-reveal-glyph');
      window.__tickerSamples = [];
      window.__tickerSampleTimer = setInterval(() => {
        const panel = document.querySelector('.task-space-transcript-window');
        const active = [...panel.querySelectorAll('li[data-reveal="active"]')];
        const last = panel.querySelector('li:last-child');
        window.__tickerSamples.push({ phase: panel.dataset.feedPhase, active: active.length,
          key: last.dataset.subtitleKey, y: last.getBoundingClientRect().y,
          text: last.querySelector('.task-space-accessible-text').textContent });
      }, 35);
    });
    liveCount = 51;
    await page.waitForFunction(() => document.querySelector('.task-space-transcript .task-space-strip-heading b')?.textContent === '51');
    assert.ok(await page.evaluate(() => window.__retainedGlyph.isConnected && Number(getComputedStyle(window.__retainedGlyph.firstElementChild).opacity) === 1), 'New rows do not replay surviving glyphs');
    await page.waitForFunction(() => document.querySelector('.task-space-transcript-window')?.dataset.feedPhase === 'idle');
    const ticker = await page.evaluate(() => {
      clearInterval(window.__tickerSampleTimer);
      return { samples: window.__tickerSamples, backgrounds: [...document.querySelectorAll('.task-space-transcript li')].map(el => getComputedStyle(el).backgroundColor) };
    });
    assert.ok(ticker.samples.every(sample => sample.active <= 1), 'Only one sentence reveals at any instant');
    const revealed = [...new Set(ticker.samples.filter(sample => sample.active === 1).map(sample => sample.text))];
    assert.deepEqual(revealed, fixture.subtitles.slice(48, 51).map(item => item.text), 'A new batch plays in sentence order, never as three simultaneous rows');
    const scrolling = ticker.samples.filter(sample => sample.phase === 'scrolling');
    assert.ok(scrolling.some((sample, index) => scrolling.slice(index + 1).some(next => sample.key === next.key && Math.abs(sample.y - next.y) > 2)), 'Rows visibly scroll between sampled frames');
    assert.ok(ticker.backgrounds.every(color => color === 'rgba(0, 0, 0, 0)'), 'No white highlighted row');
    fs.writeFileSync(path.join(output, 'transcript-sequence.json'), JSON.stringify(ticker, null, 2));
    await page.screenshot({ path: path.join(output, 'subtitle-connected.png') });
    await page.waitForFunction(() => document.querySelector('.task-space canvas')?.dataset.pending === '0');
    await page.waitForTimeout(1500);
    const a = await pixels('asr-geometric-1'); await page.waitForTimeout(900); const b = await pixels('asr-geometric-2');
    assert.ok(a.silver > 20, 'Silver glyphs are visible against the graphite background');
    assert.ok(a.silver > a.cyan, 'Neutral glyphs dominate instead of saturated cyan');
    assert.notEqual(a.glyphHash, b.glyphHash, 'Bright glyphs move, not only the dark background');
    const planes = await page.locator('.asr-caption-pane').evaluate(el => {
      const css = getComputedStyle(el);
      return {
        clear: css.backgroundColor === 'rgba(0, 0, 0, 0)' && css.backgroundImage === 'none'
          && css.boxShadow === 'none' && css.borderStyle === 'none',
        words: [...el.querySelectorAll('li[data-subtitle-key]')].map(row => {
          const glyph = row.querySelector('.task-space-reveal-glyph').getBoundingClientRect();
          const stamp = row.querySelector('time').getBoundingClientRect();
          return { height: glyph.height, x: stamp.x, y: stamp.y };
        }),
      };
    });
    assert.ok(planes.clear, 'The orbital captions float without a panel, border or shadow');
    const [far, middle, near] = planes.words;
    assert.ok(near.height > 24 && near.height > middle.height * 1.25 && middle.height > far.height
      && near.x < middle.x && middle.x < far.x && near.y > middle.y && middle.y > far.y,
      `Live words lead; history recedes on two successive arcs: ${JSON.stringify(planes)}`);
    assert.equal(await page.locator('.workbench-topbar .task-indicator').evaluate(el => getComputedStyle(el).backgroundColor), 'rgb(37, 42, 39)', 'Task status matches the dark surface');
    await checkNarrowTools('transcribing');
    for (const width of [856, 1316, 1540, 1920]) {
      await page.setViewportSize({ width, height: 949 }); await page.waitForTimeout(200);
      await page.screenshot({ path: path.join(output, `asr-page-${width}.png`) });
      const stop = await page.getByRole('button', { name: '停止处理', exact: true }).boundingBox();
      assert.ok(stop && stop.y + stop.height <= 949, `Task controls in first viewport ${width}`);
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      const composition = await page.evaluate(() => {
        const canvas = document.querySelector('.task-space canvas').getBoundingClientRect();
        const telemetry = document.querySelector('.asr-flight-telemetry').getBoundingClientRect();
        const stage = document.querySelector('.task-space-body').getBoundingClientRect();
        const transcript = document.querySelector('.asr-caption-float li:last-child').getBoundingClientRect();
        const latest = document.elementFromPoint(transcript.x + transcript.width / 2, transcript.y + transcript.height / 2);
        const heading = document.querySelector('.asr-chapter h2');
        const settings = document.querySelector('.asr-prologue-kit dl').getBoundingClientRect();
        return { canvasCenter: (canvas.x + canvas.width / 2 - stage.x) / stage.width,
          lowerProgress: telemetry.top >= canvas.y + canvas.height / 2,
          foregroundText: Boolean(latest?.closest('.task-space-transcript')),
          weight: Number(getComputedStyle(heading).fontWeight),
          configFits: settings.left >= stage.left && settings.right <= stage.right && settings.bottom <= telemetry.top };
      });
      assert.ok(composition.canvasCenter >= .19 && composition.canvasCenter <= .29 &&
        composition.lowerProgress && composition.foregroundText,
        `The left-hand ribbon leaves the right orbit readable and progress beneath it at ${width}px: ${JSON.stringify(composition)}`);
      assert.ok(composition.weight >= 650 && composition.configFits, `Text hierarchy and complete configuration ${width}`);
      await exerciseView(`asr-${width}`);
      for (const [selector, front] of [['.asr-chapter-tilt', '.asr-chapter-surface'], ['.asr-caption-tilt', '.asr-caption-pane']]) {
        const panel = page.locator(selector), face = panel.locator(':scope > ' + front);
        const resting = await face.evaluate(el => getComputedStyle(el).transform);
        const bounds = await panel.boundingBox();
        await page.mouse.move(bounds.x + bounds.width * .85, bounds.y + bounds.height * .2);
        await page.waitForTimeout(300);
        assert.equal(await panel.getAttribute('data-hovered'), 'true');
        assert.notEqual(await face.evaluate(el => getComputedStyle(el).transform), resting, `Pointer tilts ${selector} at ${width}`);
        const fit = await face.evaluate(el => {
          const rect = el.getBoundingClientRect(), parent = el.closest('.task-space-body').getBoundingClientRect();
          return rect.left >= parent.left && rect.right <= parent.right && rect.top >= parent.top && rect.bottom <= parent.bottom;
        });
        assert.ok(fit, `Tilt is not clipped ${selector} at ${width}`);
        await page.screenshot({ path: path.join(output, `floating-${selector.includes('caption') ? 'transcript' : 'chapter'}-${width}.png`) });
        await page.mouse.move(2, 2); await page.waitForTimeout(300);
        assert.equal(await panel.getAttribute('data-hovered'), null);
        assert.equal(await face.evaluate(el => getComputedStyle(el).transform), resting, 'Panel returns to rest');
      }
    }
    // Compare draws with available browser callbacks, not with a fixed FPS.
    // Headless CI hardware can delay both; one draw should not be skipped by the app.
    const { fps, draws, callbacks } = await page.locator('.task-space canvas').evaluate(canvas => new Promise(resolve => {
      let start, first, callbacks = 0;
      const measure = now => {
        const frames = Number(canvas.dataset.frames);
        if (start === undefined) { start = now; first = frames; }
        else callbacks++;
        if (now - start < 1200) requestAnimationFrame(measure);
        else resolve({ fps: (frames - first) * 1000 / (now - start), draws: frames - first, callbacks });
      };
      requestAnimationFrame(measure);
    }));
    assert.ok(draws > 0 && Math.abs(draws - callbacks) <= 1,
      `ASR uses the available display callbacks: ${draws} draws / ${callbacks} callbacks`);
    const originalCanvas = await page.locator('.task-space canvas').elementHandle();
    assert.equal(await page.locator('.task-space .asr-prologue').count(), 1);
    job = { ...job, stage: 'analyzing', progress: 65 };
    await page.waitForFunction(() => document.querySelector('.task-space canvas')?.dataset.phase === 'analyzing');
    // If the previous stage still reports FireRed recovery data, preserve
    // the readable resource panel rather than laying effects over it.
    const resource = page.locator('.task-space[data-phase="analyzing"] .firered-resource-status');
    await resource.waitFor();
    assert.ok((await resource.innerText()).includes('当前 BS6'));
    assert.equal(await page.locator('.task-space[data-loading-sky]').count(), 0);
    job = { ...job, resource: null, message: '课堂字幕分析' };
    await page.locator('.task-space[data-loading-sky]').waitFor();
    const analysisCanvas = page.locator('.task-space canvas');
    assert.equal(await analysisCanvas.count(), 1);
    assert.ok(await analysisCanvas.evaluate((el, before) => el === before, originalCanvas), 'One WebGL surface across stages');
    assert.equal(await analysisCanvas.getAttribute('data-stage-transition-count'), '1', 'The handoff does not replay on updates');
    assert.equal(await page.locator('.task-space .asr-prologue').count(), 0);
    await originalCanvas.dispose();
    await page.waitForFunction(() => Number(document.querySelector('.task-space canvas')?.dataset.characters) > 0);
    await page.waitForTimeout(700);
    for (const width of [856, 1316, 1540, 1920]) {
      await page.setViewportSize({ width, height: 949 }); await page.waitForTimeout(250);
      const wall = await pixels(`layers-${width}`);
      assert.ok(wall.silver > 20, `Neutral subtitle layers visible ${width}`);
      assert.ok(wall.silver > wall.red, `Analysis no longer uses the red distortion wall ${width}`);
      assert.equal(await page.locator('.task-space canvas').getAttribute('data-analysis-scanning'), 'true');
      await page.screenshot({ path: path.join(output, `process-${width}.png`) });
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `No overflow ${width}`);
      await exerciseView(`wall-${width}`);
      const { points: _, ...wallPixels } = wall;
      snapshots.push({ width, wall: wallPixels });
    }
    const sky = page.locator('.task-space[data-loading-sky]');
    assert.equal(await sky.locator('.task-space-evidence').count(), 0, 'No evidence before the first verified chunk');
    assert.ok(await sky.locator('.sky-prelude').isVisible(), 'The unverified state explains what will appear');
    completedChunks = 1;
    await page.getByText('正在分析第 2 / 3 块', { exact: true }).waitFor();
    // The camera move briefly emphasizes evidence in red before the text settles in green.
    const waitForSettledHits = (count) => page.waitForFunction(minimum => {
      const canvas = document.querySelector('.task-space canvas');
      return Number(canvas?.dataset.highlighted) >= minimum
        && Number(canvas?.dataset.gravityJourney) > 0 && canvas?.dataset.gravityPresenting === 'false';
    }, count);
    await waitForSettledHits(1);
    assert.ok(await sky.locator('.task-space-evidence').isVisible(), 'An actual verified chunk unlocks the source card');
    assert.equal(await sky.locator('.sky-prelude').count(), 0);
    assert.equal(await sky.locator('.chapter-rail [data-state="active"]').count(), 1);
    const firstHits = Number(await page.locator('.task-space canvas').getAttribute('data-highlighted'));
    const firstChunk = await pixels('chunk-1');
    assert.ok(firstChunk.green > 0 && firstChunk.silver > 20, 'First chunk highlights evidence while other text stays neutral');
    await page.getByRole('button', { name: '本次考点预览', exact: true }).click();
    assertResultHeading(await resultHeadingGeometry());
    await page.locator('.task-space-result-list button').first().click();
    assert.equal(await page.locator('.task-space-detail a').count(), 0, 'Preview is not a saved review record');
    await page.keyboard.press('Escape');
    completedChunks = 2;
    await page.getByText('正在分析第 3 / 3 块', { exact: true }).waitFor();
    await page.waitForTimeout(1600);
    assert.ok(Number(await page.locator('.task-space canvas').getAttribute('data-highlighted')) > firstHits, 'Next chunk adds hits while analysis is still running');
    await checkNarrowTools('analyzing');
    for (const width of [856, 1316, 1540, 1920]) {
      await page.setViewportSize({ width, height: 949 }); await page.waitForTimeout(200);
      await page.screenshot({ path: path.join(output, `chunk-progress-${width}.png`) });
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `Chunk status fits ${width}`);
    }
    await page.reload(); await waitCanvas();
    await page.getByText('正在分析第 3 / 3 块', { exact: true }).waitFor();
    await page.waitForFunction(() => Number(document.querySelector('.task-space canvas')?.dataset.highlighted) > 0);
    completedChunks = 3;
    // "highlighted" counts characters, not packets. A restored two-chunk
    // view can already have more than three of them before the next poll.
    await page.waitForFunction(() => document.querySelector('.task-space canvas')?.dataset.gravityFeatured === '-3');
    await waitForSettledHits(3);
    assert.equal(await page.locator('.task-space-evidence-quote').innerText(), fixture.markers[2].source_quote);
    const { points: _, ...result } = await pixels('result');
    assert.ok(result.green > 20, 'Only mapped results turn green while analysis continues');
    // The cinematic canvas extends past the clipping aperture. Its element
    // screenshot includes offscreen margins, so do not project those pixels
    // into clicks. Verify both the original sample AND the visible area.
    const aperture = await page.locator('.task-space-viewport').boundingBox();
    const size = page.viewportSize();
    const x = Math.max(0, Math.ceil(aperture.x)), y = Math.max(0, Math.ceil(aperture.y));
    const clip = { x, y, width: Math.min(size.width, Math.floor(aperture.x + aperture.width)) - x,
      height: Math.min(size.height, Math.floor(aperture.y + aperture.height)) - y };
    const { points: greenPoints, ...visibleResult } = await pixels('result-visible', clip);
    assert.ok(visibleResult.green > 20 && visibleResult.silver > 20, 'The third result remains green within the visible scene');
    for (const point of greenPoints) {
      const screen = { x: clip.x + point.x * clip.width, y: clip.y + point.y * clip.height };
      const exposed = await page.evaluate(p => document.elementFromPoint(p.x, p.y)?.tagName === 'CANVAS', screen);
      if (!exposed) continue;
      await page.mouse.click(screen.x, screen.y);
      if (await page.locator('.task-space-detail').count()) break;
    }
    assert.ok(await page.locator('.task-space-detail').count(), 'Exposed green characters remain clickable behind foreground panels');
    await page.locator('.task-space-result-list button').first().click();
    assert.ok(await page.locator('.task-space-detail blockquote').innerText());
    for (const width of [856, 1316, 1540, 1920]) {
      await page.setViewportSize({ width, height: 949 }); await page.waitForTimeout(150);
      await page.screenshot({ path: path.join(output, `results-${width}.png`) });
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    }
    await page.keyboard.press('Escape'); assert.equal(await page.locator('.task-space-results').count(), 0);
    job = { ...job, status: 'awaiting_api', stage: 'awaiting_api', progress: 75 };
    await page.waitForFunction(() => document.querySelector('.task-space canvas')?.dataset.phase === 'waiting');
    assert.equal(await page.locator('.task-space canvas').getAttribute('data-analysis-scanning'), 'false');
    assert.ok(page.url().includes('/process?videoId=7'), 'Waiting for API does not open review');
    await page.waitForTimeout(500); const settled = await frames(); await page.waitForTimeout(500);
    assert.equal(await frames(), settled, 'Waiting scene has no permanent render loop');
    // Leaving the processing view never sends a cancellation request.
    await page.getByRole('button', { name: '查看配置' }).click(); await page.waitForSelector('.task-space', { state: 'detached' });
    assert.deepEqual(writes, ['/api/videos/7/process']);
    await page.getByRole('button', { name: '打开字幕空间' }).click(); await waitCanvas();
    await page.emulateMedia({ reducedMotion: 'reduce' });
    job = { ...job, id: 'reduced-job', job_id: 'reduced-job', status: 'running', stage: 'transcribing' };
    await page.goto(`${origin}/process?videoId=7`); await waitCanvas();
    await page.waitForSelector('.task-space-reveal-glyph');
    assert.ok(await page.locator('.task-space-reveal-glyph > span').evaluateAll(nodes => nodes.every(el => getComputedStyle(el).animationName === 'none' && getComputedStyle(el).opacity === '1')), 'Reduced motion shows complete text immediately');
    const reducedPanel = page.locator('.asr-chapter-tilt');
    await reducedPanel.hover(); await page.waitForTimeout(250);
    assert.equal(await reducedPanel.getAttribute('data-hovered'), null);
    assert.equal(await reducedPanel.locator(':scope > .asr-chapter-surface').evaluate(el => getComputedStyle(el).transform), 'none');
    await page.waitForFunction(() => document.querySelector('.task-space canvas')?.dataset.pending === '0');
    await page.waitForTimeout(100);
    const staticFrame = await frames(); await page.waitForTimeout(600); assert.equal(await frames(), staticFrame, 'Static mode has no permanent render loop');
    await page.emulateMedia({ reducedMotion: 'no-preference' });
    await page.getByRole('button', { name: '停止处理', exact: true }).click();
    await page.waitForSelector('.is-space-returning');
    await page.screenshot({ path: path.join(output, 'stop-transition.png') });
    await page.waitForSelector('.task-space', { state: 'detached' });
    await page.waitForTimeout(1000);
    assert.equal(await page.locator('.is-space-cooling').count(), 0);
    assert.equal(await page.locator('.job-error').count(), 0, 'User stop is not an error');
    await page.screenshot({ path: path.join(output, 'stop-restored-warm.png') });
    assert.deepEqual(writes, ['/api/videos/7/process', '/api/jobs/reduced-job/cancel']);
    await page.locator('.process-start-button').click(); await waitCanvas();
    await page.waitForFunction(() => document.querySelector('.task-space canvas')?.dataset.phase === 'transcribing');
    assert.ok(writes.includes('/api/videos/7/retry'));
    job = { ...job, status: 'completed', stage: 'completed', progress: 100 };
    await page.waitForURL(`${origin}/review/7?library_id=visual-test`);
    await page.waitForSelector('.video-player');
    assert.equal(await page.locator('.task-space').count(), 0, 'Completion leaves the animation immediately');
    await page.waitForFunction(() => { const video = document.querySelector('.video-player'); return video && !video.paused && video.currentTime > 0; });
    for (const width of [856, 1316, 1540, 1920]) {
      await page.setViewportSize({ width, height: 949 }); await page.waitForTimeout(150);
      await page.screenshot({ path: path.join(output, `completed-review-${width}.png`) });
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    }
    noResults = true; completedChunks = 0; job = { ...job, id: 'empty-job', job_id: 'empty-job', status: 'completed', stage: 'completed' };
    await page.goto(`${origin}/process?videoId=7`);
    await page.waitForURL(`${origin}/review/7?library_id=visual-test`);
    await page.waitForSelector('.video-player');
    assert.equal(await page.locator('.marker-item').count(), 0, 'Zero results still open the playable video');
    await page.goto(`${origin}/settings?section=experimental`); await toggle.uncheck();
    started = false;
    await page.goto(`${origin}/process?videoId=7`); await page.getByRole('heading', { name: '处理选项' }).waitFor();
    assert.equal(await page.locator('.task-space').count(), 0);
    assert.equal(await page.locator('.is-space-cooling').count(), 0);
    assert.equal(await page.evaluate((key) => localStorage.getItem(key), key), 'off');
    assert.deepEqual(errors, []);
    fs.writeFileSync(path.join(output, 'report.json'), JSON.stringify({ snapshots, fps, draws, callbacks, result, visibleResult, writes, errors }, null, 2));
    console.log(JSON.stringify({ output, passed: true, fps, draws, callbacks, result }));
  } catch (error) {
    await page.screenshot({ path: path.join(output, 'failure.png') });
    console.error({ output, errors, message: error.stack }); process.exitCode = 1;
  } finally { await browser.close(); }
})();
