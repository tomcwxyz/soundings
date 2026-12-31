# Soundings — current state

> Last updated: **9 November 2026**
>
> Current position: **Phase 6.5 started — questions before sources**. Phase 7 (Observations MVP) is shipped and merged to `main` (PR #43), together with the 360Giving grant index, temporal foundations and ONS CHD historical geography work (PRs #45–#59).

This file is the canonical short-form statement of what is actually implemented. Older phase plans in `docs/plans/` are useful design history, but should not be read as the current status.

## Freshness and runtime follow-up — 9 November 2026

On `codex/freshness-review-followup-20261109`, scheduled imports now record their
whole outcome and health separates failed/stale/untracked/unavailable sources.
Stored indicator retrieval dates are preserved. Charity Commission, Companies
House, ONS geography and IMD 2025 full refreshes completed successfully after
isolated validation; previously missing ONS display layers are populated. Ask measurements
now reach the server log without question text or unrelated INFO logging.

Public map and MCP checks passed. The evaluation set is now 44 questions;
model-backed scoring completed 30 answers within the approved £5 ceiling. Missing historical import records
and unimplemented housing live tables remain explicit, rather than being hidden
by synthetic success records. The grant index is outside this follow-up.

Details and remaining priorities: `docs/reviews/2026-11-09-runtime-review.md`.

## Local integration — 9 November 2026

PRs #65 (Wales/Scotland coverage) and #66 (geometry, MCP discovery and Ask
metrics) are combined on `codex/local-deploy-20261109`; neither PR has been
merged into `main` by this deployment work.

- Keep Scottish automatic sub-area selection together with the geometry fix;
  map endpoints return stored boundaries without degree-based simplification.
- MCP neighbourhood defaults must match the shared tool: `auto` geography
  and `worst_first` sorting, including Welsh deprivation ranks/deciles.
- Scottish lookup imports support the official column names and CP1252 export;
  polygon imports repair invalid rings before storing MultiPolygons.
- MCP preserves host protection while allowing the configured UI origin through
  a reverse proxy, alongside loopback access.
- Initial WIMD and OSCR imports were validated in an isolated database:
  34,506 values across all 1,917 Welsh LSOAs; 24,990 charities, with 23,273
  registered postcodes matched and 1,717 unmatched.
- Scottish geography was validated and imported: 7,392 named Data Zones,
  1,334 Intermediate Zones, 24,876 hierarchy links and 7,392 valid, nonempty
  Data Zone boundaries. No Scottish deprivation indicator is implied by these
  geography imports.
- Scottish charity coverage is registered-address based. The existing place-page
  civil-society panel still excludes Scotland; OSCR is available through tools.
- Runtime services were rebuilt and restarted together. Local and public smoke
  checks passed for pages, Welsh maps, Scottish profiles and MCP discovery/tool
  calls. Verification includes 466 unit tests, 158 UI tests, lint/type checks,
  the full non-live suite on a clean database before final import fixes, and
  targeted PostGIS regressions after those fixes.
- The existing health degradation remains: older sources are stale and the
  full grant index is incomplete. The deployment-triggered GrantNav bootstrap
  received HTTP 503 from the upstream CSV endpoint.
- Annual source schedules require explicit initial geography/WIMD imports.
  Deployment imports use the existing tracked-loader wrapper; scheduled loader
  callbacks still need consistent run tracking as a follow-up.

## Repository health

The 29 August consolidation established a clean baseline:

- **PR #31** fixes the nightly workflow so destructive/live tests use the isolated `soundings_test` database rather than the development database.
- **PR #33** reconciles code/test drift from the July civil-society and multi-turn work.
- PR #33 is green across:
  - Python lint + formatting + strict mypy;
  - server unit/integration test job;
  - Astro/TypeScript typecheck + UI tests.
- The corrected nightly workflow was exercised manually on **29 August 2026**. The first real run exposed upstream drift; after fixes, a fresh live run passed.
- Stat-Xplore was then enabled with a real Actions secret and its current authenticated schema was verified. The Universal Credit mapping now uses the live `UC_Monthly` local-authority/date IDs and narrows latest-value queries to one month, avoiding the old 60-second full-series timeout.
- The latest live validation passes with **13 passed and 1 deliberate skip**. The skipped check is the live Ask/Anthropic smoke; it is intentionally not being pursued in the current phase.
- Live schema inspection also retired two speculative Stat-Xplore capabilities: `economy.claimant_count_rate` and `deprivation.child_poverty_ahc`. The current DWP products expose Alternative Claimant Count and AHC Relative Low Income as counts; Soundings had advertised proportion-shaped values without a tested denominator/derivation. Those indicators are no longer active until a question-led use case justifies a correct derived measure.
- Live validation also updated source assumptions for DfE pagination, Police.uk rate limiting, Find That Charity v1, and Stat-Xplore's current geography/date schema.

## Product state

### Phase 0–5

Complete. These phases established:

- the geography spine and catalogue;
- Postgres/PostGIS storage and migrations;
- loader/passthrough adapter architecture;
- HTTP + MCP transports;
- place profiles, comparisons and trends;
- consent-aware question capture and sanitisation, on the site and from connected
  AI tools (`/connect`, `server/soundings/mcp/sharing.py`);
- the public question bank and its monthly releases;
- civil-society organisation and grant data;
- the first production UI and charting layer.

### Phase 6a — depth

Shipped.

- `/v1/ask` tool-use orchestration and `/ask` UI.
- Typed answer blocks for prose, indicator cards, charts, maps, organisations and neighbourhood tables.
- Multi-turn follow-up questions with stored conversation/place context.
- Completed first-turn answers are cached for 24 hours with their full tool/message history, so reload/back-navigation can replay instantly without losing follow-up capability.
- The UI keeps a browser-local list of recently completed questions; any cross-user “previously asked” experience should be built from the consented question bank rather than the private answer cache.
- LSOA/ward neighbourhood analysis through `get_sub_areas`.
- Give Food point data for food-bank questions.
- Richer civil-society profiles, cause classifications, notable organisations and operating-area context.
- Guardrails preventing unsuitable indicators from producing broken choropleths.

### Phase 6b — breadth

Partially shipped. It remains available as a data-expansion track, but it is no longer the default next step.

Implemented sources include, alongside the earlier ONS/IMD/OHID/DfE/Police/Charity Commission/360Giving stack:

- Companies House;
- Friends of the Earth green-space data;
- OpenWeather/CAMS-modelled air quality;
- Sport England Active Lives;
- NSPL/postcode enrichment.

Additional housing, environment, transport, digital and service-quality sources remain candidates rather than assumed commitments.

**Find That Charity capability note:** the current v1 API supports direct charity lookup, but no longer exposes the filtered country/place search Soundings originally used for Scottish and Northern Irish local-authority discovery. That place-discovery path now fails closed with an empty organisation list **and `partial: true` plus an explicit coverage caveat**, rather than presenting national results as local or making missing coverage look like a genuine zero. A replacement area-discovery source is needed before that capability can be restored.

## Phase 6.5 — questions before sources

Started on **29 August 2026**.

Soundings now has a curated 30-question evaluation baseline in `evaluation/questions.yaml`. It spans summaries, peer comparisons, neighbourhoods, trends, health, education, housing, crime, civil society, infrastructure, environment and cross-UK coverage.

Each case records:

- whether the current system is expected to be **supported**, **partial** or a known **gap**;
- the Soundings tools and active indicators the question should rely on;
- likely answer-block forms and explicit success criteria;
- known coverage/derived-measure gaps where relevant.

`server/scripts/check_question_set.py` validates the set without an Anthropic key, and CI ensures the baseline references real tools/active indicators and exercises every non-terminal Ask tool.

This is an **evaluation hypothesis set**, not a claim that all 30 questions are currently answered well. The development loop is now: run/inspect questions, classify the failure, fix the smallest reusable capability, then re-run affected questions. New sources should be added because important questions need them, not simply to increase source count.

The live Ask/Anthropic smoke remains deliberately skipped for this phase.

## Phase 7 — Observations MVP

Shipped on `feat/observations-mvp`, merged into this baseline on 29 August 2026.

A hybrid contribution layer sitting alongside the read-only indicator stack: organisations record short, attributed observations (quantitative or qualitative) against a place, a theme and optionally an existing indicator.

- New `catalogue.theme`, `data.observation` and `contribution.contributor_session` tables (migration `0016_observation_schema`, renumbered during the 16 September integration to chain after the 360Giving/temporal migrations `0011`–`0015`). 12 initial themes seeded; 18 since December 2026.
- **Hybrid sign-up:** organisations sign in with an emailed link. Those on a register get one straight away if the address matches the register's contact email or website; everyone else waits for the site owner to approve them (`python -m soundings.contribute.admin`). Approving an organisation on no register creates its profile (`source_id = 'ctx.manual_signup'`).
- Append-only, auto-accept, public attribution for the MVP — no moderation queue yet.
- `POST /v1/observations` submission endpoint, and `get_observations` surfaced through HTTP, MCP, and the `/v1/ask` dispatcher.
- UI: an observations panel on `/place/[id]`, a public `/observations` stream, and a `/contribute` submission form (with a footer nav link alongside Explore/Corpus/About).
- Plan: `docs/plans/2026-08-24-observations-mvp.md`.

## Architecture

```mermaid
flowchart LR
    upstream[UK open data + APIs] --> adapters[Loaders / passthrough adapters]
    adapters --> db[(Postgres + PostGIS)]
    db --> tools[Question-shaped Soundings tools]
    tools --> http[HTTP API]
    tools --> mcp[MCP]
    tools --> ask[Ask orchestrator]
    ask --> ui[Astro UI / maps / charts]
    ui --> capture[Consent-aware question capture]
    capture --> corpus[Public question bank]
```

The catalogue remains the contract: source/indicator definitions determine what adapters can serve and what the UI/model should be allowed to request.

## Operational boundary

Generic infrastructure stays public in `soundings/infra`.

The private `soundings-ops` repository is for the operated instance only: encrypted environment material, host-specific deployment settings, backups/restores and private operational notes. The public repository must remain sufficient to understand and reproduce the software without exposing those instance details.

## Known follow-ups

These are the repo-level follow-ups that remain after consolidation:

1. **Keep the Anthropic Ask smoke skipped for now.** The rest of the configured live suite is the active integration gate.
2. **Replace Scottish/NI organisation place discovery** with a source that genuinely supports area-level lookup; FTC direct lookup alone is not sufficient.
3. **Run the Phase 6.5 question baseline and classify failures.** Prioritise fixes that improve several high-value questions.
4. **Reintroduce derived claimant-count / child-poverty rates only if the question baseline justifies them**, with explicit denominators and tests rather than relabelling counts.
5. **Keep TypeScript/Pydantic mirrors together** whenever organisation or answer-block contracts change.
6. **Retire stale branches deliberately.** Several branches have no commits ahead of `main`; squash-merged branches can appear technically divergent even where their content is already present. Compare before deleting rather than reviving old branches.
7. **Observations MVP has no moderation queue.** Append-only/auto-accept was an explicit MVP scope call; revisit once contribution volume makes it necessary.

## Branch notes from the consolidation

Clearly superseded/represented on `main` include the completed chart, corpus-homepage, Phase 4 FTC and Ask grant-steering branches, plus the Good Ship analytics branch and the nightly fix branch.

The old Ask timeout/choropleth branch is also superseded: its safeguards are already present on current `main`, which has subsequent follow-up work on top.

The NSPL/recovery branches should be compared file-by-file before deletion because later fixes were layered across several branches.

`claude/blog-repo-approach-96xj5i` contains unique blog/diagram draft material and should be preserved until that material is intentionally merged or discarded.

## Ask evaluation — 9 November 2026

Completed 30 of 40 non-grant cases; Q25 stopped before a final answer when the
budget guard could not reserve another response; nine cases were unattempted.
Estimated provider cost $4.514 (about £3.36); conservative tax/FX allowance £4.23,
within the approved £5. Median manual score 9/12; three rubric hard failures.
Median latency 32.9s; p90 96.0s, including evaluation preflight overhead.

See [evaluation report](evaluation/results/2026-11-09/report.md) and its score and
usage artifacts. Next priorities: density values, APS variable cache collision,
unit contracts and final source propagation; then peer/denominator synthesis,
filtered block hydration and tool payload/latency. No application changes or
new deployment were made during the evaluation. Paid reruns need a new budget.
