"""Recode questionnaires so the data matches a codebook.

The changes are listed in an Excel sheet: every question with its new code and
every option and answer code with its new code, so AHS can confirm them before
they are applied. Question codes, option codes, the stored answers and the
report fields that refer to them are changed together.

A question whose wording changed during the year can be split: its answers from
before the change move to an archived copy with its own code, so the export
keeps the two versions apart.
"""

import datetime as dt
import io
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

import openpyxl
import xlsxwriter
from django.db import transaction
from django.utils import timezone

from sure.models import (
    ClientAnswer,
    ClientOption,
    ClientQuestion,
    ConsultantAnswer,
    ConsultantOption,
    ConsultantQuestion,
    Questionnaire,
    ReportField,
    ReportSource,
)
from sure.reminder import REMINDER_QUESTION_LABEL
from sure.report_forms import GENDER_QUESTION, SEX_QUESTION

CLIENT = "Client"
CONSULTANT = "Consultant"
PARTS = {
    CLIENT: (ClientQuestion, ClientOption, ClientAnswer),
    CONSULTANT: (ConsultantQuestion, ConsultantOption, ConsultantAnswer),
}
REPORT_SOURCES = {
    ReportSource.CLIENT_ANSWER: CLIENT,
    ReportSource.CONSULTANT_ANSWER: CONSULTANT,
}

#: Question codes the application looks up by name, they have to exist after a remap.
REFERENCED_CODES = {
    CLIENT: {
        GENDER_QUESTION: "sure/report_forms.py",
        SEX_QUESTION: "sure/report_forms.py",
        "BIRTHYEAR": "frontend/src/components/LabComponent.vue",
    },
    CONSULTANT: {REMINDER_QUESTION_LABEL: "sure/reminder.py"},
}

OPTION = "Option"
REMOVED = "Removed, only in answers"

QUESTION_COLUMNS = [
    "Questionnaire ID",
    "Questionnaire",
    "Part",
    "Code",
    "New code",
    "Split at",
    "Code before split",
    "Question text",
    "Stored answers",
    "Note",
]
OPTION_COLUMNS = [
    "Questionnaire ID",
    "Questionnaire",
    "Part",
    "Question",
    "Code",
    "New code",
    "Option text",
    "Status",
    "Stored answers",
    "Note",
]

EXPLANATION = [
    "Recoding of the questionnaires",
    "",
    (
        "Questions: every question with its current code. The new code is what the "
        "question is called in the codebook and in the export."
    ),
    (
        "Split at: answers given before this date and time (Swiss time) are kept "
        "under 'Code before split', for questions whose wording changed during the "
        "year. Later answers use the new code."
    ),
    (
        "Options: every answer code of every question, also codes that are no longer "
        "offered but appear in stored answers (status 'Removed'). The new code is "
        "the code in the codebook, several old codes can get the same new code."
    ),
    "Note: explanations and open questions, it is not applied.",
    (
        "Cells with a change are highlighted. Every row needs a new code, an "
        "unchanged code is the same as the current one."
    ),
]


class RemapError(Exception):
    """The mapping cannot be applied, problems lists every reason."""

    def __init__(self, problems: list[str]):
        super().__init__("\n".join(problems))
        self.problems = problems


@dataclass
class QuestionRow:
    questionnaire_id: int
    questionnaire: str
    part: str
    code: str
    text: str
    answers: int
    new_code: str = ""
    split_at: dt.datetime | None = None
    split_code: str = ""
    note: str = ""


@dataclass
class OptionRow:
    questionnaire_id: int
    questionnaire: str
    part: str
    question: str
    code: str
    text: str
    status: str
    answers: int
    new_code: str = ""
    note: str = ""


@dataclass
class QuestionMap:
    questionnaire_id: int
    part: str
    code: str
    new_code: str
    split_at: dt.datetime | None = None
    split_code: str = ""
    #: old option code -> new option code
    options: dict[str, str] = field(default_factory=dict)

    def changed_options(self) -> frozenset[tuple[str, str]]:
        return frozenset((old, new) for old, new in self.options.items() if old != new)


def questions_of(questionnaire: Questionnaire, part: str):
    if part == CLIENT:
        return ClientQuestion.objects.filter(
            section__questionnaire=questionnaire
        ).order_by("section__order", "order", "pk")
    return ConsultantQuestion.objects.filter(questionnaire=questionnaire).order_by(
        "order", "pk"
    )


def _removed_option_text(option_model, question, code: str) -> str:
    """Text of an option that no longer exists, from its last historical version."""
    record = (
        option_model.history.filter(question_id=question.pk, code=code)
        .order_by("-history_date")
        .first()
    )
    return (record.text_en or record.text) if record else ""


def collect_rows(questionnaires) -> tuple[list[QuestionRow], list[OptionRow]]:
    """Rows of the mapping sheet, every code unchanged."""
    question_rows, option_rows = [], []
    for questionnaire in questionnaires:
        for part, (_, option_model, answer_model) in PARTS.items():
            for question in questions_of(questionnaire, part):
                answer_codes = Counter()
                answers = answer_model.objects.filter(question=question)
                for choices in answers.values_list("choices", flat=True).iterator():
                    answer_codes.update(str(choice) for choice in choices)
                question_rows.append(
                    QuestionRow(
                        questionnaire.pk,
                        questionnaire.name,
                        part,
                        question.code,
                        question.question_text_en or question.question_text,
                        answers.count(),
                        new_code=question.code,
                    )
                )
                options = question.options.order_by("order", "pk")
                codes = [option.code for option in options]
                for option in options:
                    option_rows.append(
                        OptionRow(
                            questionnaire.pk,
                            questionnaire.name,
                            part,
                            question.code,
                            option.code,
                            option.text_en or option.text,
                            OPTION,
                            answer_codes[option.code],
                            new_code=option.code,
                        )
                    )
                for code in sorted(set(answer_codes) - set(codes), key=int):
                    option_rows.append(
                        OptionRow(
                            questionnaire.pk,
                            questionnaire.name,
                            part,
                            question.code,
                            code,
                            _removed_option_text(option_model, question, code),
                            REMOVED,
                            answer_codes[code],
                            new_code=code,
                        )
                    )
    return question_rows, option_rows


def _cell_code(value) -> str:
    """Codes as text, Excel turns them into numbers."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _code_cell(code: str):
    return int(code) if code.isdigit() else code


def write_mapping_workbook(
    question_rows: list[QuestionRow], option_rows: list[OptionRow]
) -> bytes:
    output = io.BytesIO()
    workbook = xlsxwriter.Workbook(output, {"in_memory": True})
    header = workbook.add_format({"bold": True, "bg_color": "#DDDDDD"})
    wrap = workbook.add_format({"text_wrap": True, "valign": "top"})
    changed = workbook.add_format({"bg_color": "#FFEB9C", "bold": True})
    date = workbook.add_format({"num_format": "yyyy-mm-dd hh:mm"})

    explanation = workbook.add_worksheet("Explanation")
    explanation.set_column(0, 0, 120, wrap)
    for index, line in enumerate(EXPLANATION):
        explanation.write(index, 0, line, header if index == 0 else wrap)

    questions = workbook.add_worksheet("Questions")
    questions.write_row(0, 0, QUESTION_COLUMNS, header)
    questions.freeze_panes(1, 4)
    for column, width in enumerate([6, 20, 11, 34, 34, 17, 30, 80, 10, 60]):
        questions.set_column(column, column, width, wrap if column in (7, 9) else None)
    for index, row in enumerate(question_rows, start=1):
        questions.write_row(
            index,
            0,
            [
                row.questionnaire_id,
                row.questionnaire,
                row.part,
                row.code,
                row.new_code,
            ],
        )
        if row.split_at:
            questions.write_datetime(
                index, 5, timezone.localtime(row.split_at).replace(tzinfo=None), date
            )
        questions.write_row(index, 6, [row.split_code, row.text, row.answers, row.note])
    last = len(question_rows)
    questions.conditional_format(
        1, 4, last, 4, {"type": "formula", "criteria": "=$E2<>$D2", "format": changed}
    )
    questions.conditional_format(
        1, 5, last, 6, {"type": "formula", "criteria": '=$G2<>""', "format": changed}
    )
    questions.autofilter(0, 0, last, len(QUESTION_COLUMNS) - 1)

    options = workbook.add_worksheet("Options")
    options.write_row(0, 0, OPTION_COLUMNS, header)
    options.freeze_panes(1, 5)
    for column, width in enumerate([6, 20, 11, 34, 7, 10, 60, 22, 10, 60]):
        options.set_column(column, column, width, wrap if column in (6, 9) else None)
    for index, row in enumerate(option_rows, start=1):
        options.write_row(
            index,
            0,
            [
                row.questionnaire_id,
                row.questionnaire,
                row.part,
                row.question,
                _code_cell(row.code),
                _code_cell(row.new_code),
                row.text,
                row.status,
                row.answers,
                row.note,
            ],
        )
    last = len(option_rows)
    options.conditional_format(
        1,
        5,
        last,
        5,
        {"type": "formula", "criteria": '=$F2&""<>$E2&""', "format": changed},
    )
    options.autofilter(0, 0, last, len(OPTION_COLUMNS) - 1)

    workbook.close()
    return output.getvalue()


def _sheet_rows(sheet, columns: list[str]) -> list[tuple[int, dict]]:
    rows = sheet.iter_rows(values_only=True)
    header = [str(value).strip() if value else "" for value in next(rows, ())]
    missing = [column for column in columns if column not in header]
    if missing:
        raise RemapError(
            [f"Sheet {sheet.title} lacks the columns {', '.join(missing)}"]
        )
    result = []
    for number, values in enumerate(rows, start=2):
        row = dict(zip(header, values))
        if any(row.get(column) not in (None, "") for column in columns):
            result.append((number, row))
    return result


def _split_at(value) -> dt.datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, str):
        value = dt.datetime.fromisoformat(value.strip())
    elif isinstance(value, dt.date) and not isinstance(value, dt.datetime):
        value = dt.datetime.combine(value, dt.time.min)
    if timezone.is_naive(value):
        value = timezone.make_aware(value)
    return value


def read_mapping(file) -> list[QuestionMap]:
    """The mappings of an Excel sheet written by write_mapping_workbook."""
    workbook = openpyxl.load_workbook(file, read_only=True, data_only=True)
    problems = []
    maps: dict[tuple[int, str, str], QuestionMap] = {}
    for number, row in _sheet_rows(workbook["Questions"], QUESTION_COLUMNS):
        try:
            key = (
                int(row["Questionnaire ID"]),
                str(row["Part"]).strip(),
                _cell_code(row["Code"]),
            )
            split_at = _split_at(row["Split at"])
        except (TypeError, ValueError) as error:
            problems.append(f"Questions row {number}: {error}")
            continue
        if key in maps:
            problems.append(f"Questions row {number}: {key[2]} is listed twice")
        maps[key] = QuestionMap(
            *key,
            new_code=_cell_code(row["New code"]),
            split_at=split_at,
            split_code=_cell_code(row["Code before split"]),
        )
    for number, row in _sheet_rows(workbook["Options"], OPTION_COLUMNS):
        try:
            key = (
                int(row["Questionnaire ID"]),
                str(row["Part"]).strip(),
                _cell_code(row["Question"]),
            )
        except (TypeError, ValueError) as error:
            problems.append(f"Options row {number}: {error}")
            continue
        question_map = maps.get(key)
        code = _cell_code(row["Code"])
        if question_map is None:
            problems.append(
                f"Options row {number}: question {key[2]} is not in Questions"
            )
        elif code in question_map.options:
            problems.append(
                f"Options row {number}: code {code} of {key[2]} is listed twice"
            )
        else:
            question_map.options[code] = _cell_code(row["New code"])
    if problems:
        raise RemapError(problems)
    return list(maps.values())


@dataclass
class _Resolved:
    question_map: QuestionMap
    question: ClientQuestion | ConsultantQuestion
    label: str


def _validate(question_maps: list[QuestionMap]) -> list[_Resolved]:
    problems: list[str] = []
    resolved: list[_Resolved] = []
    by_questionnaire: dict[int, list[QuestionMap]] = defaultdict(list)
    for question_map in question_maps:
        if question_map.part not in PARTS:
            problems.append(
                f"{question_map.code}: the part is {question_map.part!r}, "
                f"not {' or '.join(PARTS)}"
            )
        by_questionnaire[question_map.questionnaire_id].append(question_map)

    for questionnaire_id, maps in by_questionnaire.items():
        questionnaire = Questionnaire.objects.filter(pk=questionnaire_id).first()
        if questionnaire is None:
            problems.append(f"There is no questionnaire with ID {questionnaire_id}")
            continue
        final_codes: Counter[str] = Counter()
        for part, (_, _, answer_model) in PARTS.items():
            questions = {
                question.code: question
                for question in questions_of(questionnaire, part)
            }
            listed = {m.code: m for m in maps if m.part == part}
            for code in questions.keys() - listed.keys():
                problems.append(
                    f"{questionnaire.name} / {part}: {code} is missing in the sheet"
                )
            for code, question_map in listed.items():
                label = f"{questionnaire.name} / {part} / {code}"
                question = questions.get(code)
                if question is None:
                    problems.append(f"{label}: there is no such question")
                    continue
                problems += _validate_question(
                    question_map, question, answer_model, label
                )
                final_codes[question_map.new_code] += 1
                if question_map.split_code:
                    final_codes[question_map.split_code] += 1
                resolved.append(_Resolved(question_map, question, label))
        # Client and consultant answers share the columns of the export.
        for code, count in final_codes.items():
            if code and count > 1:
                problems.append(
                    f"{questionnaire.name}: the new code {code} is used {count} times"
                )

    problems += _validate_report_fields(question_maps)
    if problems:
        raise RemapError(problems)
    return resolved


def _validate_question(question_map, question, answer_model, label) -> list[str]:
    problems = []
    if not question_map.new_code:
        problems.append(f"{label}: the new code is empty")
    if bool(question_map.split_at) != bool(question_map.split_code):
        problems.append(
            f"{label}: a split needs both a date and a code before the split"
        )

    option_codes = set(question.options.values_list("code", flat=True))
    answer_codes = set()
    for choices in (
        answer_model.objects.filter(question=question)
        .values_list("choices", flat=True)
        .iterator()
    ):
        answer_codes.update(str(choice) for choice in choices)
    for code in sorted(
        (option_codes | answer_codes) - question_map.options.keys(), key=_sort_key
    ):
        problems.append(f"{label}: code {code} is missing in the sheet")
    for code in sorted(
        question_map.options.keys() - option_codes - answer_codes, key=_sort_key
    ):
        problems.append(f"{label}: code {code} is neither an option nor in an answer")
    for code, new_code in question_map.options.items():
        if not new_code.isdigit():
            problems.append(
                f"{label}: the new code of {code} is not a number ({new_code!r})"
            )
    targets = Counter(
        question_map.options[code]
        for code in option_codes
        if code in question_map.options
    )
    for new_code, count in targets.items():
        if count > 1:
            problems.append(f"{label}: {count} options get the new code {new_code}")
    return problems


def _sort_key(code: str):
    return (0, int(code)) if code.isdigit() else (1, code)


def _final_mappings(question_maps: list[QuestionMap]) -> dict[tuple[str, str], set]:
    """What every question code of every questionnaire becomes, per part."""
    mapped = {(m.questionnaire_id, m.part, m.code): m for m in question_maps}
    result: dict[tuple[str, str], set] = defaultdict(set)
    for part, (question_model, _, _) in PARTS.items():
        questionnaire_field = (
            "section__questionnaire_id" if part == CLIENT else "questionnaire_id"
        )
        for questionnaire_id, code in question_model.objects.values_list(
            questionnaire_field, "code"
        ):
            question_map = mapped.get((questionnaire_id, part, code))
            if question_map is None:
                result[part, code].add((code, frozenset()))
            else:
                result[part, code].add(
                    (question_map.new_code, question_map.changed_options())
                )
    return result


def _validate_report_fields(question_maps: list[QuestionMap]) -> list[str]:
    """Report fields refer to a question code in every questionnaire, all of them
    have to change the same way."""
    final = _final_mappings(question_maps)
    problems = []
    for report_field in ReportField.objects.filter(
        source__in=REPORT_SOURCES
    ).select_related("file"):
        outcomes = final.get(
            (REPORT_SOURCES[report_field.source], report_field.question_code), set()
        )
        if len(outcomes) > 1:
            problems.append(
                f"Report field {report_field.name} ({report_field.file}) refers to "
                f"{report_field.question_code}, which changes differently between questionnaires"
            )
    return problems


def _missing_references(question_maps: list[QuestionMap]) -> list[str]:
    """Codes the application looks up by name that would not exist after the remap."""
    final = _final_mappings(question_maps)
    problems = []
    for part, references in REFERENCED_CODES.items():
        new_codes = {
            new_code
            for (p, _), outcomes in final.items()
            if p == part
            for new_code, _ in outcomes
        }
        for code, where in references.items():
            if code not in new_codes:
                problems.append(
                    f"{where} refers to the {part.lower()} question {code}, which would not exist"
                )
    return problems


def _recode(choices: list[int], texts: list[str], options: dict[str, str]):
    """Recoded choices and their texts, a code that occurs twice is kept once."""
    new_choices, new_texts = [], []
    for index, choice in enumerate(choices):
        new_choice = int(options[str(choice)])
        if new_choice in new_choices:
            continue
        new_choices.append(new_choice)
        new_texts.append(texts[index] if index < len(texts) else "")
    return new_choices, new_texts


def _clone(obj, **overrides):
    values = {
        f.attname: getattr(obj, f.attname)
        for f in obj._meta.fields
        if not f.primary_key
    }
    values.update(overrides)
    return obj.__class__.objects.create(**values)


def _apply_question(resolved: _Resolved, part: str) -> list[str]:
    question_map, question = resolved.question_map, resolved.question
    _, option_model, _ = PARTS[part]
    # ClientAnswer and ConsultantAnswer share the fields used here, ty can't call
    # bulk_update on the union of both managers.
    answer_model: Any = PARTS[part][2]
    lines = []

    # Options first, in two steps, so swapped codes don't clash on the unique code.
    changing = [
        (option, option.code, question_map.options[option.code])
        for option in question.options.all()
        if question_map.options[option.code] != option.code
    ]
    for option, _, _ in changing:
        option_model.objects.filter(pk=option.pk).update(code=f"remap-{option.pk}")
    for option, _, new_code in changing:
        option.code = new_code
        option.save(update_fields=["code"])

    copy = None
    if question_map.split_code:
        copy = _clone(question, code=question_map.split_code, archived=True)
        for option in question.options.all():
            _clone(option, question_id=copy.pk)
        if isinstance(question, ClientQuestion):
            copy.show_for_options.set(question.show_for_options.all())
            for condition in question.conditions.all():
                copied = _clone(condition, question_id=copy.pk)
                copied.options.set(condition.options.all())

    recoded: Counter[tuple[int, int]] = Counter()
    moved = 0
    changed_answers = []
    for answer in answer_model.objects.filter(question=question).iterator(
        chunk_size=2000
    ):
        choices, texts = _recode(answer.choices, answer.texts, question_map.options)
        recoded.update(
            (old, int(question_map.options[str(old)]))
            for old in answer.choices
            if str(old) != question_map.options[str(old)]
        )
        is_moved = copy is not None and answer.created_at < question_map.split_at
        if choices != answer.choices or texts != answer.texts or is_moved:
            answer.choices, answer.texts = choices, texts
            if is_moved:
                answer.question_id = copy.pk
                moved += 1
            changed_answers.append(answer)
    answer_model.objects.bulk_update(
        changed_answers, ["choices", "texts", "question"], batch_size=1000
    )

    if question_map.new_code != question.code:
        lines.append(f"{resolved.label} -> {question_map.new_code}")
        question.code = question_map.new_code
        question.save(update_fields=["code"])
    else:
        lines.append(resolved.label)
    for _, old, new in changing:
        lines.append(f"    option {old} -> {new}")
    for (old, new), count in sorted(recoded.items()):
        lines.append(f"    answers {old} -> {new}: {count}")
    if copy is not None:
        local = timezone.localtime(question_map.split_at).strftime("%Y-%m-%d %H:%M")
        lines.append(
            f"    {moved} answers before {local} moved to the archived {copy.code}"
        )
    return lines


def _apply_report_fields(question_maps: list[QuestionMap]) -> list[str]:
    changes = {}
    for question_map in question_maps:
        if question_map.new_code != question_map.code or question_map.changed_options():
            changes[question_map.part, question_map.code] = question_map
    lines = []
    for report_field in ReportField.objects.filter(source__in=REPORT_SOURCES):
        question_map = changes.get(
            (REPORT_SOURCES[report_field.source], report_field.question_code)
        )
        if question_map is None:
            continue
        values = [
            value.strip() for value in report_field.value.split(",") if value.strip()
        ]
        report_field.question_code = question_map.new_code
        report_field.value = ",".join(
            question_map.options.get(value, value) for value in values
        )
        report_field.save(update_fields=["question_code", "value"])
        lines.append(
            f"Report field {report_field.name}: {question_map.code} -> {question_map.new_code}"
        )
    return lines


def remap(question_maps: list[QuestionMap], commit: bool = False) -> list[str]:
    """Apply the mappings and describe what changed. Without commit everything is
    rolled back, so a dry run reports exactly what a commit would do."""
    with transaction.atomic():
        resolved = _validate(question_maps)
        warnings = [
            f"WARNING: {problem}" for problem in _missing_references(question_maps)
        ]
        lines = []
        for item in resolved:
            lines += _apply_question(item, item.question_map.part)
        lines += _apply_report_fields(question_maps)
        lines += warnings
        if not commit:
            transaction.set_rollback(True)
    return lines
