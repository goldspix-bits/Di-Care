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
// Outside the application, so that no screen can remove or cover it.
const MARK = `<style>.dc-synthetic{position:sticky;top:0;z-index:9;padding:6px 6vw;background:#ffd34d;color:#231a00;font-weight:700}@media print{.dc-synthetic,body .dc-synthetic{visibility:visible;position:fixed;top:auto;bottom:0;left:0}}</style><div class="dc-synthetic" role="note">SYNTHETIC DATA. Made-up centres, people and money.</div>`;
const synthetic = process.env.DI_CARE_SYNTHETIC === "1";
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
        let body = await readFile(file);
        if (synthetic && path === "/")
          body = body.toString("utf8").replace("<body>", "<body>" + MARK);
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
