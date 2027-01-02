// Answers the screens of Di-Care from a recording, without a server.
// It loads before the application, which is the same code as in an installation.
(() => {
  const asked = new URLSearchParams(location.search);
  const login = /^[a-z]+$/.test(asked.get("as") ?? "")
    ? asked.get("as")
    : "manager";
  const wanted = asked.get("at") ?? "";
  const view = asked.get("view");
  const read = window.fetch.bind(window);
  const load = (file) =>
    read(`../answers/${file}`).then((answer) => {
      if (!answer.ok) throw new Error(`No recording ${file}`);
      return answer.json();
    });
  const person = load(`${login}.json`);
  let here = {};
  let note = () => {};

  // The screens work with the day of the recording.
  const RealDate = Date;
  let ahead = 0;
  window.Date = class extends RealDate {
    constructor(...values) {
      if (values.length) super(...values);
      else super(RealDate.now() - ahead);
    }
    static now() {
      return RealDate.now() - ahead;
    }
  };
  const ready = person.then((found) => {
    ahead = RealDate.now() - found.now;
    return found;
  });

  const json = (status, value) =>
    new Response(status === 204 ? null : JSON.stringify(value), {
      status,
      headers: { "content-type": "application/json" },
    });
  const give = (kept) =>
    kept.base64 === undefined
      ? json(kept.status, kept.json)
      : new Response(
          Uint8Array.from(atob(kept.base64), (one) => one.charCodeAt(0)),
          { status: kept.status, headers: { "content-type": kept.type } },
        );
  window.fetch = async (input, options = {}) => {
    const url = new URL(
      typeof input === "string" ? input : input.url,
      location.origin,
    );
    if (!url.pathname.startsWith("/api/v1/")) return read(input, options);
    const found = await ready;
    options.signal?.throwIfAborted();
    const path = url.pathname + url.search;
    const method = (options.method ?? "GET").toUpperCase();
    if (path === "/api/v1/auth/unlock" && method === "GET")
      return json(200, []);
    if (path === "/api/v1/auth/logout") return json(204);
    if (path === "/api/v1/me/context" && method === "POST") {
      const site = JSON.parse(options.body).site_id;
      const place = found.places.find((one) => one.where.site_id === site);
      if (!place) {
        note("This person was recorded at the first centre only.");
        return json(404, { detail: "Not recorded" });
      }
      here = await load(place.file);
      return json(200, { csrf: "recorded" });
    }
    const key = method === "GET" ? path : `${method} ${options.body} ${path}`;
    const kept = here[key] ?? found.answers[key];
    if (kept) return give(kept);
    note(
      method === "GET"
        ? "This part was not recorded. Run the release to see all of it."
        : "Nothing is saved on this page. Run the release to try this step.",
    );
    return json(method === "GET" ? 404 : 409, { detail: "Not recorded" });
  };

  // Signing in needs no window and no password here.
  window.open = () => ({
    closed: false,
    close() {},
    location: { origin: location.origin, pathname: "/callback" },
    document: { body: { textContent: '{"csrf":"recorded"}' } },
  });
  HTMLFormElement.prototype.submit = () => {};

  const press = (find) =>
    new Promise((done) => {
      const end = RealDate.now() + 20_000;
      const timer = setInterval(() => {
        const button = find();
        if (!button && RealDate.now() < end) return;
        clearInterval(timer);
        button?.click();
        done();
      }, 50);
    });
  const named = (selector, text) =>
    [...document.querySelectorAll(selector)].find(
      (one) => one.textContent === text,
    );
  addEventListener("DOMContentLoaded", () => {
    const line = document.querySelector("#recorded");
    let timer;
    note = (text) => {
      line.textContent = text;
      line.hidden = false;
      clearTimeout(timer);
      timer = setTimeout(() => (line.hidden = true), 6000);
    };
    ready
      .then(async (found) => {
        await press(() => named("main button", "Sign in"));
        const place =
          found.places.find((one) => one.name.startsWith(wanted)) ??
          found.places[0];
        await press(() => named(".choices button", place.name));
        const label = place.labels.includes(view) ? view : place.labels[0];
        await press(() => named('nav[aria-label="Work"] button', label));
      })
      .catch(() => note("The recording could not be loaded."));
  });
})();
