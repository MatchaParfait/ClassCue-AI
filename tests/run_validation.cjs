// Test launcher. Arguments after -- are passed directly to the child, without a shell.
const { spawn, spawnSync } = require("node:child_process");
const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");
const { run, artifactDir, frontendDist, testPython } = require("./artifacts.cjs");

const ROOT = path.resolve(__dirname, "..");
let child, server, cancelled = false;

function executable(command, args) {
  if (command === "node") return [process.execPath, args];
  if (command === "npm" || command === "npx") {
    const cli = command === "npm" ? "npm-cli.js" : "npx-cli.js";
    const candidates = [
      path.join(path.dirname(process.execPath), "node_modules/npm/bin", cli),
      ...(process.env.PATH || "").split(path.delimiter).map(item => path.join(item, "node_modules/npm/bin", cli)),
    ];
    const installed = candidates.find(item => fs.existsSync(item));
    if (!installed) throw new Error(`Cannot locate ${cli}; use the installed CLI's absolute path`);
    return [process.execPath, [installed, ...args]];
  }
  return [command, args];
}

async function execute(command, args, cwd, output, name) {
  if (cancelled) return 130;
  const [program, parameters] = executable(command, args);
  const log = fs.createWriteStream(path.join(output, `${name}.log`));
  try {
    return await new Promise((resolve, reject) => {
      child = spawn(program, parameters, { cwd, windowsHide: true, env: process.env, stdio: ["inherit", "pipe", "pipe"] });
      child.stdout.on("data", data => { log.write(data); process.stdout.write(data); });
      child.stderr.on("data", data => { log.write(data); process.stderr.write(data); });
      child.once("error", reject);
      child.once("close", (code, signal) => resolve(cancelled ? 130 : code ?? (signal ? 130 : 1)));
    });
  } finally {
    child = undefined;
    await new Promise(resolve => log.end(resolve));
  }
}

async function build(output) {
  const frontend = path.join(ROOT, "frontend");
  const directory = artifactDir("frontend", "build");
  for (const name of ["app", "node"]) {
    const code = await execute(process.execPath, [
      path.join(frontend, "node_modules/typescript/bin/tsc"),
      "-p", `tsconfig.${name}.json`, "--incremental", "--tsBuildInfoFile", path.join(directory, `${name}.tsbuildinfo`),
    ], frontend, output, `types-${name}`);
    if (code !== 0) return code;
  }
  const dist = path.join(directory, "frontend", "dist");
  const code = await execute(process.execPath, [path.join(frontend, "node_modules/vite/bin/vite.js"), "build",
    "--outDir", dist], frontend, output, "build");
  if (code === 0) {
    process.env.CLASSCUE_TEST_FRONTEND_DIST = dist;
    const record = path.join(directory, "frontend-build.json");
    fs.writeFileSync(record, JSON.stringify({
      dist: path.relative(run().root, dist), completed: new Date().toISOString(),
    }, null, 2) + "\n");
    fs.renameSync(record, path.join(run().root, "frontend-build.json"));
  }
  return code;
}

async function fullValidation(output) {
  const frontend = path.join(ROOT, "frontend");
  const steps = [
    ["Backend tests", () => execute(testPython(), ["-m", "pytest", "tests", "-q"], ROOT, output, "backend")],
    ["Frontend tests", () => execute("node", [
      path.join(frontend, "node_modules/vitest/vitest.mjs"), "run", "--maxWorkers=1", "--minWorkers=1", "--silent",
    ], frontend, output, "frontend")],
    ["Production build", () => build(output)],
  ];
  let result = 0;
  for (const [label, step] of steps) {
    if (cancelled) return 130;
    console.error(`\n${label}`);
    const code = await step();
    if (code === 130) return code;
    if (result === 0) result = code;
  }
  return result;
}

async function serve() {
  const dist = frontendDist();
  const types = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".json": "application/json",
    ".png": "image/png", ".webp": "image/webp", ".svg": "image/svg+xml", ".woff2": "font/woff2", ".wasm": "application/wasm" };
  server = http.createServer((request, response) => {
    try {
      const pathname = decodeURIComponent(new URL(request.url, "http://127.0.0.1").pathname);
      const candidate = path.resolve(dist, `.${pathname}`);
      const relative = path.relative(dist, candidate);
      if (relative.startsWith("..") || path.isAbsolute(relative)) { response.writeHead(404).end(); return; }
      const file = fs.existsSync(candidate) && fs.statSync(candidate).isFile() ? candidate : path.join(dist, "index.html");
      response.writeHead(200, { "Content-Type": types[path.extname(file)] || "application/octet-stream" });
      fs.createReadStream(file).on("error", () => response.destroy()).pipe(response);
    } catch { response.writeHead(400).end(); }
  });
  await new Promise((resolve, reject) => { server.once("error", reject); server.listen(0, "127.0.0.1", resolve); });
  process.env.FRONTEND_URL = `http://127.0.0.1:${server.address().port}`;
}

async function main() {
  const args = process.argv.slice(2);
  const separator = args.indexOf("--");
  const options = separator < 0 ? args : args.slice(0, separator);
  const command = separator < 0 ? [] : args.slice(separator + 1);
  let label, cwd = process.cwd(), shouldBuild = false, shouldServe = false, full = false;
  for (let index = 0; index < options.length; index++) {
    const option = options[index];
    if (["--label", "--cwd", "--run-dir"].includes(option)) {
      const value = options[++index];
      if (!value) throw new Error(`${option} needs a value`);
      if (option === "--label") label = value;
      else if (option === "--cwd") cwd = path.resolve(value);
      else process.env.CLASSCUE_TEST_RUN_DIR = path.resolve(value);
    } else if (option === "--build") shouldBuild = true;
    else if (option === "--serve") shouldServe = true;
    else if (option === "--full") full = true;
    else throw new Error(`Unknown option: ${option}`);
  }
  if (full && (separator !== -1 || shouldBuild || shouldServe || options.includes("--cwd"))) {
    throw new Error("--full runs its own steps and accepts only --label and --run-dir");
  }
  if (!full && !command.length && !shouldBuild) throw new Error("Usage: node tests/run_validation.cjs --full or [--label name] [--build] [--serve] -- command args");
  if (shouldServe && !command.length) throw new Error("--serve requires a test command");
  label ??= full ? "full" : "validation";
  const context = run(label);
  const output = artifactDir("commands", label);
  console.error(`Test artifacts: ${context.root}`);
  const stop = () => {
    cancelled = true;
    if (child?.pid && child.exitCode === null) {
      if (process.platform === "win32") spawnSync("taskkill.exe", ["/PID", String(child.pid), "/T", "/F"], { windowsHide: true });
      else child.kill("SIGTERM");
    }
  };
  process.on("SIGINT", stop);
  process.on("SIGTERM", stop);
  let code = 1;
  try {
    code = full ? await fullValidation(output) : shouldBuild ? await build(output) : 0;
    if (code === 0 && shouldServe) await serve();
    if (code === 0 && command.length) code = await execute(command[0], command.slice(1), cwd, output, "command");
  } finally {
    if (server) { server.closeAllConnections(); await new Promise(resolve => server.close(resolve)); }
    process.off("SIGINT", stop);
    process.off("SIGTERM", stop);
    context.finish(cancelled ? 130 : code, { log_directory: path.relative(context.root, output) });
    context.summarize();
  }
  process.exitCode = cancelled ? 130 : code;
}
main().catch(error => { console.error(error); process.exitCode = 1; });
