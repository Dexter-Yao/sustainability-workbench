// ABOUTME(en): Build and verify the standalone session candidate in an isolated headless browser.
// ABOUTME(en): Run from the checkout with Node 22, npm dependencies, uv sync and Playwright Chromium.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { once } from "node:events";
import { mkdtemp, mkdir, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";

import { chromium, expect, webkit } from "@playwright/test";
import { build } from "vite";

const frontend = fileURLToPath(new URL("../", import.meta.url));
const backend = fileURLToPath(new URL("../../backend/", import.meta.url));
const sessionPath = "/api/runtime/local-session";
const accountPath = "/api/account";
const proofHeader = "X-Workbench-Session-Proof";
const accountId = randomUUID();
const evidence = process.argv[2] ? resolve(process.argv[2]) : null;
const engine = process.argv[3] ?? "chromium";
const launchBrowser = {
  chromium: () => chromium.launch(),
  chrome: () => chromium.launch({ channel: "chrome" }),
  webkit: () => webkit.launch(),
};
assert.ok(Object.hasOwn(launchBrowser, engine), "Specify chromium, chrome or webkit.");

async function startServer(assets, port = "0") {
  const child = spawn("uv", [
    "run", "--project", backend, "--no-sync", "python", join(backend, "tests/local_session_acceptance.py"),
    "--assets", assets, "--account-id", accountId, "--port", port,
  ], { stdio: ["ignore", "pipe", "pipe"] });
  const exited = once(child, "exit");
  let diagnostics = "";
  child.stderr.setEncoding("utf8").on("data", (chunk) => { diagnostics += chunk; });
  const output = createInterface({ input: child.stdout });

  async function stop() {
    if (child.exitCode === null && child.signalCode === null) child.kill();
    await exited;
  }

  try {
    const [line] = await Promise.race([
      once(output, "line", { signal: AbortSignal.timeout(15_000) }),
      exited.then(() => { throw new Error(`Loopback process exited before startup.\n${diagnostics}`); }),
    ]);
    const launch = URL.parse(line);
    assert.ok(launch?.protocol === "http:" && launch.hostname === "127.0.0.1" && launch.port);
    assert.equal(launch.pathname, "/local-launch");
    assert.ok(/^#launch_code=[A-Za-z0-9_-]{43}$/.test(launch.hash), "expected a one-time launch code");
    return { launch, stop };
  } catch (error) {
    await stop();
    throw error;
  } finally {
    output.close();
  }
}

function withoutFragment(url) {
  const address = new URL(url);
  address.hash = "";
  return address;
}

async function openPage(page, url) {
  await page.goto("about:blank");
  await page.goto(url.href).catch(() => { throw new Error("Could not load the localhost launch page."); });
}

async function checkAccount(page, origin, loadPage) {
  const sent = page.waitForRequest((request) => request.url() === origin + accountPath);
  await loadPage();
  await expect(page.getByRole("heading")).toHaveText("工作台已打开");
  const proof = await (await sent).headerValue(proofHeader);
  assert.ok(proof, "The browser did not attach the tab's proof");
  const response = await page.request.get(origin + accountPath, { headers: { [proofHeader]: proof } });
  assert.equal(response.status(), 200);
  const snapshot = await response.json();
  assert.equal(snapshot.account.id, accountId);
  assert.equal(snapshot.account.email, null);
  assert.equal(snapshot.capabilities.can_create_report, true);
}

async function screenshot(page, name) {
  if (evidence) await page.screenshot({ path: join(evidence, name) });
}

const scratch = await mkdtemp(join(tmpdir(), "sw-local-session-"));
let server;
let browser;
try {
  const assets = join(scratch, "browser");
  await build({
    configFile: false,
    root: join(frontend, "e2e/fixtures/local-session"),
    publicDir: false,
    build: { outDir: assets },
    logLevel: "error",
  });
  if (evidence) await mkdir(evidence, { recursive: true });

  server = await startServer(assets);
  const { origin, port } = server.launch;
  const launchPage = withoutFragment(server.launch);
  const oldCode = new URLSearchParams(server.launch.hash.slice(1)).get("launch_code");
  const api = (path, init) => fetch(origin + path, init);
  const config = await api("/api/runtime/client-config");
  assert.equal(config.status, 200);
  assert.deepEqual(Object.keys(await config.json()).sort(), ["environment", "report_contract_version"]);

  browser = await launchBrowser[engine]();
  const context = await browser.newContext({ locale: "zh-CN", viewport: { width: 1100, height: 720 } });
  await context.route("**/*", (route) => new URL(route.request().url()).origin === origin
    ? route.continue()
    : route.abort());
  const page = await context.newPage();
  await openPage(page, launchPage);
  await expect(page.getByRole("status")).toHaveText("请从本机启动器打开工作台。");
  assert.equal((await api(accountPath)).status, 401);
  await screenshot(page, "local-session-launch-required.png");

  const wrongCode = new URL(launchPage);
  wrongCode.hash = "launch_code=invalid";
  await openPage(page, wrongCode);
  await expect(page.getByRole("alert")).toHaveText("启动授权无效或已过期。请从启动器重新打开。");
  assert.equal(new URL(page.url()).hash, "");
  assert.equal((await context.cookies()).length, 0);
  await screenshot(page, "local-session-invalid.png");

  const exchange = await api(sessionPath, {
    method: "POST",
    headers: { "Content-Type": "application/json", Origin: "http://127.0.0.1:1" },
    body: JSON.stringify({ code: oldCode }),
  });
  assert.equal(exchange.status, 403);

  const launched = page.waitForResponse((response) => response.url() === origin + sessionPath && response.request().method() === "POST");
  await checkAccount(page, origin, () => openPage(page, server.launch));
  const exchangeResponse = await launched;
  const proof = await exchangeResponse.headerValue(proofHeader);
  assert.equal(await exchangeResponse.request().headerValue("origin"), origin);
  assert.ok(proof?.length === 43, "Launch response did not contain a valid proof");
  assert.equal(new URL(page.url()).hash, "");
  const [session] = await context.cookies(origin + accountPath);
  assert.equal(session?.httpOnly, true);
  assert.equal(session?.secure, false);
  assert.equal(session?.sameSite, "Strict");
  assert.equal(session?.path, "/api");
  assert.equal((await context.request.get(origin + accountPath)).status(), 401);
  assert.equal((await api(accountPath, { headers: { [proofHeader]: proof } })).status, 401);
  await screenshot(page, "local-session-open.png");

  const separateTab = await context.newPage();
  await openPage(separateTab, launchPage);
  await expect(separateTab.getByRole("status")).toHaveText("请从本机启动器打开工作台。");
  await separateTab.close();

  await openPage(page, server.launch);
  await expect(page.getByRole("alert")).toBeVisible();
  await checkAccount(page, origin, () => page.reload());

  await server.stop();
  server = await startServer(assets, port);
  assert.equal(server.launch.origin, origin);
  assert.equal((await api(accountPath, {
    headers: { Cookie: `${session.name}=${session.value}`, [proofHeader]: proof },
  })).status, 401);
  await openPage(page, launchPage);
  await expect(page.getByRole("status")).toHaveText("请从本机启动器打开工作台。");
  const reopened = page.waitForResponse((response) => response.url() === origin + sessionPath && response.request().method() === "POST");
  await checkAccount(page, origin, () => openPage(page, server.launch));
  const activeProof = await (await reopened).headerValue(proofHeader);
  assert.ok(activeProof && activeProof !== proof, "Restart did not rotate the proof");

  const [active] = await context.cookies(origin + accountPath);
  await page.getByRole("button", { name: "退出工作台" }).click();
  await expect(page.getByRole("heading")).toHaveText("已退出工作台");
  assert.equal((await context.cookies(origin + accountPath)).length, 0);
  assert.equal((await api(accountPath, {
    headers: { Cookie: `${active.name}=${active.value}`, [proofHeader]: activeProof },
  })).status, 401);
  await screenshot(page, "local-session-signed-out.png");

  console.log(`Passed localhost ${engine} acceptance: rejected incomplete credentials, tab isolation, exchange, replay, refresh, restart and logout.`);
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
