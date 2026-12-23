from django.test import TestCase

from texts.models import Text


class HospitalModeTextsTests(TestCase):
    def test_removed_hospital_privacy_texts_do_not_exist(self):
        self.assertFalse(
            Text.objects.filter(
                slug__in=("hospital-privacy-header", "hospital-privacy-text")
            ).exists()
        )
        self.assertTrue(
            Text.objects.filter(slug="client-done-hospital-message").exists()
        )


class PrivacyTitleAndHospitalDoneMigrationTests(TestCase):
    def test_removes_title_from_privacy_text_and_uses_du_form(self):
        from importlib import import_module

        from django.apps import apps

        migration = import_module(
            "texts.migrations.0008_privacy_title_and_hospital_done"
        )
        Text.objects.update_or_create(
            slug="client-phone-privacy",
            defaults={
                "content": "**How We Protect Your Privacy**\n\nWe process your data.",
                "content_en": "**How We Protect Your Privacy**\n\nWe process your data.",
                "content_fr": "**Comment nous protégeons ta vie privée**\r\n\r\nNous utilisons.",
                "content_de": "Wir nutzen deine Daten.",
            },
        )
        Text.objects.filter(slug="client-done-hospital-message").update(
            content_de=migration.HOSPITAL_DONE_DE_OLD
        )

        migration.update_texts(apps, None)

        privacy = Text.objects.get(slug="client-phone-privacy")
        self.assertEqual(privacy.content_en, "We process your data.")  # ty: ignore[missing-attribute]
        self.assertEqual(privacy.content_fr, "Nous utilisons.")  # ty: ignore[missing-attribute]
        self.assertEqual(privacy.content_de, "Wir nutzen deine Daten.")  # ty: ignore[missing-attribute]
        self.assertEqual(
            Text.objects.get(slug="client-done-hospital-message").content_de,  # ty: ignore[missing-attribute]
            "Deine Angaben wurden übermittelt. Du kannst diese Seite schliessen.",
        )
