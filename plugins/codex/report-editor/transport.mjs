// ABOUTME(en): Routes the demo over HTTP or through the MCP Apps methods exercised by the iframe probe.
const embedded = window.parent !== window;
let sequence = 0;
const pending = new Map();

window.addEventListener("message", (event) => {
  if (event.source !== window.parent || event.data?.jsonrpc !== "2.0") return;
  const request = pending.get(event.data.id);
  if (!request) return;
  pending.delete(event.data.id);
  clearTimeout(request.timer);
  if (event.data.error) request.reject(new Error("APP_BRIDGE_ERROR"));
  else request.resolve(event.data.result);
});

function rpc(method, params) {
  const id = ++sequence;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      pending.delete(id);
      reject(new Error("APP_BRIDGE_TIMEOUT"));
    }, 5000);
    pending.set(id, { resolve, reject, timer });
    window.parent.postMessage({ jsonrpc: "2.0", id, method, params }, "*");
  });
}

export async function connect() {
  if (!embedded) {
    return {
      async tool(name, args = {}) {
        const response = await fetch("/prototype", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name, arguments: args }),
        });
        if (!response.ok) throw new Error("PROTOTYPE_REQUEST_ERROR");
        return response.json();
      },
    };
  }
  const host = await rpc("ui/initialize", {
    appInfo: { name: "Report editor prototype", version: "0.1.0" },
    appCapabilities: {},
    protocolVersion: "2026-01-26",
  });
  window.parent.postMessage({ jsonrpc: "2.0", method: "ui/notifications/initialized" }, "*");
  const { displayMode, availableDisplayModes, locale } = host.hostContext;
  if (displayMode !== "fullscreen" && availableDisplayModes?.includes("fullscreen")) {
    // The host can retain its current display mode. Editing uses the space it allocates.
    void rpc("ui/request-display-mode", { mode: "fullscreen" }).catch(() => {});
  }
  const tools = {
    locale,
    async tool(name, args = {}) {
      const result = await rpc("tools/call", { name, arguments: args });
      return result.structuredContent;
    },
  };
  if (host.hostCapabilities.updateModelContext) {
    tools.attach = (text) => rpc("ui/update-model-context", { content: [{ type: "text", text }] });
  }
  return tools;
}
