import datetime as dt
import io
from pathlib import Path
from tempfile import TemporaryDirectory

import openpyxl
from django.contrib.auth.models import User
from django.core.management import CommandError, call_command
from django.test import TestCase
from django.utils import timezone

from sure.cases import filter_questions_for_location
from sure.models import (
    Case,
    ClientAnswer,
    ClientQuestion,
    ConsultantAnswer,
    Questionnaire,
    ReportField,
    ReportFieldKind,
    ReportForm,
    ReportFormFile,
    ReportSource,
    Visit,
)
from sure.remap import (
    REMOVED,
    RemapError,
    collect_rows,
    read_mapping,
    remap,
    write_mapping_workbook,
)
from tenants.models import Location, Tenant

SPLIT_AT = timezone.make_aware(dt.datetime(2026, 6, 1, 9, 30))


class RemapTestCase(TestCase):
    def setUp(self):
        owner = User.objects.create_user(username="owner", password="pw")
        tenant = Tenant.objects.create(name="Tenant", owner=owner)
        self.location = Location.objects.create(tenant=tenant, name="Center")
        self.questionnaire = Questionnaire.objects.create(name="VCT")
        section = self.questionnaire.sections.create(title="About you")
        self.gender = section.client_questions.create(
            code="SEDFACT-GENDER", question_text="Today, you are:", order=0
        )
        self.man = self.gender.options.create(code="1", text="Man", order=0)
        self.woman = self.gender.options.create(code="2", text="Woman", order=1)
        self.gender.options.create(code="4", text="Other", allow_text=True, order=2)
        removed = self.gender.options.create(
            code="99", text="I don't want to say.", order=3
        )
        removed.delete()

        self.partners = section.client_questions.create(
            code="SEXHEALTH-PARTNERSGENDER",
            question_text="With whom have you had sex in the last 12 months?",
            format="multiple choice",
            order=1,
        )
        self.partners.options.create(code="1", text="Cis men", order=0)
        self.partners.options.create(code="97", text="I'm not sure.", order=1)
        self.partners.show_for_options.set([self.woman])

        self.reminder = self.questionnaire.consultant_questions.create(
            code="REMINDER", question_text="I recommend another screening."
        )
        self.reminder.options.create(code="1", text="2 weeks", order=0)
        self.reminder.options.create(code="97", text="No reminder useful", order=1)

        case = Case.objects.create(id="1234567", location=self.location)
        self.visit = Visit.objects.create(case=case, questionnaire=self.questionnaire)

    def client_answer(self, question, choices, texts=None, created_at=None):
        answer = ClientAnswer.objects.create(
            visit=self.visit,
            question=question,
            choices=choices,
            texts=texts or ["-"] * len(choices),
        )
        if created_at:
            ClientAnswer.objects.filter(pk=answer.pk).update(created_at=created_at)
        return answer

    def mapping(self, questions=None, options=None):
        """The sheet with every code unchanged, then the given changes."""
        question_rows, option_rows = collect_rows([self.questionnaire])
        for row in question_rows:
            for key, value in (questions or {}).get(row.code, {}).items():
                setattr(row, key, value)
        for row in option_rows:
            row.new_code = (options or {}).get(row.question, {}).get(row.code, row.code)
        return read_mapping(
            io.BytesIO(write_mapping_workbook(question_rows, option_rows))
        )

    def codebook_mapping(self):
        return self.mapping(
            questions={
                "SEDFACT-GENDER": {"new_code": "GENDER"},
                "SEXHEALTH-PARTNERSGENDER": {
                    "new_code": "PARTNERSGENDER_2026",
                    "split_at": SPLIT_AT,
                    "split_code": "PARTNERSGENDER_2026A",
                },
                "REMINDER": {"new_code": "CONSULTANT_reminder"},
            },
            options={
                "SEDFACT-GENDER": {"1": "2", "2": "1", "4": "96", "99": "97"},
                "SEXHEALTH-PARTNERSGENDER": {"97": "98"},
                "REMINDER": {"97": "0"},
            },
        )


class MappingSheetTest(RemapTestCase):
    def test_lists_every_code_also_the_removed_ones(self):
        self.client_answer(self.gender, [1])
        self.client_answer(self.gender, [99])

        question_rows, option_rows = collect_rows([self.questionnaire])

        self.assertEqual(
            [(row.part, row.code, row.answers) for row in question_rows],
            [
                ("Client", "SEDFACT-GENDER", 2),
                ("Client", "SEXHEALTH-PARTNERSGENDER", 0),
                ("Consultant", "REMINDER", 0),
            ],
        )
        gender = [row for row in option_rows if row.question == "SEDFACT-GENDER"]
        self.assertEqual(
            [(row.code, row.text, row.answers) for row in gender],
            [
                ("1", "Man", 1),
                ("2", "Woman", 0),
                ("4", "Other", 0),
                ("99", "I don't want to say.", 1),
            ],
        )
        self.assertEqual(gender[-1].status, REMOVED)

    def test_sheet_reads_back_as_written(self):
        mapping = {m.code: m for m in self.codebook_mapping()}

        gender = mapping["SEDFACT-GENDER"]
        self.assertEqual(gender.new_code, "GENDER")
        self.assertEqual(gender.options, {"1": "2", "2": "1", "4": "96"})
        partners = mapping["SEXHEALTH-PARTNERSGENDER"]
        self.assertEqual(partners.split_at, SPLIT_AT)
        self.assertEqual(partners.split_code, "PARTNERSGENDER_2026A")

    def test_codes_typed_as_numbers_or_text_are_the_same(self):
        question_rows, option_rows = collect_rows([self.questionnaire])
        workbook = openpyxl.load_workbook(
            io.BytesIO(write_mapping_workbook(question_rows, option_rows))
        )
        sheet = workbook["Options"]
        sheet["F2"] = "2"
        sheet["F3"] = 1.0
        output = io.BytesIO()
        workbook.save(output)
        output.seek(0)

        gender = next(m for m in read_mapping(output) if m.code == "SEDFACT-GENDER")
        self.assertEqual(gender.options["1"], "2")
        self.assertEqual(gender.options["2"], "1")


class RemapTest(RemapTestCase):
    def test_recodes_questions_options_and_answers(self):
        man = self.client_answer(self.gender, [1], ["Man"])
        refused = self.client_answer(self.gender, [99], ["I don't want to say."])
        other = self.client_answer(self.gender, [4], ["Agender"])
        reminder = ConsultantAnswer.objects.create(
            visit=self.visit, question=self.reminder, choices=[97], texts=["-"]
        )

        remap(self.codebook_mapping(), commit=True)

        self.gender.refresh_from_db()
        self.assertEqual(self.gender.code, "GENDER")
        self.assertEqual(
            list(self.gender.options.order_by("order").values_list("code", "text")),
            [("2", "Man"), ("1", "Woman"), ("96", "Other")],
        )
        man.refresh_from_db()
        refused.refresh_from_db()
        other.refresh_from_db()
        reminder.refresh_from_db()
        self.assertEqual((man.choices, man.texts), ([2], ["Man"]))
        self.assertEqual(refused.choices, [97])
        self.assertEqual((other.choices, other.texts), ([96], ["Agender"]))
        self.assertEqual(reminder.choices, [0])
        self.reminder.refresh_from_db()
        self.assertEqual(self.reminder.code, "CONSULTANT_reminder")

    def test_conditions_follow_the_recoded_option(self):
        remap(self.codebook_mapping(), commit=True)

        self.partners.refresh_from_db()
        self.assertEqual(
            [(o.question.code, o.code) for o in self.partners.show_for_options.all()],
            [("GENDER", "1")],
        )

    def test_split_moves_earlier_answers_to_an_archived_copy(self):
        before = self.client_answer(
            self.partners, [97], created_at=SPLIT_AT - dt.timedelta(minutes=1)
        )
        after = self.client_answer(self.partners, [1], created_at=SPLIT_AT)

        lines = remap(self.codebook_mapping(), commit=True)

        copy = ClientQuestion.objects.get(code="PARTNERSGENDER_2026A")
        self.assertTrue(copy.archived)
        self.assertEqual(copy.section, self.partners.section)
        self.assertEqual(
            sorted(copy.options.values_list("code", flat=True)), ["1", "98"]
        )
        self.assertEqual(
            [(o.question.code, o.code) for o in copy.show_for_options.all()],
            [("GENDER", "1")],
        )
        before.refresh_from_db()
        after.refresh_from_db()
        self.assertEqual((before.question, before.choices), (copy, [98]))
        self.assertEqual(before.question_id, copy.pk)
        self.assertEqual(after.question_id, self.partners.pk)
        self.assertIn(
            "    1 answers before 2026-06-01 09:30 moved to the archived PARTNERSGENDER_2026A",
            lines,
        )

        visible = filter_questions_for_location(
            ClientQuestion.objects.all(),
            self.location.excluded_questions,
            self.location.included_questions,
        )
        self.assertNotIn(copy, visible)

    def test_codes_appearing_twice_are_kept_once(self):
        self.gender.format = "multiple choice"
        self.gender.save()
        answer = self.client_answer(self.gender, [4, 99], ["Agender", "-"])

        remap(
            self.mapping(options={"SEDFACT-GENDER": {"4": "96", "99": "96"}}),
            commit=True,
        )

        answer.refresh_from_db()
        self.assertEqual((answer.choices, answer.texts), ([96], ["Agender"]))

    def test_report_fields_follow_the_question(self):
        form = ReportForm.objects.create(name="BAG")
        [file] = ReportFormFile.objects.bulk_create(
            [ReportFormFile(form=form, language="de", pdf="report_forms/bag.pdf")]
        )
        field = ReportField.objects.create(
            file=file,
            number=1,
            name="Woman",
            kind=ReportFieldKind.CHECKBOX,
            source=ReportSource.CLIENT_ANSWER,
            question_code="SEDFACT-GENDER",
            value="2, 4",
        )

        remap(self.codebook_mapping(), commit=True)

        field.refresh_from_db()
        self.assertEqual((field.question_code, field.value), ("GENDER", "1,96"))

    def test_dry_run_changes_nothing(self):
        answer = self.client_answer(self.gender, [1])

        lines = remap(self.codebook_mapping())

        self.assertIn("VCT / Client / SEDFACT-GENDER -> GENDER", lines)
        self.assertIn("    answers 1 -> 2: 1", lines)
        self.gender.refresh_from_db()
        answer.refresh_from_db()
        self.assertEqual(self.gender.code, "SEDFACT-GENDER")
        self.assertEqual(answer.choices, [1])
        self.assertFalse(ClientQuestion.objects.filter(archived=True).exists())

    def test_warns_about_codes_the_application_needs(self):
        lines = remap(self.codebook_mapping())

        self.assertIn(
            "WARNING: sure/report_forms.py refers to the client question SEX, "
            "which would not exist",
            lines,
        )
        self.assertNotIn(
            "WARNING: sure/reminder.py refers to the consultant question "
            "CONSULTANT_reminder, which would not exist",
            lines,
        )


class RemapValidationTest(RemapTestCase):
    def problems(self, question_maps):
        with self.assertRaises(RemapError) as context:
            remap(question_maps, commit=True)
        return context.exception.problems

    def test_every_code_in_the_answers_needs_a_new_code(self):
        question_maps = self.mapping()
        self.client_answer(self.gender, [5])

        self.assertIn(
            "VCT / Client / SEDFACT-GENDER: code 5 is missing in the sheet",
            self.problems(question_maps),
        )

    def test_every_question_has_to_be_listed(self):
        question_maps = [m for m in self.mapping() if m.code != "REMINDER"]

        self.assertIn(
            "VCT / Consultant: REMINDER is missing in the sheet",
            self.problems(question_maps),
        )

    def test_options_cannot_share_a_new_code(self):
        problems = self.problems(self.mapping(options={"SEDFACT-GENDER": {"1": "2"}}))

        self.assertIn(
            "VCT / Client / SEDFACT-GENDER: 2 options get the new code 2", problems
        )

    def test_new_codes_are_unique_in_the_questionnaire(self):
        problems = self.problems(
            self.mapping(questions={"REMINDER": {"new_code": "SEDFACT-GENDER"}})
        )

        self.assertIn("VCT: the new code SEDFACT-GENDER is used 2 times", problems)

    def test_new_codes_are_numbers(self):
        problems = self.problems(
            self.mapping(options={"SEDFACT-GENDER": {"4": "other"}})
        )

        self.assertIn(
            "VCT / Client / SEDFACT-GENDER: the new code of 4 is not a number ('other')",
            problems,
        )

    def test_nothing_is_saved_when_the_sheet_is_wrong(self):
        question_maps = self.mapping(
            questions={"SEDFACT-GENDER": {"new_code": "GENDER"}},
            options={"REMINDER": {"97": "x"}},
        )

        self.problems(question_maps)

        self.gender.refresh_from_db()
        self.assertEqual(self.gender.code, "SEDFACT-GENDER")


class RemapCommandTest(RemapTestCase):
    def test_template_and_dry_run(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "mapping.xlsx"
            call_command(
                "remap_questionnaire", "template", str(path), stdout=io.StringIO()
            )
            out = io.StringIO()
            call_command("remap_questionnaire", "apply", str(path), stdout=out)

        self.assertIn("VCT / Client / SEDFACT-GENDER", out.getvalue())
        self.assertIn("Dry run, nothing was saved.", out.getvalue())

    def test_invalid_sheet_fails(self):
        question_rows, option_rows = collect_rows([self.questionnaire])
        option_rows[0].new_code = "x"
        with TemporaryDirectory() as directory:
            path = Path(directory) / "mapping.xlsx"
            path.write_bytes(write_mapping_workbook(question_rows, option_rows))
            with self.assertRaises(CommandError) as context:
                call_command("remap_questionnaire", "apply", str(path), "--commit")

        self.assertIn("is not a number", str(context.exception))
