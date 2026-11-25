// ABOUTME(en): Opens and revokes a local session with credentials scoped to the launch tab.
// ABOUTME(en): The cookie is HttpOnly; the paired proof stays in the tab's origin storage.
const sessionPath = "/api/runtime/local-session";
const proofHeader = "X-Workbench-Session-Proof";
const proofKey = "sustainability_desk.session-proof";

/** Read and remove the fragment before any request or navigation. */
export function takeLocalLaunchCode(): string | null {
  const { hash, pathname, search } = window.location;
  if (!hash || pathname !== "/login") return null;

  const codes = new URLSearchParams(hash.slice(1)).getAll("launch_code");
  if (!codes.length) return null;
  window.history.replaceState(window.history.state, "", pathname + search);
  return codes.length === 1 ? codes[0] : "";
}

/** Attach this tab's proof to a same-origin request. */
export function localSessionHeaders(): Record<string, string> {
  const proof = window.sessionStorage.getItem(proofKey);
  return proof ? { [proofHeader]: proof } : {};
}

/** Drop a stale or revoked proof from the current tab. */
export function clearLocalSessionProof(): void {
  window.sessionStorage.removeItem(proofKey);
}

/** Exchange a launch code and retain the proof paired with the HttpOnly cookie. */
export async function exchangeLocalLaunchCode(code: string): Promise<Response> {
  const response = await fetch(sessionPath, {
    method: "POST",
    credentials: "same-origin",
    redirect: "error",
    cache: "no-store",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code }),
  });
  if (response.status === 204) {
    const proof = response.headers.get(proofHeader);
    if (!proof) {
      clearLocalSessionProof();
      throw new Error("Local session proof is missing");
    }
    window.sessionStorage.setItem(proofKey, proof);
  }
  return response;
}

/** Revoke the current session and discard the proof for this tab. */
export async function endLocalSession(): Promise<Response> {
  const response = await fetch(sessionPath, {
    method: "DELETE",
    credentials: "same-origin",
    redirect: "error",
    cache: "no-store",
    headers: localSessionHeaders(),
  });
  if (response.status === 204 || response.status === 401) clearLocalSessionProof();
  return response;
}

/** Send a protected request only to the current browser origin and never follow redirects. */
export function localApiFetch(path: string, init?: RequestInit): Promise<Response> {
  const url = new URL(path, window.location.origin);
  if (url.origin !== window.location.origin || !url.pathname.startsWith("/api/")) {
    return Promise.reject(new Error("Invalid workbench API path"));
  }
  const headers = { ...Object.fromEntries(new Headers(init?.headers)), ...localSessionHeaders() };
  return fetch(url.pathname + url.search, {
    ...init,
    headers,
    credentials: "same-origin",
    redirect: "error",
    cache: "no-store",
  });
}
