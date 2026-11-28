# JX-ELMO-001 Public Runtime CI

This public repository contains only manually triggered, synthetic-data test harnesses for the public MIT-licensed Elmo source repository.

## Source pin

The workflows check out the upstream source at the exact commit recorded in [config/elmo-source.lock](config/elmo-source.lock). The upstream source is not copied into this repository.

## Safety boundary

- This repository is public: workflow definitions and workflow logs are public.
- No private Elmo files, local databases, customer data, credentials, API keys, or deployment secrets belong here.
- Tests use synthetic E2E fixtures and the upstream no-network `stub:stub` provider.
- No paid AI/data provider is called.
- No production deployment is performed.
- No workflow artifacts are uploaded.
- Workflows are manual-only (`workflow_dispatch`).
- They use standard GitHub-hosted `ubuntu-24.04` runners.

## Workflows

### 1. Elmo Runtime Smoke (Stub only)

A focused local-mode check covering image build, PostgreSQL, Web, local browser/API/MCP tests, real stub-backed Worker processing, and PostgreSQL container-restart persistence.

### 2. Elmo Full Deployment-Mode Acceptance (Stub only)

A broader acceptance run covering:

- Local, Cloud, Whitelabel, and Demo deployment modes.
- Cloud signup, plan enforcement, and tenant boundaries.
- Whitelabel SSO hand-off, branding, and report-page availability.
- Cloud report-generation-disabled behavior.
- Demo read-only behavior and write refusal.
- Local/Cloud/Worker API tests and OpenAPI response validation.
- Local and Cloud scheduling policy, usage metering, cancellation, and resubscribe revival.
- PostgreSQL data retention across a container restart for local, cloud, and whitelabel databases.

The broader workflow has a 90-minute timeout. Both workflows create disposable test databases and remove their CI containers and volumes at the end.

## Run

Open **Actions**, select the workflow, then choose **Run workflow** on the `main` branch.

## Scope of results

A passing run demonstrates that the pinned upstream source passed the selected synthetic E2E checks on a GitHub-hosted runner. It does not prove real AI-provider connectivity, multi-day production reliability, production security, customer data protection, or commercial readiness.