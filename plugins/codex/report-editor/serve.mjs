// ABOUTME(en): Serves the synthetic editor on loopback. The test double accepts only this origin.
import { createServer } from "node:http";
import { readFileSync } from "node:fs";
import { openStore } from "./store.mjs";

const editor = new URL("./", import.meta.url);
const hostProbe = new URL("../host-probe/", import.meta.url);
const files = new Map([
  ["/", [new URL("index.html", editor), "text/html"]],
  ["/editor.css", [new URL("editor.css", editor), "text/css"]],
  ...["editor.mjs", "transport.mjs", "messages.mjs"].map((file) =>
    ["/" + file, [new URL(file, editor), "text/javascript"]]),
  ["/host-probe", [new URL("index.html", hostProbe), "text/html"]],
  ["/host-probe.mjs", [new URL("host.mjs", hostProbe), "text/javascript"]],
]);

export function startServer(fixturePath, statePath, port = 0) {
  const runTool = openStore(fixturePath, statePath);
  return createServer(async (request, response) => {
    const local = [`localhost:${response.socket.localPort}`, `127.0.0.1:${response.socket.localPort}`];
    if (!local.includes(request.headers.host)) {
      response.writeHead(403).end();
      return;
    }
    const path = new URL(request.url, "http://localhost").pathname;
    response.setHeader("Cache-Control", "no-store");
    response.setHeader("X-Content-Type-Options", "nosniff");
    if (request.method === "GET" && files.has(path)) {
      const [file, mediaType] = files.get(path);
      response.writeHead(200, { "Content-Type": mediaType + "; charset=utf-8" }).end(readFileSync(file));
      return;
    }
    if (path !== "/prototype" || request.method !== "POST") {
      response.writeHead(404).end();
      return;
    }
    if (request.headers.origin !== `http://${request.headers.host}`) {
      response.writeHead(403).end();
      return;
    }
    request.setEncoding("utf8");
    let body = "";
    for await (const chunk of request) {
      body += chunk;
      if (body.length > 100_000) {
        response.writeHead(413).end();
        return;
      }
    }
    try {
      const requestBody = JSON.parse(body);
      const result = runTool(requestBody.name, requestBody.arguments ?? {});
      response.writeHead(200, { "Content-Type": "application/json" }).end(JSON.stringify(result));
    } catch {
      response.writeHead(400).end();
    }
  }).listen(port, "127.0.0.1");
}

if (process.argv[1] && new URL(import.meta.url).pathname === process.argv[1]) {
  const [, , fixturePath, statePath, port] = process.argv;
  if (!fixturePath || !statePath) throw new Error("Pass fixture path, state path and optionally a port");
  const server = startServer(fixturePath, statePath, port ? Number(port) : 4319);
  server.on("listening", () => console.log(`http://localhost:${server.address().port}`));
}
