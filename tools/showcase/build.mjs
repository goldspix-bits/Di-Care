// Puts the page together: the built screens, the recording and the start page.
//   npm run build --prefix web
//   node tools/showcase/build.mjs <recording folder> <site folder>
import { cp, mkdir, readFile, writeFile } from "node:fs/promises";
import { join } from "node:path";

const [recording, site] = process.argv.slice(2);
if (!recording || !site) throw new Error("Name the recording and the site");
await mkdir(join(site, "app"), { recursive: true });
await cp(recording, join(site, "answers"), { recursive: true });
await cp("web/dist", join(site, "app", "assets"), { recursive: true });
await cp("tools/showcase/play.js", join(site, "app", "play.js"));
await cp("tools/showcase/start.html", join(site, "index.html"));
await writeFile(join(site, ".nojekyll"), "");
const MARK = `<style>.dc-strip{position:sticky;top:0;z-index:9;display:flex;flex-wrap:wrap;gap:4px 20px;justify-content:space-between;padding:6px 6vw;background:#ffd34d;color:#231a00;font-weight:600}.dc-strip a{color:#231a00}#recorded{position:fixed;z-index:10;left:16px;right:16px;bottom:16px;max-width:560px;margin:auto;padding:14px 18px;border-radius:8px;background:#231a00;color:#fff}#recorded[hidden]{display:none}</style><div class="dc-strip" role="note"><span>SYNTHETIC DATA. A recording: nothing you enter is saved.</span><a href="../">Choose another person or centre</a></div><div id="recorded" role="status" hidden></div>`;
const page = await readFile("web/index.html", "utf8");
const made = page
  .replace("<body>", `<body>${MARK}<script src="play.js"></script>`)
  .replace('src="/assets/main.js"', 'src="assets/main.js"');
if (!made.includes("play.js") || !made.includes('"assets/main.js"'))
  throw new Error("web/index.html has changed: update this script");
await writeFile(join(site, "app", "index.html"), made);
