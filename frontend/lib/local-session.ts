// ABOUTME(en): The standalone browser's same-origin launch and logout requests.
// ABOUTME(en): A launch grant is read once from the fragment and held only while exchanging it.
const sessionPath = "/api/runtime/local-session";

/** Read and remove the fragment before any request or navigation. */
export function takeLocalLaunchCode(): string | null {
  const { hash, pathname, search } = window.location;
  if (!hash) return null;

  window.history.replaceState(window.history.state, "", pathname + search);
  const codes = new URLSearchParams(hash.slice(1)).getAll("launch_code");
  return codes.length === 1 ? codes[0] : "";
}

/** Exchange a launch code for the browser's HttpOnly session. */
export function exchangeLocalLaunchCode(code: string): Promise<Response> {
  return fetch(sessionPath, {
    method: "POST",
    credentials: "same-origin",
    redirect: "error",
    cache: "no-store",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code }),
  });
}

/** Revoke the current browser session and clear its cookie. */
export function endLocalSession(): Promise<Response> {
  return fetch(sessionPath, {
    method: "DELETE",
    credentials: "same-origin",
    redirect: "error",
    cache: "no-store",
  });
}
