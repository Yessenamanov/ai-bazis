# AI БАЗИС — локальное окружение

Канонические продуктовые и технические решения находятся в `PROJECT_CONTEXT.md`.
Product Core — локальный Python-модуль в `src/`; внешний сервер, БД и облачный CI сейчас не нужны.

## Окружение

Проверенное локальное окружение: Windows, Python 3.14.8, `openpyxl` 3.1.5, `pytest` 9.1.1. Зависимости закреплены в `requirements-dev.txt`.

Создание окружения в новом checkout:

```powershell
New-Item -ItemType Directory -Path '.tmp' -Force | Out-Null
$env:TEMP = Join-Path (Get-Location) '.tmp'
$env:TMP = $env:TEMP
& 'C:\Users\ASUS\AppData\Local\Programs\Python\Python314\python.exe' -m venv .venv
& '.\.venv\Scripts\python.exe' -m pip install -r requirements-dev.txt
```

На другой машине заменить путь к системному `python.exe`. `.venv` не копировать и не добавлять в Git.

## Источник

QA snapshot: `data/BAZIS_catalog_manager_polished_v8_source_audited.xlsx`  
SHA-256: `062d0e5890db2e0ad349689a4c5c1baf7265bfa599c8564211556dd97ee47270`

Runtime-source Product Core — только лист `Все товары`. Excel читается read-only и передаётся в код путём/параметром.

## Проверки: только локально

В проекте намеренно **нет CI/CD в GitHub Actions**. `.github/workflows/` должен отсутствовать/быть пустым. Push не должен запускать build/test/deploy.

Перед **каждым push** выполнить один локальный gate:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\verify_local.ps1
```

Он проверяет отсутствие GitHub Actions workflows, компиляцию Python, полезный pytest corpus и `pip check`. При любой ошибке push не делать.

Прямой запуск тестов при разработке:

```powershell
$env:TEMP = Join-Path (Get-Location) '.tmp'
$env:TMP = $env:TEMP
& '.\.venv\Scripts\python.exe' -m pytest -q
```

## Стратегия тестов

Тесты держим короткими и полезными:

- основной приоритет — интеграционные проверки публичного Product Core API;
- реальный Excel snapshot используется для критических товарных сценариев и глобальных invariants;
- синтетические XLSX — только для важных fail-closed ошибок импорта;
- unit tests — минимум;
- короткий E2E появится только для действительно критических внешних потоков, когда будут каналы;
- не накапливать параметризованные дубли и тесты внутренних implementation details ради количества.

Product Core corrective восстановлен из принятого V2 и VERIFIED LOCALLY. Актуальный suite: 30 интеграционных тестов; полный local gate прошёл. История и результаты проверки — в PROJECT_CONTEXT.md.
