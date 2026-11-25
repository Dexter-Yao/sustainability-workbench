// ABOUTME(en): Ensures protected client calls send only the tab proof to the same-origin API.
// @vitest-environment happy-dom
import { afterEach, expect, it, vi } from "vitest";

import { fetchPromptConfig } from "./api";
import { localApiFetch } from "./local-session";

afterEach(() => {
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

it("sends the tab proof with cookies and never follows redirects", async () => {
  sessionStorage.setItem("sustainability_desk.session-proof", "test-proof");
  const fetchMock = vi.fn().mockResolvedValue(new Response(
    JSON.stringify({ blocks: [], user_visible_disclosure_clause_annotations: [] }),
  ));
  vi.stubGlobal("fetch", fetchMock);
  await fetchPromptConfig();
  const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
  expect(url).toBe("/api/prompt-config");
  expect(new Headers(init.headers).get("X-Workbench-Session-Proof")).toBe("test-proof");
  expect(init.credentials).toBe("same-origin");
  expect(init.redirect).toBe("error");
});

it("rejects artifact links outside the current workbench origin", async () => {
  const fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
  await expect(localApiFetch("http://127.0.0.1:1/api/reports")).rejects.toThrow("Invalid workbench API path");
  await expect(localApiFetch("/api/../private")).rejects.toThrow("Invalid workbench API path");
  expect(fetchMock).not.toHaveBeenCalled();
});
