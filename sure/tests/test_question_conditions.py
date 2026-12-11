import io

import pandas as pd
from django.contrib import admin
from django.contrib.auth.models import User
from django.test import TestCase

from sure.cases import get_client_answers_export
from sure.models import (
    Case,
    ClientAnswer,
    ClientOption,
    ClientQuestion,
    ClientQuestionCondition,
    Questionnaire,
    Section,
    Visit,
)
from sure.questionnaire import questionnaires_workbook
from sure.schema import ClientQuestionSchema
from tenants.models import Location, Tenant

COUNTRIES_EN = ["Switzerland", "Germany", "Liechtenstein"]
COUNTRIES_DE = ["Schweiz", "Deutschland", "Liechtenstein"]


class TestQuestionConditions(TestCase):
    """IMMIGRATIONYEAR is shown for BIRTHCOUNTRY ≠ Switzerland AND
    RESIDENCECOUNTRY = Switzerland, conditions on the entries of a list."""

    def setUp(self):
        user = User.objects.create_user(username="owner", password="pw")
        tenant = Tenant.objects.create(name="Tenant", owner=user)
        self.location = Location.objects.create(name="Location", tenant=tenant)
        self.questionnaire = Questionnaire.objects.create(name="VCT 2027")
        section = Section.objects.create(
            questionnaire=self.questionnaire, title="About you", order=0
        )

        def country_question(code, order):
            question = ClientQuestion.objects.create(
                section=section, code=code, format="single choice", order=order
            )
            ClientOption.objects.create(
                question=question,
                code="1",
                text_en="Please select:",
                choices_en=COUNTRIES_EN,
                choices_de=COUNTRIES_DE,
                order=0,
            )
            return question

        self.birth = country_question("BIRTHCOUNTRY", 0)
        self.residence = country_question("RESIDENCECOUNTRY", 1)
        self.year = ClientQuestion.objects.create(
            section=section,
            code="IMMIGRATIONYEAR",
            format="open text field",
            validation=r"^\d{4}$",
            order=2,
        )
        ClientOption.objects.create(question=self.year, code="1", allow_text=True)
        ClientQuestionCondition.objects.create(
            question=self.year,
            depends_on=self.birth,
            negate=True,
            entries=["Switzerland"],
        )
        ClientQuestionCondition.objects.create(
            question=self.year, depends_on=self.residence, entries=["Switzerland"]
        )

    def export(self, birth: str | None, residence: str | None, language="de"):
        case = Case.objects.create(location=self.location, language=language)
        visit = Visit.objects.create(case=case, questionnaire=self.questionnaire)
        for question, text in ((self.birth, birth), (self.residence, residence)):
            if text is not None:
                ClientAnswer.objects.create(
                    visit=visit, question=question, choices=[1], texts=[text]
                )
        ClientAnswer.objects.create(
            visit=visit, question=self.year, choices=[1], texts=["2010"]
        )
        return get_client_answers_export(visit)

    def test_export_includes_the_question_when_all_conditions_hold(self):
        row = self.export("Deutschland", "Schweiz")
        self.assertEqual(row["IMMIGRATIONYEAR_codes"], 1)
        self.assertEqual(row["BIRTHCOUNTRY_texts"], "Germany")

    def test_export_leaves_out_the_question_when_a_condition_fails(self):
        self.assertNotIn("IMMIGRATIONYEAR_codes", self.export("Schweiz", "Schweiz"))
        self.assertNotIn(
            "IMMIGRATIONYEAR_codes", self.export("Deutschland", "Deutschland")
        )

    def test_unanswered_question_fulfils_no_condition(self):
        # "≠ Switzerland" does not hold without a country of birth
        self.assertNotIn("IMMIGRATIONYEAR_codes", self.export(None, "Schweiz"))

    def test_schema_sends_the_entries_in_all_languages(self):
        conditions = ClientQuestionSchema.resolve_conditions(self.year)
        self.assertEqual(
            [(c.depends_on, c.negate, c.option_codes, c.entries) for c in conditions],
            [
                (self.birth.pk, True, [], ["Schweiz", "Switzerland"]),
                (self.residence.pk, False, [], ["Schweiz", "Switzerland"]),
            ],
        )

    def test_questionnaire_export_writes_the_conditions(self):
        df = pd.read_excel(
            io.BytesIO(questionnaires_workbook([self.questionnaire])),
            sheet_name="VCT 2027",
            dtype=str,
        ).fillna("")
        row = df[df["Item"] == "IMMIGRATIONYEAR"].iloc[0]
        self.assertEqual(
            row["Specials"],
            "Conditional: BIRTHCOUNTRY ≠ Switzerland AND RESIDENCECOUNTRY = Switzerland",
        )

    def test_duplicated_questionnaire_keeps_the_conditions(self):
        model_admin = admin.site._registry[Questionnaire]
        copy = model_admin._duplicate_single_questionnaire(  # ty: ignore[missing-attribute]
            self.questionnaire
        )
        year = ClientQuestion.objects.get(
            section__questionnaire=copy, code="IMMIGRATIONYEAR"
        )
        self.assertEqual(
            [
                (c.depends_on.section.questionnaire_id, c.depends_on.code, c.negate)
                for c in year.conditions.order_by("pk")
            ],
            [(copy.pk, "BIRTHCOUNTRY", True), (copy.pk, "RESIDENCECOUNTRY", False)],
        )
