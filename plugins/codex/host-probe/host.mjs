// ABOUTME(en): Browser-side MCP Apps host double with explicit request receipts for the headless test.
import { interfaceMessages } from "/messages.mjs";

const iframe = document.querySelector("iframe");
const locale = new URLSearchParams(location.search).get("locale") ?? navigator.language;
const { language, copy } = interfaceMessages(locale, ...navigator.languages);
document.documentElement.lang = language;
document.title = copy.app;
iframe.title = copy.app;
const receipts = [];
Object.defineProperty(window, "probeReceipts", { get: () => structuredClone(receipts) });

async function callTool({ name, arguments: args }) {
  const response = await fetch("/prototype", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name: name === "open_report" ? "read_report" : name, arguments: args }),
  });
  if (!response.ok) throw new Error("TEST_DOUBLE_REQUEST_FAILED");
  const result = await response.json();
  return result._meta || result.structuredContent || result.isError ? result : { structuredContent: result };
}

async function handle(method, params) {
  switch (method) {
    case "ui/initialize":
      return {
        protocolVersion: params.protocolVersion,
        hostInfo: { name: "Local MCP Apps host double", version: "0.1.0" },
        hostCapabilities: { serverTools: {}, updateModelContext: { text: {} }, message: { text: {} }, downloadFile: {} },
        hostContext: { displayMode: "inline", availableDisplayModes: ["inline", "fullscreen"], locale },
      };
    case "ui/request-display-mode":
      iframe.dataset.mode = params.mode;
      return { mode: iframe.dataset.mode };
    case "ui/update-model-context":
    case "ui/message":
    case "ui/download-file":
      return {};
    case "tools/call":
      return callTool(params);
    default:
      throw new Error("METHOD_NOT_FOUND");
  }
}

window.addEventListener("message", async (event) => {
  if (event.source !== iframe.contentWindow || event.origin !== location.origin || event.data?.jsonrpc !== "2.0") return;
  const { method, params, id } = event.data;
  receipts.push({ method, params });
  if (method === "ui/notifications/initialized") {
    const result = await callTool({ name: "open_report", arguments: {} }).catch(() => ({ isError: true }));
    event.source.postMessage({ jsonrpc: "2.0", method: "ui/notifications/tool-result", params: result }, event.origin);
    return;
  }
  if (id === undefined) return;
  const response = { jsonrpc: "2.0", id };
  try {
    response.result = await handle(method, params);
  } catch {
    response.error = { code: -32603, message: "Local host probe request failed" };
  }
  event.source.postMessage(response, event.origin);
});

iframe.src = "/";
