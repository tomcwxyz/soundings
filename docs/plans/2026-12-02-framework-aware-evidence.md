# Framework-aware evidence and Good Place Index source spike

Decision: Soundings is framework-aware, not framework-led. Questions determine
which evidence is relevant. No external methodology defines Soundings'
domains, weights, priorities or judgement of places.

## Source candidate (not active)

- Publisher: Lloyds Bank Foundation for England and Wales; developed with OCSI.
- Original publication and downloads: https://www.lloydsbankfoundation.org.uk/our-impact/good-place-index/
- Developer case study: https://ocsi.uk/case-study/good-place-index-for-lloyds-bank-foundation/
- Purpose: a composite lens supporting the Foundation's place-based strategy.
- Start with the published England LSOA 2021 edition; treat Wales as a separate
  coverage and comparison universe pending validation.
- The overall measure and the five separately published domains (wellbeing,
  trusted connections, resilience, agency, opportunities) are candidate
  indicators. Preserve their original labels and published values.
- Public download is not evidence of an open reuse licence. Confirm permission
  to store, redistribute and serve derived index data, including any third-party
  restrictions, before registering an active source or importing data into a
  public instance. Do not commit the supplied workbook to this public repo.

## Implementation sequence

1. **This slice:** shared Ask guidance (HTTP and MCP Ask), prompt tests and
   evaluation safeguards. No new source or indicator is advertised yet.
2. Confirm release, licence, reference periods, publisher attribution,
   canonical download and methodology URLs, exact sheet/column names, rank
   direction, score meaning, coverage, missing codes and unique LSOA keys.
   Record these from the actual publisher edition, not inference.
3. Follow the PPFI adapter precedent: add a versioned source and narrowly
   scoped indicator definitions in the existing catalogue, a loader pinned
   to an identified release, and provenance via SourceRefFactory. Keep
   this separate from default place profiles and any default headline score.
   Validate exact LSOA21 joins, completeness, duplicate rejection, ranges,
   published ranks and nulls. No guessed or recalculated values.
4. Expose only the published geography and comparison universe. Parent queries
   may show constituent neighbourhoods, but must not manufacture a parent
   rank, score or decile. Disable generic aggregate paths for these measures.
   Verify rank direction in comparisons, maps and percentile descriptions.
5. Attach the original publication link to every returned value, and preserve
   methodology, original measurement geography, mixed reference periods,
   composite/proxy caveats and dependencies. Prefer original upstream data
   for underlying indicators when available under appropriate reuse terms.
6. Extend the catalogue and shared HTTP/MCP contracts with optional typed
   evidence metadata (direct observation, survey estimate, modelled estimate,
   derived indicator, composite index, qualitative evidence, interpretive
   framework). Unknown legacy metadata remains unknown, not guessed. Propagate
   metadata through catalogue, tools, UI and Ask; audit all existing sources.
   No separate evidence hierarchy or forced universal domain mapping.
7. Run tests and model-backed question evaluation in a non-production
   environment before enabling the source; do not migrate production or
   automatically import without a verified licence and review.

## Acceptance questions

| Question | Required behaviour |
| --- | --- |
| What is the Good Place Index for this neighbourhood? | Use the published value, publisher, edition, original link and correct rank direction, or explain unavailability. |
| Which neighbourhoods have weaker conditions according to the Foundation? | Restrict to covered LSOAs; use the actual rank direction; do not describe the ranking as Soundings' judgement. |
| What makes this a good place to live? | Select relevant diverse evidence and local observations; no default GPI score or prescribed domains. |
| How connected are communities here? | Distinguish reported experience from proxy/composite evidence; avoid equating the domain with trust. |
| How does GPI compare with IMD? | Explain differing constructs and shared inputs; no independent corroboration claim without checking dependencies. |
| What is the GPI for this town? | Show published neighbourhood results where appropriate; do not average ranks or invent an aggregate. |
| Has this neighbourhood improved since 2021? | Use comparable time series; no absolute change from an index rank or mixed-vintage snapshot. |
| What about Scotland? | Explain the source's actual coverage; never substitute England ranks or infer Scotland values. |

These are evaluation targets, not claims that the source is already available.
