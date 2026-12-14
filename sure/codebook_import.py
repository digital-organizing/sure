"""Create a questionnaire from a workbook in the layout of the AHS codebook.

The workbook (e.g. `SURE_Questions_in_all_languages_2027-01-01.xlsx`) has one sheet
"Variables" that describes several variants of the client questionnaire side by side:

- row 1: "Section", "Item", "Code", "Format", "Specials" and a column per language
  (EN, DE, …), each followed by a "Label" column
- row 2: the names of the variants above their number columns (VCT, OutreachMSM, …)
- a section row has a number in a variant's column ("1") and the title as text
- a question row has a number ("1_01", "n/a" when the variant does not ask it), an
  item (the question code), a format and specials
- the option rows below a question have a code, specials and the option text

The number of a question decides its section and position in a variant, so a
question can sit in different sections in different variants.

Specials of a question: "Extra" (opt-in for centres in every variant) and
"Conditional: …", which becomes the options or list entries the question is shown
for. "(extra)" after the number of a variant makes the question opt-in in that
variant only, "(not extra)" leaves a variant out. Specials of an option: "Allow
text" and "Exclusive".

The label column of a question, section or option is what the consultant sees (an
option's `text_for_consultant`).

A row with "CONSULTANT" in every variant column starts the consultant questions;
their texts are in the label columns. "Tags" are the visit's tags and not imported.
Without such rows, consultant questions can be copied from an existing
questionnaire.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

import openpyxl
from django.conf import settings
from django.db import transaction

from sure.models import (
    ClientOption,
    ClientQuestion,
    ConsultantQuestion,
    QuestionFormats,
    Questionnaire,
)

ABSENT = {"", "n/a", "-"}
#: "(extra)" or "(not extra)" after the number of a variant
EXTRA_MARK = re.compile(r"\(\s*(?P<not>not\s+)?extra\s*\)", re.IGNORECASE)
#: The row that starts the consultant questions has this in every variant column
CONSULTANT_MARK = "consultant"
TAGS_FORMAT = "tags"
LONG_TEXT_FORMAT = "long text field"
LIST_FORMAT = "single selection from list"
#: Input masks of the frontend (PrimeVue InputMask, 9 = a digit), stored as `validation`
NUMBER_FORMATS = {"four-digit number": "9999", "five-digit number": "99999"}
CHOICE_FORMATS = {
    "single choice": (
        QuestionFormats.SINGLE_CHOICE,
        QuestionFormats.SINGLE_CHOICE_WITH_TEXT,
    ),
    "multiple choice": (
        QuestionFormats.MULTIPLE_CHOICE,
        QuestionFormats.MULTIPLE_CHOICE_WITH_TEXT,
    ),
}
CONDITION = re.compile(r"^(?P<code>[A-Za-z0-9_]+)\s*(?P<op>=|≠|≥)\s*(?P<values>.+)$")


class CodebookImportError(Exception):
    def __init__(self, problems: list[str]):
        super().__init__("\n".join(problems))
        self.problems = problems


@dataclass
class Texts:
    """A text and a label per language code."""

    text: dict[str, str] = field(default_factory=dict)
    label: dict[str, str] = field(default_factory=dict)

    @property
    def en(self) -> str:
        return self.text.get("en", "")


@dataclass
class OptionSpec:
    code: str
    texts: Texts
    allow_text: bool
    exclusive: bool


@dataclass
class QuestionSpec:
    row: int
    code: str
    answer_format: str
    specials: str
    texts: Texts
    #: Number per variant, e.g. {"VCT": "2_01"}; with "(extra)" removed
    numbers: dict[str, str]
    #: Variants in which centres opt in to the question
    extra: set[str]
    #: A consultant question; its texts come from the label columns
    consultant: bool = False
    options: list[OptionSpec] = field(default_factory=list)


@dataclass
class SectionSpec:
    row: int
    numbers: dict[str, str]
    texts: Texts


@dataclass
class Codebook:
    variants: list[str]
    sections: list[SectionSpec]
    questions: list[QuestionSpec]


def _cell(value) -> str:
    """The text of a cell without invisible format characters (e.g. U+2064, which
    texts copied from the app carry); non-breaking spaces stay."""
    if value is None:
        return ""
    text = "".join(ch for ch in str(value) if unicodedata.category(ch) != "Cf")
    return text.strip()


def _number(value) -> str:
    """The number in a variant column, "" when the variant does not have it."""
    text = _cell(value)
    if text.lower() in ABSENT:
        return ""
    return EXTRA_MARK.sub("", text).strip()


def _extra_variants(
    row, variants: list[str], numbers: dict[str, str], specials: str
) -> set[str]:
    """Variants in which a question is opt-in for centres: those marked "(extra)";
    without such a mark, all of them when the specials say "Extra", except those
    marked "(not extra)"."""
    marks = {}
    for index, name in enumerate(variants):
        match = EXTRA_MARK.search(_cell(row[index]))
        if match:
            marks[name] = not match["not"]
    if any(marks.values()):
        return {name for name, extra in marks.items() if extra}
    if specials.lower().startswith("extra"):
        return {name for name in numbers if marks.get(name, True)}
    return set()


def read_codebook(file) -> Codebook:
    """Read the "Variables" sheet of a workbook in the codebook layout."""
    workbook = openpyxl.load_workbook(file, read_only=True, data_only=True)
    rows = [list(row) for row in workbook["Variables"].iter_rows(values_only=True)]
    header = [_cell(value) for value in rows[0]]
    second = [_cell(value) for value in rows[1]]
    problems = []

    def column(name: str) -> int:
        if name not in header:
            problems.append(f"Column '{name}' is missing in the first row")
            return -1
        return header.index(name)

    item, code, fmt, specials = (
        column(name) for name in ("Item", "Code", "Format", "Specials")
    )
    languages = {
        lang: header.index(lang.upper())
        for lang, _ in settings.LANGUAGES
        if lang.upper() in header
    }
    if "en" not in languages:
        problems.append("Column 'EN' is missing in the first row")
    variants = [name for name in second[: max(item, 0)] if name]
    if not variants:
        problems.append("No variant names in the second row")
    if problems:
        raise CodebookImportError(problems)

    def texts(row) -> Texts:
        return Texts(
            text={lang: _cell(row[col]) for lang, col in languages.items()},
            label={
                lang: _cell(row[col + 1]) if col + 1 < len(row) else ""
                for lang, col in languages.items()
            },
        )

    def consultant_texts(row) -> Texts:
        # Consultant questions have their text in the label ("Text for consultant")
        return Texts(text=texts(row).label, label={})

    sections: list[SectionSpec] = []
    questions: list[QuestionSpec] = []
    consultant = False
    for index, row in enumerate(rows[2:], start=3):
        row = row + [None] * (len(header) - len(row))
        variant_cells = [_cell(row[i]).lower() for i in range(len(variants))]
        if (
            not _cell(row[item])
            and variant_cells
            and all(cell == CONSULTANT_MARK for cell in variant_cells)
        ):
            consultant = True
            continue
        numbers = {name: _number(row[i]) for i, name in enumerate(variants)}
        numbers = {name: number for name, number in numbers.items() if number}
        row_texts = consultant_texts(row) if consultant else texts(row)
        if _cell(row[item]):
            questions.append(
                QuestionSpec(
                    row=index,
                    code=_cell(row[item]),
                    answer_format=_cell(row[fmt]),
                    specials=_cell(row[specials]),
                    texts=row_texts,
                    numbers=numbers,
                    extra=_extra_variants(row, variants, numbers, _cell(row[specials])),
                    consultant=consultant,
                )
            )
        elif _cell(row[code]):
            if not questions:
                problems.append(f"Row {index}: option before the first question")
                continue
            option_specials = _cell(row[specials]).lower()
            questions[-1].options.append(
                OptionSpec(
                    code=_cell(row[code]),
                    texts=row_texts,
                    allow_text="allow text" in option_specials,
                    exclusive="exclusive" in option_specials,
                )
            )
        elif numbers and row_texts.en and not consultant:
            sections.append(SectionSpec(row=index, numbers=numbers, texts=row_texts))
    if problems:
        raise CodebookImportError(problems)
    return Codebook(variants=variants, sections=sections, questions=questions)


def _norm(text: str) -> str:
    text = text.lower().replace("’", "'").replace("‘", "'")
    return re.sub(r"[\s\"“”„.]+", " ", text).strip()


#: The codes that mean the same in every question ("Fixed Codes" in the workbook),
#: by their text there; conditions may name them so after an option was reworded.
FIXED_CODES = {
    "other": "96",
    "i don't want to say": "97",
    "i'm not sure": "98",
    "missing": "99",
}


def _option_codes(question: QuestionSpec, value: str) -> list[str]:
    """Codes of the options a value of a condition names, by text, or by the text
    of a fixed code."""
    wanted = _norm(value)
    exact = [o.code for o in question.options if _norm(o.texts.en) == wanted]
    if exact:
        return exact
    starting = [
        o.code for o in question.options if _norm(o.texts.en).startswith(wanted)
    ]
    if starting:
        return starting
    fixed = FIXED_CODES.get(wanted)
    return [o.code for o in question.options if o.code == fixed]


@dataclass
class Clause:
    """One part of a condition: the answer to `dependency` selects one of `codes`
    or chose one of `entries` of its list; with `negate`, neither."""

    dependency: str
    codes: list[str] = field(default_factory=list)
    entries: list[str] = field(default_factory=list)
    negate: bool = False

    def __str__(self) -> str:
        return f"{self.dependency} {'≠' if self.negate else '='} " + ", ".join(
            self.codes + self.entries
        )


def _parse_clause(
    expression: str, questions: dict[str, QuestionSpec], list_entries: list[str]
) -> Clause | str:
    match = CONDITION.match(expression.strip())
    if not match:
        return f"has an unknown form ({expression})"
    dependency = questions.get(match["code"])
    if dependency is None:
        return f"refers to {match['code']}, which comes later or is not asked"
    values, _, excluded = match["values"].partition(" BUT ≠ ")
    names = [value.strip() for value in re.split(r"\s+OR\s+", values)]

    if dependency.answer_format.lower().startswith(LIST_FORMAT):
        if match["op"] == "≥" or excluded:
            return f"compares the list of {dependency.code} in a way only = and ≠ can"
        unknown = [name for name in names if name not in list_entries]
        if unknown:
            return f"names {', '.join(unknown)}, which is not in the list"
        return Clause(dependency.code, entries=names, negate=match["op"] == "≠")

    codes: list[str] = []
    if match["op"] == "≥":
        if not values.strip().isdigit():
            return f"compares with '{values}', which is not a number"
        codes = [
            o.code
            for o in dependency.options
            if o.code.isdigit() and int(o.code) >= int(values)
        ]
    else:
        named: list[str] = []
        for value in names:
            found = _option_codes(dependency, value)
            if len(found) != 1:
                return f"names '{value}', which matches {len(found)} options of {dependency.code}"
            named += found
        codes = (
            named
            if match["op"] == "="
            else [o.code for o in dependency.options if o.code not in named]
        )
    if excluded:
        found = _option_codes(dependency, excluded)
        if len(found) != 1:
            return f"excludes '{excluded}', which matches {len(found)} options"
        codes = [c for c in codes if c not in found]
    if not codes:
        return "leaves no option to show the question for"
    return Clause(dependency.code, codes=codes)


def parse_condition(
    specials: str,
    questions: dict[str, QuestionSpec],
    list_entries: list[str] | None = None,
) -> list[Clause] | str:
    """The clauses of a "Conditional: …" special, all of which must hold, or the
    reason it cannot be read. Values are option texts, or entries of a list (e.g.
    countries) in English."""
    expression = specials.split(":", 1)[1].strip()
    clauses = []
    for part in re.split(r"\s+AND\s+", expression):
        clause = _parse_clause(part, questions, list_entries or [])
        if isinstance(clause, str):
            return clause
        clauses.append(clause)
    return clauses


def _position(number: str) -> tuple[str, int]:
    section, _, position = number.partition("_")
    return section.strip(), int(position) if position.isdigit() else 0


def _translated(prefix: str, texts: dict[str, str]) -> dict[str, str]:
    return {f"{prefix}_{lang}": text for lang, text in texts.items()}


def import_variant(
    codebook: Codebook,
    variant: str,
    name: str,
    list_source: ClientOption | None = None,
    consultant_source: Questionnaire | None = None,
    location_ids: list[int] | None = None,
    commit: bool = False,
) -> list[str]:
    """Create the questionnaire `name` from a variant of the codebook.

    Returns the report; raises CodebookImportError when the variant cannot be
    imported. Without `commit`, everything is rolled back."""
    if variant not in codebook.variants:
        raise CodebookImportError(
            [
                f"Variant '{variant}' is not in the sheet ({', '.join(codebook.variants)})"
            ]
        )
    if Questionnaire.objects.filter(name=name).exists():
        raise CodebookImportError([f"A questionnaire '{name}' exists already"])

    sections = {
        s.numbers[variant]: s for s in codebook.sections if variant in s.numbers
    }
    questions = [
        q for q in codebook.questions if variant in q.numbers and not q.consultant
    ]
    consultant_questions = [
        q for q in codebook.questions if variant in q.numbers and q.consultant
    ]
    problems = []
    for question in consultant_questions:
        fmt = question.answer_format.lower()
        if fmt in CHOICE_FORMATS and not question.options:
            problems.append(f"Row {question.row}: {question.code} has no options")
        elif fmt not in CHOICE_FORMATS and fmt not in (LONG_TEXT_FORMAT, TAGS_FORMAT):
            problems.append(
                f"Row {question.row}: consultant question {question.code} has the "
                f"unknown format '{question.answer_format}'"
            )
    for question in questions:
        section_number, _ = _position(question.numbers[variant])
        if section_number not in sections:
            problems.append(
                f"Row {question.row}: {question.code} has number "
                f"{question.numbers[variant]}, but there is no section {section_number}"
            )
        fmt = question.answer_format.lower()
        if fmt.startswith(LIST_FORMAT):
            if list_source is None:
                problems.append(
                    f"Row {question.row}: {question.code} is a list, which needs an "
                    "existing option with the list to copy"
                )
        elif fmt not in NUMBER_FORMATS and fmt not in CHOICE_FORMATS:
            problems.append(
                f"Row {question.row}: {question.code} has the unknown format "
                f"'{question.answer_format}'"
            )
        elif fmt in CHOICE_FORMATS and not question.options:
            problems.append(f"Row {question.row}: {question.code} has no options")
    codes = [q.code for q in questions + consultant_questions]
    for code in sorted({c for c in codes if codes.count(c) > 1}):
        problems.append(f"{code} is asked twice in {variant}")
    if problems:
        raise CodebookImportError(problems)

    report = [f"Questionnaire '{name}' from variant {variant}:"]
    with transaction.atomic():
        questionnaire = Questionnaire.objects.create(
            name=name,
            order=(
                Questionnaire.objects.order_by("-order").first()
                or Questionnaire(order=0)
            ).order
            + 1,
        )
        created_sections = {}
        for order, number in enumerate(
            sorted(sections, key=lambda n: int(n) if n.isdigit() else 0)
        ):
            spec = sections[number]
            titles, descriptions = {}, {}
            for lang, text in spec.texts.text.items():
                title, _, description = text.partition("\n")
                titles[lang], descriptions[lang] = title.strip(), description.strip()
            created_sections[number] = questionnaire.sections.create(
                order=order,
                **_translated("title", titles),
                **_translated("description", descriptions),
                **_translated("label", spec.texts.label),
            )
            report.append(f"  section {number}: {spec.texts.en.splitlines()[0]}")

        by_code: dict[str, QuestionSpec] = {}
        created: dict[str, ClientQuestion] = {}
        warnings = []

        def number_key(spec: QuestionSpec) -> tuple[int, int]:
            section_number, position = _position(spec.numbers[variant])
            return int(section_number) if section_number.isdigit() else 0, position

        for spec in sorted(questions, key=number_key):
            section_number, position = _position(spec.numbers[variant])
            if spec.answer_format.lower() == "single choice":
                if any(option.exclusive for option in spec.options):
                    warnings.append(
                        f"WARNING: {spec.code} is a single choice with an "
                        "'Exclusive' option, which only means something in a "
                        "multiple choice"
                    )
                if "multiple answers possible" in spec.texts.en.lower():
                    warnings.append(
                        f"WARNING: {spec.code} is a single choice, but its text says "
                        "'Multiple answers possible'"
                    )
            question = _create_question(
                spec, created_sections[section_number], position, variant, list_source
            )
            created[spec.code] = question
            by_code[spec.code] = spec
            line = f"  {spec.numbers[variant]} {spec.code} ({question.format}"
            if question.validation:
                line += f", {question.validation}"
            line += f", {question.options.count()} options"
            if question.extra_for_centers:
                line += ", opt-in for centres"
            report.append(line + ")")

        # Conditions after all questions, they refer to questions by code
        for spec in questions:
            if not spec.specials.lower().startswith("conditional"):
                continue
            list_entries = (
                list(getattr(list_source, "choices_en", None) or [])
                if list_source
                else []
            )
            clauses = parse_condition(spec.specials, by_code, list_entries)
            if isinstance(clauses, str):
                warnings.append(
                    f"WARNING: {spec.code} is shown to everyone, its condition "
                    f"{clauses}: {spec.specials}"
                )
                continue
            question = created[spec.code]
            if len(clauses) == 1 and not clauses[0].entries:
                # One condition on options, as the admin edits it
                question.show_for_options.set(
                    created[clauses[0].dependency].options.filter(
                        code__in=clauses[0].codes
                    )
                )
            else:
                for clause in clauses:
                    condition = question.conditions.create(
                        depends_on=created[clause.dependency],
                        negate=clause.negate,
                        entries=clause.entries,
                    )
                    condition.options.set(
                        created[clause.dependency].options.filter(code__in=clause.codes)
                    )
            report.append(
                f"  {spec.code} shown for {' AND '.join(str(c) for c in clauses)}"
            )

        if consultant_questions:
            for order, spec in enumerate(consultant_questions):
                if spec.answer_format.lower() == TAGS_FORMAT:
                    report.append(
                        f"  consultant {spec.code}: tags are the visit's tags, "
                        "not a question"
                    )
                    continue
                question = _create_consultant_question(spec, questionnaire, order)
                report.append(
                    f"  consultant {spec.code} ({question.format}, "
                    f"{question.options.count()} options)"
                )
            if consultant_source is not None:
                report.append(
                    f"  consultant questions from the workbook, not copied from "
                    f"'{consultant_source.name}'"
                )
        elif consultant_source is not None:
            copied = _copy_consultant_questions(consultant_source, questionnaire)
            report.append(
                f"  {copied} consultant questions copied from '{consultant_source.name}'"
            )
        if location_ids:
            questionnaire.locations.add(*location_ids)
            report.append(
                "  enabled for "
                + ", ".join(questionnaire.locations.values_list("name", flat=True))
            )

        report += warnings
        report.append("Saved." if commit else "Dry run, nothing was saved.")
        if not commit:
            transaction.set_rollback(True)
    return report


def _create_question(
    spec: QuestionSpec,
    section,
    order: int,
    variant: str,
    list_source: ClientOption | None,
) -> ClientQuestion:
    fmt = spec.answer_format.lower()
    validation = NUMBER_FORMATS.get(fmt, "")
    if fmt in CHOICE_FORMATS:
        plain, with_text = CHOICE_FORMATS[fmt]
        answer_format = with_text if any(o.allow_text for o in spec.options) else plain
    elif validation:
        answer_format = QuestionFormats.OPEN_TEXT
    else:  # a list, e.g. of countries
        answer_format = QuestionFormats.SINGLE_CHOICE

    question = section.client_questions.create(
        code=spec.code,
        format=answer_format,
        validation=validation,
        order=order,
        extra_for_centers=variant in spec.extra,
        **_translated("question_text", spec.texts.text),
        **_translated("label", spec.texts.label),
    )
    if validation:
        # Open text is stored as the text of option 1
        question.options.create(code="1", text="", allow_text=True, order=0)
    elif answer_format == QuestionFormats.SINGLE_CHOICE and fmt.startswith(LIST_FORMAT):
        languages = [lang for lang, _ in settings.LANGUAGES]
        question.options.create(
            code="1",
            order=0,
            **{
                f"text_{lang}": getattr(list_source, f"text_{lang}")
                for lang in languages
            },
            **{
                f"choices_{lang}": list(getattr(list_source, f"choices_{lang}") or [])
                for lang in languages
            },
        )
    for order_index, option in enumerate(spec.options):
        question.options.create(
            code=option.code,
            order=order_index,
            allow_text=option.allow_text,
            exclusive=option.exclusive,
            **_translated("text", option.texts.text),
            # The label column of an option is what the consultant sees
            **_translated("text_for_consultant", option.texts.label),
        )
    return question


def _create_consultant_question(
    spec: QuestionSpec, questionnaire: Questionnaire, order: int
) -> ConsultantQuestion:
    fmt = spec.answer_format.lower()
    if fmt == LONG_TEXT_FORMAT:
        answer_format = QuestionFormats.LONG_TEXT
    else:
        plain, with_text = CHOICE_FORMATS[fmt]
        answer_format = with_text if any(o.allow_text for o in spec.options) else plain
    question = questionnaire.consultant_questions.create(
        code=spec.code,
        format=answer_format,
        order=order,
        **_translated("question_text", spec.texts.text),
    )
    if fmt == LONG_TEXT_FORMAT:
        # Text is stored as the text of option 1, as for open text
        question.options.create(code="1", text="", allow_text=True, order=0)
    for order_index, option in enumerate(spec.options):
        question.options.create(
            code=option.code,
            order=order_index,
            allow_text=option.allow_text,
            exclusive=option.exclusive,
            **_translated("text", option.texts.text),
        )
    return question


def _copy_consultant_questions(source: Questionnaire, target: Questionnaire) -> int:
    languages = [lang for lang, _ in settings.LANGUAGES]
    question_fields = [
        "code",
        "format",
        "copy_paste",
        "use_textarea",
        "order",
        "validation",
        "optional_for_centers",
        "extra_for_centers",
    ] + [f"{name}_{lang}" for name in ("question_text", "label") for lang in languages]
    option_fields = ["code", "allow_text", "exclusive", "order"] + [
        f"{name}_{lang}" for name in ("text", "choices") for lang in languages
    ]
    copied = 0
    for question in ConsultantQuestion.objects.filter(
        questionnaire=source, archived=False
    ).prefetch_related("options"):
        new = target.consultant_questions.create(
            **{name: getattr(question, name) for name in question_fields}
        )
        for option in question.options.all():
            new.options.create(
                **{name: getattr(option, name) for name in option_fields}
            )
        copied += 1
    return copied
