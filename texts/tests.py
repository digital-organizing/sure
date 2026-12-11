from django.test import TestCase

from texts.models import Text


class HospitalModeTextsTests(TestCase):
    def test_removed_hospital_privacy_texts_do_not_exist(self):
        self.assertFalse(
            Text.objects.filter(
                slug__in=("hospital-privacy-header", "hospital-privacy-text")
            ).exists()
        )
        self.assertTrue(Text.objects.filter(slug="client-done-hospital-message").exists())
