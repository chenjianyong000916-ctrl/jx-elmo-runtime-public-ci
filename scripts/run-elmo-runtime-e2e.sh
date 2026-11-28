#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="${GITHUB_WORKSPACE:?GITHUB_WORKSPACE is required}/upstream-elmo"
cd "$ROOT"

EXPECTED_COMMIT="1f6994348cb3a690b7441860d26f928bf781300c"
ACTUAL_COMMIT="$(git rev-parse HEAD)"
if [[ "$ACTUAL_COMMIT" != "$EXPECTED_COMMIT" ]]; then
  echo "::error::Unexpected upstream commit: $ACTUAL_COMMIT"
  exit 1
fi

echo "=== Runtime environment ==="
date -u
git rev-parse HEAD
nproc
free -h
df -h "$GITHUB_WORKSPACE"
docker version
docker buildx version

echo "=== Install pinned workspace dependencies ==="
pnpm install --no-frozen-lockfile

echo "=== Install Chromium required by upstream Playwright E2E ==="
installed=0
for attempt in 1 2 3; do
  if pnpm -C apps/web exec playwright install chromium; then
    installed=1
    break
  fi
  echo "Chromium install attempt $attempt failed."
  sleep 5
done
if [[ "$installed" != "1" ]]; then
  echo "::error::Could not install Playwright Chromium after three attempts."
  exit 1
fi

echo "=== Build upstream Elmo CLI ==="
pnpm -C apps/cli build

echo "=== Generate an isolated synthetic local Elmo configuration ==="
mkdir -p e2e/.elmo
(
  cd e2e
  npx tsx cli-driver.ts "$PWD/.elmo" "$ROOT"
)

if [[ ! -s e2e/.elmo/.env ]]; then
  echo "::error::Elmo CLI did not create the expected E2E .env file."
  exit 1
fi

# Synthetic placeholders only. No real provider credentials are used.
cat >> e2e/.elmo/.env <<'PATCH'

# Public CI safety overrides
ADMIN_API_KEYS=test-api-key-e2e
ONBOARDING_LLM_TARGET=stub:stub
SENTRY_DSN=https://examplePublicKey@o0.ingest.sentry.io/0
DISABLE_TELEMETRY=1
PATCH

echo "=== Validate the Compose configuration (do not print .env) ==="
docker compose config --quiet

echo "=== Build only the upstream web, migration, and worker images ==="
docker buildx bake -f e2e/docker-bake.hcl --progress=plain

echo "=== Start the local web stack and disposable auxiliary databases ==="
docker compose up -d --no-build web db-migrate-cloud db-migrate-whitelabel
bash e2e/wait-for-web.sh http://localhost:1515/

echo "=== Seed only synthetic E2E fixtures into disposable databases ==="
(
  cd e2e
  npx tsx seed.ts
)

echo "=== Run upstream local browser E2E suite ==="
PLAYWRIGHT_HTML_REPORT=playwright-report-local \
  pnpm -C e2e exec playwright test --project=local --reporter=list,github

echo "=== Run upstream local API suite (includes API/MCP coverage) ==="
pnpm test:api

echo "=== Start the no-network stub worker ==="
docker compose up -d --no-build worker

echo "=== Verify real worker dequeue, processing, and local mention judging ==="
pnpm -C e2e exec playwright test --project=worker --reporter=list,github

echo "=== Stop worker before database persistence check ==="
docker compose stop worker

echo "=== Insert a synthetic persistence marker ==="
MARKER="jx-elmo-ci-${GITHUB_RUN_ID:?GITHUB_RUN_ID is required}"
docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U postgres -d elmo \
  -c "INSERT INTO organization (id, name, slug, created_at) VALUES ('$MARKER', '$MARKER', '$MARKER', NOW()) ON CONFLICT (id) DO NOTHING"

echo "=== Restart PostgreSQL container and verify the marker survives ==="
docker compose restart postgres
ready=0
for attempt in $(seq 1 60); do
  if docker compose exec -T postgres pg_isready -U postgres -d elmo >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 2
done
if [[ "$ready" != "1" ]]; then
  echo "::error::PostgreSQL did not become healthy after restart."
  exit 1
fi

found="$(docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U postgres -d elmo -Atc "SELECT count(*) FROM organization WHERE id = '$MARKER'")"
if [[ "$found" != "1" ]]; then
  echo "::error::Synthetic database marker was not retained after PostgreSQL restart."
  exit 1
fi

echo "=== Final runtime evidence ==="
docker compose ps
docker stats --no-stream || true
free -h
df -h "$GITHUB_WORKSPACE"
echo "ELMO_RUNTIME_SMOKE=PASS"
