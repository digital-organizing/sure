import json
from datetime import datetime

from django.contrib.auth.models import Permission, User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import translation
from django.utils.timezone import make_aware
from django_otp.plugins.otp_totp.models import TOTPDevice

from sure.models import Case
from tenants.models import Location, Tenant

# Rejected/admin forms need static files without a manifest.
PLAIN_STATICFILES = {
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}


class TestLocation(TestCase):
    def test_opening_hours(self):
        user = User.objects.create_user(username="testuser", password="testpass")
        tenant = Tenant.objects.create(
            name="Test Tenant",
            owner=user,
        )
        location = Location.objects.create(
            tenant=tenant,
            name="Test Location",
            opening_hours={
                "monday": [["09:00", "12:00"], ["13:00", "17:00"]],
                "tuesday": [["09:00", "12:00"], ["13:00", "17:00"]],
                "wednesday": [["09:00", "12:00"], ["13:00", "17:00"]],
                "thursday": [["09:00", "12:00"], ["13:00", "17:00"]],
                "friday": [["09:00", "12:00"], ["13:00", "17:00"]],
                "saturday": [],
                "sunday": [],
            },
        )

        date_1 = make_aware(datetime(2024, 6, 3, 10, 0))  # Monday

        next_opening_1 = location.get_next_opening(date_1)
        self.assertEqual(next_opening_1, make_aware(datetime(2024, 6, 3, 9, 0)))

        date_2 = make_aware(datetime(2024, 6, 3, 18, 0))  # Monday after hours
        next_opening_2 = location.get_next_opening(date_2)
        self.assertEqual(next_opening_2, make_aware(datetime(2024, 6, 4, 9, 0)))


@override_settings(STORAGES=PLAIN_STATICFILES)
class TestLocationHospitalModeAdmin(TestCase):
    def setUp(self):
        self.admin_a = User.objects.create_user("admin_a", password="pw", is_staff=True)
        self.admin_a.user_permissions.set(Permission.objects.all())
        owner_b = User.objects.create_user("owner_b", password="pw")

        self.tenant_a = Tenant.objects.create(name="Tenant A", owner=self.admin_a)
        self.tenant_a.admins.add(self.admin_a)
        self.tenant_b = Tenant.objects.create(name="Tenant B", owner=owner_b)

        self.location_a = Location.objects.create(tenant=self.tenant_a, name="Hospital")
        self.location_b = Location.objects.create(
            tenant=self.tenant_b, name="Other Hospital"
        )

        device = TOTPDevice.objects.create(
            user=self.admin_a, name="default", confirmed=True
        )
        self.client.force_login(self.admin_a)
        session = self.client.session
        session["otp_device_id"] = device.persistent_id
        session.save()

    def _post_location(
        self,
        location: Location,
        hospital_mode: bool,
        done_instructions: dict[str, str] | None = None,
    ):
        url = reverse("admin:tenants_location_change", args=[location.pk])
        instructions = done_instructions or {}
        data = {
            "name": location.name,
            "tenant": location.tenant_id,
            "opening_hours": json.dumps(location.opening_hours),
            "address": location.address or "",
            "phone_number": location.phone_number or "",
            "reminder_text_en": "",
            "reminder_text_de": "",
            "reminder_text_fr": "",
            "reminder_text_it": "",
            "reminder_text_es": "",
            "reminder_text_pt": "",
            "done_instructions_en": instructions.get("en", ""),
            "done_instructions_de": instructions.get("de", ""),
            "done_instructions_fr": instructions.get("fr", ""),
            "done_instructions_it": instructions.get("it", ""),
            "done_instructions_es": instructions.get("es", ""),
            "done_instructions_pt": instructions.get("pt", ""),
            "locationtolab_set-TOTAL_FORMS": "0",
            "locationtolab_set-INITIAL_FORMS": "0",
            "locationtolab_set-MIN_NUM_FORMS": "0",
            "locationtolab_set-MAX_NUM_FORMS": "1000",
            "_save": "Save",
        }
        if hospital_mode:
            data["hospital_mode"] = "on"
        return self.client.post(url, data)

    def test_tenant_admin_can_toggle_hospital_mode(self):
        url = reverse("admin:tenants_location_change", args=[self.location_a.pk])
        get_response = self.client.get(url)
        self.assertEqual(get_response.status_code, 200)
        self.assertContains(get_response, 'name="hospital_mode"')

        response = self._post_location(self.location_a, hospital_mode=True)
        self.assertEqual(response.status_code, 302)
        self.location_a.refresh_from_db()
        self.assertTrue(self.location_a.hospital_mode)

        response = self._post_location(self.location_a, hospital_mode=False)
        self.assertEqual(response.status_code, 302)
        self.location_a.refresh_from_db()
        self.assertFalse(self.location_a.hospital_mode)

    def test_tenant_admin_cannot_toggle_foreign_location(self):
        response = self._post_location(self.location_b, hospital_mode=True)
        self.assertIn(response.status_code, (302, 403, 404))
        self.location_b.refresh_from_db()
        self.assertFalse(self.location_b.hospital_mode)

    def test_tenant_admin_can_save_done_instructions(self):
        url = reverse("admin:tenants_location_change", args=[self.location_a.pk])
        get_response = self.client.get(url)
        self.assertEqual(get_response.status_code, 200)
        self.assertContains(get_response, 'name="done_instructions_en"')
        self.assertContains(get_response, 'name="done_instructions_de"')

        response = self._post_location(
            self.location_a,
            hospital_mode=False,
            done_instructions={
                "en": "Go to **reception**.",
                "de": "Bitte am **Empfang** melden.",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.location_a.refresh_from_db()
        self.assertEqual(
            self.location_a.done_instructions_en,  # ty: ignore[missing-attribute]
            "Go to **reception**.",
        )
        self.assertEqual(
            self.location_a.done_instructions_de,  # ty: ignore[missing-attribute]
            "Bitte am **Empfang** melden.",
        )


class TestDoneInstructionsAPI(TestCase):
    def setUp(self):
        self.addCleanup(translation.activate, translation.get_language())
        owner = User.objects.create_user(username="owner", password="pw")
        tenant = Tenant.objects.create(name="Tenant", owner=owner)
        self.empty_location = Location.objects.create(tenant=tenant, name="Empty")
        self.empty_case = Case.objects.create(id="9100001", location=self.empty_location)

        self.location = Location.objects.create(
            tenant=tenant,
            name="Hospital",
            hospital_mode=True,
            done_instructions_en="Report to **Desk A**.",
            done_instructions_de="Bitte bei **Schalter A** melden.",
            done_instructions_fr="Veuillez vous présenter au **guichet A**.",
        )
        self.case = Case.objects.create(id="9100002", location=self.location)

    def test_empty_instructions_returns_none_without_login(self):
        response = self.client.get(
            f"/api/tenants/done-instructions/{self.empty_case.human_id}?lang=de"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"done_instructions": None})

    def test_per_language_and_fallback_without_login(self):
        de_resp = self.client.get(
            f"/api/tenants/done-instructions/{self.case.human_id}?lang=de"
        )
        self.assertEqual(de_resp.status_code, 200)
        self.assertEqual(
            de_resp.json(),
            {"done_instructions": "Bitte bei **Schalter A** melden."},
        )

        fr_resp = self.client.get(
            f"/api/tenants/done-instructions/{self.case.human_id}?lang=fr"
        )
        self.assertEqual(fr_resp.status_code, 200)
        self.assertEqual(
            fr_resp.json(),
            {"done_instructions": "Veuillez vous présenter au **guichet A**."},
        )

        en_resp = self.client.get(
            f"/api/tenants/done-instructions/{self.case.human_id}?lang=en"
        )
        self.assertEqual(en_resp.status_code, 200)
        self.assertEqual(
            en_resp.json(),
            {"done_instructions": "Report to **Desk A**."},
        )

        # Missing Italian text falls back to modeltranslation's default language (en).
        it_resp = self.client.get(
            f"/api/tenants/done-instructions/{self.case.human_id}?lang=it"
        )
        self.assertEqual(it_resp.status_code, 200)
        self.assertEqual(
            it_resp.json(),
            {"done_instructions": "Report to **Desk A**."},
        )

    def test_done_instructions_not_exposed_on_location_schema(self):
        resp = self.client.get(f"/api/tenants/tenant/{self.case.human_id}")
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("done_instructions", resp.json())
