# Build-and-check image for the TypeScript sources. There is no web server yet.
FROM node:22.19.0-bookworm-slim@sha256:4a4884e8a44826194dff92ba316264f392056cbe243dcc9fd3551e71cea02b90

WORKDIR /srv/di-care/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit
COPY web/src src
COPY web/tsconfig.json ./
COPY tools/ci/web-test.mjs ../tools/ci/web-test.mjs
RUN npm run typecheck
USER node
CMD ["node", "../tools/ci/web-test.mjs", "src/health/health.test.ts"]
