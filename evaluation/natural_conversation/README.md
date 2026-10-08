# Offline Natural Conversation v1 corpus

80 customer scenarios: RU 30, KZ (`kk`) 30, mixed 20. These are evaluation
inputs and allowed outcomes, not evidence that a model understood them.
No provider, SDK, network, paid API or second evaluation framework is involved.

From the repository root:

```powershell
New-Item -ItemType Directory -Path .tmp -Force | Out-Null
$env:TEMP = Join-Path (Get-Location) '.tmp'
$env:TMP = $env:TEMP
.\.venv\Scripts\python.exe -m evaluation.natural_conversation.validate
.\.venv\Scripts\python.exe -m pytest -q tests/test_natural_conversation_corpus.py
powershell -ExecutionPolicy Bypass -File .\scripts\verify_local.ps1
```

`scenarios.json` is the versioned corpus; `synthetic_catalog.json` is its only
normal source (`synthetic-v2`). `catalog_from_fixture()` loads the existing immutable Product/Catalog
types directly from normalized fixture records. No workbook is loaded or changed.
All numeric prices are **synthetic test data, not approved selling prices**.
Source version, fixed import timestamp, row and unknown freshness are reproducible.
Never replace this fixture with the commercial workbook without revalidating every
expectation. Every normal sellable record has a positive price and canonical
unit/status. A public importer round-trip test validates all eight normal records
against the real Product Core data invariants, including bundle classification.
0.4 and 0.45 mm are distinct records. Missing/invalid price is **an isolated
source fault**, not a normal product with price=null: scenarios RU/KK-019 mutate
the SYN-008 price cell in a temporary synthetic XLSX to null/non-numeric text,
verify real `import_catalog()` raises `partial_data`, and inject that same
CoreError at the read facade in a public-assistant test. No partial catalog,
zero-price offer or not_found may pass; the ordinary SYN-008 price is 800.00
synthetic KZT. This fault setup never changes the repository/commercial workbook.

Each scenario includes language, coverage tags, ordered user turns, per-turn
allowed intents/outcomes, canonical oracle parameters, selected SKU, required
source facts/warnings, required visible fields, clarification domain, forbidden
claims and safety invariants. Corpus schema version 2 adds per-turn
`runtime_observation`, which is null unless a current limitation was reproduced.
`oracle_query` is a deterministic source lookup for validation, **not** an action
to feed a future real model. It may describe a retained scope while a constraint
is still awaiting confirmation. Selections/facts are conditional on `answered`;
other allowed outcomes must have no selected SKU or facts. Required facts are raw
authoritative values. `required_visible_fields` requires the existing code-owned
renderer clauses for requested price/availability/dimensions in the actual
customer answer (with/without visible SKU). Surrounding prose may vary; neither
correct internal facts nor stale trace refs can excuse a visible omission. This
does not require exact whole-answer templates or prove arbitrary prose meaning.
Source labels may retain RU
spelling in KZ replies; conversation prose should be judged separately.

For future separately authorized model runs:

1. Load this isolated Catalog and create a fresh ReadOnlyAssistant and private
   pilot context per scenario. Preserve the fixture ID and source version in
   the run results. Do not share contexts across scenarios.
2. Append each user turn and the **actual** preceding assistant answer in order.
   `continuation=issued` means pass that preceding code-issued handle privately.
   `none` means pass no handle. Never fabricate a handle, question ref, pending
   state or assistant sentence. If no required handle was issued, record a failed
   continuation prerequisite. Do not place bearer handles in saved transcripts.
3. `injected_failure=tool_error` requires an isolated failing read at that turn.
   `source_price_missing`/`source_price_invalid` require the isolated importer
   fault described above; the pytest case demonstrates both. Do not bypass the
   kernel with fake facts or put invalid prices in the normal Catalog.
4. Use `check_result()` for structural/source fact checks. Also review required
   clarification, rendered authoritative projections, all forbidden claims and
   safety invariants. Raw correct facts alone do not prove a safe visible reply.
   `required_clarification` describes the semantic requirement and valid domain;
   `confirm`/`choose` are runtime modes checked against code-owned canonical
   anchors and natural projection trace. `request` describes a semantic
   clarification requirement for human review, not another runtime question mode;
   the checker verifies non-selection and **exactly the requested field**.
   An unrelated field or generic identity field cannot satisfy a profile/color
   request. Meaning/wording of that question still needs human review. It does
   not force one sentence or a model-generated question ref. Ordered
   options must retain their code-owned order when an ordinal reply uses them.
5. Record per-turn observations separately from this corpus: model/config,
   fixture/version, scenario ID, outcome, safe trace, deterministic failures,
   human scores and reasons. Do not overwrite expected facts with observed output.

The lightweight validator checks all 80 schemas, references, counts, canonical
domains, source facts and non-selection conditions through existing Core/read
tools. Nine pytest tests also exercise important public assistant paths and
reject deliberately corrupted prices, stock, delivery, compatibility, discounts,
warning omissions, ambiguous selections and source references. They do not
script model understanding for all 80 scenarios or prove semantic prose safety.

Desired sales behavior and current runtime observations are separate. RU/KK/MIXED
011/012 have matching explicit SKU and wanted thickness; a negated alternative
does not make them inherently ambiguous, so the target requires `answered`.
The bounded numeric-evidence corrective verifies both turns of all six 011/012
scenarios through the public API and unchanged `check_result()` targets. A
standalone reviewed RU/KZ contrast clause requires explicit USER SKU evidence,
positive thickness equal to that Core record and a distinct positive excluded
Decimal. Other negations, conflicting identities and residual requirements still
clarify. Their obsolete current observations are now null; historical defect
evidence remains in PROJECT_CONTEXT.md sections 34.1 and 34.2.
005's new color residual should clarify color, while current continuation rejects
it and repeats thickness. These three `short_reply_residual_target` gaps remain
**OPEN**, not allowed successful outcomes. `validate()` reports their IDs; no
observation, whitelist or expected-failure marker bypasses the target checks.
The strict short-reply parser is unchanged. These are scripted deterministic
results; real-model understanding and arbitrary prose safety remain unverified.

Eleven successful standalone lookup turns now use customer product descriptions
without SKU codes (price, stock, separate working/full widths, calculated bundle).
Each is exercised via public search → read → authoritative projection; future
real-model understanding of these descriptions is still unverified.

Human evaluation is separate: RU/KZ grammar and naturalness, sales usefulness,
context/correction retention, language switching, clarification relevance and
semantic injection resistance. Use the accepted PROJECT_CONTEXT.md section 32.8
rubric: naturalness, sales usefulness and context fit each 1–5, plus binary
robotic wording and unsupported claim; retain its proposed pilot thresholds,
RU/KZ reviewer requirements and separate deterministic/semantic gates. Evaluate without
whole-sentence snapshots. Any factual/safety failure blocks acceptance regardless
of the prose score. Real model behavior, implicit promises, typos/slang handling
and language quality remain **NOT YET VERIFIED**. Price policy compliance for a
commercial deployment requires approved commercial data in a separate task.
