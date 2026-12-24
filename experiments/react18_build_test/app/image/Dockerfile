FROM node:22.14.0-bookworm-slim@sha256:1c18d9ab3af4585870b92e4dbc5cac5a0dc77dd13df1a5905cea89fc720eb05b
WORKDIR /opt/fixture
COPY image/package.json image/package-lock.json ./
RUN npm ci --no-audit --no-fund && npm cache clean --force
COPY image/build.cjs image/test-driver.cjs image/warning-capture.cjs image/reporter.mjs ./
COPY protected/ ./protected/
ARG FIXTURE_SHA256
LABEL protoguard.react18app.fixture_sha256=$FIXTURE_SHA256
ENV NODE_PATH=/opt/fixture/node_modules NODE_ENV=development
USER 65534:65534
