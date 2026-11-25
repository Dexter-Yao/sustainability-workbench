// @vitest-environment happy-dom
// ABOUTME: 产品账户 API 合同测试：当前账户读取与引导已读写入的传输失败与鉴权头。
// ABOUTME: The launcher session protects account API requests.
import { afterEach, describe, expect, it, vi } from "vitest";


import { fetchCurrentAccount, putOnboardingSeen } from "./account";

describe("account api", () => {
  afterEach(() => {
    sessionStorage.clear();
    vi.unstubAllGlobals();
  });

  it("maps transport failures to a stable account-domain message", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));

    await expect(fetchCurrentAccount()).rejects.toThrow("无法连接账户服务，请检查网络后重试");
  });

  it("sends the tab proof and the full onboarding step set", async () => {
    sessionStorage.setItem("sustainability_desk.session-proof", "test-proof");
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ onboarding_seen: ["a", "b"] }), { status: 200 }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await expect(putOnboardingSeen(["b", "a"])).resolves.toEqual(["a", "b"]);
    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(init.method).toBe("PUT");
    expect(new Headers(init.headers).get("X-Workbench-Session-Proof")).toBe("test-proof");
    expect(init.body).toBe(JSON.stringify({ steps: ["b", "a"] }));
  });
});
