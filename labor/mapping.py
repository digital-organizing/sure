"""Round trip of a laboratory's test mapping through an Excel sheet.

Labs and AHS fill in how SURE's tests map to the laboratory: the code we order
with, the code the result comes back under (OBX-3) and which texts the
laboratory sends for each result option. The export lists every lab test in
SURE with all its result options, next to the codes and values the laboratory
has actually sent; the lookups are Excel formulas, so they follow a result
code as soon as it is typed in. The edited sheet is imported again: first as
a preview of every change, then applied in one transaction and kept with its
file as an audit trail.
"""

import datetime as dt
import io
import logging
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from decimal import Decimal, InvalidOperation
from typing import Any

import hl7
import openpyxl
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Font, PatternFill, Protection
from openpyxl.utils import get_column_letter, quote_sheetname
from openpyxl.workbook.properties import CalcProperties
from openpyxl.worksheet.datavalidation import DataValidation

from labor.models import (
    HL7Result,
    Laboratory,
    MappingImport,
    ResultMapping,
    TestProfile,
    is_single_result_code,
)
from labor.service import (
    RESULT_MESSAGE_CODE,
    _extract_test_info,
    _get_message_code,
    _is_document_obx,
    _normalize_segments,
    _unescape_hl7_text,
)
from sure.models import TestKind, TestResultOption

logger = logging.getLogger(__name__)

INSTRUCTIONS_SHEET = "Instructions"
TESTS_SHEET = "Tests"
RESULTS_SHEET = "Results"
RECEIVED_SHEET = "Received codes"

LABORATORY_ID = "Laboratory ID"

NUMBER = "Test number"
TEST = "Test"
ORDER_CODE = "Order code"
ORDER_NAME = "Order name"
RESULT_CODE = "Result code (OBX-3)"
LAB_NAME = "Name at the lab"
MATERIALS = "Materials"
MATERIAL_CODES = "Material codes"
N_MATERIALS = "Number of materials"
ADDITIONAL = "Require additional"
PRICE_VCT = "Price VCT"
PRICE_KK = "Price KK"
NOTE = "Note"

RESULT_OPTION = "Result option"
LAB_TEXT = "Lab text"
OTHER_VALUES = "Use for other values"
VALUES_RECEIVED = "Values received"

#: Columns of a sheet: title, whether it is filled in, width.
TEST_COLUMNS = [
    (NUMBER, False, 8),
    (TEST, False, 42),
    (ORDER_CODE, True, 12),
    (ORDER_NAME, True, 32),
    (RESULT_CODE, True, 14),
    (LAB_NAME, False, 32),
    (MATERIALS, True, 20),
    (MATERIAL_CODES, True, 12),
    (N_MATERIALS, True, 10),
    (ADDITIONAL, True, 10),
    (PRICE_VCT, True, 10),
    (PRICE_KK, True, 10),
    (NOTE, True, 30),
]
RESULT_COLUMNS = [
    (NUMBER, False, 8),
    (TEST, False, 42),
    (RESULT_OPTION, False, 20),
    (LAB_TEXT, True, 24),
    (OTHER_VALUES, True, 12),
    (VALUES_RECEIVED, False, 50),
]
ASSIGNED = "Assigned to test"
RECEIVED_COLUMNS = [
    ("Result code", False, 14),
    (LAB_NAME, False, 36),
    ("Unit", False, 10),
    ("Reference range", False, 14),
    ("Flags", False, 8),
    (VALUES_RECEIVED, False, 50),
    ("Messages", False, 10),
    ("Last received", False, 12),
    (ASSIGNED, False, 40),
]
#: Column letter of the result code on the Tests sheet, which the lookups use.
RESULT_CODE_COLUMN = get_column_letter(
    [c[0] for c in TEST_COLUMNS].index(RESULT_CODE) + 1
)

#: The Tests columns that make a test offered by the laboratory.
PROFILE_COLUMNS = [
    ORDER_CODE,
    ORDER_NAME,
    RESULT_CODE,
    MATERIALS,
    MATERIAL_CODES,
    PRICE_VCT,
    PRICE_KK,
    NOTE,
]
NUMBER_COLUMNS = {N_MATERIALS, PRICE_VCT, PRICE_KK}

YES = "yes"
NO = "no"
_TRUE = {"yes", "y", "ja", "j", "oui", "x", "true", "1"}
_FALSE = {"", "no", "n", "nein", "non", "false", "0"}
#: Separates several lab texts for one result option.
TEXT_SEPARATOR = ";"

#: Values that are a measurement rather than a verdict: 0.5, <5, >10.0, 1:76.
#: They are recorded under "Use for other values" by design, so they are not
#: reported as missing a lab text.
_MEASUREMENT = re.compile(r"^[<>≤≥]?=?\s*-?\d+(?:[.,]\d+)?$|^\d+:\d+$")
#: Values listed per code in the received sheet, most frequent first.
MAX_VALUES_SHOWN = 15

HEADER_FONT = Font(bold=True)
LOCKED_FILL = PatternFill("solid", fgColor="EEEEEE")
WARNING_FILL = PatternFill("solid", fgColor="FFC7CE")
NOTICE_FILL = PatternFill("solid", fgColor="FFEB9C")
WRAP = Alignment(wrap_text=True, vertical="top")
UNLOCKED = Protection(locked=False)


@dataclass(frozen=True)
class ProfileData:
    """The setup of one test at the laboratory, as it is or as it should be."""

    profile_code: str
    profile_name: str
    result_label: str = ""
    materials: tuple[str, ...] = ()
    material_codes: tuple[str, ...] = ()
    n_materials: int = 1
    require_additional: bool = False
    #: Result option recorded for values without a lab text
    fallback: str = ""
    price_vct: Decimal | None = None
    price_kk: Decimal | None = None
    note: str = ""


@dataclass
class TestSetup:
    kind: TestKind
    options: list[str]
    profile: ProfileData | None = None
    #: Lab text -> result option label
    mappings: dict[str, str] = field(default_factory=dict)

    @property
    def in_sheet(self) -> bool:
        """Rapid tests never go to a laboratory, unless one is set up anyway."""
        return not self.kind.rapid or self.profile is not None


@dataclass
class ReceivedCode:
    """An OBX-3 code as the laboratory has sent it so far."""

    code: str
    names: Counter = field(default_factory=Counter)
    units: Counter = field(default_factory=Counter)
    ranges: Counter = field(default_factory=Counter)
    flags: Counter = field(default_factory=Counter)
    values: Counter = field(default_factory=Counter)
    messages: int = 0
    last_received: dt.datetime | None = None


@dataclass
class Change:
    number: int
    test: str
    action: str
    details: list[str]


@dataclass
class ImportPlan:
    laboratory: Laboratory
    setup: dict[int, TestSetup]
    changes: list[Change]
    errors: list[str]
    #: Test number -> problems that remain after the import
    problems: dict[int, list[str]]

    @property
    def can_apply(self) -> bool:
        return not self.errors and bool(self.changes)


def is_measurement(value: str) -> bool:
    return bool(_MEASUREMENT.match(value.strip()))


def current_setup(laboratory: Laboratory) -> dict[int, TestSetup]:
    """Every test kind in SURE with its setup at ``laboratory``."""
    options = defaultdict(list)
    for option in TestResultOption.objects.order_by("label"):
        options[option.test_kind_id].append(option.label)

    profiles = {
        profile.test_kind_id: profile
        for profile in TestProfile.objects.filter(laboratory=laboratory)
        .select_related("fallback_result_option")
        .prefetch_related("result_mappings__result_option")
    }

    setup = {}
    for kind in TestKind.objects.order_by("number"):
        entry = TestSetup(kind=kind, options=options[kind.pk])
        profile = profiles.get(kind.pk)
        if profile:
            entry.profile = ProfileData(
                profile_code=profile.profile_code,
                profile_name=profile.profile_name,
                result_label=profile.result_label,
                materials=tuple(profile.materials),
                material_codes=tuple(profile.material_codes),
                n_materials=profile.n_materials,
                require_additional=profile.require_additional,
                fallback=(
                    profile.fallback_result_option.label
                    if profile.fallback_result_option
                    else ""
                ),
                price_vct=profile.price_vct,
                price_kk=profile.price_kk,
                note=profile.note,
            )
            for mapping in profile.result_mappings.all():
                entry.mappings[mapping.result_text] = mapping.result_option.label
        setup[kind.number] = entry
    return setup


def _component(seg, index: int) -> str:
    return str(seg[index]).strip() if len(seg) > index else ""


def received_codes(laboratory: Laboratory) -> dict[str, ReceivedCode]:
    """The OBX-3 codes and values in every result the laboratory has sent."""
    received: dict[str, ReceivedCode] = {}

    for result in HL7Result.objects.filter(laboratory=laboratory).order_by(
        "created_at"
    ):
        try:
            message = hl7.parse(_normalize_segments(result.content))
            if _get_message_code(message) != RESULT_MESSAGE_CODE:
                continue
        except Exception:
            # A broken message is visible in the HL7 result admin, it has
            # nothing to contribute here.
            logger.info("HL7 result %s skipped, it cannot be parsed", result.pk)
            continue

        seen = set()
        for seg in message:
            if str(seg[0]) != "OBX" or len(seg) <= 5 or _is_document_obx(seg):
                continue
            code, name = _extract_test_info(seg[3])
            if not code:
                continue
            entry = received.setdefault(code, ReceivedCode(code=code))
            entry.names[name] += 1
            if value := _unescape_hl7_text(str(seg[5][0])).strip():
                entry.values[value] += 1
            for counter, index in (
                (entry.units, 6),
                (entry.ranges, 7),
                (entry.flags, 8),
            ):
                if component := _component(seg, index):
                    counter[component] += 1
            if code not in seen:
                seen.add(code)
                entry.messages += 1
                entry.last_received = result.created_at

    return received


def find_problems(
    setup: dict[int, TestSetup], received: dict[str, ReceivedCode]
) -> dict[int, list[str]]:
    """What keeps results of a test from arriving as they should."""
    by_order_code = defaultdict(list)
    for number, entry in setup.items():
        if entry.profile:
            by_order_code[entry.profile.profile_code].append(number)

    problems: dict[int, list[str]] = {}
    for number, entry in setup.items():
        profile = entry.profile
        if not profile:
            continue
        found = []

        if not profile.result_label:
            found.append("No result code: results cannot reach this test.")

        if len(by_order_code[profile.profile_code]) > 1:
            others = ", ".join(
                str(n) for n in by_order_code[profile.profile_code] if n != number
            )
            found.append(
                f"Order code {profile.profile_code} is also used by test "
                f"{others}, it is sent once per test in each order."
            )

        if not profile.fallback:
            found.append(
                f"No result option marked {OTHER_VALUES!r}: values without a "
                "lab text are dropped."
            )

        if profile.result_label in received:
            unmapped = [
                value
                for value in received[profile.result_label].values
                if value not in entry.mappings and not is_measurement(value)
            ]
            if unmapped:
                found.append(
                    "Received without a lab text, recorded as "
                    f"{profile.fallback or 'nothing'}: " + ", ".join(unmapped)
                )

        if found:
            problems[number] = found
    return problems


# Export


def _yes_no(value: bool) -> str:
    return YES if value else NO


def _most_common(counter: Counter, limit: int | None = None) -> str:
    text = ", ".join(
        f"{value} ({count})" if count > 1 else value
        for value, count in counter.most_common(limit)
    )
    if limit and len(counter) > limit:
        text += f", … {len(counter) - limit} more"
    return text


def _ref(sheet: str, columns: str) -> str:
    return f"{quote_sheetname(sheet)}!{columns}"


class _Sheet:
    """A sheet whose header comes from a column list, with helpers to fill it."""

    def __init__(self, workbook, title: str, columns):
        self.sheet = workbook.create_sheet(title)
        self.titles = [title for title, _, _ in columns]
        self.inputs = {title for title, filled, _ in columns if filled}
        self.validations: dict[str, DataValidation] = {}
        for index, (heading, _, width) in enumerate(columns, start=1):
            cell = self.sheet.cell(row=1, column=index, value=heading)
            cell.font = HEADER_FONT
            cell.alignment = WRAP
            self.sheet.column_dimensions[get_column_letter(index)].width = width
        self.sheet.freeze_panes = "C2"

    def letter(self, title: str) -> str:
        return get_column_letter(self.titles.index(title) + 1)

    def append(self, values: dict) -> int:
        row = self.sheet.max_row + 1
        for index, title in enumerate(self.titles, start=1):
            cell = self.sheet.cell(row=row, column=index, value=values.get(title))
            cell.alignment = WRAP
            if title in self.inputs:
                # Locked cells stay locked; only what is filled in is open.
                cell.protection = UNLOCKED
                if title not in NUMBER_COLUMNS:
                    # Keeps Excel from turning 1:1 into a time or 0.50 into 0.5.
                    cell.number_format = "@"
            else:
                cell.fill = LOCKED_FILL
        return row

    def dropdown(self, cell: str, formula: str, strict: bool = True) -> None:
        """A list to pick from; not strict lists only suggest values."""
        key = f"{formula}|{strict}"
        if key not in self.validations:
            validation = DataValidation(
                type="list",
                formula1=formula,
                allow_blank=True,
                showErrorMessage=strict,
            )
            self.sheet.add_data_validation(validation)
            self.validations[key] = validation
        self.validations[key].add(cell)

    def highlight(self, column: str, rows: int, formula: str, fill) -> None:
        if rows < 2:
            return  # Nothing below the header, e.g. no codes received yet.
        self.sheet.conditional_formatting.add(
            f"{column}2:{column}{rows}", FormulaRule(formula=[formula], fill=fill)
        )

    def protect(self) -> None:
        # Without a password: a guard against typing into the wrong cell,
        # AHS can lift it under Review > Unprotect Sheet.
        protection = self.sheet.protection
        protection.sheet = True
        protection.formatColumns = False
        protection.formatRows = False
        protection.autoFilter = False


def _write_instructions(sheet, laboratory: Laboratory) -> None:
    lines = [
        ("Laboratory", laboratory.name),
        (LABORATORY_ID, laboratory.pk),
        ("Exported", timezone.localtime().strftime("%d.%m.%Y %H:%M")),
        (),
        ("How to fill in this file",),
        (
            TESTS_SHEET,
            (
                "One row per test in SURE. Fill in the white cells for every "
                "test the laboratory offers and leave them empty for the "
                "others. Grey cells are filled in by SURE."
            ),
        ),
        (ORDER_CODE, "The code SURE orders the test with (OBR-4)."),
        (
            RESULT_CODE,
            (
                "The one code the result comes back with (OBX-3), e.g. CMT. "
                "The list suggests the codes the laboratory has sent so far. "
                f"{LAB_NAME!r} then shows the laboratory's name for the code "
                "as a check that it is the right one."
            ),
        ),
        (
            RESULTS_SHEET,
            (
                "One row per result option of every test. Enter the text the "
                "laboratory sends for it (OBX-5) under "
                f"{LAB_TEXT!r}, several texts separated by '{TEXT_SEPARATOR}'. "
                f"{VALUES_RECEIVED!r} shows what has arrived under the result "
                "code entered on the Tests sheet."
            ),
        ),
        (
            OTHER_VALUES,
            (
                "Mark one option per test, usually 'unclear'. Every value "
                "without a lab text is recorded under it, including "
                "measurements such as 0.5, <5 or 1:76: a consultant judges "
                "them. Without it such values are dropped."
            ),
        ),
        (
            RECEIVED_SHEET,
            "Every code and value the laboratory has sent to SURE so far.",
        ),
        (),
        (
            "Import",
            (
                "Upload the file on the laboratory page in the SURE admin. "
                "You see every change before it is saved."
            ),
        ),
    ]
    for line in lines:
        sheet.append(list(line))
    sheet["A5"].font = HEADER_FONT
    sheet.column_dimensions["A"].width = 24
    sheet.column_dimensions["B"].width = 100
    for row in sheet.iter_rows(min_row=6):
        for cell in row:
            cell.alignment = WRAP


def export_workbook(laboratory: Laboratory) -> bytes:
    setup = {
        number: entry
        for number, entry in current_setup(laboratory).items()
        if entry.in_sheet
    }
    received = received_codes(laboratory)

    workbook = openpyxl.Workbook()
    # The lookups are formulas without stored results, calculated on opening.
    workbook.calculation = CalcProperties(fullCalcOnLoad=True)
    _write_instructions(workbook.active, laboratory)
    workbook.active.title = INSTRUCTIONS_SHEET

    _write_tests(workbook, setup, len(received))
    _write_results(workbook, setup)
    _write_received(workbook, received)
    workbook.active = workbook.sheetnames.index(TESTS_SHEET)

    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def _write_tests(workbook, setup, received_count: int) -> None:
    tests = _Sheet(workbook, TESTS_SHEET, TEST_COLUMNS)
    code = tests.letter(RESULT_CODE)
    order = tests.letter(ORDER_CODE)
    codes_received = _ref(RECEIVED_SHEET, f"$A$2:$A${received_count + 1}")

    for number, entry in setup.items():
        profile = entry.profile
        values = {NUMBER: number, TEST: entry.kind.name}
        if profile:
            values |= {
                ORDER_CODE: profile.profile_code,
                ORDER_NAME: profile.profile_name,
                RESULT_CODE: profile.result_label,
                MATERIALS: ", ".join(profile.materials),
                MATERIAL_CODES: ", ".join(profile.material_codes),
                N_MATERIALS: profile.n_materials,
                ADDITIONAL: _yes_no(profile.require_additional),
                PRICE_VCT: profile.price_vct,
                PRICE_KK: profile.price_kk,
                NOTE: profile.note,
            }
        row = tests.append(values)
        tests.sheet[f"{tests.letter(LAB_NAME)}{row}"] = (
            f'=IF(${code}{row}="","",IFERROR(VLOOKUP(${code}{row},'
            f'{_ref(RECEIVED_SHEET, "$A:$B")},2,FALSE),"Not received yet"))'
        )
        tests.dropdown(f"{tests.letter(ADDITIONAL)}{row}", f'"{YES},{NO}"')
        if received_count:
            tests.dropdown(f"{code}{row}", codes_received, strict=False)

    rows = tests.sheet.max_row
    # A list of codes, or a code another test already uses, never matches.
    tests.highlight(
        code,
        rows,
        f'AND(${code}2<>"",OR(COUNTIF(${code}$2:${code}${rows},${code}2)>1,'
        f'ISNUMBER(FIND(",",${code}2)),ISNUMBER(FIND(" ",${code}2)),'
        f'ISNUMBER(FIND(";",${code}2))))',
        WARNING_FILL,
    )
    tests.highlight(code, rows, f'AND(${order}2<>"",${code}2="")', NOTICE_FILL)
    tests.protect()


def _write_results(workbook, setup) -> None:
    results = _Sheet(workbook, RESULTS_SHEET, RESULT_COLUMNS)
    other = results.letter(OTHER_VALUES)
    tests_ref = _ref(TESTS_SHEET, f"$A:${RESULT_CODE_COLUMN}")
    code_index = [title for title, _, _ in TEST_COLUMNS].index(RESULT_CODE) + 1

    for number, entry in setup.items():
        texts = defaultdict(list)
        for text, label in entry.mappings.items():
            texts[label].append(text)
        fallback = entry.profile.fallback if entry.profile else ""
        for label in entry.options:
            row = results.append(
                {
                    NUMBER: number,
                    TEST: entry.kind.name,
                    RESULT_OPTION: label,
                    LAB_TEXT: f"{TEXT_SEPARATOR} ".join(sorted(texts[label])),
                    OTHER_VALUES: YES if label == fallback else None,
                }
            )
            # The values arrive under the result code entered on the Tests
            # sheet, which may change while the file is filled in.
            results.sheet[f"{results.letter(VALUES_RECEIVED)}{row}"] = (
                f"=IFERROR(VLOOKUP(VLOOKUP($A{row},{tests_ref},{code_index},FALSE),"
                f'{_ref(RECEIVED_SHEET, "$A:$F")},6,FALSE),"")'
            )
            results.dropdown(f"{other}{row}", f'"{YES}"')

    rows = results.sheet.max_row
    results.highlight(
        other,
        rows,
        f'COUNTIFS($A$2:$A${rows},$A2,${other}$2:${other}${rows},"{YES}")>1',
        WARNING_FILL,
    )
    results.protect()


def _write_received(workbook, received) -> None:
    sheet = _Sheet(workbook, RECEIVED_SHEET, RECEIVED_COLUMNS)
    tests_ref = _ref(TESTS_SHEET, "$B:$B")
    codes_ref = _ref(TESTS_SHEET, f"${RESULT_CODE_COLUMN}:${RESULT_CODE_COLUMN}")
    assigned = sheet.letter(ASSIGNED)
    for code in sorted(received):
        entry = received[code]
        row = sheet.append(
            {
                "Result code": code,
                LAB_NAME: entry.names.most_common(1)[0][0],
                "Unit": _most_common(entry.units),
                "Reference range": _most_common(entry.ranges),
                "Flags": _most_common(entry.flags),
                VALUES_RECEIVED: _most_common(entry.values, MAX_VALUES_SHOWN),
                "Messages": entry.messages,
                "Last received": entry.last_received.strftime("%d.%m.%Y")
                if entry.last_received
                else "",
            }
        )
        sheet.sheet[f"{assigned}{row}"] = (
            f'=IFERROR(INDEX({tests_ref},MATCH($A{row},{codes_ref},0)),"Not assigned")'
        )
    sheet.highlight(
        assigned, sheet.sheet.max_row, f'${assigned}2="Not assigned"', NOTICE_FILL
    )
    sheet.protect()


# Import


class _SheetError(Exception):
    pass


def _text(value, where: str) -> str:
    """A cell as the text it shows, refusing what Excel converted on its own."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return YES if value else NO
    if isinstance(value, (dt.datetime, dt.date, dt.time, dt.timedelta)):
        raise _SheetError(
            f"{where}: Excel turned the value into a date or time. Format the "
            "cell as text and type the value again."
        )
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    return str(value).strip()


def _split(value: str, separator: str = ",") -> tuple[str, ...]:
    return tuple(part.strip() for part in value.split(separator) if part.strip())


def _price(value: str, where: str) -> Decimal | None:
    if not value:
        return None
    try:
        return Decimal(value.replace(",", ".").replace("'", ""))
    except InvalidOperation:
        raise _SheetError(f"{where}: {value!r} is not a price.") from None


def _option(label: str, options: list[str], where: str) -> str:
    """The option called ``label``, ignoring case, as it is spelled in SURE."""
    for option in options:
        if option.casefold() == label.casefold():
            return option
    raise _SheetError(
        f"{where}: {label!r} is not a result option of this test. "
        f"Options: {', '.join(options) or 'none'}."
    )


def _rows(workbook, name: str, columns) -> list[tuple[int, dict]]:
    if name not in workbook.sheetnames:
        raise _SheetError(f"The sheet {name!r} is missing.")
    sheet = workbook[name]
    header = [
        _text(cell.value, name)
        for cell in next(sheet.iter_rows(min_row=1, max_row=1), [])
    ]
    missing = [title for title in columns if title not in header]
    if missing:
        raise _SheetError(f"Sheet {name!r} is missing the columns {missing}.")
    rows = []
    for index, values in enumerate(sheet.iter_rows(min_row=2, values_only=True), 2):
        row = {
            title: values[position] if position < len(values) else None
            for position, title in enumerate(header)
            if title in columns
        }
        if any(value not in (None, "") for value in row.values()):
            rows.append((index, row))
    return rows


def _read_laboratory_id(workbook) -> int | None:
    if INSTRUCTIONS_SHEET not in workbook.sheetnames:
        return None
    for label, value, *_ in workbook[INSTRUCTIONS_SHEET].iter_rows(
        values_only=True, max_col=2
    ):
        if label == LABORATORY_ID:
            try:
                return int(value)
            except (TypeError, ValueError):
                return None
    return None


TEST_INPUTS = [NUMBER] + [title for title, filled, _ in TEST_COLUMNS if filled]
RESULT_INPUTS = [NUMBER, RESULT_OPTION, LAB_TEXT, OTHER_VALUES]


def _read_profile(row: dict, where: str) -> ProfileData | None:
    values = {
        title: _text(row.get(title), f"{where}, {title}") for title in TEST_INPUTS
    }
    if not any(values[title] for title in PROFILE_COLUMNS):
        return None

    if not values[ORDER_CODE] or not values[ORDER_NAME]:
        raise _SheetError(
            f"{where}: {ORDER_CODE} and {ORDER_NAME} are required for a test "
            "the laboratory offers. Leave the row empty otherwise."
        )

    materials = _split(values[MATERIALS])
    material_codes = _split(values[MATERIAL_CODES])
    if len(materials) != len(material_codes):
        raise _SheetError(
            f"{where}: {len(materials)} materials but {len(material_codes)} "
            "material codes, they are paired in order."
        )

    n_materials = values[N_MATERIALS] or "1"
    if not n_materials.isdigit() or int(n_materials) < 1:
        raise _SheetError(f"{where}: {N_MATERIALS} must be a whole number from 1.")

    additional = values[ADDITIONAL].casefold()
    if additional not in _TRUE | _FALSE:
        raise _SheetError(f"{where}: {ADDITIONAL} must be yes or no.")

    return ProfileData(
        profile_code=values[ORDER_CODE],
        profile_name=values[ORDER_NAME],
        result_label=values[RESULT_CODE],
        materials=materials,
        material_codes=material_codes,
        n_materials=int(n_materials),
        require_additional=additional in _TRUE,
        price_vct=_price(values[PRICE_VCT], f"{where}, {PRICE_VCT}"),
        price_kk=_price(values[PRICE_KK], f"{where}, {PRICE_KK}"),
        note=values[NOTE],
    )


def _number(row: dict, setup: dict[int, TestSetup], where: str) -> int:
    value = _text(row.get(NUMBER), where)
    if not value.isdigit() or int(value) not in setup:
        raise _SheetError(f"{where}: {value!r} is not a test number in SURE.")
    return int(value)


def read_workbook(
    content: bytes, laboratory: Laboratory, current: dict[int, TestSetup]
) -> tuple[dict[int, TestSetup], list[str]]:
    """The setup the sheet asks for, and every error that prevents it.

    Tests missing from the sheet keep their ``current`` setup. For a test on
    the Results sheet, its rows replace the lab texts and the option used for
    other values.
    """
    errors: list[str] = []

    try:
        workbook = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
    except Exception:
        return current, ["The file is not an Excel file (.xlsx)."]

    lab_id = _read_laboratory_id(workbook)
    if lab_id is not None and lab_id != laboratory.pk:
        return current, [
            (
                f"The file was exported for another laboratory (ID {lab_id}), "
                f"not for {laboratory.name} (ID {laboratory.pk})."
            )
        ]

    try:
        test_rows = _rows(workbook, TESTS_SHEET, TEST_INPUTS)
        result_rows = _rows(workbook, RESULTS_SHEET, RESULT_INPUTS)
    except _SheetError as error:
        return current, [str(error)]

    desired = {
        number: replace(entry, mappings=dict(entry.mappings))
        for number, entry in current.items()
    }
    # A row with an error keeps the current setup; checking it again against
    # the other tests would only repeat the error in other words.
    failed: set[int] = set()
    in_sheet: set[int] = set()

    for index, row in test_rows:
        where = f"{TESTS_SHEET} row {index}"
        number = None
        try:
            number = _number(row, current, where)
            if number in in_sheet:
                raise _SheetError(f"{where}: test {number} is listed twice.")
            in_sheet.add(number)
            profile = _read_profile(row, where)
            # Kept unless the Results sheet marks another option.
            before = current[number].profile
            if profile and before:
                profile = replace(profile, fallback=before.fallback)
            desired[number].profile = profile
        except _SheetError as error:
            errors.append(str(error))
            if number is not None:
                failed.add(number)

    grouped = defaultdict(list)
    for index, row in result_rows:
        where = f"{RESULTS_SHEET} row {index}"
        try:
            grouped[_number(row, current, where)].append((where, row))
        except _SheetError as error:
            errors.append(str(error))

    for number, rows in grouped.items():
        if number in failed:
            continue
        try:
            _read_results(desired[number], number, rows)
        except _SheetError as error:
            errors.append(str(error))
            failed.add(number)

    errors += _conflicts(desired, failed)
    return desired, errors


def _read_results(entry: TestSetup, number: int, rows) -> None:
    """Sets the lab texts and the option for other values of one test."""
    mappings: dict[str, str] = {}
    fallback = ""
    for where, row in rows:
        label = _option(
            _text(row.get(RESULT_OPTION), where),
            entry.options,
            f"{where}, {RESULT_OPTION}",
        )
        texts = _split(_text(row.get(LAB_TEXT), f"{where}, {LAB_TEXT}"), TEXT_SEPARATOR)
        other = _text(row.get(OTHER_VALUES), f"{where}, {OTHER_VALUES}").casefold()
        if other not in _TRUE | _FALSE:
            raise _SheetError(f"{where}: {OTHER_VALUES} must be yes or empty.")

        for text in texts:
            if mappings.get(text, label) != label:
                raise _SheetError(
                    f"{where}: the lab text {text!r} is entered for both "
                    f"{mappings[text]!r} and {label!r} of test {number}."
                )
            mappings[text] = label
        if other in _TRUE:
            if fallback:
                raise _SheetError(
                    f"{where}: {OTHER_VALUES} is marked for both {fallback!r} "
                    f"and {label!r} of test {number}, mark one option."
                )
            fallback = label

    if entry.profile is None:
        if mappings or fallback:
            raise _SheetError(
                f"Test {number} has lab texts on the {RESULTS_SHEET} sheet but "
                f"is not offered on the {TESTS_SHEET} sheet: fill in its order "
                "code there, or clear its lab texts."
            )
        return
    entry.mappings = mappings
    entry.profile = replace(entry.profile, fallback=fallback)


def _conflicts(desired: dict[int, TestSetup], failed: set[int]) -> list[str]:
    """Result codes that would leave a result without a single test to go to."""
    errors = []
    by_code = defaultdict(list)
    for number, entry in desired.items():
        code = entry.profile.result_label if entry.profile else ""
        if not code or number in failed:
            continue
        if not is_single_result_code(code):
            errors.append(
                f"Test {number}: result code {code!r} is not a single code. "
                "Results are matched on the exact OBX-3 code."
            )
        by_code[code].append(number)
    for code, numbers in by_code.items():
        if len(numbers) > 1:
            errors.append(
                f"Result code {code} is used by tests "
                f"{', '.join(str(n) for n in numbers)}; a result can only "
                "reach one test."
            )
    return errors


_FIELD_LABELS = {
    "profile_code": ORDER_CODE,
    "profile_name": ORDER_NAME,
    "result_label": RESULT_CODE,
    "materials": MATERIALS,
    "material_codes": MATERIAL_CODES,
    "n_materials": N_MATERIALS,
    "require_additional": ADDITIONAL,
    "fallback": OTHER_VALUES,
    "price_vct": PRICE_VCT,
    "price_kk": PRICE_KK,
    "note": NOTE,
}


def _show(value) -> str:
    if isinstance(value, tuple):
        value = ", ".join(value)
    if isinstance(value, bool):
        value = _yes_no(value)
    return "(empty)" if value in (None, "") else str(value)


def _profile_details(before: ProfileData | None, after: ProfileData | None):
    if before and not after:
        return "Remove", ["No longer offered by the laboratory."]
    if after and not before:
        return "Add", [
            f"{label}: {_show(getattr(after, name))}"
            for name, label in _FIELD_LABELS.items()
            if getattr(after, name) not in ("", (), None)
        ]
    if after and before:
        return "Change", [
            f"{label}: {_show(getattr(before, name))} → {_show(getattr(after, name))}"
            for name, label in _FIELD_LABELS.items()
            if getattr(before, name) != getattr(after, name)
        ]
    return None, []


def _mapping_details(before: dict[str, str], after: dict[str, str]) -> list[str]:
    details = []
    for text in sorted(set(before) | set(after)):
        old, new = before.get(text), after.get(text)
        if old == new:
            continue
        if old is None:
            details.append(f"Lab text added: {text} → {new}")
        elif new is None:
            details.append(f"Lab text removed: {text} → {old}")
        else:
            details.append(f"Lab text changed: {text} → {old} → {new}")
    return details


def _changes(current: dict[int, TestSetup], desired: dict[int, TestSetup]):
    changes = []
    for number, entry in desired.items():
        before = current[number]
        action, details = _profile_details(before.profile, entry.profile)
        if action is None:
            continue
        details += _mapping_details(before.mappings, entry.mappings)
        if details:
            changes.append(Change(number, entry.kind.name, action, details))
    return changes


def plan_import(content: bytes, laboratory: Laboratory) -> ImportPlan:
    current = current_setup(laboratory)
    desired, errors = read_workbook(content, laboratory, current)
    return ImportPlan(
        laboratory=laboratory,
        setup=desired,
        changes=[] if errors else _changes(current, desired),
        errors=errors,
        problems=find_problems(desired, received_codes(laboratory)),
    )


def change_summary(changes: list[Change]) -> str:
    """The changes as plain text, one line per change, for the audit trail."""
    return "\n".join(
        f"{change.number} - {change.test} ({change.action}): {detail}"
        for change in changes
        for detail in change.details
    )


def _mark_history(profile: Any, reason: str, user) -> None:
    """Names the import and its user in the history entry of the next save."""
    profile._change_reason = reason
    profile._history_user = user


def _save_mappings(profile: TestProfile, mappings: dict[str, str], options) -> None:
    existing = {m.result_text: m for m in profile.result_mappings.all()}
    for text, mapping in existing.items():
        if text not in mappings:
            mapping.delete()
    for text, label in mappings.items():
        option = options[(profile.test_kind_id, label)]
        mapping = existing.get(text)
        if mapping is None:
            ResultMapping.objects.create(
                profile=profile, result_text=text, result_option=option
            )
        elif mapping.result_option_id != option.pk:
            mapping.result_option = option
            mapping.save(update_fields=["result_option"])


@transaction.atomic
def apply_import(
    plan: ImportPlan, *, content: bytes, filename: str, user=None
) -> MappingImport:
    """Applies the plan and records it, with the uploaded file, for the audit trail."""
    if plan.errors:
        raise ValueError("An import with errors cannot be applied.")

    laboratory = plan.laboratory
    record = MappingImport(
        laboratory=laboratory,
        filename=filename,
        imported_by=user,
        changes=change_summary(plan.changes),
    )
    record.file.save(filename, ContentFile(content), save=False)
    record.save()
    # Shown in the history of every profile the import touches; the history
    # keeps 100 characters of it.
    reason = f"Mapping import #{record.pk} ({filename})"[:100]

    profiles = {
        profile.test_kind_id: profile
        for profile in TestProfile.objects.select_for_update().filter(
            laboratory=laboratory
        )
    }
    options = {
        (option.test_kind_id, option.label): option
        for option in TestResultOption.objects.all()
    }

    for number in sorted(change.number for change in plan.changes):
        entry = plan.setup[number]
        profile = profiles.get(entry.kind.pk)
        data = entry.profile

        if data is None:
            if profile:
                _mark_history(profile, reason, user)
                profile.delete()
            continue

        if profile is None:
            profile = TestProfile(laboratory=laboratory, test_kind=entry.kind)
        profile.profile_code = data.profile_code
        profile.profile_name = data.profile_name
        profile.result_label = data.result_label
        profile.materials = list(data.materials)
        profile.material_codes = list(data.material_codes)
        profile.n_materials = data.n_materials
        profile.require_additional = data.require_additional
        profile.fallback_result_option = (
            options[(entry.kind.pk, data.fallback)] if data.fallback else None
        )
        profile.price_vct = data.price_vct
        profile.price_kk = data.price_kk
        profile.note = data.note
        _mark_history(profile, reason, user)
        profile.save()
        _save_mappings(profile, entry.mappings, options)

    return record
