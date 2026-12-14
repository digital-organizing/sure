"""Functions for handling questions: import from and export to excel, get question in different language."""

import io
import logging
import re

import pandas as pd
import xlsxwriter
from django.conf import settings
from django.db.models import Prefetch

from sure.models import (
    ClientOption,
    ClientQuestion,
    ConsultantOption,
    QuestionFormats,
    Questionnaire,
    Section,
)

logger = logging.getLogger(__name__)

TEXT_ALLOWED = "__"
YES = "yes"
DO_NOT_SHOW = "// do not show directly //"
FOUR_DIGIT_NUMBER = "four-digit number"

DROPDOWN = "drop-down with search function"


def map_answer_format(answer_format: str) -> tuple[str, str]:
    """Map the answer format from the excel file to the internal representation."""
    answer_format = answer_format.strip().lower()
    if answer_format == FOUR_DIGIT_NUMBER:
        return QuestionFormats.OPEN_TEXT, "9999"

    if answer_format == DROPDOWN:
        return QuestionFormats.SINGLE_CHOICE_WITH_TEXT, ""

    if answer_format not in QuestionFormats.values:
        raise ValueError(f"Unknown format: {answer_format}")

    return answer_format, ""


def create_section(row, order, questionnaire: Questionnaire) -> Section:
    """Create a section from a row in the excel file."""
    title, _, text = str(row["Question-Text"]).partition("\n")
    section = questionnaire.sections.create(
        title=title.strip(),
        description=text.strip(),
        order=order,
    )
    return section


def create_options(row, question):
    """Create options for a question from a row in the excel file."""
    options = str(row["Answer-Options"]).split("\n")

    for index, option in enumerate(options):
        if option.strip() == "":  # Skip empty options
            continue
        code, _, text = option.partition(": ")
        if not code or not text:
            logger.warning("Invalid option format: %s", option)
            continue
        allow_text = TEXT_ALLOWED in text
        text = text.replace("_", "").strip()
        question.options.update_or_create(
            code=code.strip(),
            defaults={
                "text": text,
                "order": index,
                "allow_text": allow_text,
            },
        )


def create_question(row, order, section) -> ClientQuestion | None:
    """Create a question from a row in the excel file."""
    try:
        answer_format, validation = map_answer_format(str(row["Answer-Format"]))
    except ValueError as e:
        logger.error("Error in question '%s': %s", row["Question-Text"], e)
        return None

    question, _ = section.client_questions.update_or_create(
        section=section,
        code=row["Label"],
        defaults={
            "question_text": row["Question-Text"],
            "format": answer_format,
            "copy_paste": str(row["Export via temporary storage button"]) == YES,
            "validation": validation,
            "order": order,
            "do_not_show_directly": str(row["Shown in Consultant as:"]) == DO_NOT_SHOW,
            "optional_for_centers": str(row["optional for centers"]) == YES,
        },
    )

    create_options(row, question)
    return question


def import_client_questions(df: pd.DataFrame, questionnaire: Questionnaire):
    """Import client questions from a pandas DataFrame."""
    df = df.fillna("")

    columns = list(df.columns)

    question_index = columns.index("Question-Text")
    label_columns = columns[:question_index]

    df["Label"] = df.apply(lambda row: "".join(list(set(row[label_columns]))), axis=1)
    section = None
    section_count = 0
    question_count = 0

    for _, row in df.iterrows():
        if str(row["Label"]) == "":
            # Section
            section = create_section(row, section_count, questionnaire)
            section_count += 1
            question_count = 0
            continue

        if section is None:
            logger.warning(
                "Skipping question outside of section: %s", row["Question-Text"]
            )
            continue
        if str(row["Question-Text"]).strip() == "":
            logger.warning(
                "Skipping question with empty text in section %s", section.title
            )
            continue
        create_question(row, question_count, section)

        question_count += 1


SKIP_QUESTIONS = [
    "TESTS-PERFORMED",
    "TESTS-RESULTS",
    "TAGS",
]


def import_consultant_questions(df: pd.DataFrame, questionnaire: Questionnaire):
    """Import consultant questions from a pandas DataFrame."""
    df = df.fillna("")

    for index, (_, row) in enumerate(df.iterrows()):
        code = str(row["Question-Code"]).strip()
        if code in SKIP_QUESTIONS:
            logger.info("Skipping question %s", code)
            continue
        text = str(row["Question-Text"]).strip()
        answer_format = map_answer_format(str(row["Answer-Format"]).strip())[0]

        question, _ = questionnaire.consultant_questions.update_or_create(
            code=code,
            defaults={
                "question_text": text,
                "format": answer_format,
                "order": index,
            },
        )

        create_options(row, question)


#: Formats as AHS names them in the codebook, text inputs show up as "Allow
#: text" on the option instead of in the format.
EXPORT_FORMATS = {
    QuestionFormats.SINGLE_CHOICE: "Single choice",
    QuestionFormats.SINGLE_CHOICE_WITH_TEXT: "Single choice",
    QuestionFormats.MULTIPLE_CHOICE: "Multiple choice",
    QuestionFormats.MULTIPLE_CHOICE_WITH_TEXT: "Multiple choice",
    QuestionFormats.MULTI_CHOICE_MULTI_TEXT: "Multiple choice",
    QuestionFormats.OPEN_TEXT: "Open text",
    QuestionFormats.LONG_TEXT: "Long text field",
}
#: `validation` is the input mask of the frontend, 9 stands for a digit
VALIDATION_FORMATS = {"9999": "Four-digit number", "99999": "Five-digit number"}
NO_SPECIALS = "-"
EXPORT_COLUMNS = ["Nr", "Item", "Code", "Format", "Specials"]


def _export_format(question) -> str:
    if question.validation in VALIDATION_FORMATS:
        return VALIDATION_FORMATS[question.validation]
    if any(option.choices for option in question.options.all()):
        return "Single selection from list"
    return EXPORT_FORMATS.get(question.format, question.format)


def _question_specials(question) -> str:
    specials = []
    conditions: dict[str, list[str]] = {}
    show_for_options = (
        question.show_for_options.all() if isinstance(question, ClientQuestion) else []
    )
    # Sorted in Python: the relation has no order, and the prefetch would be lost
    # by order_by, so the export would differ from run to run.
    for option in sorted(
        show_for_options, key=lambda o: (o.question.order, o.order, o.pk)
    ):
        conditions.setdefault(option.question.code, []).append(option.code)
    clauses = []
    if conditions:
        clauses.append(
            " OR ".join(
                f"{code} = {' OR '.join(codes)}" for code, codes in conditions.items()
            )
        )
    if isinstance(question, ClientQuestion):
        for condition in sorted(question.conditions.all(), key=lambda c: c.pk):
            values = [
                option.code
                for option in sorted(condition.options.all(), key=lambda o: o.order)
            ] + list(condition.entries)
            operator = "≠" if condition.negate else "="
            clauses.append(
                f"{condition.depends_on.code} {operator} {' OR '.join(values)}"
            )
    if clauses:
        specials.append("Conditional: " + " AND ".join(clauses))
    if question.extra_for_centers:
        specials.append("Opt-in for centres")
    if question.optional_for_centers:
        specials.append("Opt-out for centres")
    if isinstance(question, ClientQuestion) and question.do_not_show_directly:
        specials.append("Do not show directly")
    if question.copy_paste:
        specials.append("Export via temporary storage button")
    return "; ".join(specials) or NO_SPECIALS


def _option_specials(option) -> str:
    specials = []
    if option.allow_text:
        specials.append("Allow text")
    if option.exclusive:
        specials.append("Exclusive")
    if option.choices:
        specials.append(f"List of {len(option.choices)} entries")
    return "; ".join(specials) or NO_SPECIALS


def _translations(obj, text_field: str, label_field: str | None) -> list[str]:
    cells = []
    for lang, _ in settings.LANGUAGES:
        cells.append(getattr(obj, f"{text_field}_{lang}") or "")
        label = getattr(obj, f"{label_field}_{lang}") if label_field else ""
        cells.append(label or "")
    return cells


def _questionnaire_rows(questionnaire: Questionnaire) -> list[list[str]]:
    """Rows of a questionnaire in the layout of the AHS codebook."""
    rows = [["CLIENT QUESTIONNAIRE"]]
    sections = questionnaire.sections.prefetch_related(
        Prefetch(
            "client_questions__options",
            queryset=ClientOption.objects.order_by("order"),
        ),
        "client_questions__show_for_options__question",
        "client_questions__conditions__options",
        "client_questions__conditions__depends_on",
    )
    for section_number, section in enumerate(sections, start=1):
        title = [
            "\n".join(
                filter(
                    None,
                    [
                        getattr(section, f"title_{lang}"),
                        getattr(section, f"description_{lang}"),
                    ],
                )
            )
            for lang, _ in settings.LANGUAGES
        ]
        labels = [
            getattr(section, f"label_{lang}") or "" for lang, _ in settings.LANGUAGES
        ]
        rows.append(
            [str(section_number), "", "", "", ""]
            + [cell for pair in zip(title, labels) for cell in pair]
        )
        for question_number, question in enumerate(
            section.client_questions.all(), start=1
        ):
            rows.append(
                [
                    f"{section_number}_{question_number:02d}",
                    question.code,
                    "",
                    _export_format(question),
                    _question_specials(question),
                    *_translations(question, "question_text", "label"),
                ]
            )
            for option in question.options.all():
                rows.append(
                    ["", "", option.code, "", _option_specials(option)]
                    + _translations(option, "text", "text_for_consultant")
                )

    rows.append(["CONSULTANT QUESTIONNAIRE"])
    consultant_questions = questionnaire.consultant_questions.prefetch_related(
        Prefetch("options", queryset=ConsultantOption.objects.order_by("order"))
    )
    for question_number, question in enumerate(consultant_questions, start=1):
        rows.append(
            [
                str(question_number),
                question.code,
                "",
                _export_format(question),
                _question_specials(question),
                *_translations(question, "question_text", "label"),
            ]
        )
        for option in question.options.all():
            rows.append(
                ["", "", option.code, "", _option_specials(option)]
                + _translations(option, "text", None)
            )
    return rows


def _sheet_name(name: str, used: set[str]) -> str:
    """Excel limits sheet names to 31 characters without []:*?/\\."""
    base = re.sub(r"[\[\]:*?/\\]", "", name)[:31] or "Questionnaire"
    sheet_name, counter = base, 2
    while sheet_name.lower() in used:
        suffix = f" ({counter})"
        sheet_name, counter = base[: 31 - len(suffix)] + suffix, counter + 1
    used.add(sheet_name.lower())
    return sheet_name


def write_questionnaire_sheets(
    workbook: xlsxwriter.Workbook,
    questionnaires,
    used: set[str] | None = None,
    prefix: str = "",
) -> None:
    """Adds a sheet per questionnaire to the workbook, in the layout of the AHS
    codebook. `used` holds the lower-case names of sheets already in the workbook."""
    used = set() if used is None else used
    header = workbook.add_format(
        {"bold": True, "bg_color": "#DDDDDD", "text_wrap": True}
    )
    part = workbook.add_format({"bold": True, "font_size": 12})
    section = workbook.add_format(
        {"bold": True, "bg_color": "#EEEEEE", "text_wrap": True}
    )
    wrap = workbook.add_format({"text_wrap": True, "valign": "top"})

    columns = list(EXPORT_COLUMNS)
    for lang, _ in settings.LANGUAGES:
        columns += [lang.upper(), f"{lang.upper()} Label"]

    for questionnaire in questionnaires:
        sheet = workbook.add_worksheet(
            _sheet_name(f"{prefix}{questionnaire.name}", used)
        )
        sheet.write_row(0, 0, columns, header)
        sheet.freeze_panes(1, 0)
        sheet.set_column(0, 0, 8)
        sheet.set_column(1, 1, 36)
        sheet.set_column(2, 2, 6)
        sheet.set_column(3, 3, 18)
        sheet.set_column(4, 4, 30, wrap)
        for lang_index in range(len(settings.LANGUAGES)):
            first = len(EXPORT_COLUMNS) + 2 * lang_index
            sheet.set_column(first, first, 50, wrap)
            sheet.set_column(first + 1, first + 1, 25, wrap)

        for row_index, row in enumerate(_questionnaire_rows(questionnaire), start=1):
            if len(row) == 1:
                sheet.write(row_index, 0, row[0], part)
            elif not row[1] and not row[2]:
                sheet.write_row(row_index, 0, row, section)
            else:
                sheet.write_row(row_index, 0, row)


def questionnaires_workbook(questionnaires) -> bytes:
    """Writes every questionnaire to its own sheet, in the layout of the AHS codebook."""
    output = io.BytesIO()
    workbook = xlsxwriter.Workbook(output, {"in_memory": True})
    write_questionnaire_sheets(workbook, questionnaires)
    workbook.close()
    return output.getvalue()
