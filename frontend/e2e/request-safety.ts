// ABOUTME: Playwright E2E 请求安全守卫，允许页面读取与认证换取会话，但阻断业务写入。
// ABOUTME: 合成链路不得调用生成、Judge、导出或修改报告、资料和账户状态。
import type { Page } from "@playwright/test";

const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);
const READ_ONLY_POST_PATHS = [
  /^\/api\/plan$/,
  /^\/api\/assessment\/matrix$/,
  /^\/api\/reports\/[^/]+\/diagnose$/,
  /^\/api\/reports\/[^/]+\/sections\/[^/]+\/generation-freshness$/,
  // Browser error diagnostics append a local event without changing report or account state.
  /^\/api\/reports\/[^/]+\/telemetry\/page-error$/,
];

const workbenchOrigin = new URL(
  process.env.SUSTAINABILITY_DESK_E2E_BASE_URL ?? "http://127.0.0.1:8010",
).origin;

export function isAuthenticationRequest(method: string, urlValue: string): boolean {
  const url = new URL(urlValue);
  return method === "POST" && url.origin === workbenchOrigin && url.pathname === "/api/runtime/local-session";
}

export function isReadOnlyRequest(method: string, urlValue: string): boolean {
  const url = new URL(urlValue);
  if (url.origin !== workbenchOrigin) return false;
  if (SAFE_METHODS.has(method)) return true;
  return (
    method === "POST"
    && READ_ONLY_POST_PATHS.some((pattern) => pattern.test(url.pathname))
  );
}

export async function guardBusinessWrites(page: Page): Promise<string[]> {
  const blocked: string[] = [];
  await page.route("**/*", async (route) => {
    const request = route.request();
    if (
      isReadOnlyRequest(request.method(), request.url())
      || isAuthenticationRequest(request.method(), request.url())
    ) {
      await route.continue();
      return;
    }
    const url = new URL(request.url());
    blocked.push(`${request.method()} ${url.pathname}`);
    await route.abort("blockedbyclient");
  });
  return blocked;
}
