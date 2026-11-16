// Keep the on-disk contract in sync with artifacts.py. No product runtime imports this module.
const fs = require("node:fs");
const path = require("node:path");
const { randomUUID } = require("node:crypto");

const ROOT = path.resolve(__dirname, "..");
const MARKER = ".classcue-test-run.json";
const slug = value => String(value).replace(/[^a-zA-Z0-9_-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60) || "test";
const unique = () => randomUUID().replaceAll("-", "").slice(0, 10);
const same = (a, b) => process.platform === "win32" ? a.toLowerCase() === b.toLowerCase() : a === b;
const within = (child, parent) => {
  const relative = path.relative(parent, child);
  return relative !== "" && relative !== ".." && !relative.startsWith(`..${path.sep}`) && !path.isAbsolute(relative);
};
function unlinked(value) {
  const resolved = path.resolve(value);
  for (let item = resolved; ; item = path.dirname(item)) {
    if (fs.existsSync(item) && fs.lstatSync(item).isSymbolicLink())
      throw new Error("Test output must not pass through a link or junction");
    if (path.dirname(item) === item) break;
  }
  return resolved;
}
function outside(value) {
  const resolved = unlinked(value);
  if (same(resolved, ROOT) || within(resolved, ROOT))
    throw new Error("Test run directories must be outside the source checkout");
  return resolved;
}
function atomic(file, text) {
  const temporary = `${file}.${unique()}.tmp`;
  fs.writeFileSync(temporary, text);
  fs.renameSync(temporary, file);
}
let current;

function run(label = path.basename(process.argv[1] || "node")) {
  if (current) return current;
  const inherited = process.env.CLASSCUE_TEST_RUN_DIR;
  const owner = !inherited;
  let root;
  if (inherited) {
    root = outside(inherited);
    const marker = JSON.parse(fs.readFileSync(path.join(root, MARKER), "utf8"));
    if (marker.schema !== 1 || !same(marker.repository || "", ROOT))
      throw new Error("Not a test run for this source checkout");
  } else {
    const base = outside(process.env.CLASSCUE_TEST_RUNS_ROOT || path.join(path.dirname(ROOT), ".classcue-test-runs", path.basename(ROOT)));
    const clock = new Date().toISOString();
    root = path.join(base, clock.slice(0, 10), `${clock.slice(11, 19).replaceAll(":", "")}Z-${slug(label).slice(0, 10)}-${unique()}`);
    fs.mkdirSync(root, { recursive: true });
    fs.writeFileSync(path.join(root, MARKER), JSON.stringify({ schema: 1, repository: ROOT, started: clock, label }, null, 2) + "\n");
  }
  process.env.CLASSCUE_TEST_RUN_DIR = root;
  process.env.CLASSCUE_TEST_SOURCE_ROOT = ROOT;
  const temporary = path.join(root, "temp");
  fs.mkdirSync(temporary, { recursive: true });
  for (const key of ["TEMP", "TMP", "TMPDIR"]) process.env[key] = temporary;
  const results = path.join(root, "results");
  fs.mkdirSync(results, { recursive: true });
  const record = path.join(results, `${process.pid}-${unique()}.json`);
  const info = { label, pid: process.pid, started: new Date().toISOString(), status: "running" };
  const summarize = () => {
    const items = fs.readdirSync(results).filter(name => name.endsWith(".json"))
      .map(name => JSON.parse(fs.readFileSync(path.join(results, name), "utf8"))).sort((a, b) => a.started.localeCompare(b.started));
    atomic(path.join(root, "summary.md"),
      "# 测试运行记录\n\n时间使用 UTC；每行对应一次调用，详细结果保存在 results/。\n\n" +
      "| 调用 | 状态 | 开始 | 结束 | 测试计数 |\n| --- | --- | --- | --- | --- |\n" +
      items.map(item => `| ${String(item.label).replace(/[\r\n]/g, " ").replaceAll("|", "\\|")} | ${item.status} | ${item.started} | ${item.finished || "-"} | ${JSON.stringify(item.counts || {})} |`).join("\n") +
      "\n\n目录只收纳本轮产物；共享工具、依赖环境和下载缓存单独保存。\n" +
      "running/incomplete 表示未确认正常结束，需先核对相关进程。\n" +
      "手动删除前停止使用此目录的服务，并保留仍需排查的证据。\n");
  };
  const write = () => {
    atomic(record, JSON.stringify(info, null, 2) + "\n");
    if (owner) summarize();
  };
  current = {
    root,
    summarize,
    directory(category, name) {
      const parent = unlinked(path.join(root, slug(category)));
      fs.mkdirSync(parent, { recursive: true });
      const result = path.join(parent, `${slug(name)}-${unique()}`);
      fs.mkdirSync(result);
      return result;
    },
    contains(value) {
      const selected = unlinked(value);
      if (!within(selected, root)) throw new Error("Output must be a child of the current test run");
      return selected;
    },
    finish(code = 0, details = {}) {
      Object.assign(info, details, { status: code === 0 ? "passed" : code === 130 ? "cancelled" : "failed",
        exit_code: code, finished: new Date().toISOString() });
      write();
    },
  };
  write();
  let uncaught = false;
  process.on("uncaughtExceptionMonitor", () => { uncaught = true; });
  process.once("exit", code => {
    if (info.status === "running") current.finish(uncaught ? 1 : code);
  });
  return current;
}

function artifactDir(category, label) { return run(label).directory(category, label); }
function testPython(windowed = false) {
  const candidates = [path.join(ROOT, ".venv/Scripts/python.exe"), path.join(ROOT, ".runtime/venv/Scripts/python.exe")];
  const selected = process.env.CLASSROOM_TEST_PYTHON || candidates.find(file => fs.existsSync(file)) || candidates[0];
  return windowed ? path.join(path.dirname(selected), "pythonw.exe") : selected;
}
function frontendDist() {
  const context = run();
  const build = path.join(context.root, "frontend-build.json");
  const selected = process.env.CLASSCUE_TEST_FRONTEND_DIST || (fs.existsSync(build)
    ? path.join(context.root, JSON.parse(fs.readFileSync(build, "utf8")).dist) : undefined);
  if (!selected) throw new Error("Use node tests/run_validation.cjs --build -- <command> for built-page acceptance");
  const resolved = context.contains(selected);
  if (!fs.existsSync(path.join(resolved, "index.html"))) throw new Error("The selected validation frontend has not been built");
  return resolved;
}
module.exports = { run, artifactDir, frontendDist, testPython };
