from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django_otp.plugins.otp_totp.models import TOTPDevice

from sure.reminder import reminder_message
from tenants.models import Location, Tenant
from texts.models import Text

PLAIN_STATICFILES = {
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}


@override_settings(STORAGES=PLAIN_STATICFILES)
class ReminderPreviewTests(TestCase):
    def setUp(self):
        Text.objects.update_or_create(
            slug="reminder-notification",
            defaults={
                "content": "Get tested!",
                "content_en": "Get tested!",
                "content_de": "Lass dich testen!",
            },
        )
        self.user = User.objects.create_superuser("admin", password="pw")
        self.location = Location.objects.create(
            tenant=Tenant.objects.create(name="T", owner=self.user),
            name="Center",
            reminder_text_en="Book at example.org",
            reminder_text_de="Termin auf example.org",
        )

    def test_message_joins_general_and_location_text_per_language(self):
        self.assertEqual(
            reminder_message(self.location, "de"),
            "Lass dich testen!\nTermin auf example.org",
        )
        self.assertEqual(
            reminder_message(self.location, "en"), "Get tested!\nBook at example.org"
        )

    def test_message_without_location_text_is_the_general_text(self):
        self.location.reminder_text_en = ""  # ty: ignore[missing-attribute]
        self.location.reminder_text_de = ""  # ty: ignore[missing-attribute]
        self.location.save()

        self.assertEqual(reminder_message(self.location, "de"), "Lass dich testen!")

    def test_change_page_shows_the_full_sms(self):
        device = TOTPDevice.objects.create(
            user=self.user, name="default", confirmed=True
        )
        self.client.force_login(self.user)
        session = self.client.session
        session["otp_device_id"] = device.persistent_id
        session.save()

        response = self.client.get(
            reverse("admin:tenants_location_change", args=[self.location.pk])
        )

        self.assertContains(response, "Reminder SMS preview")
        self.assertContains(response, "Lass dich testen!<br>Termin auf example.org")
