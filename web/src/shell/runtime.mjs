import http from "node:http";
import { readFile } from "node:fs/promises";
import { resolve, sep } from "node:path";

const upstream = new URL(process.env.API_UPSTREAM || "http://api:8000");
if (
  upstream.protocol !== "http:" ||
  upstream.username ||
  upstream.password ||
  upstream.pathname !== "/" ||
  upstream.search ||
  upstream.hash
)
  throw new Error("API_UPSTREAM must be a bare HTTP origin");
const assetRoot = resolve("dist") + sep;
http
  .createServer(async (request, response) => {
    if (!request.url?.startsWith("/") || request.url.startsWith("//")) {
      response.writeHead(400).end();
      return;
    }
    let target;
    try {
      target = new URL(request.url, "http://localhost");
    } catch {
      response.writeHead(400).end();
      return;
    }
    const path = target.pathname;
    const single = { "/": "index.html", "/sw.js": "sw.mjs" }[path];
    if (single || path.startsWith("/assets/")) {
      const file = single ? resolve(single) : resolve("dist", path.slice(8));
      if (!single && !file.startsWith(assetRoot)) {
        response.writeHead(404).end();
        return;
      }
      try {
        const body = await readFile(file);
        response.writeHead(200, {
          "content-type":
            path === "/"
              ? "text/html; charset=utf-8"
              : "text/javascript; charset=utf-8",
          "cache-control": "no-store",
        });
        response.end(body);
      } catch {
        response.writeHead(404).end();
      }
      return;
    }
    if (path !== "/callback" && !path.startsWith("/api/")) {
      response.writeHead(404).end();
      return;
    }
    const proxy = http.request(
      {
        hostname: upstream.hostname,
        port: upstream.port || 80,
        path: path + target.search,
        method: request.method,
        headers: request.headers,
      },
      (result) => {
        response.writeHead(result.statusCode, result.headers);
        result.pipe(response);
      },
    );
    proxy.on("error", () => {
      if (!response.headersSent) response.writeHead(502);
      response.end();
    });
    request.pipe(proxy);
  })
  .listen(Number(process.env.PORT || 8765), "0.0.0.0");
