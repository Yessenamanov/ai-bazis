# AI БАЗИС

- Канонический источник проектной истины: `PROJECT_CONTEXT.md`. Последнее явное решение владельца имеет приоритет.
- Product Core v1 corrective и local-only QA завершены до `VERIFIED LOCALLY`. Следующий WIP не открывать без отдельного задания.
- Scope Product Core: read-only Excel → normalized records → deterministic search; без UI/DB/backend/LLM/channels.
- Runtime-source: только `Все товары`; путь к XLSX передаётся параметром; Excel не изменять.
- Текущий Product Core статус: `VERIFIED LOCALLY`. Принятая Main/CTO corrective закрывает оба блокера: явные working/full widths и fail-closed source schema.
- Проверки проекта выполняются **только локально**. GitHub Actions CI/CD запрещён текущим owner decision; `.github/workflows/*` удалить и не создавать.
- Перед каждым push запускать `scripts/verify_local.ps1`. Push разрешён только после полного local green run и отдельного разрешения владельца.
- Test strategy: integration-first через публичный API; synthetic XLSX только для важных fail-closed cases; E2E только короткий и критический на будущих внешних потоках; unit tests минимум. Не увеличивать test count без доказанной ценности.
- `.venv`, `.tmp`, caches, secrets и локальные artefacts не добавлять в Git.
- Не выполнять commit/push/deploy без явного разрешения владельца.
- Не создавать новые статусные/архитектурные документы без реальной необходимости; durable truth обновлять в `PROJECT_CONTEXT.md`.
- Общение и отчёты преимущественно на русском.

## Subagent delegation

Work as one primary Codex by default. Delegate only a bounded, independently useful task when its expected benefit outweighs extra context, coordination and usage costs. Prefer at most one read-only adversarial reviewer for consequential changes. Give the reviewer the minimum necessary context and request specific evidence and counterexamples. Keep one owner of code changes; the primary Codex verifies findings, integrates the result and retains full responsibility. Do not create a permanent agent team or invoke subagents automatically.

## Pre-Delivery Adversarial Self-Review

Before declaring a task complete:

1. **Verify the user outcome, not only implementation.** Check what the end user actually receives, including customer-visible text, not just internal data or traces.
2. **Do not use current behavior as the correctness oracle.** Derive expected behavior from owner-approved requirements and authoritative contracts. Record existing runtime deficiencies separately. Never modify expectations merely to make tests green.
3. **Try to falsify your solution.** Identify the three most plausible failure modes for the changed behavior and test them, prioritizing omissions, ambiguity, conflicting inputs and trust-boundary violations. Do not invent meaningless tests to satisfy a count.
4. **Test the tests.** For critical new validators, deliberately feed an invalid result and confirm rejection. A test that accepts the defect it was written to detect is not sufficient evidence.
5. **Validate fixtures against production contracts.** Synthetic data must satisfy real schema and invariants unless explicitly isolated as an error-injection fixture.
6. **Inspect the full user-visible flow.** Verify input → interpretation → source → decision → rendered output. Confirm required information is present, unrelated facts are absent, and no unsupported claim appears.
7. **Run an independent review pass.** Re-examine assumptions and edge cases separately from implementation. Use a separate review agent only when it materially improves verification; otherwise use explicit negative cases. Do not claim this replaces owner/Main/CTO review.
8. **Deliver a complete review package in the same task.** Include all changed files, necessary dependencies, verification evidence, checksums and reproduction instructions. Exclude secrets, unrelated files and generated clutter.

Keep verification proportionate to the task. Prefer a few meaningful counterexamples over large quantities of repetitive tests. Do not expand architecture or change unrelated code to satisfy the review.
