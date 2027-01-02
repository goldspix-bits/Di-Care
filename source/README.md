# The page without a server

<https://goldspix-bits.github.io/Di-Care/> shows the real screens of this version. A recording of the [demonstration](https://github.com/goldspix-bits/Di-Care/blob/main/tools/demo/README.md) answers them, so it needs no server, login or database. All of it is made up, and nothing is saved.

| File | What it does |
| --- | --- |
| `record.mjs` | Signs in to the running demonstration as each made-up person, opens each tab and keeps the answers. It stops every request that would change something. |
| `play.js` | Runs before the screens and answers their requests from the recording. |
| `start.html` | The start page. |
| `build.mjs` | Puts the page together. |

Check out `main`, copy this folder there as `tools/showcase`, and start the demonstration without a Gemini key. Then run this from the top folder. It needs Chrome.

```sh
npm ci --prefix web
npm run build --prefix web
node tools/showcase/record.mjs recording
node tools/showcase/build.mjs recording site
```

Record only the demonstration. Never point it at an installation that people work with. This recording was made on 2 January 2027 from commit `7ef9205`.
