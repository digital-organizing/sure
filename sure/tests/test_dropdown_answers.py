from django.contrib.auth.models import User
from django.test import TestCase

from sure.client_service import record_client_answers, record_consultant_answers
from sure.models import (
    Case,
    ClientOption,
    ClientQuestion,
    ConsultantOption,
    ConsultantQuestion,
    Questionnaire,
    Section,
    Visit,
)
from sure.schema import AnswerSchema, ChoiceSchema
from tenants.models import Location, Tenant


def answer(question, code: str, text: str) -> AnswerSchema:
    return AnswerSchema(
        questionId=question.pk, choices=[ChoiceSchema(code=code, text=text)]
    )


class TestDropdownPlaceholder(TestCase):
    """A drop-down left on its placeholder ("Please select:") is no answer."""

    def setUp(self):
        self.user = User.objects.create_user(username="consultant", password="pw")
        tenant = Tenant.objects.create(name="Tenant", owner=self.user)
        location = Location.objects.create(name="Location", tenant=tenant)
        questionnaire = Questionnaire.objects.create(name="VCT")
        section = Section.objects.create(
            questionnaire=questionnaire, title="S", order=0
        )

        self.country = ClientQuestion.objects.create(
            section=section, code="BIRTHCOUNTRY", format="single choice", order=0
        )
        ClientOption.objects.create(
            question=self.country,
            code="1",
            text_en="Please select:",
            text_de="Bitte auswählen:",
            choices_en=["Switzerland", "Germany"],
            choices_de=["Schweiz", "Deutschland"],
            order=0,
        )
        self.gender = ClientQuestion.objects.create(
            section=section, code="GENDER", format="single choice", order=1
        )
        ClientOption.objects.create(
            question=self.gender, code="1", text="Woman", order=0
        )

        self.consultant_country = ConsultantQuestion.objects.create(
            questionnaire=questionnaire,
            code="CONSULTANT_country",
            format="single choice",
        )
        ConsultantOption.objects.create(
            question=self.consultant_country,
            code="1",
            text_en="Please select:",
            choices_en=["Switzerland", "Germany"],
            order=0,
        )

        case = Case.objects.create(location=location)
        self.visit = Visit.objects.create(case=case, questionnaire=questionnaire)

    def stored(self, related, question):
        stored = getattr(self.visit, related).get(question=question)
        return stored.choices, stored.texts

    def test_placeholder_is_stored_as_no_answer(self):
        record_client_answers(
            self.visit,
            [
                answer(self.country, "1", "Please select:"),
                answer(self.gender, "1", "Woman"),
            ],
            user=self.user,
        )
        self.assertEqual(self.stored("client_answers", self.country), ([], []))
        self.assertEqual(self.stored("client_answers", self.gender), ([1], ["Woman"]))

    def test_placeholder_in_another_language_is_no_answer(self):
        record_client_answers(
            self.visit, [answer(self.country, "1", "Bitte auswählen:")], user=self.user
        )
        self.assertEqual(self.stored("client_answers", self.country), ([], []))

    def test_chosen_entry_is_stored(self):
        record_client_answers(
            self.visit, [answer(self.country, "1", "Schweiz")], user=self.user
        )
        self.assertEqual(
            self.stored("client_answers", self.country), ([1], ["Schweiz"])
        )

    def test_placeholder_replaces_an_earlier_answer_with_no_answer(self):
        record_client_answers(
            self.visit, [answer(self.country, "1", "Germany")], user=self.user
        )
        record_client_answers(
            self.visit, [answer(self.country, "1", "Please select:")], user=self.user
        )
        latest = self.visit.client_answers.filter(question=self.country).latest(
            "created_at"
        )
        self.assertEqual((latest.choices, latest.texts), ([], []))

    def test_consultant_placeholder_is_no_answer(self):
        record_consultant_answers(
            self.visit,
            [answer(self.consultant_country, "1", "Please select:")],
            self.user,
        )
        self.assertEqual(
            self.stored("consultant_answers", self.consultant_country), ([], [])
        )
