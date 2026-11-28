# JX-ELMO-001 Public Runtime CI

This repository contains only a manually triggered, synthetic-data runtime test harness for the public MIT-licensed Elmo source repository.

## Source pin

The harness checks out the upstream source at the exact commit recorded in [config/elmo-source.lock](config/elmo-source.lock). It does not copy the upstream source into this repository.

## Safety boundary

- Public repository: all workflow definitions, scripts, and workflow logs are public.
- No private Elmo files, local databases, customer data, credentials, API keys, or deployment secrets belong here.
- The workflow uses only synthetic E2E fixtures and the upstream `stub:stub` provider.
- No paid AI/data provider is called.
- No production deployment is performed.
- No workflow artifacts are uploaded.
- The workflow is manual-only (`workflow_dispatch`).
- It uses the standard GitHub-hosted `ubuntu-24.04` runner, not a paid larger runner.

## Run

After the workflow file is present on the default branch, open **Actions → Elmo Runtime Smoke (Stub only) → Run workflow**.

The workflow has a 90-minute timeout and checks runner memory/disk before building. It tests the upstream local E2E path, API tests, the real stub-backed worker job, and PostgreSQL data retention across a container restart. It is a disposable CI test, not a persistent production host.

## Scope of results

A passing run demonstrates that the pinned upstream source can build and pass this selected local synthetic E2E path on the GitHub-hosted runner. It does not prove real AI-provider connectivity, multi-day worker reliability, production security, or commercial readiness.
