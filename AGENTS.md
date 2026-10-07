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
