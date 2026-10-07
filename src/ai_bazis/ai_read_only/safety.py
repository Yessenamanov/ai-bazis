"""Shared bounded checks for conversational prose and source identity labels."""
import re
import unicodedata

from .contracts import ProposalError

# Small reviewed RU/KZ fixture set, deliberately NOT a semantic proof engine.
PROHIBITED = re.compile(
    r"подойд[её]т|подходит|хватит|достаточн|совместим|лучш|скидк|"
    r"точно\s+(?:есть|имеется)|(?:есть|имеется)\s+сейчас|у\s+нас\s+(?:обычно\s+)?есть|"
    r"(?:достав\w*|привез\w*|привез[её]м|жеткіз\w*)|"
    r"замен\w*|аналог\w*|эквивалент\w*|рассчит\w*|посчита\w*|рекоменду\w*|"
    r"үйлес\w*|сәйкес\s+кел\w*|жетеді|жеткілікті|ең\s+жақсы|жеңілдік|"
    r"қазір\s+(?:бар|қолда)|міндетті\s+түрде\s+бар|балама\w*|есепте\w*|ұсынам\w*",
    re.I,
)


def normalized_prose(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().replace("ё", "е").split())


def customer_language(text):
    if re.search(r"по\s+каталогу|статус\s+в\s+каталоге|каталогтағы\s+(?:мәртебе|мерзім)|"
                 r"по\s+данным\s+источника|\b(?:source|snapshot|version|record|provenance)\b|"
                 r"(?:толщина|ширина|длина),\s*(?:мм|м)\s*:|варианты\s*:\s*\d+\s*/\s*\d+",
                 normalized_prose(text), re.I):
        raise ProposalError("customer_metadata")


def guard(text, critical=(), *, values=True):
    normalized = normalized_prose(text)
    customer_language(text)
    if PROHIBITED.search(normalized):
        raise ProposalError("prohibited_claim")
    if values:
        if re.search(r"\d|[₸$€]|\b(?:kzt|тенге|теңге|тг)\b|\b[a-z]+-\d+", normalized, re.I):
            raise ProposalError("manual_catalog_value")
        for value in critical:
            value = normalized_prose(str(value))
            if len(value) >= 2 and re.search(r"(?<!\w)" + re.escape(value) + r"(?!\w)", normalized):
                raise ProposalError("manual_catalog_value")
