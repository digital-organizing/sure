import io

import openpyxl
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils import timezone

from sure.models import (
    Case,
    ClientAnswer,
    ClientOption,
    ClientQuestion,
    Questionnaire,
    Section,
    Visit,
    VisitExport,
)
from sure.tasks import create_export
from tenants.models import Location, Tenant

IN_MEMORY_STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}


@override_settings(STORAGES=IN_MEMORY_STORAGES)
class TestVisitExportCodebook(TestCase):
    """The visit export explains its codes with a codebook sheet per questionnaire."""

    def setUp(self):
        self.user = User.objects.create_superuser(username="admin", password="pw")
        tenant = Tenant.objects.create(name="Tenant", owner=self.user)
        location = Location.objects.create(name="Location", tenant=tenant)

        self.vct = Questionnaire.objects.create(name="VCT", order=0)
        self.outreach = Questionnaire.objects.create(
            name="Outreach gbqMSM/TSM", order=1
        )
        Questionnaire.objects.create(name="Unused", order=2)

        for questionnaire in (self.vct, self.outreach):
            section = Section.objects.create(
                questionnaire=questionnaire, title="About me", order=0
            )
            question = ClientQuestion.objects.create(
                section=section,
                code="GENDER",
                question_text="What is your gender identity?",
                format="single choice",
                order=0,
            )
            ClientOption.objects.create(
                question=question, code="1", text="Woman", order=0
            )
            ClientOption.objects.create(
                question=question, code="2", text="Man", order=1
            )
            case = Case.objects.create(location=location)
            visit = Visit.objects.create(case=case, questionnaire=questionnaire)
            ClientAnswer.objects.create(
                visit=visit, question=question, choices=[1], texts=["Woman"]
            )

    def export_workbook(self) -> openpyxl.Workbook:
        today = timezone.localdate()
        export = VisitExport.objects.create(
            user=self.user, start_date=today, end_date=today
        )
        create_export(export.pk)
        export.refresh_from_db()
        with export.file.open("rb") as file:
            return openpyxl.load_workbook(io.BytesIO(file.read()))

    def test_visits_first_then_a_codebook_per_exported_questionnaire(self):
        workbook = self.export_workbook()

        self.assertEqual(
            workbook.sheetnames,
            ["Sheet1", "Codebook VCT", "Codebook Outreach gbqMSMTSM"],
        )
        header = [cell.value for cell in workbook["Sheet1"][1]]
        self.assertIn("GENDER_codes", header)
        self.assertEqual(workbook["Sheet1"].max_row, 3)

    def test_codebook_sheet_lists_codes_and_options(self):
        sheet = self.export_workbook()["Codebook VCT"]
        rows = list(sheet.iter_rows(values_only=True))

        self.assertEqual(rows[0][:3], ("Nr", "Item", "Code"))
        self.assertIn("GENDER", [row[1] for row in rows])
        options = [(row[2], row[5]) for row in rows if row[2]]
        self.assertIn(("1", "Woman"), options)
        self.assertIn(("2", "Man"), options)
