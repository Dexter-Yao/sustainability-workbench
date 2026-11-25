// ABOUTME(en): Isolated browser surface for exercising the real same-origin session exchange.
import { en } from "../../../lib/i18n/en";
import { zhHans } from "../../../lib/i18n/zh-Hans";
import {
  clearLocalSessionProof,
  endLocalSession,
  exchangeLocalLaunchCode,
  localSessionHeaders,
  takeLocalLaunchCode,
} from "../../../lib/local-session";
import { PRODUCT_NAME } from "../../../lib/product-name";

const chinese = navigator.language.toLowerCase().startsWith("zh");
const { localSession: copy } = chinese ? zhHans : en;
const heading = document.querySelector("h1")!;
const status = document.querySelector<HTMLParagraphElement>("#status")!;
const error = document.querySelector<HTMLParagraphElement>("#error")!;
const signOut = document.querySelector("button")!;

document.documentElement.lang = chinese ? "zh-Hans" : "en";
document.title = PRODUCT_NAME;
document.querySelector("#brand")!.textContent = PRODUCT_NAME;
heading.textContent = copy.heading;
status.textContent = copy.opening;
signOut.textContent = copy.signOut;

function showError(message: string) {
  status.textContent = "";
  error.hidden = false;
  error.textContent = message;
}

async function openWorkbench() {
  const launchCode = takeLocalLaunchCode();
  if (launchCode !== null) {
    const result = await exchangeLocalLaunchCode(launchCode);
    if (result.status === 401) return showError(copy.launchInvalid);
    if (result.status !== 204) return showError(copy.unavailable);
  }

  const result = await fetch("/api/account", {
    cache: "no-store",
    redirect: "error",
    headers: localSessionHeaders(),
  });
  if (result.status === 401) {
    clearLocalSessionProof();
    status.textContent = copy.launchRequired;
    return;
  }
  if (!result.ok) return showError(copy.unavailable);

  heading.textContent = copy.ready;
  status.textContent = "";
  signOut.hidden = false;
}

signOut.addEventListener("click", async () => {
  signOut.disabled = true;
  try {
    const result = await endLocalSession();
    if (result.status !== 204) return showError(copy.unavailable);
    heading.textContent = copy.closed;
    status.textContent = copy.launchRequired;
    error.hidden = true;
    heading.tabIndex = -1;
    heading.focus();
    signOut.hidden = true;
  } catch {
    showError(copy.unavailable);
  } finally {
    signOut.disabled = false;
  }
});

void openWorkbench().catch(() => showError(copy.unavailable));
