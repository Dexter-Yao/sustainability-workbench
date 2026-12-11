// ABOUTME(en): Exercises the built workbench through the actual loopback launcher in a headless browser.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, mkdir, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";

import { chromium, expect, webkit } from "@playwright/test";

const backend = fileURLToPath(new URL("../../backend/", import.meta.url));
const sessionPath = "/api/runtime/local-session";
const proofHeader = "X-Workbench-Session-Proof";
const scratch = await mkdtemp(join(tmpdir(), "workbench-browser-"));
const evidence = process.argv[2] ? resolve(process.argv[2]) : null;
const engine = process.argv[3] ?? "chromium";
const browsers = { chromium, webkit };
const title = "合成报告 · 本机恢复";

async function start(port = "0") {
  const child = spawn("uv", [
    "run", "--project", backend, "--frozen", "python", "-m", "sustainability_desk.local_workbench",
    "--no-open", "--port", port,
  ], {
    env: {
      ...process.env,
      SUSTAINABILITY_DESK_DATA_DIR: scratch,
      SUSTAINABILITY_DESK_MODEL_SETTINGS_PATH: join(scratch, "settings", "model.json"),
      SUSTAINABILITY_DESK_DEFAULT_MODEL_ID: "",
      SUSTAINABILITY_DESK_OBSERVABILITY_ROOT: join(scratch, "observability"),
      SUSTAINABILITY_DESK_OTLP_TRACES_ENDPOINT: "",
    },
    stdio: ["ignore", "pipe", "pipe"],
  });
  let diagnostics = "";
  child.stderr.on("data", (chunk) => { diagnostics += chunk.toString(); });
  const exited = once(child, "exit");
  const lines = createInterface({ input: child.stdout });

  async function stop() {
    if (child.exitCode === null && child.signalCode === null) child.kill();
    await exited;
  }

  try {
    const [line] = await Promise.race([
      once(lines, "line", { signal: AbortSignal.timeout(25_000) }),
      exited.then(() => { throw new Error(`Workbench exited before startup.\n${diagnostics}`); }),
    ]);
    const launch = new URL(line);
    assert.equal(launch.hostname, "127.0.0.1");
    assert.equal(launch.pathname, "/login");
    assert.match(launch.hash, /^#launch_code=[A-Za-z0-9_-]{43}$/);
    return { launch, stop };
  } catch (error) {
    await stop();
    throw error;
  } finally {
    lines.close();
  }
}

async function capture(page, name) {
  if (evidence) await page.screenshot({ path: join(evidence, `${name}.png`), animations: "disabled" });
}

async function openAccount(page, url) {
  const accountRequest = page.waitForRequest((request) => new URL(request.url()).pathname === "/api/account");
  await page.goto("about:blank");
  await page.goto(url.toString());
  const request = await accountRequest;
  const response = await request.response();
  assert.equal(response?.status(), 200);
  const proof = await request.headerValue(proofHeader);
  assert.equal(proof?.length, 43);
  const account = await page.request.get(new URL("/api/account", url).href, { headers: { [proofHeader]: proof } });
  assert.equal(account.status(), 200);
  assert.equal(new URL(page.url()).hash, "");
  return { proof, account: (await account.json()).account };
}

let server;
let browser;
try {
  assert.ok(Object.hasOwn(browsers, engine));
  if (evidence) await mkdir(evidence, { recursive: true });
  server = await start();
  const { port, origin } = server.launch;
  browser = await browsers[engine].launch();
  const context = await browser.newContext({ locale: "zh-CN", baseURL: origin, viewport: { width: 1280, height: 880 } });
  const page = await context.newPage();

  await page.goto("/intake/info");
  await expect(page).toHaveURL(/\/login$/);
  await expect(page.getByText("请从本机启动器打开工作台。")).toBeVisible();
  await capture(page, "launch-required");
  const readiness = await context.request.get("/api/health/ready");
  assert.equal(readiness.status(), 200);
  const rejected = await context.request.post(sessionPath, {
    headers: { Origin: "http://127.0.0.1:1" }, data: { code: "invalid" },
  });
  assert.equal(rejected.status(), 403);

  await page.goto("about:blank");
  await page.goto("/login#launch_code=invalid");
  await expect(page.locator("main").getByRole("alert")).toHaveText("启动授权无效或已过期。请从启动器重新打开。");
  await capture(page, "invalid-grant");

  const first = await openAccount(page, server.launch);
  assert.deepEqual(first.account, { id: first.account.id, status: "active", onboarding_seen: [] });
  const [cookie] = await context.cookies(`${origin}/api/account`);
  assert.equal(cookie.httpOnly, true);
  assert.equal(cookie.sameSite, "Strict");
  assert.equal((await context.request.get("/api/account")).status(), 401);
  assert.equal((await fetch(`${origin}/api/account`, { headers: { [proofHeader]: first.proof } })).status, 401);
  await expect(page.getByRole("heading", { name: "开始你的第一份 ESG 报告" })).toBeVisible();

  const created = await context.request.post("/api/reports", {
    headers: { Origin: origin, [proofHeader]: first.proof },
    data: { title },
  });
  assert.equal(created.status(), 201);
  const report = await created.json();
  await page.reload();
  await expect(page.getByText(title, { exact: true })).toBeVisible();
  await page.evaluate(() => { window.location.hash = "reports"; });
  await expect(page).toHaveURL(/\/reports#reports$/);
  await expect(page.getByText(title, { exact: true })).toBeVisible();
  await capture(page, "report-list");
  await page.getByRole("button", { name: "账户菜单" }).click();
  await page.getByRole("menuitem", { name: "模型设置" }).click();
  await expect(page).toHaveURL(/\/settings\/model$/);
  await page.getByRole("button", { name: "添加模型配置" }).click();
  await page.getByLabel("服务商的模型标识", { exact: true }).fill("gpt-5.6-luna");
  await page.getByLabel("API Key", { exact: true }).fill("synthetic-openai-key");
  await page.getByRole("button", { name: "添加模型配置" }).click();
  const secondProfile = page.getByRole("group", { name: "模型配置 2" });
  await secondProfile.getByRole("combobox").selectOption("deepseek");
  await secondProfile.getByLabel("服务商的模型标识", { exact: true }).fill("deepseek-v4-flash");
  await secondProfile.getByLabel("API Key", { exact: true }).fill("synthetic-deepseek-key");
  await page.getByRole("button", { name: "保存模型配置" }).click();
  await expect(page.getByText("设置已保存。", { exact: false })).toBeVisible();
  await expect(page.getByLabel("API Key", { exact: true }).first()).toHaveValue("");
  await capture(page, "model-settings");
  const secondTab = await context.newPage();
  await secondTab.goto("/reports");
  await expect(secondTab).toHaveURL(/\/login$/);
  await secondTab.close();
  const replay = await context.request.post(sessionPath, {
    headers: { Origin: origin },
    data: { code: new URLSearchParams(server.launch.hash.slice(1)).get("launch_code") },
  });
  assert.equal(replay.status(), 401);

  await server.stop();
  server = await start(port);
  assert.equal(server.launch.origin, origin);
  assert.equal((await context.request.get("/api/account", { headers: { [proofHeader]: first.proof } })).status(), 401);
  const reopened = await openAccount(page, server.launch);
  assert.equal(reopened.account.id, first.account.id);
  assert.notEqual(reopened.proof, first.proof);
  const stored = await context.request.get(`/api/reports/${report.id}/state`, { headers: { [proofHeader]: reopened.proof } });
  assert.equal(stored.status(), 200);
  assert.equal((await stored.json()).state_seq, 1);
  await expect(page).toHaveURL(/\/intake\/info$/);
  const modelSettings = await context.request.get("/api/runtime/model-settings", { headers: { [proofHeader]: reopened.proof } });
  assert.equal(modelSettings.status(), 200);
  const selection = await modelSettings.json();
  assert.equal(selection.pending_restart, false);
  assert.deepEqual(selection.profiles.map((profile) => profile.provider), ["openai", "deepseek"]);
  const modelsResponse = await context.request.get("/api/reports/generation-models", { headers: { [proofHeader]: reopened.proof } });
  assert.equal(modelsResponse.status(), 200);
  const models = await modelsResponse.json();
  assert.equal(selection.active_model_names[models.default_model_id], "gpt-5.6-luna");
  await page.goto("/reports");
  await expect(page.getByText(title, { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "账户菜单" }).click();
  await page.getByRole("menuitem", { name: "退出工作台" }).click();
  await expect(page).toHaveURL(/\/login$/);
  assert.equal((await context.request.get("/api/account", { headers: { [proofHeader]: reopened.proof } })).status(), 401);
  await capture(page, "signed-out");
  console.log(`Passed ${engine} standalone launch, tab isolation, report recovery, model settings and sign-out.`);
} finally {
  try {
    await browser?.close();
  } finally {
    try {
      await server?.stop();
    } finally {
      await rm(scratch, { recursive: true, force: true });
    }
  }
}
