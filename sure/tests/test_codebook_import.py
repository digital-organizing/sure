import io
from pathlib import Path

import openpyxl
from django.conf import settings
from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase

from sure.codebook_import import (
    CodebookImportError,
    import_variant,
    read_codebook,
)
from sure.models import (
    ClientOption,
    ClientQuestion,
    ConsultantQuestion,
    Questionnaire,
    Section,
)
from tenants.models import Location, Tenant

WORKBOOK_2027 = (
    Path(settings.BASE_DIR)
    / "docs/remap-2026/SURE_Questions_in_all_languages_2027-01-01.xlsx"
)

# The same order in every language, as in the app
COUNTRIES_EN = ["Switzerland", "Austria", "France", "Germany", "Italy", "Liechtenstein"]
COUNTRIES_DE = [
    "Schweiz",
    "Österreich",
    "Frankreich",
    "Deutschland",
    "Italien",
    "Liechtenstein",
]

HEADER = ["Section", None, "Item", "Code", "Format", "Specials", "EN", None, "DE", None]
VARIANTS = ["VCT", "APIS", None, None, None, None, "Text", "Label", "Text", "Label"]
ROWS = [
    ["1", "1", None, None, None, None, "About you", None, "Über dich", None],
    [
        "1_01",
        "1_01",
        "BIRTHYEAR",
        None,
        "Four-digit number",
        "-",
        "Year of birth?",
        "Year",
        "Geburtsjahr?",
        "Jahr",
    ],
    [
        "1_02",
        "1_02",
        "BIRTHCOUNTRY",
        None,
        "Single selection from list ISO 3166-1",
        "-",
        "Born where?",
        None,
        "Wo geboren?",
        None,
    ],
    [
        "1_03",
        "2_01 (not extra)",
        "INSURANCE",
        None,
        "Single choice",
        "Extra",
        "Insured?",
        None,
        "Versichert?",
        None,
    ],
    [None, None, None, 1, None, "-", "Yes", None, "Ja", None],
    [None, None, None, 0, None, "-", "No", None, "Nein", None],
    [
        "1_04",
        "n/a",
        "PARTNERS",
        None,
        "Single choice",
        "-",
        "How many partners?",
        None,
        "Wie viele?",
        None,
    ],
    [None, None, None, 0, None, "-", "0", None, "0", None],
    [None, None, None, 1, None, "-", "1", None, "1", None],
    [None, None, None, 2, None, "-", "2-5", None, "2-5", None],
    [
        None,
        None,
        None,
        97,
        None,
        "-",
        "I don't want to say.",
        None,
        "Möchte ich nicht sagen.",
        None,
    ],
    [
        "1_05",
        "n/a",
        "PRACTICES",
        None,
        "Multiple choice",
        "Conditional: PARTNERS ≥ 1 BUT ≠ I don't want to say.",
        "How?",
        None,
        "Wie?",
        None,
    ],
    [None, None, None, 1, None, "-", "Anal sex", None, "Analsex", None],
    [None, None, None, 96, None, "Allow text", "Other", None, "Anderes", None],
    [
        None,
        None,
        None,
        98,
        None,
        "Exclusive",
        "I'm not sure.",
        None,
        "Weiss nicht.",
        None,
    ],
    [
        "1_06",
        "n/a",
        "NOINSURANCE",
        None,
        "Single choice",
        "Conditional: INSURANCE ≠ Yes",
        "Why not?",
        None,
        "Warum nicht?",
        None,
    ],
    [None, None, None, 1, None, "-", "Too expensive", None, "Zu teuer", None],
    [
        "1_07",
        "n/a",
        "POSTCODE",
        None,
        "Four-digit number",
        "Conditional: BIRTHCOUNTRY = Switzerland",
        "Postcode?",
        None,
        "PLZ?",
        None,
    ],
    [
        "1_08",
        "n/a",
        "IMMIGRATION",
        None,
        "Four-digit number",
        "Conditional: BIRTHCOUNTRY ≠ Switzerland AND INSURANCE = Yes",
        "Since when?",
        None,
        "Seit wann?",
        None,
    ],
    [
        "n/a",
        "2",
        None,
        None,
        None,
        None,
        "Access\nAbout your access to care",
        None,
        "Zugang\nÜber deinen Zugang",
        None,
    ],
]


def workbook_bytes(rows=ROWS) -> io.BytesIO:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Variables"
    for row in [HEADER, VARIANTS, *rows]:
        sheet.append(row)
    output = io.BytesIO()
    workbook.save(output)
    output.seek(0)
    return output


class CodebookImportTestCase(TestCase):
    def setUp(self):
        # An existing questionnaire with the list of countries and consultant questions
        self.existing = Questionnaire.objects.create(name="VCT 2026")
        section = Section.objects.create(
            questionnaire=self.existing, title="S", order=0
        )
        country = ClientQuestion.objects.create(
            section=section, code="BIRTHCOUNTRY", format="single choice", order=0
        )
        self.countries = ClientOption.objects.create(
            question=country,
            code="1",
            text_en="Please select:",
            text_de="Bitte auswählen:",
            choices_en=COUNTRIES_EN,
            choices_de=COUNTRIES_DE,
            order=0,
        )
        reminder = ConsultantQuestion.objects.create(
            questionnaire=self.existing,
            code="CONSULTANT_reminder",
            question_text_en="Reminder",
            format="single choice",
        )
        reminder.options.create(code="1", text_en="4 weeks", order=0)
        ConsultantQuestion.objects.create(
            questionnaire=self.existing,
            code="OLD",
            format="single choice",
            archived=True,
        )


class TestImportVariant(CodebookImportTestCase):
    def run_import(
        self,
        variant="VCT",
        commit=True,
        consultant_source=None,
        location_ids=None,
    ) -> list[str]:
        return import_variant(
            read_codebook(workbook_bytes()),
            variant,
            f"{variant} 2027",
            list_source=self.countries,
            consultant_source=consultant_source,
            location_ids=location_ids,
            commit=commit,
        )

    def questions(self, name="VCT 2027"):
        return {
            q.code: q
            for q in ClientQuestion.objects.filter(section__questionnaire__name=name)
        }

    def test_sections_questions_and_translations(self):
        self.run_import()
        questionnaire = Questionnaire.objects.get(name="VCT 2027")
        self.assertEqual(
            list(questionnaire.sections.values_list("title_en", "title_de")),
            [("About you", "Über dich")],
        )
        questions = self.questions()
        self.assertEqual(
            list(questions),
            [
                "BIRTHYEAR",
                "BIRTHCOUNTRY",
                "INSURANCE",
                "PARTNERS",
                "PRACTICES",
                "NOINSURANCE",
                "POSTCODE",
                "IMMIGRATION",
            ],
        )
        birthyear = questions["BIRTHYEAR"]
        self.assertEqual(
            (
                birthyear.format,
                birthyear.validation,
                birthyear.label_en,
                birthyear.question_text_de,
            ),
            ("open text field", r"^\d{4}$", "Year", "Geburtsjahr?"),
        )
        self.assertEqual(
            list(birthyear.options.values_list("code", "allow_text")), [("1", True)]
        )
        self.assertEqual(
            list(questions["PARTNERS"].options.values_list("code", "text_de")),
            [("0", "0"), ("1", "1"), ("2", "2-5"), ("97", "Möchte ich nicht sagen.")],
        )

    def test_formats_and_option_specials(self):
        self.run_import()
        practices = self.questions()["PRACTICES"]
        self.assertEqual(practices.format, "multiple choice + open text field")
        self.assertEqual(
            list(practices.options.values_list("code", "allow_text", "exclusive")),
            [("1", False, False), ("96", True, False), ("98", False, True)],
        )

    def test_list_is_copied_with_its_placeholder(self):
        self.run_import()
        country = self.questions()["BIRTHCOUNTRY"]
        option = country.options.get()
        self.assertEqual(country.format, "single choice")
        self.assertEqual(
            (option.code, option.text_de, option.choices_de),
            ("1", "Bitte auswählen:", COUNTRIES_DE),
        )

    def test_extra_and_not_extra(self):
        self.run_import()
        self.run_import("APIS")
        self.assertTrue(self.questions()["INSURANCE"].extra_for_centers)
        self.assertFalse(self.questions("APIS 2027")["INSURANCE"].extra_for_centers)

    def test_number_places_the_question_in_the_variant(self):
        self.run_import("APIS")
        questionnaire = Questionnaire.objects.get(name="APIS 2027")
        sections = list(questionnaire.sections.order_by("order"))
        self.assertEqual(
            [(s.title_en, s.description_en) for s in sections],  # ty: ignore[missing-attribute]
            [("About you", ""), ("Access", "About your access to care")],
        )
        self.assertEqual(
            list(sections[1].client_questions.values_list("code", flat=True)),
            ["INSURANCE"],
        )

    def test_conditions(self):
        report = self.run_import()
        questions = self.questions()

        def shown_for(code):
            return sorted(
                (o.question.code, o.code)
                for o in questions[code].show_for_options.all()
            )

        self.assertEqual(shown_for("PRACTICES"), [("PARTNERS", "1"), ("PARTNERS", "2")])
        self.assertEqual(shown_for("NOINSURANCE"), [("INSURANCE", "0")])
        self.assertNotIn("WARNING", "\n".join(report))

        def conditions(code):
            return [
                (
                    c.depends_on.code,
                    c.negate,
                    sorted(o.code for o in c.options.all()),
                    c.entries,
                )
                for c in questions[code].conditions.order_by("pk")
            ]

        self.assertEqual(shown_for("POSTCODE"), [])
        self.assertEqual(
            conditions("POSTCODE"), [("BIRTHCOUNTRY", False, [], ["Switzerland"])]
        )
        self.assertEqual(
            conditions("IMMIGRATION"),
            [
                ("BIRTHCOUNTRY", True, [], ["Switzerland"]),
                ("INSURANCE", False, ["1"], []),
            ],
        )
        self.assertIn(
            "  IMMIGRATION shown for BIRTHCOUNTRY ≠ Switzerland AND INSURANCE = 1",
            report,
        )

    def test_unknown_list_entry_is_a_warning(self):
        rows = [
            *ROWS[:-1],
            [
                "1_09",
                "n/a",
                "NARNIA",
                None,
                "Four-digit number",
                "Conditional: BIRTHCOUNTRY = Narnia",
                "?",
                None,
                None,
                None,
            ],
        ]
        report = import_variant(
            read_codebook(workbook_bytes(rows)),
            "VCT",
            "VCT 2027",
            list_source=self.countries,
        )
        self.assertIn(
            "WARNING: NARNIA is shown to everyone, its condition names Narnia, which "
            "is not in the list: Conditional: BIRTHCOUNTRY = Narnia",
            report,
        )

    def test_consultant_questions_and_locations(self):
        user = User.objects.create_user(username="owner", password="pw")
        tenant = Tenant.objects.create(name="Tenant", owner=user)
        location = Location.objects.create(name="Test location", tenant=tenant)

        self.run_import(consultant_source=self.existing, location_ids=[location.pk])

        questionnaire = Questionnaire.objects.get(name="VCT 2027")
        reminder = questionnaire.consultant_questions.get()
        self.assertEqual(
            (reminder.code, list(reminder.options.values_list("code", "text_en"))),
            ("CONSULTANT_reminder", [("1", "4 weeks")]),
        )
        self.assertEqual(list(questionnaire.locations.all()), [location])

    def test_dry_run_saves_nothing(self):
        report = self.run_import(commit=False)
        self.assertEqual(report[-1], "Dry run, nothing was saved.")
        self.assertFalse(Questionnaire.objects.filter(name="VCT 2027").exists())

    def test_refuses_an_existing_name_and_unknown_variant(self):
        self.run_import()
        with self.assertRaises(CodebookImportError):
            self.run_import()
        with self.assertRaises(CodebookImportError):
            self.run_import("Outreach")

    def test_refuses_unknown_formats_and_missing_sections(self):
        rows = [
            *ROWS,
            ["9_01", "n/a", "ODD", None, "Slider", "-", "Odd?", None, None, None],
        ]
        with self.assertRaises(CodebookImportError) as raised:
            import_variant(
                read_codebook(workbook_bytes(rows)),
                "VCT",
                "VCT 2027",
                list_source=self.countries,
            )
        self.assertEqual(
            raised.exception.problems,
            [
                "Row 23: ODD has number 9_01, but there is no section 9",
                "Row 23: ODD has the unknown format 'Slider'",
            ],
        )


class TestImportWorkbook2027(CodebookImportTestCase):
    """The workbook AHS sent for 2027 imports in all its variants."""

    def test_variants(self):
        expected = {"VCT": 47, "OutreachMSM": 34, "APIS": 32}
        for variant, count in expected.items():
            output = io.StringIO()
            call_command(
                "import_codebook",
                str(WORKBOOK_2027),
                variant=variant,
                name=f"{variant} 2027",
                consultant_from=self.existing.pk,
                commit=True,
                stdout=output,
            )
            report = output.getvalue().splitlines()
            self.assertEqual(report[-1], "Saved.")
            self.assertEqual(
                ClientQuestion.objects.filter(
                    section__questionnaire__name=f"{variant} 2027"
                ).count(),
                count,
            )
            self.assertFalse(
                [line for line in report if "is shown to everyone" in line]
            )

        vct = {
            q.code: q
            for q in ClientQuestion.objects.filter(
                section__questionnaire__name="VCT 2027"
            )
        }
        self.assertEqual(
            sorted(o.code for o in vct["PARTNERSGENDER"].show_for_options.all()),
            ["1", "2", "3", "4"],
        )
        self.assertEqual(
            sorted(o.code for o in vct["CAGEAID_1"].show_for_options.all()),
            ["1", "2", "3", "96"],
        )
        self.assertEqual(vct["POSTCODE_5"].validation, r"^\d{5}$")
        self.assertEqual(
            [
                (c.depends_on.code, c.negate, c.entries)
                for c in vct["IMMIGRATIONYEAR"].conditions.order_by("pk")
            ],
            [
                ("BIRTHCOUNTRY", True, ["Switzerland"]),
                ("RESIDENCECOUNTRY", False, ["Switzerland"]),
            ],
        )
        self.assertEqual(
            vct["POSTCODE_5"].conditions.get().entries,
            ["Austria", "France", "Germany", "Italy"],
        )
        self.assertEqual(
            vct["RESIDENCECOUNTRY"].options.get().choices_en[0],  # ty: ignore[missing-attribute]
            "Switzerland",
        )
