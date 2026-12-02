"""Round trip of a laboratory's test mapping through Excel.

The setup mirrors staging in November 2026, where three results from Team W
would have been recorded as "unclear" or dropped: result codes entered as
lists ("CMT, TRES"), no option for other values and no lab texts at all.
"""

import datetime as dt
import io
from pathlib import Path

import openpyxl
from django.contrib.auth.models import Permission, User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django_otp.plugins.otp_totp.models import TOTPDevice

from labor.mapping import (
    ADDITIONAL,
    LAB_NAME,
    LAB_TEXT,
    MATERIAL_CODES,
    MATERIALS,
    NOTE,
    NUMBER,
    ORDER_CODE,
    ORDER_NAME,
    OTHER_VALUES,
    PRICE_KK,
    PRICE_VCT,
    RECEIVED_SHEET,
    RESULT_CODE,
    RESULT_OPTION,
    RESULTS_SHEET,
    TESTS_SHEET,
    VALUES_RECEIVED,
    apply_import,
    export_workbook,
    plan_import,
)
from labor.models import (
    HL7Result,
    Laboratory,
    LabOrder,
    LabOrderCounter,
    LocationToLab,
    MappingImport,
    ResultMapping,
    TestProfile,
)
from labor.service import parse_hl7_to_db
from sure.models import (
    Case,
    Questionnaire,
    Test,
    TestCategory,
    TestKind,
    TestResultOption,
    Visit,
)
from tenants.models import Location, Tenant

RESULT_FILE = Path(__file__).resolve().parent / "bsp_result_befund.hl7"

REACTIVE = ["unclear", "reactive", "negative"]
IMMUNITY = ["unclear", "not sufficient", "sufficient"]

#: number, name, options, rapid
KINDS = [
    (11, "HIV 1+2 Ag+Ak", REACTIVE, False),
    (12, "HIV Rapid Test", REACTIVE, True),
    (21, "Syphilis Screen", REACTIVE, False),
    (22, "Syphilis TPHA", REACTIVE, False),
    (23, "Syphilis VDRL", REACTIVE, False),
    (31, "Chlamydia PCR pooled", REACTIVE, False),
    (40, "Pregnancy", ["pregnant", "not pregnant", "unclear"], False),
    (41, "Gonorrhoea PCR pooled", REACTIVE, False),
    (52, "Hepatitis A immunity", IMMUNITY, False),
    (54, "Hepatitis B anti-HBs", IMMUNITY, False),
    (55, "Hepatitis B anti-HBc", REACTIVE, False),
    (56, "Hepatitis B HBsAg", REACTIVE, False),
    (62, "Hepatitis C anti-HCV", REACTIVE, False),
]

#: number -> order code, order name, result code, option for other values;
#: as on staging
PROFILES = {
    11: ("401", "HIV I/II, Ag/Ak", "HIVDUO", "unclear"),
    21: ("449", "Lues: Treponema pallidum Ak Screen", "TRES", "unclear"),
    23: ("448", "Lues: VDRL", "CMT, TRES", None),
    31: ("456", "Chlamydia + Gonorrhoe", "CHTPCR, GOPCR", "unclear"),
    40: ("200", "β-hCG (Schwangerschaft)", "HCGS", "unclear"),
    41: ("456", "Chlamydia + Gonorrhoe", "CHTPCR, GOPCR", "unclear"),
    52: ("412", "Hepatitis A: anti-HAV IgG", "AHA", None),
    54: ("416", "Hepatitis B: anti-HBs quantitativ", "AHBSI", "unclear"),
    55: ("415", "Hepatitis B: anti-HBc IgG", "AHBC", "unclear"),
    56: ("413", "Hepatitis B: HBs-Antigen", "HBSAG", "unclear"),
    62: ("421", "Hepatitis C: anti-HCV", "AHC", "unclear"),
}

#: Tests sheet columns that leave a test not offered when emptied.
PROFILE_CELLS = [
    ORDER_CODE,
    ORDER_NAME,
    RESULT_CODE,
    MATERIALS,
    MATERIAL_CODES,
    PRICE_VCT,
    PRICE_KK,
    NOTE,
]

# Imports keep the uploaded file; rendered admin pages need static files
# without a manifest.
PLAIN_STATICFILES = {
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}


class Workbook:
    """An exported mapping, edited the way someone would in Excel."""

    def __init__(self, content: bytes):
        self.book = openpyxl.load_workbook(io.BytesIO(content))

    def rows(self, sheet: str) -> list[dict]:
        header = [cell.value for cell in self.book[sheet][1]]
        return [
            dict(zip(header, values))
            for values in self.book[sheet].iter_rows(min_row=2, values_only=True)
            if any(value is not None for value in values)
        ]

    def test_row(self, number: int) -> dict:
        return next(r for r in self.rows(TESTS_SHEET) if r[NUMBER] == number)

    def result_rows(self, number: int) -> dict[str, dict]:
        return {
            r[RESULT_OPTION]: r for r in self.rows(RESULTS_SHEET) if r[NUMBER] == number
        }

    def _cells(self, sheet_name: str, match: dict):
        sheet = self.book[sheet_name]
        header = [cell.value for cell in sheet[1]]
        for row in sheet.iter_rows(min_row=2):
            if all(row[header.index(k)].value == v for k, v in match.items()):
                return {title: row[index] for index, title in enumerate(header)}
        raise AssertionError(f"No row {match} on {sheet_name}")

    def set(self, number: int, values: dict) -> None:
        cells = self._cells(TESTS_SHEET, {NUMBER: number})
        for title, value in values.items():
            cells[title].value = value

    def set_result(self, number: int, option: str, **values) -> None:
        cells = self._cells(RESULTS_SHEET, {NUMBER: number, RESULT_OPTION: option})
        for title, value in values.items():
            cells[title].value = value

    def save(self) -> bytes:
        output = io.BytesIO()
        self.book.save(output)
        return output.getvalue()


@override_settings(STORAGES=PLAIN_STATICFILES)
class MappingTestCase(TestCase):
    def setUp(self):
        self.laboratory = Laboratory.objects.create(name="labor team")
        category = TestCategory.objects.create(number=1, name="STI")
        self.kinds = {}
        self.options = {}
        for number, name, labels, rapid in KINDS:
            kind = TestKind.objects.create(
                category=category, number=number, name=name, rapid=rapid
            )
            self.kinds[number] = kind
            for label in labels:
                self.options[number, label] = TestResultOption.objects.create(
                    test_kind=kind, label=label
                )
        for number, (code, name, result_code, fallback) in PROFILES.items():
            TestProfile.objects.create(
                laboratory=self.laboratory,
                test_kind=self.kinds[number],
                profile_code=code,
                profile_name=name,
                result_label=result_code,
                fallback_result_option=self.options[number, fallback]
                if fallback
                else None,
                materials=["Serum 1ml"],
                material_codes=["S"],
            )

    def apply(self, plan, content=b"xlsx"):
        return apply_import(plan, content=content, filename="mapping.xlsx")

    def export(self) -> Workbook:
        return Workbook(export_workbook(self.laboratory))

    def fixed_export(self) -> Workbook:
        """The export with what staging needs to process the November results."""
        workbook = self.export()
        workbook.set(23, {RESULT_CODE: "CMT"})
        workbook.set(31, {RESULT_CODE: "CHTPCR"})
        workbook.set(41, {RESULT_CODE: "GOPCR"})
        workbook.set_result(23, "unclear", **{OTHER_VALUES: "yes"})
        workbook.set_result(52, "unclear", **{OTHER_VALUES: "yes"})
        return workbook

    def receive_result(self) -> None:
        HL7Result.objects.create(
            laboratory=self.laboratory,
            content=RESULT_FILE.read_bytes().decode("utf-8"),
        )

    def profile(self, number: int) -> TestProfile:
        return TestProfile.objects.get(
            laboratory=self.laboratory, test_kind=self.kinds[number]
        )


class ExportTests(MappingTestCase):
    def test_lists_every_lab_test_in_sure(self):
        rows = self.export().rows(TESTS_SHEET)

        # Rapid tests never go to a laboratory.
        self.assertEqual(
            [row[NUMBER] for row in rows], [k[0] for k in KINDS if not k[3]]
        )
        self.assertEqual(self.export().test_row(22)[ORDER_CODE], None)

    def test_lists_every_result_option_with_its_lab_texts(self):
        ResultMapping.objects.create(
            profile=self.profile(11),
            result_text="negativ",
            result_option=self.options[11, "negative"],
        )
        ResultMapping.objects.create(
            profile=self.profile(11),
            result_text="neg.",
            result_option=self.options[11, "negative"],
        )

        results = self.export().result_rows(11)

        self.assertEqual(set(results), set(REACTIVE))
        self.assertEqual(results["negative"][LAB_TEXT], "neg.; negativ")
        self.assertEqual(results["unclear"][OTHER_VALUES], "yes")
        self.assertIsNone(results["reactive"][OTHER_VALUES])

    def test_received_values_follow_the_result_code_entered(self):
        # The lookups are formulas, so they also cover a result code typed in
        # after the export; LibreOffice calculates them, see the module docs.
        self.receive_result()

        workbook = self.export()
        tests = workbook.book[TESTS_SHEET]
        results = workbook.book[RESULTS_SHEET]

        self.assertIn("VLOOKUP($E2,'Received codes'!$A:$B,2,FALSE)", tests["F2"].value)
        self.assertIn("VLOOKUP(VLOOKUP($A2,'Tests'!$A:$E,5,FALSE)", results["F2"].value)
        self.assertTrue(workbook.book.calculation.fullCalcOnLoad)

    def test_lists_the_codes_the_laboratory_sent(self):
        self.receive_result()

        received = {
            row["Result code"]: row for row in self.export().rows(RECEIVED_SHEET)
        }

        self.assertEqual(received["CMT"][VALUES_RECEIVED], "1:1")
        self.assertEqual(received["CMT"][LAB_NAME], "Treponema VDRL")
        self.assertEqual(received["CMT"]["Reference range"], "<1:2")
        self.assertEqual(received["AHA"]["Unit"], "MOC")

    def test_only_the_cells_to_fill_in_are_open(self):
        workbook = self.export()
        tests = workbook.book[TESTS_SHEET]
        results = workbook.book[RESULTS_SHEET]

        self.assertTrue(tests.protection.sheet)
        self.assertTrue(results.protection.sheet)
        self.assertTrue(tests["B2"].protection.locked)  # test name
        self.assertFalse(tests["E2"].protection.locked)  # result code
        self.assertTrue(results["C2"].protection.locked)  # result option
        self.assertFalse(results["D2"].protection.locked)  # lab text
        # Typed as text, so Excel keeps 1:1 instead of turning it into a time.
        self.assertEqual(results["D2"].number_format, "@")


class ImportTests(MappingTestCase):
    def test_unchanged_export_of_a_valid_mapping_changes_nothing(self):
        self.apply(plan_import(self.fixed_export().save(), self.laboratory))

        plan = plan_import(self.export().save(), self.laboratory)

        self.assertEqual(plan.errors, [])
        self.assertEqual(plan.changes, [])

    def test_result_codes_entered_as_lists_block_the_import(self):
        plan = plan_import(self.export().save(), self.laboratory)

        self.assertFalse(plan.can_apply)
        self.assertTrue(any("'CMT, TRES'" in error for error in plan.errors))
        self.assertTrue(any("'CHTPCR, GOPCR'" in error for error in plan.errors))

    def test_fixed_mapping_processes_the_november_result(self):
        workbook = self.fixed_export()
        workbook.set_result(11, "negative", **{LAB_TEXT: "negativ; neg."})

        plan = plan_import(workbook.save(), self.laboratory)
        self.assertEqual(plan.errors, [])
        self.assertEqual(
            {change.number: change.details for change in plan.changes},
            {
                11: [
                    "Lab text added: neg. → negative",
                    "Lab text added: negativ → negative",
                ],
                23: [
                    "Result code (OBX-3): CMT, TRES → CMT",
                    "Use for other values: (empty) → unclear",
                ],
                31: ["Result code (OBX-3): CHTPCR, GOPCR → CHTPCR"],
                41: ["Result code (OBX-3): CHTPCR, GOPCR → GOPCR"],
                52: ["Use for other values: (empty) → unclear"],
            },
        )
        self.apply(plan)

        self.assertEqual(self.profile(23).result_label, "CMT")
        self.assertEqual(
            self.profile(52).fallback_result_option, self.options[52, "unclear"]
        )
        self.assertEqual(
            {
                (m.result_text, m.result_option.label)
                for m in ResultMapping.objects.filter(profile=self.profile(11))
            },
            {("negativ", "negative"), ("neg.", "negative")},
        )

        visit = self._visit_with_order("96100001297807")
        parse_hl7_to_db(RESULT_FILE.read_bytes().decode("utf-8"))

        results = {
            test.test_kind.number: test.results.get()
            for test in Test.objects.filter(visit=visit)
        }
        # Previously HIV was "unclear", VDRL and hepatitis A were dropped.
        self.assertEqual(results[11].result_option.label, "negative")
        self.assertEqual(results[23].result_option.label, "unclear")
        self.assertEqual(results[23].note, "1:1")
        self.assertEqual(results[52].note, "0.5")
        self.assertEqual(results[21].note, "0.5")
        self.assertEqual(sorted(results), [11, 21, 23, 40, 52, 54, 55, 56, 62])

    def _visit_with_order(self, order_number: str) -> Visit:
        owner = User.objects.create_user(username="owner", password="pw")
        tenant = Tenant.objects.create(name="Test d/o", owner=owner)
        location = Location.objects.create(tenant=tenant, name="Büro Langstrasse")
        counter = LabOrderCounter.objects.create(
            nr_kreis="9610", base_number="0001297740"
        )
        LocationToLab.objects.create(
            labor=self.laboratory, location=location, client_code="XXWPET"
        )
        visit = Visit.objects.create(
            case=Case.objects.create(id="tuvx9sb", location=location),
            questionnaire=Questionnaire.objects.create(name="Q"),
        )
        LabOrder.objects.create(
            visit=visit, lab_order_counter=counter, order_number=order_number
        )
        return visit

    def test_removed_lab_text_and_test_are_shown_and_applied(self):
        mapping = ResultMapping.objects.create(
            profile=self.profile(11),
            result_text="negativ",
            result_option=self.options[11, "negative"],
        )
        workbook = self.fixed_export()
        workbook.set_result(11, "negative", **{LAB_TEXT: None})
        workbook.set(62, dict.fromkeys(PROFILE_CELLS))
        workbook.set_result(62, "unclear", **{OTHER_VALUES: None})

        plan = plan_import(workbook.save(), self.laboratory)
        changes = {change.number: change for change in plan.changes}

        self.assertEqual(plan.errors, [])
        self.assertEqual(changes[11].details, ["Lab text removed: negativ → negative"])
        self.assertEqual(changes[62].action, "Remove")
        self.apply(plan)
        self.assertFalse(ResultMapping.objects.filter(pk=mapping.pk).exists())
        self.assertFalse(TestProfile.objects.filter(test_kind=self.kinds[62]).exists())

    def test_new_test_is_added(self):
        workbook = self.fixed_export()
        workbook.set(
            22,
            {
                ORDER_CODE: "447",
                ORDER_NAME: "Lues: TPHA",
                RESULT_CODE: "TPHA",
                MATERIALS: "Serum 1ml",
                MATERIAL_CODES: "S",
                ADDITIONAL: "no",
            },
        )
        workbook.set_result(22, "unclear", **{OTHER_VALUES: "YES"})

        plan = plan_import(workbook.save(), self.laboratory)
        self.assertEqual(plan.errors, [])
        self.apply(plan)

        profile = self.profile(22)
        self.assertEqual(profile.result_label, "TPHA")
        self.assertEqual(profile.material_codes, ["S"])
        self.assertEqual(profile.fallback_result_option, self.options[22, "unclear"])

    def test_errors_block_the_whole_import(self):
        cases = {
            "codes as a list": lambda w: w.set(23, {RESULT_CODE: "CMT TRES"}),
            "duplicate result code": lambda w: w.set(23, {RESULT_CODE: "TRES"}),
            "materials without codes": lambda w: w.set(
                21, {MATERIALS: "Serum, EDTA", MATERIAL_CODES: "S"}
            ),
            "order code missing": lambda w: w.set(21, {ORDER_CODE: None}),
            "converted to a time": lambda w: w.set_result(
                23, "reactive", **{LAB_TEXT: dt.time(1, 1)}
            ),
            "two options for other values": lambda w: w.set_result(
                54, "sufficient", **{OTHER_VALUES: "yes"}
            ),
            "one text for two options": lambda w: (
                w.set_result(56, "negative", **{LAB_TEXT: "negativ"}),
                w.set_result(56, "reactive", **{LAB_TEXT: "positiv; negativ"}),
            ),
            "lab text for a test not offered": lambda w: w.set_result(
                22, "negative", **{LAB_TEXT: "negativ"}
            ),
            "renamed result option": lambda w: w.set_result(
                55, "negative", **{RESULT_OPTION: "negatif"}
            ),
            "unknown test": lambda w: w.set(54, {NUMBER: 999}),
        }
        for name, edit in cases.items():
            with self.subTest(name):
                workbook = self.fixed_export()
                workbook.set(11, {ORDER_NAME: "Changed as well"})
                edit(workbook)

                plan = plan_import(workbook.save(), self.laboratory)

                self.assertEqual(len(plan.errors), 1, plan.errors)
                self.assertFalse(plan.can_apply)
                with self.assertRaises(ValueError):
                    self.apply(plan)
                self.assertEqual(self.profile(11).profile_name, "HIV I/II, Ag/Ak")

    def test_preview_lists_received_texts_without_a_lab_text(self):
        self.receive_result()

        plan = plan_import(self.fixed_export().save(), self.laboratory)

        self.assertIn(
            "Received without a lab text, recorded as unclear: negativ",
            plan.problems[11],
        )
        # A measurement is recorded under "Use for other values" by design.
        self.assertNotIn(21, plan.problems)

    def test_applied_import_is_kept_for_the_audit_trail(self):
        user = User.objects.create_user(username="ahs", password="pw")
        content = self.fixed_export().save()
        plan = plan_import(content, self.laboratory)

        record = apply_import(
            plan, content=content, filename="Team W mapping.xlsx", user=user
        )

        record.refresh_from_db()
        self.assertEqual(record.laboratory, self.laboratory)
        self.assertEqual(record.imported_by, user)
        self.assertEqual(record.filename, "Team W mapping.xlsx")
        with record.file.open("rb") as stored:
            self.assertEqual(stored.read(), content)
        self.assertIn(
            "23 - Syphilis VDRL (Change): Result code (OBX-3): CMT, TRES → CMT",
            record.changes.splitlines(),
        )
        # The profile history names the import and who made it.
        latest = self.profile(23).history.first()  # ty: ignore[unresolved-attribute]
        self.assertEqual(
            latest.history_change_reason,
            f"Mapping import #{record.pk} (Team W mapping.xlsx)",
        )
        self.assertEqual(latest.history_user, user)

    def test_failed_import_is_not_recorded(self):
        plan = plan_import(self.export().save(), self.laboratory)

        with self.assertRaises(ValueError):
            self.apply(plan)
        self.assertFalse(MappingImport.objects.exists())

    def test_file_of_another_laboratory_is_refused(self):
        other = Laboratory.objects.create(name="Unilabs")

        plan = plan_import(self.fixed_export().save(), other)

        self.assertIn("another laboratory", plan.errors[0])

    def test_not_an_excel_file(self):
        plan = plan_import(b"MSH|^~\\&|LX", self.laboratory)

        self.assertEqual(plan.errors, ["The file is not an Excel file (.xlsx)."])


class ProfileValidationTests(MappingTestCase):
    def test_result_code_must_be_a_single_code(self):
        profile = self.profile(23)
        for code in ("CMT, TRES", "CMT TRES", "CMT;TRES", "CMT^VDRL"):
            profile.result_label = code
            with self.subTest(code), self.assertRaises(ValidationError) as ctx:
                profile.clean()
            self.assertIn("result_label", ctx.exception.message_dict)

    def test_result_code_must_be_unique_per_laboratory(self):
        profile = self.profile(23)
        profile.result_label = "TRES"

        with self.assertRaises(ValidationError) as ctx:
            profile.clean()
        self.assertIn("Syphilis Screen", str(ctx.exception))

        profile.result_label = " CMT "
        profile.clean()
        self.assertEqual(profile.result_label, "CMT")


class AdminTests(MappingTestCase):
    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user(
            username="ahs", password="pw", is_staff=True, is_superuser=True
        )
        self._login(self.user)

    def _login(self, user):
        device = TOTPDevice.objects.create(user=user, name="default", confirmed=True)
        self.client.force_login(user)
        session = self.client.session
        session["otp_device_id"] = device.persistent_id
        session.save()

    def _import_url(self):
        return reverse(
            "admin:labor_laboratory_mapping_import", args=[self.laboratory.pk]
        )

    def test_export_downloads_the_workbook(self):
        response = self.client.get(
            reverse("admin:labor_laboratory_export_mapping", args=[self.laboratory.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("test_mapping_labor-team.xlsx", response["Content-Disposition"])
        Workbook(response.content).test_row(23)

    def test_preview_then_confirm(self):
        upload = SimpleUploadedFile("mapping.xlsx", self.fixed_export().save())

        response = self.client.post(self._import_url(), {"mapping_file": upload})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "4 tests will change")
        self.assertContains(response, "CMT, TRES → CMT")
        self.assertEqual(self.profile(23).result_label, "CMT, TRES")
        self.assertFalse(MappingImport.objects.exists())

        response = self.client.post(
            self._import_url(),
            {
                "payload": response.context["payload"],
                "filename": response.context["filename"],
                "confirm": "on",
            },
        )

        self.assertRedirects(
            response,
            reverse("admin:labor_laboratory_change", args=[self.laboratory.pk]),
            fetch_redirect_response=False,
        )
        self.assertEqual(self.profile(23).result_label, "CMT")
        record = MappingImport.objects.get()
        self.assertEqual(record.filename, "mapping.xlsx")
        self.assertEqual(record.imported_by, self.user)

        trail = self.client.get(reverse("admin:labor_mappingimport_changelist"))
        self.assertContains(trail, "mapping.xlsx")

    def test_preview_shows_errors_and_offers_no_confirmation(self):
        upload = SimpleUploadedFile("mapping.xlsx", self.export().save())

        response = self.client.post(self._import_url(), {"mapping_file": upload})

        self.assertContains(response, "The file cannot be imported")
        self.assertNotContains(response, 'name="confirm"')

    def test_only_managers_of_the_laboratory(self):
        manager = User.objects.create_user(username="lab", password="pw", is_staff=True)
        manager.user_permissions.set(
            Permission.objects.filter(
                content_type__app_label="labor",
                codename__in=[
                    f"{verb}_{model}"
                    for verb in ("view", "add", "change", "delete")
                    for model in ("laboratory", "testprofile", "resultmapping")
                ],
            )
        )
        self._login(manager)

        self.assertEqual(self.client.get(self._import_url()).status_code, 404)

        self.laboratory.managers.add(manager)
        self.assertEqual(self.client.get(self._import_url()).status_code, 200)
