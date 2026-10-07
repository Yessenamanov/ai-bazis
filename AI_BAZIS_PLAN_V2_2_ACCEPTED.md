# AI БАЗИС — план и архитектура v2.2

**Статус:** accepted working snapshot после независимой перепроверки и Main/CTO review.  
**Канонический источник истины:** `PROJECT_CONTEXT.md`. Если этот файл расходится с `PROJECT_CONTEXT.md`, побеждает `PROJECT_CONTEXT.md`.  
**Дата:** 2026-10-07  
**Current WIP = 1:** Product Core v1.

---

## 1. Конечная цель

Построить рабочего AI-сотрудника продаж БАЗИСа, который:

- принимает обычные сообщения RU/KZ;
- понимает контекст и уточняет недостающее;
- получает товарные факты только через проверяемые tools;
- отвечает по цене, наличию и характеристикам;
- считает материалы только через детерминированные calculators;
- при спорной/неразрешённой ситуации передаёт разговор человеку;
- после разрешённого возврата продолжает диалог;
- работает через WhatsApp, Instagram, сайт, позже телефон;
- позже использует 1С как источник товарной истины;
- делает ограниченные follow-up без спама;
- оставляет audit trail, по которому можно восстановить причину ответа/действия.

Главный принцип:

> **deterministic facts first → AI second**

AI никогда не является источником цены, наличия, совместимости, размеров или подтверждённых характеристик.

---

## 2. Текущий факт по данным

Рабочий каталог:

`BAZIS_catalog_manager_polished_v8_source_audited.xlsx`

Статус:

**Excel v1 = DATA VERIFIED**

Ключевые факты:

- 592 уникальные кодированные строки;
- 0 дублей кодов;
- все 592 строки синхронизированы между `Все товары` и категорийными листами по цене/единице/наличию;
- 590 старых строк БАЗИСа сохранены без изменения;
- все 554 новые поставщицкие строки покрыты source-аудитом;
- правило новых поставщицких цен: `×1.07 → ближайшие 5 ₸`;
- 77/77 строк профлиста и 77/77 шестиметровых расчётов проверены;
- 209/209 строк водостока проверены;
- 88/88 фасадных комплектующих проверены;
- Excel открыт владельцем в реальном Microsoft Excel без repair/recovery warning.

Сознательно не импортированы до решения владельца:

- чердачные лестницы Döcke;
- ОСБ-3 / фанера Kronospan.

Instagram-прайс **deferred** и не блокирует AI/Product Core.

---

## 3. Целевая архитектура

```text
Excel сейчас / 1С позже
        ↓
   Source Adapter
        ↓
Normalized Product Layer
        ↓
Search / Product Facts / Calculators
        ↓
    Business Tools
        ↓
Executable Business Policy
        ↓
      AI Agent
        ↓
 Conversation Core
        ↓
WhatsApp | Instagram | Web | позже Phone
        ↓
Handoff / minimal CRM / Follow-ups

Поперечно: Audit / Logs / Metrics
```

Правила:

- AI не знает структуру Excel;
- переход Excel → 1С = замена source adapter, а не переписывание системы;
- Business Policy — исполняемый код, не набор пожеланий в prompt;
- критическое действие: `AI proposes → Policy allow/deny/require_human + reason → tool executes`;
- LLM/provider сменяемы;
- computer-use не является основой архитектуры.

---

# 4. CURRENT WIP — Product Core v1

## 4.1. Scope

Реализовать только:

`Excel → normalized records → deterministic search → structured result`

Без:

- UI;
- отдельной БД;
- backend-service;
- LLM;
- embeddings/RAG;
- сети;
- WhatsApp/Instagram;
- изменения Excel.

## 4.2. Runtime-source

Единственный runtime-source:

`Все товары`

Менеджерские/категорийные листы используются для QA и человека, но не являются параллельным runtime-source.

## 4.3. Import contract

- `.xlsx` передаётся параметром;
- имя файла не hardcode-ится в business logic;
- обязательные колонки находятся по заголовкам;
- Excel не изменяется;
- данные v1 в памяти;
- пробелы/регистр/Unicode нормализуются;
- `0,45 == 0.45`;
- допустимые units нормализуются;
- неизвестный unit у product = import error/partial data.

## 4.4. Provenance

Каждый import/search result сохраняет:

```text
source_file
source_version = filename + SHA-256
source_sheet
source_row
imported_at
as_of
```

`as_of` берётся только из явной даты источника. Если её нет — `unknown`.

`imported_at` нельзя трактовать как дату актуальности цены/наличия.

Product Core v1 **не объявляет файл stale автоматически**, потому что у него нет внешнего expected-version/freshness policy. Он возвращает hash/provenance; freshness оценивается вызывающим слоем позже.

## 4.5. Normalized Product Record

Минимум:

```text
code
category/class
name
subcategory
brand
series/model
material
thickness
length
width
working_width
full_width
area
variants/colors
coating
price
unit
availability
lead_time
pack_qty
note
record_type
source_file
source_version
source_sheet
source_row
imported_at
as_of
```

Пустые неприменимые поля не додумываются.

## 4.6. record_type

Никакого production-hardcode по SKU.

### product
Обычная продаваемая строка.

### reference
Строка явно обозначена как справочная/не продаваемая. Текущий regression case: `PF-0007`, но код не является правилом классификации.

### calculated_bundle
Строка явно обозначена как расчётная сумма компонентов / не отдельный supplier SKU.

У product пустая/нулевая/отрицательная цена = validation failure/partial data; цена клиенту не подтверждается.

## 4.7. Deterministic Search

Приоритет:

1. exact code;
2. category;
3. brand;
4. series/model;
5. profile;
6. thickness;
7. color;
8. coating;
9. другие явные structured filters.

Результаты:

- `found`;
- `needs_clarification`;
- `not_found`.

Запрещено:

- выбирать первый вариант;
- угадывать похожий SKU;
- использовать fuzzy/LLM как источник факта;
- превращать tool/source error в `not_found`.

## 4.8. Граница Product Core vs AI language understanding

Product Core умеет exact/normalized catalog values и простые детерминированные токены.

Он **не обязан** понимать:

- опечатки;
- сленг;
- сложные разговорные перефразы;
- смесь RU/KZ;
- семантические намёки.

Это задача будущего AI-layer.

Тест `серый профлист 0.45` означает простую детерминированную фильтрацию известных значений, а не создание собственного NLP engine.

## 4.9. get_catalog_options

Core должен уметь отдавать допустимые catalog values с учётом текущих ограничений, чтобы будущий AI выбирал из реальных вариантов.

Возвращать canonical values / candidates / ambiguity.

Не использовать красивое числовое `confidence` как основание критического товарного решения.

## 4.10. Error semantics

Минимум:

```text
source_unavailable
invalid_query
tool_error
partial_data
ambiguous_result / needs_clarification
permission_denied   # reserved for later policy/tools
```

`tool_error != not_found`

`source_unavailable != not_found`

Авто-`source_stale` отсутствует без внешнего freshness rule.

## 4.11. Product rules

- price always `price + unit`;
- `Уточнить` ≠ `В наличии`;
- `Под заказ` ≠ `В наличии`;
- reference не участвует в продающем поиске/get_price;
- calculated_bundle всегда несёт warning;
- водосток не смешивается между несовместимыми brand/series/diameter;
- профлист считает покрытие по working width;
- +7% не применяется повторно к рабочей цене;
- AI-generated content не создаёт catalog fact.

## 4.12. Acceptance tests

### Positive/behavioral

1. exact code;
2. серый профлист 0.45;
3. profile + thickness + coating;
4. facade brand + series;
5. siding brand + series;
6. gutter component within exact system;
7. `Уточнить` не подтверждается как stock;
8. `Под заказ` остаётся `Под заказ`;
9. ambiguous request → candidates;
10. nonexistent → not_found;
11. PF-0007 не даёт sellable price;
12. calculated bundle marked correctly;
13. price always with unit;
14. same-name incompatible system parts do not mix;
15. `0,45` and `0.45` equivalent.

### Negative importer tests

- missing required column;
- renamed required header;
- invalid/text price;
- zero/negative/empty price for product;
- unknown unit;
- unknown availability state;
- empty code;
- duplicate code;
- duplicate code with conflicting price/unit;
- invalid thickness;
- formulas where confirmed runtime values are required;
- empty `Все товары`;
- corrupted/partial workbook;
- Unicode/whitespace variants.

Acceptance = structured expected result, not visual judgement.

## 4.13. Definition of VERIFIED LOCALLY

После Codex Main/CTO проверяет:

- source/diff;
- dependencies;
- importer;
- tests;
- real queries;
- hidden hardcode;
- mutation absence;
- error semantics;
- provenance.

Только потом:

`Product Core v1 = VERIFIED LOCALLY`

---

# 5. Что идёт после Product Core

```text
Product Core VERIFIED LOCALLY
        ↓
AI read-only (internal only)
        ↓
Internal manager pilot
        ↓
Minimal calculators when real pilot needs them
        ↓
Executable Business Policy + Conversation State
        ↓
Privacy / Security gate
        ↓
WhatsApp pilot
        ↓
Handoff / minimal CRM
        ↓
Instagram
        ↓
Follow-ups
        ↓
1C read-only
        ↓
Expanded calculators / Media / Orders
        ↓
Voice
        ↓
DEPLOYED
        ↓
LIVE VERIFIED
```

Calculators не блокируют первую проверку AI на товарных вопросах. Если пилот быстро показывает реальную потребность в расчётах, минимальный roofing calculator становится следующим bounded tool.

---

# 6. AI read-only layer

AI делает:

```text
understand request
→ map language to existing catalog options
→ call read-only tool
→ ask clarification if needed
→ formulate response
```

AI не делает:

- invent price;
- invent stock;
- discount decision;
- reserve stock;
- order mutation;
- payment confirmation by guess.

Критичные числа желательно рендерить из tool-result контролируемым renderer/шаблоном, а не доверять свободной генерации текста как единственной защите.

Модель выбирается benchmark-ом RU/KZ + tool calling; architecture provider-neutral.

---

# 7. Business Policy

Critical action pipeline:

```text
AI proposes action
→ Policy evaluates
→ allow / deny / require_human + reason
→ tool executes only if allowed
```

В Policy позже живут:

- можно ли сообщить цену;
- можно ли подтвердить availability;
- freshness rules;
- discount prohibition/approval;
- handoff triggers;
- follow-up limits;
- permissions for order/payment workflows.

Критические правила не копятся бесконечно в giant prompt.

---

# 8. Conversation State / Handoff

Conversation Core хранит:

- customer/conversation identity;
- RU/KZ;
- known parameters;
- selected product;
- AI/manager ownership;
- handoff reason;
- lead state.

State merge deterministic: LLM предлагает delta, код применяет `set/replace/remove/confirm/reject`.

После handoff действует **handoff lock**:

> AI молчит до явного возврата разговора AI.

Менеджер может отвечать текстом или голосом; AI может сформулировать клиентский ответ после надёжного распознавания смысла.

---

# 9. Computer Use / «AI-сотрудник за компьютером»

Клиентский эффект может быть очень автономным, но production-core не строится как unrestricted desktop-agent.

## API/tools first

Для каналов, 1С, платежей и других систем предпочитать официальный/documented integration path.

Перед интеграцией проверять актуальные platform rules; не делать универсальных утверждений о разрешённости/запрете автоматизации без проверки конкретной платформы.

## Computer Use fallback

Допустим позже, если API отсутствует и GUI реально необходим.

Требования:

- isolated environment;
- least privilege;
- allowlisted apps/sites/actions;
- secrets outside prompt/log/repo;
- customer/web/UI content = untrusted input;
- prompt injection cannot change Policy/permissions;
- critical actions need explicit approved workflow;
- не давать одному unrestricted-agent свободно одновременно банк + клиентские сообщения + файлы + admin systems.

Computer Use — вспомогательный adapter, не sales truth layer.

---

# 10. Платежи

AI не определяет оплату по уверенности, screenshot или тексту клиента.

Payment truth приходит из:

1. trusted payment/banking API с однозначным transaction status; или
2. explicit human confirmation.

После подтверждения AI выполняет только разрешённый post-payment workflow.

На ранних этапах unrestricted online-bank computer access запрещён.

---

# 11. Tone adaptation

AI может подстраиваться под:

- RU/KZ;
- явное приветствие;
- формальность;
- стиль клиента;
- явные preferences/context.

Нельзя считать пол, религию или другие sensitive traits установленным фактом только по avatar/username/photo и строить на этом критическое поведение.

Явное приветствие клиента можно естественно зеркалить в безопасной манере.

---

# 12. Follow-ups

Возобновление старой переписки — только deterministic queue:

```text
proposal sent
→ wait
→ allowed touch #2
→ allowed touch #3
→ stop
```

С лимитами, антиспамом и stop conditions.

AI не решает сам «давно не писал — напишу» вне Policy.

---

# 13. Privacy / Security gate до WhatsApp production pilot

Нужно отдельно решить и проверить:

- кто видит dialogs;
- где хранится PII/phone;
- retention;
- deletion;
- webhook signature/auth;
- idempotency/provider_message_id;
- handoff lock;
- separate audit AI vs manager;
- secrets outside repo/logs;
- актуальные требования законодательства РК по персональным данным/локализации — юридически проверить отдельно.

---

# 14. 1С

Сначала read-only:

```text
searchProducts
getProduct
getPrice
getStock
```

Переход:

```text
ExcelAdapter → Normalized Product Layer
```

заменяется на:

```text
OneCAdapter → Normalized Product Layer
```

AI/channels не переписываются.

До 1С интеграции определить:

- identity/mapping codes;
- source priority during migration;
- mismatch policy;
- timeout/error semantics;
- freshness policy;
- safe fallback/handoff.

Ошибка 1С никогда не означает `not_found`.

---

# 15. Calculators

Deterministic tools, например:

```text
calculate_profile_sheet
calculate_metal_tile
calculate_facade
calculate_insulation
calculate_gutter
```

LLM собирает параметры; математика выполняется code/tool.

Расчёт должен быть проверяемым и маркироваться как предварительный там, где нужен финальный manager/supplier confirmation.

---

# 16. Audit / observability

Должно быть возможно восстановить:

- incoming message;
- extracted parameters;
- tool call;
- selected SKU/source row;
- price source;
- availability status;
- clarification reason;
- handoff reason;
- API/tool/channel error;
- model/cost metadata where useful;
- final message actually sent.

PII в логах минимизируется.

---

# 17. Что сейчас НЕ делаем

- микросервисы;
- Kubernetes;
- Redis без необходимости;
- vector DB;
- сложный RAG;
- SaaS/multi-tenant;
- большая CRM;
- no-code platform;
- отдельный AI на каждый канал;
- админка «на будущее»;
- automatic 1C write;
- unrestricted computer agent;
- AI online-bank access;
- final Instagram price;
- Voice до зрелого text core.

---

# 18. Конечный пользовательский сценарий

```text
Клиент:
"Есть серый профлист 0.45?"

AI:
→ извлекает намерение
→ получает catalog options
→ Product Core возвращает реальные кандидаты
→ если профиль/покрытие неоднозначны — не угадывает

AI:
"Есть несколько вариантов 0,45 мм. Уточните профиль и покрытие."

Клиент:
"C20 матовый"

AI:
→ read tool
→ price + unit
→ availability

Если availability = Уточнить:
AI не говорит "есть".
Он предлагает проверить/передать менеджеру.

Если нужен расчёт:
→ собираются размеры
→ deterministic calculator
→ structured result
→ client-friendly rendering
→ handoff если нужен финальный confirmation.
```

---

# 19. Что хотим видеть в самом конце

Финальная система:

- RU/KZ human-like conversation;
- verified product facts only via tools;
- real price/unit/availability;
- ambiguity clarification instead of guessing;
- deterministic material calculations;
- WhatsApp + Instagram on one core;
- human handoff and controlled resume;
- anti-spam follow-up;
- 1С as later live source;
- optional Computer Use only for bounded no-API tasks;
- trusted payment confirmation path;
- auditability;
- safe failure behavior;
- deploy/rollback/live smoke verification.

Финальный статус:

**`LIVE VERIFIED`**

а не просто `IMPLEMENTED`.

---

# 20. Один следующий outcome

**Не обсуждать новые архитектурные слои до проверки кода.**

Current WIP:

> один Codex task: Product Core v1 — importer + normalization + deterministic search + provenance + error contract + acceptance/negative tests.

После отчёта Codex Main/CTO обязан независимо проверить diff/source/tests/real queries. Только после этого открывается следующий WIP.
