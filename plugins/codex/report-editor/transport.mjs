// ABOUTME(en): Connects the editor to private MCP App tool results or the localhost preview.
const embedded = window.parent !== window;
let sequence = 0;
const pending = new Map();
let initialResult;
let receiveInitialResult;

window.addEventListener("message", (event) => {
  const message = event.data;
  if (!embedded || event.source !== window.parent || message?.jsonrpc !== "2.0") return;
  if (message.method === "ui/notifications/tool-result") {
    initialResult ??= message.params;
    receiveInitialResult?.(initialResult);
    return;
  }
  const request = pending.get(message.id);
  if (!request) return;
  pending.delete(message.id);
  clearTimeout(request.timer);
  if (message.error) request.reject(new Error("APP_BRIDGE_ERROR"));
  else request.resolve(message.result);
});

function rpc(method, params, timeout = 5000) {
  const id = ++sequence;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      pending.delete(id);
      reject(new Error("APP_BRIDGE_TIMEOUT"));
    }, timeout);
    pending.set(id, { resolve, reject, timer });
    window.parent.postMessage({ jsonrpc: "2.0", id, method, params }, "*");
  });
}

async function localTool(name, args = {}) {
  const response = await fetch("/prototype", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, arguments: args }),
  });
  if (!response.ok) throw new Error("PROTOTYPE_REQUEST_ERROR");
  return response.json();
}

function waitForOpeningResult() {
  if (initialResult) return Promise.resolve(initialResult);
  return new Promise((resolve) => {
    const timeout = setTimeout(() => {
      receiveInitialResult = undefined;
      resolve(undefined);
    }, 3000);
    receiveInitialResult = (result) => {
      clearTimeout(timeout);
      receiveInitialResult = undefined;
      resolve(result);
    };
  });
}

export async function connect() {
  if (!embedded) {
    return { open: () => localTool("read_report"), tool: localTool };
  }

  const host = await rpc("ui/initialize", {
    appInfo: { name: "Sustainability Workbench", version: "0.1.0" },
    appCapabilities: {},
    protocolVersion: "2026-01-26",
  });
  window.parent.postMessage({ jsonrpc: "2.0", method: "ui/notifications/initialized" }, "*");
  const { displayMode, availableDisplayModes, locale } = host.hostContext ?? {};
  const capabilities = host.hostCapabilities ?? {};
  if (displayMode !== "fullscreen" && availableDisplayModes?.includes("fullscreen")) {
    // The host can retain its current display mode. Editing uses the space it allocates.
    void rpc("ui/request-display-mode", { mode: "fullscreen" }).catch(() => {});
  }
  let panelToken;
  function decode(result) {
    if (!result || typeof result !== "object") throw new Error("INVALID_APP_RESULT");
    const { _meta, structuredContent } = result;
    if (_meta?.panelToken) panelToken = _meta.panelToken;
    if (structuredContent?.code) {
      return {
        code: structuredContent.code, current: _meta?.current ?? structuredContent.current, report: _meta?.report,
      };
    }
    if (result.isError) throw new Error("APP_TOOL_ERROR");
    if (_meta?.setup) return { setup: true, interactionLocale: _meta.interactionLocale };
    if (_meta?.report) {
      const { report, inputProposal, interactionLocale } = _meta;
      return { ...report, inputProposal, interactionLocale };
    }
    if (!structuredContent) throw new Error("INVALID_APP_RESULT");
    if (_meta?.download) return { ...structuredContent, download: _meta.download };
    return structuredContent;
  }
  const tools = {
    locale,
    async open() {
      const result = await waitForOpeningResult();
      if (result) return decode(result);
      return tools.tool("open_report");
    },
    async tool(name, args = {}) {
      const parameters = panelToken ? { ...args, panelToken } : args;
      const result = await rpc("tools/call", { name, arguments: parameters }, 30000);
      return decode(result);
    },
  };
  if (capabilities.updateModelContext) {
    tools.attach = (text) => rpc("ui/update-model-context", { content: [{ type: "text", text }] });
  }
  if (capabilities.message) {
    tools.send = (text) => rpc("ui/message", { role: "user", content: [{ type: "text", text }] });
  }
  if (capabilities.downloadFile) {
    tools.download = async (resource) => {
      const result = await rpc("ui/download-file", { contents: [resource] }, 300000);
      if (result?.isError) throw new Error("APP_DOWNLOAD_ERROR");
    };
  }
  return tools;
}
