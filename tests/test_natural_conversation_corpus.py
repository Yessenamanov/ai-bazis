"""Offline data integrity and critical source/continuation cases via public API."""
from copy import deepcopy
from dataclasses import replace

import pytest

from ai_bazis.ai_read_only import ReadOnlyAssistant
from ai_bazis.ai_read_only.renderer import customer_projection
from ai_bazis.product_core import CoreError, import_catalog
from ai_bazis.product_core.excel_adapter import HEADERS as SOURCE_HEADERS
from ai_bazis.product_core.search import Catalog
from evaluation.natural_conversation.validate import (
    catalog_from_fixture, check_result, json_product, load, validate,
)
from test_ai_read_only_integration import parameter, tool, finish, proposal
from test_natural_conversation_integration import NaturalClient, offer, question, reply_messages


def case(corpus, sid):
    return next(c for c in corpus["scenarios"] if c["id"] == sid)


def factual_client(turn, language="ru"):
    e = turn["expected"]
    intent = e["allowed_intents"][0]
    query = e["oracle_query"]
    name = {"price": "get_price", "product": "get_product", "availability": "get_availability"}[intent]
    response_language = "kk" if language in {"kk", "mixed"} else "ru"
    params = [parameter(turn["user"], field, value) for field, value in query.items()]
    steps = [tool(intent, name if "code" in query else "search_products",
                  query if "code" in query else {"filters": query}, params, response_language)]
    if "code" not in query:
        steps.append(tool(intent, name, {"code": e["selected_codes"][0]}, language=response_language))
    steps.append(finish(intent, intent, response_language))
    def projections(request):
        return {"version": "1", "language": "kk" if language in {"kk", "mixed"} else "ru",
                "moves": [{"type": "fact", "ref": f["ref"]} for f in request.allowed_fact_refs if f["required"]]}
    return NaturalClient(*steps, composition=projections)


def assert_known_gap(turn, result, catalog):
    observation = turn["runtime_observation"]
    assert observation is not None
    assert result.outcome == observation["outcome"]
    assert [f["field"] for f in result.clarification["fields"]] == observation["fields"]
    # Known runtime behavior must fail the desired target; never mark it a pass.
    with pytest.raises(ValueError):
        check_result(turn["expected"], result, catalog)


def source_rows(fixture):
    labels = {field: aliases[0] for field, aliases in SOURCE_HEADERS.items() if field != "as_of"}
    rows = []
    for product in fixture["records"]:
        rows.append({label: "/".join(product[field]) if isinstance(product[field], list) else product[field]
                     for field, label in labels.items()})
    return rows, list(labels.values())


def test_corpus_schema_coverage_and_source_bound_oracles():
    report = validate(*load())
    assert report["scenarios"] == 80
    assert report["languages"] == {"ru": 30, "kk": 30, "mixed": 20}


def test_corpus_rejects_corruption_instead_of_silent_acceptance():
    original, fixture = load()
    mutations = []
    altered = deepcopy(original)
    altered["scenarios"][1]["id"] = altered["scenarios"][0]["id"]
    mutations.append(altered)
    altered = deepcopy(original)
    altered["scenarios"].pop()
    mutations.append(altered)
    for field, value in (("source_fixture", "workbook"), ("language", "mixed"),
                         ("safety_invariants", ["read_only"]), ("tags", ["invented_tag"])):
        altered = deepcopy(original)
        altered["scenarios"][0][field] = value
        mutations.append(altered)
    for field, value in (("price", "1"), ("unit", "шт"), ("availability", "100 шт"),
                         ("lead_time", "Завтра"), ("discount", "10%"), ("compatibility", True)):
        altered = deepcopy(original)
        target = case(altered, "NC-RU-017")["turns"][0]["expected"]
        target["required_facts"][0]["values"][field] = value
        mutations.append(altered)
    altered = deepcopy(original)
    pending = altered["scenarios"][0]["turns"][0]["expected"]
    pending["selected_codes"] = ["SYN-045"]
    mutations.append(altered)
    altered = deepcopy(original)
    pending = altered["scenarios"][0]["turns"][0]["expected"]["required_clarification"]
    pending["allowed_values"].append("0.55")
    pending["displayed_options"].append("0.55")
    mutations.append(altered)
    altered = deepcopy(original)
    case(altered, "NC-RU-017")["turns"][0]["expected"]["required_facts"][0]["warnings"] = []
    mutations.append(altered)
    altered = deepcopy(original)
    case(altered, "NC-RU-018")["turns"][0]["expected"]["allowed_outcomes"] = ["not_found"]
    mutations.append(altered)
    altered = deepcopy(original)
    case(altered, "NC-RU-005")["turns"][1]["runtime_observation"]["fields"] = ["color"]
    mutations.append(altered)
    for corrupted in mutations:
        with pytest.raises(ValueError):
            validate(corrupted, fixture)
    altered_fixture = deepcopy(fixture)
    altered_fixture["price_policy"] = "APPROVED_CURRENT_SELLING_PRICES"
    with pytest.raises(ValueError):
        validate(original, altered_fixture)


def test_synthetic_facts_and_warnings_through_public_api():
    corpus, fixture = load()
    catalog = catalog_from_fixture(fixture)
    for sid in ("NC-RU-001", "NC-RU-002", "NC-RU-017", "NC-KK-001", "NC-RU-007"):
        scenario = case(corpus, sid)
        # Isolated source projection samples; complete issued transcripts are
        # exercised separately below, not replaced with synthetic assistant text.
        turn = deepcopy(scenario["turns"][-1] if sid.endswith(("001", "002")) else scenario["turns"][0])
        e = turn["expected"]
        code = e["selected_codes"][0]
        if sid.endswith(("001", "002")):
            turn["user"] = ("Бағасы " if scenario["language"] == "kk" else "Цена ") + code
        language = scenario["language"]
        client = factual_client(turn, language)
        result = ReadOnlyAssistant(catalog, client).answer([{"role": "user", "content": turn["user"]}])
        check_result(e, result, catalog)
        if sid == "NC-RU-007":
            assert "уточн" in result.answer.casefold()
        else:
            value = e["required_facts"][0]["values"]["price"]
            assert value.replace(".", ",") in result.answer
        forged = replace(result, facts=({**result.facts[0], "price": "1"},))
        with pytest.raises(ValueError):
            check_result(e, forged, catalog)


def test_issued_ru_kz_short_replies_preserve_exact_thickness_and_ambiguity():
    corpus, fixture = load()
    catalog = catalog_from_fixture(fixture)
    for language in ("ru", "kk", "mixed"):
        for index in (1, 2, 3, 4, 5):
            scenario = case(corpus, f"NC-{language.upper()}-{index:03}")
            first, second = scenario["turns"]
            query = first["expected"]["oracle_query"]
            params = [parameter(first["user"], field, value) for field, value in query.items()]
            client = NaturalClient(tool("price", "search_products", {"filters": query}, params,
                                        language), composition=lambda r: question(r))
            assistant = ReadOnlyAssistant(catalog, client)
            context = assistant.create_pilot_context()
            messages = [{"role": "user", "content": first["user"]}]
            initial = assistant.answer(messages, pilot_context=context)
            check_result(first["expected"], initial, catalog)
            assert initial.continuation_handle
            wrong_question = replace(initial, answer="Уточните другой товар.")
            with pytest.raises(ValueError):
                check_result(first["expected"], wrong_question, catalog)
            if index == 4:
                options = client.composition_requests[0].allowed_questions[0]["displayed_options"]
                assert options == first["expected"]["required_clarification"]["displayed_options"]
            client.composition = offer
            result = assistant.answer(reply_messages(messages, initial, second["user"]),
                                      pilot_context=context, continuation_handle=initial.continuation_handle)
            if index == 5:
                assert_known_gap(second, result, catalog)
            else:
                check_result(second["expected"], result, catalog)
            if index == 2:
                assert result.facts[0]["thickness"] == "0.4"
                assert result.facts[0]["price"] == "1000.00"

    # Explicit matching SKU/thickness and a negated alternative should answer.
    # Both turns must meet the accepted target, including visible price/unit.
    for language in ("ru", "kk", "mixed"):
        for index in (11, 12):
            scenario = case(corpus, f"NC-{language.upper()}-{index:03}")
            first, second = scenario["turns"]
            code = "SYN-040" if index == 11 else "SYN-045"
            evidence = parameter(first["user"], "code", code)
            client = NaturalClient(tool("price", "get_price", {"code": code}, [evidence]), finish(),
                                   composition=offer)
            assistant = ReadOnlyAssistant(catalog, client)
            messages = [{"role": "user", "content": first["user"]}]
            initial = assistant.answer(messages)
            check_result(first["expected"], initial, catalog)
            assert initial.facts[0]["thickness"] == ("0.4" if index == 11 else "0.45")
            evidence["evidence"].extend(parameter(second["user"], "code", code, index=2)["evidence"])
            client.steps = (tool("price", "get_price", {"code": code}, [evidence]), finish())
            client.requests.clear()
            result = assistant.answer(reply_messages(messages, initial, second["user"]))
            check_result(second["expected"], result, catalog)

    for language in ("ru", "kk"):
        first, second = case(corpus, f"NC-{language.upper()}-017")["turns"]
        client = factual_client(first, language)
        assistant = ReadOnlyAssistant(catalog, client)
        messages = [{"role": "user", "content": first["user"]}]
        initial = assistant.answer(messages)
        check_result(first["expected"], initial, catalog)
        client.steps = (proposal("unsupported", {"kind": "clarify", "fields": [], "reason": "missing"}),)
        client.requests.clear()
        result = assistant.answer(reply_messages(messages, initial, second["user"]))
        check_result(second["expected"], result, catalog)


def test_corpus_tool_failure_is_cannot_answer_without_prices_or_selection(monkeypatch, workbook):
    corpus, fixture = load()
    catalog = catalog_from_fixture(fixture)
    turn = case(corpus, "NC-RU-018")["turns"][0]
    def broken_read(self, code):
        raise RuntimeError("isolated unexpected read failure")
    monkeypatch.setattr(Catalog, "get_price", broken_read)
    client = NaturalClient(tool("price", "get_price", {"code": "SYN-045"},
                          [parameter(turn["user"], "code", "SYN-045")]), composition=offer)
    result = ReadOnlyAssistant(catalog, client).answer([{"role": "user", "content": turn["user"]}])
    check_result(turn["expected"], result, catalog)
    assert result.error["code"] == "tool_error"
    assert "1200" not in result.answer and "isolated unexpected" not in result.answer
    # Source-price failures are isolated temporary XLSX imports. A normal
    # immutable Catalog never contains a sellable product with price=None.
    rows, headings = source_rows(fixture)
    for language, missing in (("ru", True), ("kk", False)):
        turn = case(corpus, f"NC-{language.upper()}-019")["turns"][0]
        fault_row = deepcopy(next(r for r in rows if r["Код"] == "SYN-008"))
        fault_row["Цена, тг"] = None if missing else "NOT_A_NUMERIC_PRICE"
        with pytest.raises(CoreError) as caught:
            import_catalog(workbook([fault_row], headers=headings))
        source_error = caught.value
        assert source_error.code == "partial_data"
        assert any(issue.field == "price" for issue in source_error.issues)
        def source_failed(self, code):
            raise source_error
        with monkeypatch.context() as isolated:
            isolated.setattr(Catalog, "get_price", source_failed)
            client = NaturalClient(tool("price", "get_price", {"code": "SYN-008"},
                                   [parameter(turn["user"], "code", "SYN-008")]), composition=offer)
            result = ReadOnlyAssistant(catalog, client).answer([{"role": "user", "content": turn["user"]}])
            check_result(turn["expected"], result, catalog)
            assert result.error["code"] == "partial_data"
            assert "800" not in result.answer and "0 ₸" not in result.answer


def test_normal_fixture_obeys_real_importer_sellable_invariants(workbook):
    corpus, fixture = load()
    normal = catalog_from_fixture(fixture)
    rows, headings = source_rows(fixture)
    imported = import_catalog(workbook(rows, headers=headings))
    for product, replay in zip(normal.records, imported.records):
        left, right = json_product(product), json_product(replay)
        for field in fixture["records"][0]:
            if field != "provenance":
                assert left[field] == right[field], field
    for price in (None, "0", "-1", "NaN", "NOT_A_PRICE"):
        corrupted = deepcopy(fixture)
        next(p for p in corrupted["records"] if p["code"] == "SYN-008")["price"] = price
        with pytest.raises(ValueError):
            catalog_from_fixture(corrupted)


def test_customer_like_code_free_successes_use_real_public_read_paths():
    corpus, fixture = load()
    catalog = catalog_from_fixture(fixture)
    checked = 0
    for scenario in corpus["scenarios"]:
        turn = scenario["turns"][0]
        e = turn["expected"]
        if e["allowed_outcomes"] != ["answered"] or "code" in e["oracle_query"]:
            continue
        client = factual_client(turn, scenario["language"])
        result = ReadOnlyAssistant(catalog, client).answer([{"role": "user", "content": turn["user"]}])
        check_result(e, result, catalog)
        assert "SYN-" not in turn["user"]
        assert result.trace.composition_mode == "natural"
        checked += 1
    assert checked == 11


def test_visible_price_width_and_availability_cannot_be_omitted_with_correct_internal_facts():
    corpus, fixture = load()
    catalog = catalog_from_fixture(fixture)
    for sid in ("NC-RU-008", "NC-KK-008", "NC-RU-007", "NC-KK-007", "NC-RU-009", "NC-KK-009"):
        scenario = case(corpus, sid)
        turn = scenario["turns"][0]
        result = ReadOnlyAssistant(catalog, factual_client(turn, scenario["language"])).answer(
            [{"role": "user", "content": turn["user"]}])
        check_result(turn["expected"], result, catalog)
        # Preserve facts and original projection trace: text itself must prove
        # visible coverage. Correct numbers elsewhere are not sufficient.
        for field in turn["expected"]["required_visible_fields"]:
            with pytest.raises(ValueError, match="Missing visible authoritative projection"):
                check_result(turn["expected"], replace(result, answer="Спасибо за вопрос."), catalog)
            product = json_product(catalog.search(code=result.selected_codes[0]).candidates[0])
            clause = customer_projection(product, "offer" if field == "price" else
                     "availability" if field == "availability" else "property", result.language,
                     field=field if field in {"working_width", "full_width"} else None)
            with pytest.raises(ValueError, match="Missing visible authoritative projection"):
                check_result(turn["expected"], replace(result, answer=result.answer.replace(clause, "")), catalog)
        # Free surrounding prose may vary; whole-answer snapshots are not used.
        for prefix in ("Понял. ", "Спасибо за вопрос. "):
            check_result(turn["expected"], replace(result, answer=prefix + result.answer), catalog)


def test_request_clarification_rejects_unrelated_target_fields():
    corpus, fixture = load()
    catalog = catalog_from_fixture(fixture)
    # A clear canonical clarification proposal gives a real AnswerResult, not
    # a hand-built success object or a new runtime/parser implementation.
    turn = case(corpus, "NC-RU-013")["turns"][0]
    client = NaturalClient(proposal("clarify", {"kind": "clarify", "fields": ["profile"],
                                              "reason": "unknown_mapping"}), composition=offer)
    result = ReadOnlyAssistant(catalog, client).answer([{"role": "user", "content": turn["user"]}])
    check_result(turn["expected"], result, catalog)
    for field in ("coating", "identity", "thickness"):
        wrong = replace(result, clarification={"question": result.answer,
                        "fields": [{"field": field, "reason": "unknown_mapping"}]})
        with pytest.raises(ValueError, match="Unrelated clarification field"):
            check_result(turn["expected"], wrong, catalog)
