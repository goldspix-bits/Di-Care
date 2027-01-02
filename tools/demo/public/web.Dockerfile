# The same pages as web/Dockerfile, behind a gate that decides what the internet reaches.
FROM node:22.19.0-bookworm-slim@sha256:4a4884e8a44826194dff92ba316264f392056cbe243dcc9fd3551e71cea02b90 AS build
WORKDIR /srv/di-care/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit
COPY web/src src
COPY web/tsconfig.json web/index.html ./
RUN npm run typecheck && npm run build

FROM node:22.19.0-bookworm-slim@sha256:4a4884e8a44826194dff92ba316264f392056cbe243dcc9fd3551e71cea02b90
WORKDIR /srv/di-care/web
COPY --from=build --chown=node:node /srv/di-care/web/dist ./dist
COPY --from=build --chown=node:node /srv/di-care/web/index.html ./index.html
COPY --chown=node:node web/src/shell/runtime.mjs web/src/shell/sw.mjs ./
COPY --chown=node:node tools/demo/public/gate.mjs ./
USER node
ENV DI_CARE_SYNTHETIC=1
CMD ["node", "gate.mjs"]
