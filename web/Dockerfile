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
USER node
EXPOSE 8765
CMD ["node", "runtime.mjs"]
