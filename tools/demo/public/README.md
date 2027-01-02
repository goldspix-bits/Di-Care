# The five made-up centres on the internet

This is the demonstration of the folder above, made fit for a public address. Nothing in it is about a real person, and nobody may enter anything about one.

Four services run from this repository. Only `web` has a public address. The others are reached on the private network.

| Service | Built from | Settings |
| --- | --- | --- |
| postgres | `tools/demo/public/postgres.Dockerfile` | `POSTGRES_USER=demo`, `POSTGRES_PASSWORD` |
| signin | `tools/demo/public/keycloak.Dockerfile` | `KC_HOSTNAME` and `DI_CARE_DEMO_ORIGIN`, `DEMO_PASSWORD`, `DEMO_OTP` |
| api | `Dockerfile`, started with `python -m tools.demo public` | `DATABASE_URL`, `DI_CARE_DEMO_ORIGIN` |
| web | `tools/demo/public/web.Dockerfile` | `DI_CARE_DEMO_ORIGIN`, `DEMO_OTP`, `API_UPSTREAM`, `SIGN_IN_UPSTREAM`, `PORT` |

`DI_CARE_DEMO_ORIGIN` is the public address, such as `https://demo.example`, and it must use HTTPS. Make every password and `DEMO_OTP` at random for each installation. Keep them in the settings of the host and never in this repository.

## What differs from the demonstration on a computer

- One password, `DEMO_PASSWORD`, opens all logins. The two administrators cannot sign in.
- `/guide` lists the logins and the second-factor codes of this moment. A code is of no use without the password.
- `gate.mjs` decides what the internet reaches. The consoles of the sign-in service are switched off and closed, and it has no administrator. Nobody can change the shared password.
- Nobody can send photos or files, because visitors see each other's work.
- Nothing is kept. Each start, and each night at 00:05 India time, the centres are made again for the new day. On a small host this takes up to 40 minutes, and the page says so.
- Gemini is never used.

## What remains

Whoever has the password can change the made-up data until the next night, and can type any text into it. There is no limit on how often a page is asked for, so somebody could make the service slow or use up its allowance. Set a spending limit at the host.
