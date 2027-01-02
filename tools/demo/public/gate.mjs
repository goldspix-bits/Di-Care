// The only public door of the demonstration. What is not named here stays closed.
import http from "node:http";
import { createHmac, randomUUID } from "node:crypto";

const need = (name) => {
  const value = process.env[name];
  if (!value) throw new Error(`${name} is missing`);
  return value;
};
const origin = new URL(need("DI_CARE_DEMO_ORIGIN"));
const otp = need("DEMO_OTP");
const api = new URL(need("API_UPSTREAM"));
const signIn = new URL(need("SIGN_IN_UPSTREAM"));
const port = Number(process.env.PORT || 8080);
const pages = new URL("http://127.0.0.1:8765");

const REALM = "/realms/di-care-demo/";
const SIGN_IN = {
  ".well-known/openid-configuration": ["GET"],
  "protocol/openid-connect/auth": ["GET"],
  "protocol/openid-connect/certs": ["GET"],
  "protocol/openid-connect/token": ["POST"],
  "login-actions/authenticate": ["GET", "POST"],
  "login-actions/restart": ["GET"],
};
const PEOPLE = [
  ["headoffice", "Compares all five centres. Start here: open CEO view"],
  ["manager", "Weekly report, questions, monthly totals, follow-ups"],
  ["nurse", "Prepares, starts, scans and ends dialysis sessions"],
  ["technician", "Readings, faults and running sessions"],
  ["warehouse", "Receives, labels and sends stock"],
  ["checker", "Decides on corrections of the stock"],
  ["billing", "Invoices, bills, rates and scheme files"],
  ["approver", "Approves bills and rates"],
  ["medical", "Decides on the reuse of dialyzers"],
  ["water", "Releases a water loop"],
  ["auditor", "Searches who did what"],
];

/** A time-based code with SHA-1, six digits and 30 seconds (RFC 6238). */
export function code(secret, at) {
  const step = Buffer.alloc(8);
  step.writeBigUInt64BE(BigInt(Math.floor(at / 30)));
  const mark = createHmac("sha1", secret).update(step).digest();
  const number = mark.readUInt32BE(mark[19] & 15) & 0x7fffffff;
  return String(number % 1_000_000).padStart(6, "0");
}

const STYLE = `<meta name="viewport" content="width=device-width"><style>body{font:16px/1.5 system-ui,sans-serif;max-width:46rem;margin:2rem auto;padding:0 1rem;color:#17302d}table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:.4rem .6rem;border-bottom:1px solid #cdd8d6}code{font-size:1.05em}.go{display:inline-block;background:#103d39;color:#fff;padding:.6rem 1.1rem;border-radius:.4rem;text-decoration:none}.note{background:#ffd34d;color:#231a00;padding:.5rem .8rem;font-weight:700}</style>`;

export function guide(nonce) {
  const password = process.env.PUBLIC_DEMO_PASSWORD;
  const safe = password?.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
  const now = Date.now() / 1000;
  const rows = PEOPLE.map(
    ([login, does]) =>
      `<tr><td><code>${login}</code></td><td>${does}</td><td><code>${code(`${otp}-${login}`, now)}</code></td></tr>`,
  ).join("");
  const left = 30 - (Math.floor(now) % 30);
  return `<!doctype html><html lang="en"><meta charset="utf-8"><title>Try Di-Care</title>
<meta http-equiv="refresh" content="${left + 1}">${STYLE}
<style>body{margin:1rem auto}h1,h2{line-height:1.15}h2{font-size:1.25rem}main{background:#e9f5ef;padding:1rem;border-radius:.8rem}main p{margin:.4rem 0}button{font:inherit;border:1px solid #16675c;background:white;color:#103d39;border-radius:.4rem;padding:.35rem .7rem;cursor:pointer}#pass{overflow-wrap:anywhere;font-weight:bold}a{color:#075c51}td:first-child code{overflow-wrap:anywhere}th{background:#eff5f3}@media(max-width:500px){td,th{padding:.3rem;font-size:.86rem}}</style>
<p class="note">Shared demo · Synthetic data only. Never enter real personal information.</p>
<h1>Try Di-Care</h1>
<main><p>1. Start with username <strong>headoffice</strong> to compare five centres.</p>
${safe ? `<p>2. Shared demo password &nbsp; <code id="pass">${safe}</code> <button id="copy" type="button">Copy password</button> <span role="status"></span></p>
<script nonce="${nonce}">document.getElementById("copy").onclick=async()=>{
const el=document.getElementById("pass"), msg=document.querySelector("[role=status]");
try{await navigator.clipboard.writeText(el.textContent);msg.textContent="Copied."}
catch{window.getSelection().selectAllChildren(el);msg.textContent="Use your device’s Copy command."}
}</script>` : "<p>2. Use the demo password supplied with your invitation.</p>"}
<p>3. Open the app, choose <b>Sign in</b> and allow the separate window. Enter the username and password, select <b>Banyan</b>, then open <b>CEO view</b>.</p>
<p><a class="go" href="/" target="_blank" rel="noopener">Open Di-Care</a></p></main>
<h2>Explore another role</h2><p>All 11 usernames use the same password. Try <b>nurse</b> at Ember or <b>billing</b> at Banyan.</p>
<p><strong>The six-digit code is not the login password.</strong> Only enter it when an action such as approving a bill asks for a second factor. Use the current code beside your username. Codes refresh every 30 seconds.</p>
<table><tr><th>Username</th><th>What you can explore</th><th>Action code</th></tr>${rows}</table>
<p>Everyone sees shared changes. Uploads are disabled. Data resets at 00:05 India time nightly and may take 40 minutes. <a href="https://goldspix-bits.github.io/Di-Care/">View the recording without signing in</a>.</p></html>`;
}

const WAIT = `<!doctype html><html lang="en"><title>Di-Care demonstration</title><meta http-equiv="refresh" content="20">${STYLE}<h1>One moment</h1><p>The made-up centres are being prepared. This takes up to 40 minutes, and this page opens by itself.</p></html>`;

function page(response, status, body, nonce = randomUUID()) {
  response.writeHead(status, {
    "content-type": "text/html; charset=utf-8",
    "cache-control": "no-store",
    "content-security-policy":
      `default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-${nonce}'; frame-ancestors 'none'`,
  });
  response.end(body);
}

async function ready() {
  try {
    const signal = AbortSignal.timeout(3000);
    return (await fetch(new URL("/health", api), { signal })).ok;
  } catch {
    return false;
  }
}

/** Says where a request goes, or nothing if it goes nowhere. */
export function route(method, target) {
  const path = target.pathname;
  // No trick with encoded or repeated separators reaches another service.
  if (/%(2e|2f|5c|25|00)|\/\/|\\/i.test(path)) return undefined;
  if (path.startsWith("/resources/"))
    return method === "GET" ? signIn : undefined;
  if (path.startsWith("/realms/")) {
    const methods = path.startsWith(REALM) && SIGN_IN[path.slice(REALM.length)];
    if (!methods || !methods.includes(method)) return undefined;
    // Otherwise a visitor could change the shared password.
    if ([...target.searchParams.keys()].some((k) => k.startsWith("kc_action")))
      return undefined;
    return signIn;
  }
  if (
    path === "/" ||
    path === "/sw.js" ||
    path === "/callback" ||
    path.startsWith("/assets/") ||
    path.startsWith("/api/v1/")
  )
    return pages;
  return undefined;
}

// These take the raw bytes of a picture or file, whatever they are called.
const RAW =
  /^\/api\/v1\/(photos|evidence|bot\/messages|camera-trial\/[^/]+\/images)\/?$/;

/** Visitors see each other's work, so nobody sends a picture or a file. */
export function carriesFile(method, path, headers) {
  if (method === "GET" || method === "HEAD") return false;
  if (path === "/api/v1/auth/login") return false;
  if (RAW.test(path)) return true;
  const type = (headers["content-type"] || "").split(";")[0].trim();
  return type === ""
    ? Number(headers["content-length"] || 0) > 0 ||
        "transfer-encoding" in headers
    : type !== "application/json";
}

// One bounded set of counters per web process. Health probes stay available.
export function limiter() {
  let minute = -1;
  const counts = new Map();
  return (ip, now) => {
    const current = Math.floor(now / 60000);
    if (minute !== current) {
      minute = current;
      counts.clear();
    }
    if (!counts.has(ip) && counts.size >= 4096) return false;
    const count = (counts.get(ip) || 0) + 1;
    counts.set(ip, count);
    return count <= 600;
  };
}
const allow = limiter();

async function handle(request, response) {
  response.setHeader("strict-transport-security", "max-age=31536000");
  response.setHeader("x-robots-tag", "noindex");
  response.setHeader("x-content-type-options", "nosniff");
  let target;
  try {
    if (!request.url.startsWith("/") || request.url.startsWith("//"))
      throw new Error();
    target = new URL(request.url, origin);
  } catch {
    return response.writeHead(400).end();
  }
  const { pathname } = target;
  if (pathname === "/up") return response.writeHead(204).end();
  const ip = request.headers["x-forwarded-for"]?.split(",").at(-1).trim() || request.socket.remoteAddress;
  if (!allow(ip, Date.now()))
    return response.writeHead(429, { "retry-after": "60" }).end("Please wait one minute and retry.");
  if (pathname === "/guide" && request.method === "GET") {
    const nonce = randomUUID();
    return (await ready())
      ? page(response, 200, guide(nonce), nonce)
      : page(response, 503, WAIT);
  }
  const to = route(request.method, target);
  if (!to) return response.writeHead(404).end();
  if (pathname === "/" && !(await ready())) return page(response, 503, WAIT);
  if (to === pages && carriesFile(request.method, pathname, request.headers)) {
    response.writeHead(403, { "content-type": "application/json" });
    return response.end(
      JSON.stringify({
        code: "forbidden",
        correlation_id: randomUUID(),
        retry: "never",
        fields: [],
      }),
    );
  }
  const headers = { ...request.headers, host: origin.host };
  for (const name of Object.keys(headers))
    if (name === "forwarded" || name.startsWith("x-forwarded-"))
      delete headers[name];
  headers["x-forwarded-proto"] = origin.protocol.slice(0, -1);
  headers["x-forwarded-host"] = origin.host;
  headers["x-forwarded-port"] =
    origin.port || (origin.protocol === "https:" ? "443" : "80");
  const proxy = http.request(
    {
      hostname: to.hostname,
      port: to.port || 80,
      path: pathname + target.search,
      method: request.method,
      headers,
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
  response.on("close", () => proxy.destroy());
  request.pipe(proxy);
}

if (process.env.DEMO_GATE !== "off") {
  process.env.PORT = pages.port;
  await import("./runtime.mjs");
  http
    .createServer((request, response) =>
      handle(request, response).catch(() => response.destroy()),
    )
    .listen(port, "0.0.0.0");
}
