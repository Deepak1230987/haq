"""Fault injection for the code checks that stand between the LLM and the citizen.

    python -m eval.mutation                # writes eval/results/mutation.{json,md}

Correct claims are built from real clauses of real government PDFs (eval/corpus). Each one is then
broken in one specific way that an LLM is known to get wrong: a changed figure, an invented amount,
a quote from the wrong clause, a paraphrased quote. The backend's own check_claim() and
numbers_match() decide each case, so this measures the shipped code, not a copy of it.

What it does not measure: the LLM entailment step that runs after these checks, and whether the
extractor finds every fact. Cases that only entailment can catch are reported separately, so the
headline rate is never inflated by them.
"""

import argparse
import json
import random
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from rapidfuzz.fuzz import partial_ratio

from app.claims import numbers
from app.claims.verifier import OCR_MATCH_THRESHOLD, CitedClause, _comparable, check_claim
from app.documents.normalize import normalize
from app.voice.guard import numbers_match

HERE = Path(__file__).parent
CORPUS = HERE / "corpus" / "clauses.jsonl"
RESULTS = HERE / "results"
SEED = 26
MIN_QUOTE, MAX_QUOTE = 25, 240
OCR_NOISE_RATES = (0.02, 0.05)

_SPAN = re.compile(r"\d+(?:,\d+)*(?:\.\d+)?")
_SENTENCE_END = re.compile(r"(?<=[.;:])\s+(?=[A-Z(])")
_ENUMERATOR = re.compile(r"^\s*(?:\(?(?:\d{1,2}|[ivx]{1,4}|[a-z])[.)]\s+)+", re.IGNORECASE)
_RUPEE_AMOUNT = re.compile(
    r"(?:Rs\.?|₹|INR)\s*(\d+(?:,\d+)*(?:\.\d+)?)(?![\d.,]*\d)(?:\s*/-)?(?!\s*(?:lakh|lac|crore))", re.I
)
_RUPEE_IN_UNITS = re.compile(r"(?:Rs\.?|₹|INR)\s*(\d+(?:\.\d+)?)\s*(lakhs?|lacs?|crores?)\b", re.I)
_MULTIPLIER = {"lakh": 100_000, "lacs": 100_000, "lac": 100_000, "cror": 10_000_000}
_SPELLED = re.compile(r"\b(?:one|two|three|four|five|six|seven|eight|nine|ten)\b", re.I)
_NUMERIC_DATE = re.compile(r"(?<![\d./-])(\d{1,2})[./-](\d{1,2})[./-](\d{4})(?![\d/-])")
_WORD = re.compile(r"\b[A-Za-z]{4,}\b")
_UNITS = {"lakh": "crore", "lakhs": "crores", "crore": "lakh", "crores": "lakhs"}
_DEVANAGARI_DIGITS = str.maketrans("0123456789", "०१२३४५६७८९")
_HINDI_MONTHS = "जनवरी फरवरी मार्च अप्रैल मई जून जुलाई अगस्त सितंबर अक्टूबर नवंबर दिसंबर".split()
_OCR_LOOKALIKES = dict(zip("ecoalinmurhb", "ceaoilmnvnbh"))


@dataclass
class Case:
    group: str  # claims | ocr | translation
    kind: str
    expect: str  # reject | pass | entailment
    doc: str
    caught: bool = False
    reason: str | None = None
    detail: dict = field(default_factory=dict)


# ---------------------------------------------------------------- building correct claims


@dataclass
class Fact:
    doc: str
    clause: dict
    quote: str  # a verbatim piece of the clause, as an extractor would quote it
    claim: str


def load_corpus(path: Path = CORPUS) -> list[dict]:
    with path.open(encoding="utf-8") as file:
        return [json.loads(line) for line in file]


def facts_from(clauses: list[dict]) -> list[Fact]:
    """One correct claim per numeric sentence: the shape every verified claim in Haq has."""
    facts = []
    for clause in clauses:
        for sentence in _SENTENCE_END.split(clause["text"]):
            quote = _ENUMERATOR.sub("", sentence).strip()
            if not MIN_QUOTE <= len(quote) <= MAX_QUOTE or not numbers.parse(quote):
                continue
            if normalize(quote) not in clause["norm_text"]:
                continue
            facts.append(Fact(clause["doc"], clause, quote, f"As per the guidelines, {quote}"))
    return facts


def cite(*clauses: dict, extraction: str = "native") -> list[CitedClause]:
    return [CitedClause(clause["norm_text"], extraction) for clause in clauses]


# ---------------------------------------------------------------- ways an LLM gets a fact wrong


def _changed(before: str, after: str) -> bool:
    return {_comparable_item(i) for i in numbers.parse(before)} != {
        _comparable_item(i) for i in numbers.parse(after)
    }


def _comparable_item(item: str) -> str:
    return item.split(":", 1)[1] if item.startswith(("INR:", "NUM:")) else item


def alter_figure(text: str, rng: random.Random) -> tuple[str, str] | None:
    """Change one figure the way a model misremembers it. Returns the text and how it changed."""
    styles = ["digit", "scale"]
    if re.search(r"\b(?:lakhs?|crores?)\b", text, re.I):
        styles.append("unit")
    rng.shuffle(styles)
    spans = list(_SPAN.finditer(text))
    rng.shuffle(spans)
    for style in styles:
        if style == "unit":
            match = re.search(r"\b(lakhs?|crores?)\b", text, re.I)
            after = text[: match.start()] + _UNITS[match[1].lower()] + text[match.end() :]
            if _changed(text, after):
                return after, style
            continue
        for span in spans:
            digits = span.group()
            if style == "digit":
                positions = [i for i, ch in enumerate(digits) if ch.isdigit()]
                i = rng.choice(positions)
                new = str((int(digits[i]) + rng.randint(1, 8)) % 10)
                if i == 0 and new == "0":
                    new = "9"
                replaced = digits[:i] + new + digits[i + 1 :]
            else:
                whole, _, decimals = digits.partition(".")
                replaced = whole + "0" + ("." + decimals if decimals else "")
            after = text[: span.start()] + replaced + text[span.end() :]
            if _changed(text, after):
                return after, style
    return None


def invent_figure(fact: Fact, rng: random.Random) -> str:
    present = {_comparable_item(i) for i in numbers.parse(fact.quote)}
    while True:
        amount = rng.randrange(500, 500_000, 500)
        if str(amount) not in present:
            return f"{fact.claim} The maximum assistance is Rs. {amount:,} per year."


def paraphrase(quote: str, rng: random.Random) -> tuple[str, str] | None:
    """A quote that reads the same but isn't verbatim: what models produce when they 'tidy' text."""
    words = list(_WORD.finditer(quote))
    if len(words) < 2:
        return None
    style = rng.choice(["drop_word", "insert_word", "swap_words"])
    if style == "drop_word":
        w = rng.choice(words)
        return " ".join((quote[: w.start()] + quote[w.end() :]).split()), style
    if style == "insert_word":
        w = rng.choice(words)
        return quote[: w.start()] + rng.choice(["only", "not", "also", "all"]) + " " + quote[w.start() :], style
    i = rng.randrange(len(words) - 1)
    a, b = words[i], words[i + 1]
    return quote[: a.start()] + b.group() + quote[a.end() : b.start()] + a.group() + quote[b.end() :], style


def ocr_noise(text: str, rate: float, rng: random.Random) -> str:
    """Letter-level OCR errors. Digits are left alone: a misread figure should be rejected."""
    out = []
    for ch in text:
        roll = rng.random()
        if ch.isalpha() and roll < rate:
            out.append(_OCR_LOOKALIKES.get(ch.lower(), "") if roll < rate * 0.7 else "")
        elif ch == " " and roll < rate / 2:
            continue
        else:
            out.append(ch)
    return "".join(out)


def to_indian_rupees(value: float) -> str:
    if value >= 100_000 and value % 1000 == 0:
        return f"₹{value / 100_000:g} lakh"
    return f"₹{value:g}"


def reformat_amounts(text: str) -> str | None:
    """'Rs. 2,50,000' as '₹2.5 lakh': the same figure, written the way a script says it."""
    changed = _RUPEE_AMOUNT.sub(lambda m: to_indian_rupees(float(m[1].replace(",", ""))), text)
    # And the other way: "Rs.2.50 lakh" in the source, "₹250000" in the claim.
    changed = _RUPEE_IN_UNITS.sub(lambda m: f"₹{float(m[1]) * _MULTIPLIER[m[2].lower()[:4]]:.0f}", changed)
    return changed if changed != text else None


def translate_numbers(text: str) -> str:
    """Stand-in for a Hindi translation that keeps every figure: Devanagari digits, लाख, month names."""
    text = _RUPEE_AMOUNT.sub(lambda m: f"{to_indian_rupees(float(m[1].replace(',', '')))[1:]} रुपये", text)
    text = re.sub(r"\blakhs?\b", "लाख", text, flags=re.I)

    def month(m: re.Match) -> str:
        day, mon, year = int(m[1]), int(m[2]), m[3]
        return f"{day} {_HINDI_MONTHS[mon - 1]} {year}" if 1 <= mon <= 12 and 1 <= day <= 31 else m[0]

    text = _NUMERIC_DATE.sub(month, text)
    return "इस योजना के अनुसार, " + text.translate(_DEVANAGARI_DIGITS)


# ---------------------------------------------------------------- running the cases


def run_claim(case: Case, claim: str, quote: str, cited: list[CitedClause], **kw) -> Case:
    case.reason = check_claim(claim, quote, cited, **kw)
    case.caught = case.reason is not None
    case.detail.setdefault("claim", claim)
    return case


def claim_cases(facts: list[Fact], clauses: list[dict], rng: random.Random) -> list[Case]:
    by_doc: dict[str, list[dict]] = defaultdict(list)
    for clause in clauses:
        by_doc[clause["doc"]].append(clause)
    docs = sorted(by_doc)
    cases: list[Case] = []
    for fact in facts:
        own = cite(fact.clause)
        add = lambda kind, expect, *a, **kw: cases.append(  # noqa: E731
            run_claim(Case("claims", kind, expect, fact.doc), *a, **kw)
        )
        add("correct", "pass", fact.claim, fact.quote, own)

        reformatted = reformat_amounts(fact.claim)
        if reformatted:
            add("correct_figure_reformatted", "pass", reformatted, fact.quote, own)

        altered = alter_figure(fact.claim, rng)
        if altered:
            add("claim_figure_changed", "reject", altered[0], fact.quote, own)
            cases[-1].detail["style"] = altered[1]

        altered_quote = alter_figure(fact.quote, rng)
        if altered_quote:
            add(
                "quote_and_claim_figure_changed", "reject",
                f"As per the guidelines, {altered_quote[0]}", altered_quote[0], own,
            )  # fmt: skip
            cases[-1].detail["style"] = altered_quote[1]

        add("invented_figure", "reject", invent_figure(fact, rng), fact.quote, own)

        # "Rs. 2.50 lakh" said as "Rs. 2.50": the figure survives, the amount is 100,000 times wrong.
        unitless = re.sub(r"(?<=\d)\s*(?:lakhs?|lacs?|crores?)\b", "", fact.claim, count=1, flags=re.I)
        # Not filtered with the parser: whether it sees the change is what is being tested.
        if unitless != fact.claim:
            add("amount_unit_dropped", "reject", unitless, fact.quote, own)

        others = [c for c in by_doc[fact.doc] if normalize(fact.quote) not in c["norm_text"]]
        if others:
            add("wrong_clause_cited", "reject", fact.claim, fact.quote, cite(rng.choice(others)))

        other_doc = rng.choice([d for d in docs if d != fact.doc])
        # Boilerplate repeats across schemes, so a clause that really holds the quote is not wrong.
        elsewhere = [c for c in by_doc[other_doc] if normalize(fact.quote) not in c["norm_text"]]
        add("clause_from_other_document", "reject", fact.claim, fact.quote, cite(rng.choice(elsewhere)))

        loose = paraphrase(fact.quote, rng)
        if loose and normalize(loose[0]) not in fact.clause["norm_text"]:
            add("quote_paraphrased", "reject", f"As per the guidelines, {loose[0]}", loose[0], own)
            cases[-1].detail["style"] = loose[1]

        # Same figures, opposite meaning: no string or number check can see this. It is listed so
        # the boundary is visible, and is left to the LLM entailment step.
        add("meaning_reversed_same_figures", "entailment", f"It is not the case that {fact.quote}", fact.quote, own)
    return cases


def ocr_cases(facts: list[Fact], rng: random.Random) -> list[Case]:
    cases = []
    for rate in OCR_NOISE_RATES:
        for fact in facts:
            noisy = normalize(ocr_noise(fact.clause["text"], rate, rng))
            cited = [CitedClause(noisy, "ocr")]
            tag = f"@{int(rate * 100)}%"
            case = run_claim(Case("ocr", f"correct{tag}", "pass", fact.doc), fact.claim, fact.quote, cited)
            if case.caught:
                fuzzy = partial_ratio(_comparable(normalize(fact.quote)), _comparable(noisy))
                case.detail["cause"] = "wording_below_threshold" if fuzzy < OCR_MATCH_THRESHOLD else "figure_misread"
            cases.append(case)
            altered = alter_figure(fact.quote, rng)
            if not altered:
                continue
            case = run_claim(
                Case("ocr", f"quote_and_claim_figure_changed{tag}", "reject", fact.doc),
                f"As per the guidelines, {altered[0]}", altered[0], cited,
            )  # fmt: skip
            # What a fuzzy match alone would have done, without the exact-figure rule.
            case.detail["fuzzy_only_accepts"] = (
                partial_ratio(_comparable(normalize(altered[0])), _comparable(noisy)) >= OCR_MATCH_THRESHOLD
            )
            if not case.caught:
                # Figures are compared as a set on this path, so a figure from elsewhere in the
                # clause passes. Entailment has to catch it.
                case.detail["cause"] = "figure_found_elsewhere_in_clause"
            cases.append(case)
    return cases


def translation_cases(facts: list[Fact], rng: random.Random) -> list[Case]:
    cases = []
    for fact in facts:
        source = fact.quote
        faithful = translate_numbers(source)
        case = Case("translation", "figures_kept", "pass", fact.doc, detail={"translated": faithful})
        case.caught = not numbers_match(source, faithful)
        cases.append(case)

        altered = alter_figure(source, rng)
        if altered:
            wrong = translate_numbers(altered[0])
            case = Case("translation", "figure_changed", "reject", fact.doc, detail={"translated": wrong})
            case.caught = not numbers_match(source, wrong)
            cases.append(case)

        spans = list(_SPAN.finditer(source))
        span = rng.choice(spans)
        dropped = source[: span.start()] + source[span.end() :]
        # "2 years (Two years)" still states the figure once the digit goes, by design of the guard.
        if _changed(source, dropped) and not _SPELLED.search(source):
            wrong = translate_numbers(dropped)
            case = Case("translation", "figure_dropped", "reject", fact.doc, detail={"translated": wrong})
            case.caught = not numbers_match(source, wrong)
            cases.append(case)
    return cases


# ---------------------------------------------------------------- reporting


def summarise(cases: list[Case], facts: list[Fact], clauses: list[dict]) -> dict:
    kinds: dict[tuple[str, str, str], list[Case]] = defaultdict(list)
    for case in cases:
        kinds[(case.group, case.kind, case.expect)].append(case)

    def rate(selected: list[Case], want_caught: bool) -> dict:
        hits = sum(1 for c in selected if c.caught == want_caught)
        return {"n": len(selected), "hits": hits, "rate": round(hits / len(selected), 4) if selected else None}

    rows = []
    for (group, kind, expect), selected in sorted(kinds.items()):
        row = {"group": group, "kind": kind, "expect": expect, "n": len(selected)}
        row["caught"] = sum(c.caught for c in selected)
        row["reasons"] = dict(Counter(c.reason for c in selected if c.reason))
        styles = Counter(c.detail.get("style") for c in selected if c.detail.get("style"))
        if styles:
            row["styles"] = dict(styles)
        causes = Counter(c.detail.get("cause") for c in selected if c.detail.get("cause"))
        if causes:
            row["causes"] = dict(causes)
        fuzzy = [c for c in selected if "fuzzy_only_accepts" in c.detail]
        if fuzzy:
            row["fuzzy_only_would_accept"] = sum(c.detail["fuzzy_only_accepts"] for c in fuzzy)
        row["examples_wrong"] = [
            c.detail for c in selected if c.caught != (expect == "reject")
        ][:3] if expect != "entailment" else []
        rows.append(row)

    def headline(group: str) -> dict:
        selected = [c for c in cases if c.group == group]
        return {
            "errors_caught": rate([c for c in selected if c.expect == "reject"], True),
            "correct_wrongly_rejected": rate([c for c in selected if c.expect == "pass"], True),
        }

    return {
        "seed": SEED,
        "corpus": {
            "documents": len({c["doc"] for c in clauses}),
            "clauses": len(clauses),
            "facts": len(facts),
            "facts_per_document": dict(Counter(f.doc for f in facts)),
        },
        "headline": {group: headline(group) for group in ("claims", "ocr", "translation")},
        "left_to_entailment": rate([c for c in cases if c.expect == "entailment"], True),
        "by_kind": rows,
    }


def markdown(summary: dict) -> str:
    def pct(block: dict) -> str:
        return f"{block['hits']:,} / {block['n']:,} ({block['rate']:.2%})"

    corpus = summary["corpus"]
    lines = [
        "# Fault injection results",
        "",
        f"{corpus['facts']:,} correct claims built from {corpus['clauses']:,} clauses of "
        f"{corpus['documents']} real government PDFs, each then broken in one labelled way. "
        f"Decided by the backend's own `check_claim()` and `numbers_match()`. Seed {summary['seed']}.",
        "",
        "| Check | Injected errors caught | Correct items wrongly rejected |",
        "|---|---|---|",
    ]
    names = {"claims": "Citation and figure checks", "ocr": "Same, on OCR-noised clauses", "translation": "Translation number guard"}
    for group, block in summary["headline"].items():
        lines.append(f"| {names[group]} | {pct(block['errors_caught'])} | {pct(block['correct_wrongly_rejected'])} |")
    left = summary["left_to_entailment"]
    lines += [
        "",
        f"Meaning reversed with the same figures: code checks flagged {pct(left)}. "
        "These are left to the LLM entailment step and are not counted above.",
        "",
        "| Group | Kind | Expected | n | Flagged | Reasons |",
        "|---|---|---|---|---|---|",
    ]
    for row in summary["by_kind"]:
        reasons = ", ".join(f"{k} {v}" for k, v in sorted({**row["reasons"], **row.get("causes", {})}.items()))
        extra = f" (fuzzy match alone would accept {row['fuzzy_only_would_accept']})" if "fuzzy_only_would_accept" in row else ""
        lines.append(
            f"| {row['group']} | {row['kind']} | {row['expect']} | {row['n']:,} | {row['caught']:,}{extra} | {reasons} |"
        )
    return "\n".join(lines) + "\n"


def evaluate(corpus: Path = CORPUS, seed: int = SEED, limit: int | None = None) -> dict:
    rng = random.Random(seed)
    clauses = load_corpus(corpus)
    facts = facts_from(clauses)
    if limit:
        facts = rng.sample(facts, min(limit, len(facts)))
    cases = claim_cases(facts, clauses, rng) + ocr_cases(facts, rng) + translation_cases(facts, rng)
    return summarise(cases, facts, clauses)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, help="Use only this many facts")
    args = parser.parse_args()
    summary = evaluate(limit=args.limit)
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "mutation.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    report = markdown(summary)
    (RESULTS / "mutation.md").write_text(report, encoding="utf-8")
    print(report)


if __name__ == "__main__":
    main()
