"""Tests for hospital mode per location."""

import json
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone, translation
from django_otp.plugins.otp_totp.models import TOTPDevice

from sure.client_service import can_connect_case, send_case_link, send_results_link
from sure.models import (
    Case,
    Client,
    Connection,
    ConsentChoice,
    ConsultantAnswer,
    ConsultantQuestion,
    Contact,
    Questionnaire,
    Test,
    TestCategory,
    TestKind,
    TestResultOption,
    Visit,
    VisitDocument,
    VisitNote,
    VisitStatus,
)
from sure.reminder import (
    REMINDER_QUESTION_LABEL,
    find_visits_for_reminders,
    send_reminder,
    send_reminders,
)
from tenants.models import Consultant, Location, Tenant

IN_MEMORY_STORAGE = {
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}


@override_settings(STORAGES=IN_MEMORY_STORAGE)
class HospitalModeTests(TestCase):
    def setUp(self):
        # Endpoints and send_reminder activate the case language for the thread.
        self.addCleanup(translation.activate, translation.get_language())
        self.user = User.objects.create_user(username="consultant", password="pw")
        self.tenant = Tenant.objects.create(name="Hospital Tenant", owner=self.user)
        self.hospital_location = Location.objects.create(
            tenant=self.tenant, name="Inselspital", hospital_mode=True
        )
        self.normal_location = Location.objects.create(
            tenant=self.tenant, name="Checkpoint", hospital_mode=False
        )
        self.consultant = Consultant.objects.create(
            tenant=self.tenant, user=self.user
        )
        self.consultant.locations.add(self.hospital_location, self.normal_location)

        self.questionnaire = Questionnaire.objects.create(name="Q")
        self.hospital_case = Case.objects.create(
            id="8800001", location=self.hospital_location, language="de"
        )
        self.hospital_visit = Visit.objects.create(
            case=self.hospital_case, questionnaire=self.questionnaire
        )
        self.normal_case = Case.objects.create(
            id="8800002", location=self.normal_location, language="de"
        )
        self.normal_visit = Visit.objects.create(
            case=self.normal_case, questionnaire=self.questionnaire
        )

    def _login_consultant(self):
        device = TOTPDevice.objects.create(
            user=self.user, name="default", confirmed=True
        )
        self.client.force_login(self.user)
        session = self.client.session
        session["otp_device_id"] = device.persistent_id
        session.save()

    @patch("sure.client_service.send_sms")
    def test_send_results_link_skips_hospital_locations(self, send_sms_mock):
        contact = Contact.objects.create(phone_number="+41791234567")
        client = Client.objects.create(contact=contact)
        Connection.objects.create(
            case=self.hospital_case, client=client, consent=ConsentChoice.ALLOWED
        )

        send_results_link(self.hospital_case)

        send_sms_mock.assert_not_called()

    @patch("sure.client_service.send_sms")
    def test_send_case_link_still_works_in_hospital_mode(self, send_sms_mock):
        send_case_link(self.hospital_case, "+41791234567")
        send_sms_mock.assert_called_once()

    def test_can_connect_case_is_false_for_hospital_locations(self):
        self.assertFalse(can_connect_case(self.hospital_case))
        self.assertTrue(can_connect_case(self.normal_case))

    @patch("sure.client_service.send_sms")
    def test_client_connection_and_key_endpoints_blocked_in_hospital_mode(
        self, send_sms_mock
    ):
        submit_response = self.client.post(
            f"/api/sure/case/{self.hospital_case.human_id}/submit/?lang=de",
            data=json.dumps({"answers": []}),
            content_type="application/json",
        )
        self.assertEqual(submit_response.status_code, 200)

        # Submitted hospital cases return 302 so ClientFormView redirects reloads to client-done.
        questionnaire_response = self.client.get(
            f"/api/sure/case/{self.hospital_case.human_id}/questionnaire/"
        )
        self.assertEqual(questionnaire_response.status_code, 302)

        # Even once closed, a submitted hospital visit keeps returning 302 for reload.
        self.hospital_visit.refresh_from_db()
        self.hospital_visit.status = VisitStatus.CLOSED
        self.hospital_visit.save(update_fields=["status"])
        closed_submitted_response = self.client.get(
            f"/api/sure/case/{self.hospital_case.human_id}/questionnaire/"
        )
        self.assertEqual(closed_submitted_response.status_code, 302)

        # An unsubmitted closed hospital visit is denied (403).
        unsubmitted_case = Case.objects.create(
            id="8800003", location=self.hospital_location, language="de"
        )
        Visit.objects.create(
            case=unsubmitted_case,
            questionnaire=self.questionnaire,
            status=VisitStatus.CLOSED,
        )
        unsubmitted_closed_response = self.client.get(
            f"/api/sure/case/{unsubmitted_case.human_id}/questionnaire/"
        )
        self.assertEqual(unsubmitted_closed_response.status_code, 403)

        token_response = self.client.post(
            f"/api/sure/case/{self.hospital_case.human_id}/send-token/?lang=de",
            data=json.dumps({"phone_number": "+41791234567"}),
            content_type="application/json",
        )
        self.assertEqual(token_response.status_code, 400)

        connect_response = self.client.post(
            f"/api/sure/case/{self.hospital_case.human_id}/connect/?lang=de",
            data=json.dumps(
                {
                    "phone_number": "+41791234567",
                    "token": "123456",
                    "consent": ConsentChoice.ALLOWED,
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(connect_response.status_code, 400)

        reset_response = self.client.post(
            f"/api/sure/case/{self.hospital_case.human_id}/reset-connection/?lang=de"
        )
        self.assertEqual(reset_response.status_code, 400)

        key_response = self.client.post(
            f"/api/sure/case/{self.hospital_case.human_id}/set-key/?lang=de",
            data={"key": "a-long-secret"},
        )
        self.assertEqual(key_response.status_code, 400)

        send_sms_mock.assert_not_called()

    @patch("sure.reminder.send_sms")
    def test_reminders_skip_hospital_locations(self, send_sms_mock):
        reminder_q = ConsultantQuestion.objects.create(
            questionnaire=self.questionnaire,
            code=REMINDER_QUESTION_LABEL,
            question_text="Reminder",
        )
        option = reminder_q.options.create(code="1", text="2 weeks")

        contact = Contact.objects.create(phone_number="+41791234567")
        client_a = Client.objects.create(contact=contact)
        Connection.objects.create(
            case=self.hospital_case, client=client_a, consent=ConsentChoice.ALLOWED
        )

        contact_b = Contact.objects.create(phone_number="+41791234568")
        client_b = Client.objects.create(contact=contact_b)
        Connection.objects.create(
            case=self.normal_case, client=client_b, consent=ConsentChoice.ALLOWED
        )

        past = timezone.now() - timedelta(days=30)
        for visit in (self.hospital_visit, self.normal_visit):
            answer = ConsultantAnswer.objects.create(
                visit=visit,
                question=reminder_q,
                choices=[int(option.code)],
                texts=[option.text],
            )
            ConsultantAnswer.objects.filter(pk=answer.pk).update(created_at=past)

        self.assertEqual(list(find_visits_for_reminders()), [self.normal_visit])

        sent, total = send_reminders()
        self.assertEqual((sent, total), (1, 1))
        send_sms_mock.assert_called_once()
        self.assertEqual(send_sms_mock.call_args.args[2], self.normal_location)

        self.hospital_visit.refresh_from_db()
        self.normal_visit.refresh_from_db()
        self.assertIsNone(self.hospital_visit.reminder_sent_at)
        self.assertIsNotNone(self.normal_visit.reminder_sent_at)

        # Calling send_reminder directly is also a no-op for hospital locations.
        send_sms_mock.reset_mock()
        send_reminder(self.hospital_visit)
        send_sms_mock.assert_not_called()

    @patch("sure.client_service.send_sms")
    def test_hospital_case_closes_directly_on_results_and_blocks_publish(
        self, send_sms_mock
    ):
        self._login_consultant()
        category = TestCategory.objects.create(number=1, name="Cat")
        test_kind = TestKind.objects.create(
            category=category, number=101, name="HIV Rapid"
        )
        TestResultOption.objects.create(
            test_kind=test_kind, label="Negative", information_by_sms=True
        )
        Test.objects.create(visit=self.hospital_visit, test_kind=test_kind)
        Test.objects.create(visit=self.normal_visit, test_kind=test_kind)

        payload = {
            "test_results": [{"number": 101, "label": "Negative", "note": ""}],
            "free_form_results": [],
        }

        hospital_resp = self.client.post(
            f"/api/sure/case/{self.hospital_case.human_id}/tests/results/",
            data=json.dumps(payload),
            content_type="application/json",
        )
        self.assertEqual(hospital_resp.status_code, 200)
        self.hospital_visit.refresh_from_db()
        self.assertEqual(self.hospital_visit.status, VisitStatus.CLOSED)

        normal_resp = self.client.post(
            f"/api/sure/case/{self.normal_case.human_id}/tests/results/",
            data=json.dumps(payload),
            content_type="application/json",
        )
        self.assertEqual(normal_resp.status_code, 200)
        self.normal_visit.refresh_from_db()
        self.assertEqual(self.normal_visit.status, VisitStatus.RESULTS_RECORDED)

        publish_resp = self.client.post(
            f"/api/sure/case/{self.hospital_case.human_id}/publish/"
        )
        self.assertEqual(publish_resp.status_code, 400)
        self.hospital_visit.refresh_from_db()
        self.assertEqual(self.hospital_visit.status, VisitStatus.CLOSED)
        send_sms_mock.assert_not_called()

        # Results are never visible to clients even if status were forced.
        self.hospital_visit.status = VisitStatus.RESULTS_SENT
        self.assertFalse(self.hospital_visit.results_visible_for_client)

    def test_hospital_notes_documents_and_status_are_internal_only(self):
        self._login_consultant()

        note_resp = self.client.post(
            f"/api/sure/case/{self.hospital_case.human_id}/notes/create",
            data={"content": "Internal clinical note"},
        )
        self.assertEqual(note_resp.status_code, 200)
        note = VisitNote.objects.get(visit=self.hospital_visit)
        self.assertTrue(note.hidden)

        unhide_note = self.client.post(
            f"/api/sure/case/{self.hospital_case.human_id}/notes/{note.pk}/set-hidden/",
            data={"hidden": "false"},
        )
        self.assertEqual(unhide_note.status_code, 400)

        doc_resp = self.client.post(
            f"/api/sure/case/{self.hospital_case.human_id}/documents/create",
            data={
                "name": "Lab PDF",
                "file": SimpleUploadedFile(
                    "report.pdf", b"%PDF-1.5\n", content_type="application/pdf"
                ),
            },
        )
        self.assertEqual(doc_resp.status_code, 200, doc_resp.content)
        doc = VisitDocument.objects.get(visit=self.hospital_visit)
        self.assertTrue(doc.hidden)

        unhide_doc = self.client.post(
            f"/api/sure/case/{self.hospital_case.human_id}/documents/{doc.pk}/set-hidden/",
            data={"hidden": "false"},
        )
        self.assertEqual(unhide_doc.status_code, 400)

        # Unauthenticated client calls cannot read notes, documents, or status.
        self.client.logout()
        self.assertEqual(
            self.client.post(
                f"/api/sure/case/{self.hospital_case.human_id}/notes/"
            ).json(),
            [],
        )
        self.assertEqual(
            self.client.post(
                f"/api/sure/case/{self.hospital_case.human_id}/documents/"
            ).json(),
            [],
        )
        self.assertEqual(
            self.client.post(
                f"/api/sure/case/{self.hospital_case.human_id}/documents/{doc.pk}/link/"
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                f"/api/sure/results/{self.hospital_case.human_id}/status/"
            ).status_code,
            403,
        )

    def test_hospital_mode_exposed_in_api_schemas(self):
        tenant_resp = self.client.get(
            f"/api/tenants/tenant/{self.hospital_case.human_id}"
        )
        self.assertEqual(tenant_resp.status_code, 200)
        self.assertTrue(tenant_resp.json()["hospital_mode"])

        self._login_consultant()
        visit_resp = self.client.get(
            f"/api/sure/case/{self.hospital_case.human_id}/visit/"
        )
        self.assertEqual(visit_resp.status_code, 200)
        self.assertTrue(visit_resp.json()["hospital_mode"])

        locations_resp = self.client.get("/api/tenants/locations")
        self.assertEqual(locations_resp.status_code, 200)
        by_id = {loc["id"]: loc for loc in locations_resp.json()}
        self.assertTrue(by_id[self.hospital_location.pk]["hospital_mode"])
        self.assertFalse(by_id[self.normal_location.pk]["hospital_mode"])
