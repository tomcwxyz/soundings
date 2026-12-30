# ADR-0008: Sharing questions from connected AI tools

**Status:** Accepted
**Date:** 2026-12-30

## Context

The question bank only saw questions asked on the website. AI tools connected
over MCP have no cookies and no page on which to ask for consent, and Soundings
sees their lookups, not the question behind them.

## Decision

- **Consent is in the connection address**, made on `/connect`:
  `/mcp/sse?share=full|minimal&id=<uuid>`. The plain address, or a value we don't
  recognise, records nothing.
- **The AI tool isn't trusted to ask for consent.** It could agree on somebody's
  behalf, so there is no tool to change the choice.
- **Tools gain an optional `question` input only under full consent.** Otherwise it
  isn't offered, and is dropped before anything is stored if sent anyway.
- **One question is one record**, filed under `connected_ai`, with the places and
  figures of every lookup made for it. Counting lookups would make questions that
  take more work look more common.
- **Only the AI tool knows whether the data answered the question**, as a lookup can
  work and still not help. Under full consent it is offered `report_unanswered`.
  What it reports holds for the rest of the conversation, whatever later lookups
  return.
- **`id` counts one person once**, like the website's session cookie. It is never
  published.
- Records carry consent version `v1.0-connected`, as the wording differs from the
  website's.

## Consequences

- An AI tool may leave the question out or reword it. Lookups without one are kept
  as minimal records.
- Anyone given somebody's address shares under that person's choice and counts as
  them. `/connect` says not to pass it on.
- `id` appears in web server access logs, because it is part of the address. Treat
  those logs as private.
- A question asked again in one conversation, in the same words, counts once.
