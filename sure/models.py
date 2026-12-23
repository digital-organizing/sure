"""Models for the sure app

This includes clients, cases, and connections, as well as the questionnaires and the answers."""

import os
import secrets
import uuid
from datetime import timedelta

import phonenumbers
from colorfield.fields import ColorField
from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.password_validation import (
    get_password_validators,
    validate_password,
)
from django.contrib.postgres.fields import ArrayField
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator
from django.db import models, transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape
from django.utils.http import content_disposition_header
from django.utils.safestring import mark_safe
from django.utils.translation import gettext_lazy as _
from django_clamd.validators import validate_file_infection
from html_sanitizer import Sanitizer
from markdown import markdown
from simple_history.models import HistoricalRecords
from storages.backends.s3 import S3Storage

from sure.validators import MimeTypeValidator, validate_fillable_pdf

BASE_34 = "1234567890abcdefghijkmnopqrstuvwxyz"
DIGITS = "0123456789"

CONTACT_ID_LENGTH = 7
CASE_ID_LENGTH = 7


def generate_contact_id():
    """Generate a base 58 client ID of length CLIENT_ID_LENGTH (7)."""
    return "".join(secrets.choice(BASE_34) for _ in range(CONTACT_ID_LENGTH))


def generate_case_id():
    """Generate a base 58 case ID of length CASE_ID_LENGTH (7)."""
    return "".join(secrets.choice(BASE_34) for _ in range(CASE_ID_LENGTH))


class Case(models.Model):
    """A case is one instance of a clients visit and the questions they answer."""

    id = models.CharField(
        max_length=8,
        primary_key=True,
        default=generate_case_id,
        verbose_name=_("Case ID"),
    )
    external_id = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("External ID"),
        help_text=_("An optional external ID for the case"),
    )

    visit: "Visit"

    # pid = models.CharField(
    #     max_length=255,
    #     blank=True,
    #     verbose_name=_("PID"),
    #     help_text=_("An optional PID for the case"),
    # )

    location = models.ForeignKey(
        "tenants.Location",
        on_delete=models.CASCADE,
        related_name="cases",
        verbose_name=_("Location"),
    )
    language = models.CharField(
        max_length=10,
        default="en",
        verbose_name=_("Language"),
        help_text=_("Preferred language of the client"),
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Created At"))

    key = models.TextField(
        blank=True,
        verbose_name=_("Access Key"),
        help_text=_("An optional access key for the case data"),
    )

    history = HistoricalRecords()

    def set_key(self, key: str):
        """Set the access key for the case."""
        validate_password(
            key, password_validators=get_password_validators(settings.KEY_VALIDATORS)
        )
        if len(key) > settings.MAX_KEY_LENGTH:
            raise ValueError(
                f"Key is too long (maximum is {settings.MAX_KEY_LENGTH} characters)"
            )

        key = make_password(key)

        with transaction.atomic():
            if self.key != "":
                raise ValueError("Key is already set and cannot be changed")
            self.key = key
            self.save(update_fields=["key"])

    def check_key(self, key: str) -> bool:
        return check_password(key, self.key) and self.key != ""

    def has_key(self) -> bool:
        """Check if the case has an access key set."""
        return self.key != ""

    @property
    def human_id(self):
        """SUF: Sure 'Fall' or Form/Formulaire"""
        return f"SUF-{self.id}"

    @property
    def show_external_id(self):
        return "EXT-" + self.external_id if self.external_id else ""

    class Meta:
        verbose_name = _("Case")
        verbose_name_plural = _("Cases")


class ConsentChoice(models.TextChoices):
    """Choices for consent to store data."""

    ALLOWED = "allowed", _("Allowed")
    DENIED = "denied", _("Denied")


def generate_token():
    """Generate a secure random token."""
    return "".join(secrets.choice(DIGITS) for _ in range(6))


class Contact(models.Model):
    """Contact model to store contact information for clients, if they choose to provide it."""

    id = models.UUIDField(
        primary_key=True, editable=False, unique=True, default=uuid.uuid4
    )
    phone_number = models.CharField(max_length=30)
    active = models.BooleanField(
        default=True,
        verbose_name=_("Active"),
        help_text=_("Whether the contact is active"),
    )

    tokens: models.QuerySet["Token"]

    def save(self, *args, **kwargs):
        if not phonenumbers.is_valid_number(
            phonenumbers.parse(self.phone_number, settings.DEFAULT_REGION)
        ):
            raise ValueError("Invalid phone number")
        return super().save(*args, **kwargs)

    class Meta:
        verbose_name = _("Contact")
        verbose_name_plural = _("Contacts")

    def has_recent_token(self) -> bool:
        """Check if a recent token has been generated for this contact."""
        recent_token = self.tokens.filter(
            created_at__gte=timezone.now()
            - timedelta(minutes=settings.TOKEN_RESEND_INTERVAL_MINUTES),
            used_at__isnull=True,
            disabled=False,
        ).first()

        return recent_token is not None

    @transaction.atomic
    def generate_token(self, case: Case) -> str:
        """Generate a new token for this contact."""
        # Check if recent token exists
        if self.has_recent_token():
            raise ValueError(
                "A recent token has already been generated, "
                "please wait before requesting a new one."
            )

        self.tokens.filter(used_at__isnull=True).update(disabled=True)

        token = self.tokens.create(case=case)
        return token.token

    @transaction.atomic
    def verify_token(self, token: str, case: Case) -> "Token | None":
        """Verify if the given token is valid for this contact.

        A wrong guess is counted against the open token; once it has used up its
        attempts it is no longer accepted and a new one has to be requested. It
        still counts as recent, so the resend interval limits how fast that goes.
        """
        open_tokens = self.tokens.select_for_update().filter(
            used_at__isnull=True,
            disabled=False,
            case=case,
        )
        valid_token = next(
            (
                candidate
                for candidate in open_tokens
                if candidate.failed_attempts < settings.TOKEN_MAX_ATTEMPTS
                and secrets.compare_digest(candidate.token, token)
            ),
            None,
        )

        if valid_token is None:
            open_tokens.update(failed_attempts=models.F("failed_attempts") + 1)
            return None

        valid_token.used_at = timezone.now()
        valid_token.save(update_fields=["used_at"])
        return valid_token


class Client(models.Model):
    """A client (person seeking help)"""

    id = models.CharField(
        max_length=8,
        primary_key=True,
        default=generate_contact_id,
        verbose_name=_("Client ID"),
    )
    contact = models.OneToOneField(
        Contact, on_delete=models.CASCADE, related_name="client"
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Created At"))

    @property
    def human_id(self):
        """SUC: Sure 'Client' or 'Klient'"""
        return f"SUC-{self.id}"


class Connection(models.Model):
    case = models.OneToOneField(
        Case, on_delete=models.CASCADE, related_name="connection"
    )
    client = models.ForeignKey(
        Client, on_delete=models.CASCADE, related_name="connections"
    )

    consent = models.CharField(
        max_length=10,
        choices=ConsentChoice.choices,
        default=ConsentChoice.DENIED,
        verbose_name=_("Consent"),
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Created At"))


class Token(models.Model):
    """A token to verify the ownership of a contact method (email or phone number).

    A token is generated and sent to the client, to ensure that they own the contact method
    """

    contact = models.ForeignKey(
        Contact, on_delete=models.CASCADE, related_name="tokens"
    )
    token = models.CharField(
        max_length=64,
        verbose_name=_("Token"),
        default=generate_token,
    )

    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Created At"))
    used_at = models.DateTimeField(blank=True, null=True, verbose_name=_("Used At"))

    disabled = models.BooleanField(
        default=False,
        verbose_name=_("Disabled"),
        help_text=_("Whether this token is disabled and cannot be used"),
    )

    failed_attempts = models.PositiveSmallIntegerField(
        default=0,
        verbose_name=_("Failed Attempts"),
        help_text=_("Number of wrong codes entered while this token was open"),
    )

    case = models.ForeignKey(Case, on_delete=models.CASCADE, related_name="tokens")


class Questionnaire(models.Model):
    """A questionnaire is a set of questions to be answered by the client and consultant."""

    name = models.CharField(
        max_length=255, verbose_name=_("Name"), help_text=_("Name of the questionnaire")
    )

    order = models.PositiveIntegerField(
        default=1,
        verbose_name=_("Order"),
        help_text=_("Order of the questionnaire in the list of questionnaires"),
    )

    locations = models.ManyToManyField(
        "tenants.Location",
        related_name="questionnaires",
        verbose_name=_("Locations"),
        blank=True,
    )

    sections: models.QuerySet["Section"]
    consultant_questions: models.QuerySet["ConsultantQuestion"]

    client_pdf = models.FileField(
        upload_to="questionnaire_pdfs/",
        blank=True,
        null=True,
        validators=[
            FileExtensionValidator(allowed_extensions=["pdf"]),
            validate_file_infection,
        ],
        verbose_name=_("Client PDF"),
        help_text=_("PDF file for the client questionnaire"),
    )

    consultant_pdf = models.FileField(
        upload_to="questionnaire_pdfs/",
        blank=True,
        null=True,
        validators=[
            FileExtensionValidator(allowed_extensions=["pdf"]),
            validate_file_infection,
        ],
        verbose_name=_("Consultant PDF"),
        help_text=_("PDF file for the consultant questionnaire"),
    )

    class Meta:
        verbose_name = _("Questionnaire")
        verbose_name_plural = _("Questionnaires")
        ordering = ["order"]

    def __str__(self):
        return f"{self.name}"


class Section(models.Model):
    """A section is a group of questions in a questionnaire for the client."""

    questionnaire = models.ForeignKey(
        Questionnaire, on_delete=models.CASCADE, related_name="sections"
    )
    order = models.PositiveIntegerField(
        default=0,
        verbose_name=_("Order"),
        help_text=_("Order of the section in the questionnaire"),
    )
    title = models.CharField(
        max_length=255, verbose_name=_("Title"), help_text=_("Title of the section")
    )
    label = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Label"),
        help_text=_("Short label for the section"),
    )
    description = models.TextField(
        blank=True,
        verbose_name=_("Description"),
        help_text=_("Description of the section"),
    )

    client_questions: models.QuerySet["ClientQuestion"]

    class Meta:
        ordering = ["order"]

    def __str__(self):
        return f"{self.questionnaire.name} - {self.title}"


class QuestionFormats(models.TextChoices):
    """Formats for questions."""

    SINGLE_CHOICE = "single choice", _("Single Choice")
    MULTIPLE_CHOICE = "multiple choice", _("Multiple Choice")
    MULTIPLE_CHOICE_WITH_TEXT = (
        "multiple choice + open text field",
        _("Multiple Choice with Open Text Field"),
    )
    OPEN_TEXT = "open text field", _("Open Text")
    LONG_TEXT = "long text field", _("Long Text Field")
    MULTI_CHOICE_MULTI_TEXT = (
        "multiple choice + multiple open text field",
        _("Multi Choice Multi Text"),
    )
    SINGLE_CHOICE_WITH_TEXT = (
        "single choice + open text field",
        _("Single Choice with Text"),
    )


class BaseQuestion(models.Model):
    """Base question model to be inherited by ClientQuestion and ConsultantQuestion."""

    question_text = models.TextField(verbose_name=_("Question Text"))
    code = models.CharField(
        max_length=100,
        verbose_name=_("Code"),
        help_text=_("Unique code for the question"),
    )
    format = models.CharField(
        max_length=80,
        choices=QuestionFormats.choices,
        default=QuestionFormats.SINGLE_CHOICE,
        verbose_name=_("Format"),
    )

    label = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Label"),
        help_text=_("Short label for the question"),
    )
    copy_paste = models.BooleanField(
        default=False,
        verbose_name=_("Copy Paste"),
        help_text=_("Allow copy paste for this question"),
    )
    use_textarea = models.BooleanField(
        default=False,
        verbose_name=_("Use Textarea"),
        help_text=_("Use a textarea instead of a single-line input for text responses"),
    )
    order = models.PositiveIntegerField(
        default=0,
        verbose_name=_("Order"),
        help_text=_("Order of the question in the questionnaire"),
    )

    validation = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Validation"),
        help_text=_(
            "Input mask for open text questions, 9 stands for a digit, e.g. 9999 "
            "for a year"
        ),
    )

    optional_for_centers = models.BooleanField(
        default=False,
        verbose_name=_("Optional for Centers"),
        help_text=_(
            "Whether this question is optional for centers, centers can opt-out of asking it."
        ),
    )

    extra_for_centers = models.BooleanField(
        default=False,
        verbose_name=_("Extra for Centers"),
        help_text=_(
            "Whether this question is extra for centers, centers can opt-in to asking it."
        ),
    )

    archived = models.BooleanField(
        default=False,
        verbose_name=_("Archived"),
        help_text=_(
            "No longer asked, the question only keeps its earlier answers for the export."
        ),
    )

    class Meta:
        abstract = True
        ordering = ["order"]

    def __str__(self):
        return f"{self.question_text[:50]}..."


class BaseOption(models.Model):
    """Base option model to be inherited by ClientOption and ConsultantOption.

    Combine a code and a label, and additional fields for ordering and allowing text input."""

    text = models.CharField(max_length=255, verbose_name=_("Option Text"), blank=True)
    code = models.CharField(
        max_length=100,
        verbose_name=_("Code"),
        help_text=_("Unique code for the option"),
    )
    allow_text = models.BooleanField(
        default=False,
        verbose_name=_("Allow Text"),
        help_text=_("Allow text input for this option"),
    )
    exclusive = models.BooleanField(
        default=False,
        verbose_name=_("Exclusive"),
        help_text=_(
            "If checked, all other options are disabled when this option is selected"
        ),
    )
    order = models.PositiveIntegerField(
        default=0,
        verbose_name=_("Order"),
        help_text=_("Order of the option in the question"),
    )

    choices = ArrayField(models.CharField(max_length=255), blank=True, default=list)

    class Meta:
        abstract = True
        ordering = ["order"]

    def __str__(self):
        return f"{self.code} ({self.text})"


class ClientQuestion(BaseQuestion):
    """A question to be answered by the client."""

    section = models.ForeignKey(
        Section, on_delete=models.CASCADE, related_name="client_questions"
    )

    do_not_show_directly = models.BooleanField(
        default=False,
        verbose_name=_("Do Not Show Directly"),
        help_text=_("Do not show this question directly to the client"),
    )

    show_for_options = models.ManyToManyField(
        "ClientOption",
        blank=True,
        related_name="conditional_questions",
        verbose_name=_("Show For Options"),
        help_text=_("Show this question only if one of these options is selected"),
    )

    options: models.QuerySet["ClientOption"]
    conditions: models.QuerySet["ClientQuestionCondition"]


class ClientOption(BaseOption):
    """An option for a client question."""

    question = models.ForeignKey(
        ClientQuestion, on_delete=models.CASCADE, related_name="options"
    )

    text_for_consultant = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Text for Consultant"),
        help_text=_("Text to be shown to the consultant when this option is selected"),
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["question", "code"],
                name="client_unique_option_code_per_question",
            )
        ]

    def __str__(self):
        return f"{self.question.code}={self.code}"


class ClientQuestionCondition(models.Model):
    """A further condition for showing a client question.

    A question is shown when one of its `show_for_options` is selected (if it has
    any) and every one of its conditions holds. A condition holds when the answer
    to `depends_on` selects one of `options` or, for a question with a list (e.g.
    countries), chose one of `entries`; with `negate`, when it does neither. A
    question without an answer fulfils no condition, negated or not."""

    question = models.ForeignKey(
        ClientQuestion,
        on_delete=models.CASCADE,
        related_name="conditions",
        verbose_name=_("Question"),
    )
    depends_on = models.ForeignKey(
        ClientQuestion,
        on_delete=models.CASCADE,
        related_name="dependent_conditions",
        verbose_name=_("Depends on"),
    )
    negate = models.BooleanField(
        default=False,
        verbose_name=_("Is not"),
        help_text=_("Holds when the answer is none of the options and entries"),
    )
    options = models.ManyToManyField(
        ClientOption,
        blank=True,
        related_name="conditions",
        verbose_name=_("Options"),
    )
    entries = ArrayField(
        models.CharField(max_length=255),
        blank=True,
        default=list,
        verbose_name=_("List entries"),
        help_text=_(
            "Entries of the list of the question it depends on, in English, "
            "comma-separated, e.g. Switzerland,Liechtenstein"
        ),
    )

    class Meta:
        verbose_name = _("Condition")
        verbose_name_plural = _("Conditions")

    def __str__(self):
        values = [option.code for option in self.options.all()] + list(self.entries)
        return f"{self.depends_on.code} {'≠' if self.negate else '='} {' OR '.join(values)}"

    def entries_in_all_languages(self) -> list[str]:
        """The entries in every language, the lists of all languages have the same
        order. Answers store the entry in the language of the client."""
        if not self.entries:
            return []
        languages = [lang for lang, _ in settings.LANGUAGES]
        result = set(self.entries)
        for option in self.depends_on.options.all():
            english = getattr(option, "choices_en", None) or []
            for entry in self.entries:
                if entry not in english:
                    continue
                index = english.index(entry)
                for lang in languages:
                    translated = getattr(option, f"choices_{lang}", None) or []
                    if index < len(translated):
                        result.add(translated[index])
        return sorted(result)


class ConsultantQuestion(BaseQuestion):
    """A question to be answered by the consultant."""

    questionnaire = models.ForeignKey(
        Questionnaire, on_delete=models.CASCADE, related_name="consultant_questions"
    )

    options: models.QuerySet["ConsultantOption"]


class ConsultantOption(BaseOption):
    """An option for a consultant question."""

    question = models.ForeignKey(
        ConsultantQuestion, on_delete=models.CASCADE, related_name="options"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["question", "code"],
                name="consultant_unique_option_code_per_question",
            )
        ]


class BaseAnswer(models.Model):
    """Base answer model to be inherited by ClientAnswer and ConsultantAnswer.

    Uses arrays to store multiple choices and texts and single choice."""

    choices = ArrayField(models.IntegerField(), blank=True, default=list)
    texts = ArrayField(models.TextField(max_length=2000), blank=True, default=list)
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Created At"))
    user = models.ForeignKey(
        "auth.User",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name=_("User"),
        help_text=_("The user who recorded the answer (consultant)"),
    )

    question: models.ForeignKey[BaseQuestion]

    class Meta:
        abstract = True

    def __str__(self):
        return f"Answer to {self.question}"


class ClientAnswer(BaseAnswer):
    """An answer to a client question."""

    question = models.ForeignKey(
        ClientQuestion, on_delete=models.CASCADE, related_name="answers"
    )
    question_id: int
    visit = models.ForeignKey(
        "Visit", on_delete=models.CASCADE, related_name="client_answers"
    )


class ConsultantAnswer(BaseAnswer):
    """An answer to a consultant question."""

    question = models.ForeignKey(
        ConsultantQuestion, on_delete=models.CASCADE, related_name="answers"
    )
    visit = models.ForeignKey(
        "Visit", on_delete=models.CASCADE, related_name="consultant_answers"
    )


class TestCategory(models.Model):
    number = models.PositiveIntegerField(verbose_name=_("Number"), unique=True)
    name = models.CharField(max_length=255, verbose_name=_("Name"))
    description = models.TextField(
        blank=True,
        verbose_name=_("Description"),
        help_text=_("Description of the test category"),
    )

    class Meta:
        ordering = ["number"]

    def __str__(self):
        return f"{self.number} - {self.name}"


class TestKind(models.Model):
    category = models.ForeignKey(
        TestCategory, on_delete=models.CASCADE, related_name="test_kinds"
    )
    number = models.PositiveIntegerField(verbose_name=_("Number"), unique=True)
    name = models.CharField(max_length=255, verbose_name=_("Name"))
    interpretation_needed = models.BooleanField(
        default=False,
        verbose_name=_("Interpretation Needed"),
        help_text=_("Does this test kind need interpretation?"),
    )
    rapid = models.BooleanField(
        default=False,
        verbose_name=_("Rapid"),
        help_text=_("Is this a rapid test?"),
    )

    note = models.TextField(
        max_length=2000,
        blank=True,
        verbose_name=_("Note"),
        help_text=_("Additional notes about the test"),
    )

    # lab_code = models.CharField(
    #     max_length=100,
    #     blank=True,
    #     verbose_name=_("Lab Code"),
    #     help_text=_("Laboratory code for the test kind"),
    # )

    test_bundles: models.QuerySet["TestBundle"]
    result_options: models.QuerySet["TestResultOption"]

    class Meta:
        ordering = ["number"]

    def __str__(self):
        return f"{self.number} - {self.name}"


class TestResultOption(models.Model):
    test_kind = models.ForeignKey(
        TestKind, on_delete=models.CASCADE, related_name="result_options"
    )
    test_kind_id: int
    label = models.CharField(max_length=255, verbose_name=_("Label"))
    information_by_sms = models.BooleanField(
        default=False,
        verbose_name=_("Information by SMS"),
        help_text=_("Can this result option be sent by SMS?"),
    )
    information_text = models.TextField(
        max_length=2000,
        blank=True,
        verbose_name=_("Information Text"),
        help_text=_("Information text to be sent to the client"),
    )

    color = ColorField(
        max_length=7,
        blank=True,
        verbose_name=_("Color"),
        help_text=_("Color associated with this result option (hex code)"),
    )

    def __str__(self):
        return f"{self.test_kind.name} - {self.label}"

    def save(self, *args, **kwargs):
        sanitizer = Sanitizer({"keep_typographic_whitespace": True})
        self.information_text = sanitizer.sanitize(self.information_text)
        super().save(*args, **kwargs)


class ResultInformation(models.Model):
    option = models.ForeignKey(
        TestResultOption,
        on_delete=models.CASCADE,
        related_name="result_informations",
        limit_choices_to={"information_by_sms": True},
        help_text=_(
            "Select the result for which you want to display additional information"
        ),
    )
    information_text = models.TextField(
        max_length=2000,
        blank=True,
        verbose_name=_("Information Text"),
        help_text=_(
            "Detailed information related to this result option, the information about the result is already displayed, you only need to specify additional information (booking link, ...)"
        ),
    )
    locations = models.ManyToManyField(
        "tenants.Location",
        related_name="result_informations",
        verbose_name=_("Locations"),
        help_text=_(
            "Locations where this information is applicable. To show different texts at different locations create another entry for this location."
        ),
    )

    def preview(self) -> str:
        generic = markdown(self.option.information_text)
        special = markdown(self.information_text)
        sanitizer = Sanitizer()
        sanitized = sanitizer.sanitize(generic + "<br/>" + special)
        return mark_safe(sanitized)  # nosec

    def __str__(self):
        return f"Information for {self.option} @ {', '.join([loc.name for loc in self.locations.all()])}"

    def save(self, *args, **kwargs):
        sanitizer = Sanitizer({"keep_typographic_whitespace": True})
        self.information_text = sanitizer.sanitize(self.information_text)
        super().save(*args, **kwargs)


class TestBundle(models.Model):
    name = models.CharField(max_length=255, verbose_name=_("Name"))
    test_kinds = models.ManyToManyField(TestKind, related_name="test_bundles")

    def __str__(self):
        return f"{self.name}"

    class Meta:
        verbose_name = _("Test Bundle")
        verbose_name_plural = _("Test Bundles")
        ordering = ["name"]


class VisitStatus(models.TextChoices):
    """Status of a visit."""

    CREATED = "created", _("Created")
    CLIENT_SUBMITTED = "client_submitted", _("Client Submitted")
    CONSULTANT_SUBMITTED = "consultant_submitted", _("Consultant Submitted")
    TESTS_RECORDED = "tests_recorded", _("Tests Recorded")

    #: Results arrived from the laboratory and await a consultant's review.
    #: Ingestion never publishes anything, so this status must not be treated
    #: as "ready for the client" anywhere.
    RESULTS_INGESTED = "results_ingested", _("Results Received from Lab")
    RESULTS_RECORDED = "results_recorded", _("Results Recorded")
    RESULTS_SENT = "results_sent", _("Results Sent")
    RESULTS_MISSED = "results_missed", _("Client missed results")
    RESULTS_SEEN = "results_seen", _("Client accessed results")
    CLOSED = "closed", _("Closed")

    CANCELED = "canceled", _("Canceled")


class Visit(models.Model):
    """A visit links a case to a questionnaire."""

    case = models.OneToOneField(Case, on_delete=models.CASCADE, related_name="visit")
    questionnaire = models.ForeignKey(
        Questionnaire, on_delete=models.CASCADE, related_name="visits"
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Created At"))

    published_at = models.DateTimeField(
        null=True, blank=True, verbose_name=_("Published At")
    )
    #: Set when the client answers are first submitted. The status cannot tell,
    #: as the consultant may record answers and tests before the client is done.
    client_submitted_at = models.DateTimeField(
        null=True, blank=True, verbose_name=_("Client Submitted At")
    )
    consultant = models.ForeignKey(
        "tenants.Consultant",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="visits",
    )

    status = models.CharField(
        max_length=20,
        choices=VisitStatus.choices,
        default=VisitStatus.CREATED,
        verbose_name=_("Status"),
    )

    reminder_sent_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Reminder Sent At"),
        help_text=_("Timestamp when the reminder was sent"),
    )

    no_reminder = models.BooleanField(
        default=False,
        verbose_name=_("No Reminder"),
        help_text=_("Whether to skip sending reminders for this visit"),
    )

    tags = ArrayField(models.CharField(max_length=50), blank=True, default=list)

    @property
    def results_visible_for_client(self) -> bool:
        if self.case.location.hospital_mode:
            return False
        return self.status in [VisitStatus.RESULTS_SENT, VisitStatus.RESULTS_SEEN]

    def save(self, *args, **kwargs):
        if (
            self.status in [VisitStatus.RESULTS_SENT, VisitStatus.RESULTS_SEEN]
            and self.published_at is None
        ):
            self.published_at = timezone.now()
            if "update_fields" in kwargs:
                kwargs["update_fields"].append("published_at")

        if self.published_at is not None and self.status not in [
            VisitStatus.RESULTS_SENT,
            VisitStatus.RESULTS_SEEN,
            VisitStatus.CLOSED,
        ]:
            self.published_at = None
            if "update_fields" in kwargs:
                kwargs["update_fields"].append("published_at")

        return super().save(*args, **kwargs)

    client_answers: models.QuerySet[ClientAnswer]
    consultant_answers: models.QuerySet[ConsultantAnswer]
    tests: models.QuerySet["Test"]
    documents: models.QuerySet["VisitDocument"]
    notes: models.QuerySet["VisitNote"]
    free_form_tests: models.QuerySet["FreeFormTest"]
    logs: models.QuerySet["VisitLog"]

    history = HistoricalRecords()


class VisitNote(models.Model):
    visit = models.ForeignKey(Visit, on_delete=models.CASCADE, related_name="notes")
    note = models.TextField(
        max_length=2000,
        verbose_name=_("Note"),
        help_text=_("Note content"),
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Created At"))
    user = models.ForeignKey(
        "auth.User",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name=_("User"),
        help_text=_("The user who created the note"),
    )
    hidden = models.BooleanField(
        default=False,
        verbose_name=_("Hidden"),
        help_text=_("Whether this note is hidden from clients"),
    )

    history = HistoricalRecords()

    def save(self, *args, **kwargs):
        sanitizer = Sanitizer({"keep_typographic_whitespace": True})
        self.note = sanitizer.sanitize(self.note)
        super().save(*args, **kwargs)

    class Meta:
        verbose_name = _("Visit Note")
        verbose_name_plural = _("Visit Notes")
        ordering = ["created_at"]


class VisitLog(models.Model):
    visit = models.ForeignKey(Visit, on_delete=models.CASCADE, related_name="logs")
    timestamp = models.DateTimeField(auto_now_add=True, verbose_name=_("Timestamp"))
    action = models.CharField(
        max_length=255,
        verbose_name=_("Action"),
        help_text=_("Description of the action taken"),
    )
    user = models.ForeignKey(
        "auth.User",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name=_("User"),
        help_text=_("The user who performed the action"),
    )


ALLOWED_MIMETYPES = [
    "application/pdf",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "image/jpeg",
    "image/png",
]


def _unique_key(directory: str, filename: str) -> str:
    """Storage key that cannot collide, whatever the file was called.

    The name shown to users is kept in the database instead."""
    extension = os.path.splitext(filename)[1].lower()
    return f"{directory}/{uuid.uuid4().hex}{extension}"


def visit_document_path(instance, filename: str) -> str:
    return _unique_key(f"visit_documents/{instance.visit_id}", filename)


def visit_export_path(instance, filename: str) -> str:
    return _unique_key("visit_exports", filename)


def signed_download_url(file, filename: str) -> str:
    """Link to a stored file that downloads under ``filename``.

    The storage key is a UUID, so the name is handed to S3 to send back as
    Content-Disposition. Other storages only know the plain url."""
    filename = filename or os.path.basename(file.name)
    if isinstance(file.storage, S3Storage):
        return file.storage.url(
            file.name,
            parameters={
                "ResponseContentDisposition": content_disposition_header(True, filename)
            },
        )
    return file.url


class VisitDocument(models.Model):
    visit = models.ForeignKey(Visit, on_delete=models.CASCADE, related_name="documents")
    name = models.CharField(
        max_length=255,
        verbose_name=_("Document Name"),
        help_text=_("Name of the document"),
    )
    document = models.FileField(
        upload_to=visit_document_path,
        verbose_name=_("Document"),
        help_text=_("Document related to the visit"),
        validators=[
            FileExtensionValidator(
                allowed_extensions=["pdf", "doc", "docx", "jpg", "png"]
            ),
            MimeTypeValidator(allowed_mimetypes=ALLOWED_MIMETYPES),
            validate_file_infection,
        ],
    )
    filename = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("File Name"),
        help_text=_("Name the document is downloaded as"),
    )
    uploaded_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Uploaded At"))
    user = models.ForeignKey(
        "auth.User",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name=_("User"),
        help_text=_("The user who uploaded the document"),
    )

    hidden = models.BooleanField(
        default=False,
        verbose_name=_("Hidden"),
        help_text=_("Whether this document is hidden from clients"),
    )

    history = HistoricalRecords()

    class Meta:
        verbose_name = _("Visit Document")
        verbose_name_plural = _("Visit Documents")
        ordering = ["uploaded_at"]

    def save(self, *args, **kwargs):
        # A file that is not stored yet still carries the name it was uploaded with.
        if (
            not self.filename
            and self.document
            and not getattr(self.document, "_committed", True)
        ):
            self.filename = os.path.basename(self.document.name or "")
        super().save(*args, **kwargs)

    def download_link(self) -> str:
        return signed_download_url(self.document, self.filename)


class TestQuerySet(models.QuerySet):
    def deleted(self):
        return self.filter(deleted_at__isnull=False)

    def not_deleted(self):
        return self.filter(deleted_at__isnull=True)


class ActiveTestManager(models.Manager):
    """Default manager hiding tests a consultant marked as deleted.

    Tests are never removed from the database, so this manager is what keeps
    them out of exports, lab orders, result recording and client-facing views.
    Use ``Test.all_objects`` when deleted tests must be visible (history, HL7
    ingestion, admin). It deliberately does not expose ``deleted()``, which
    could only ever return an empty queryset here.
    """

    def get_queryset(self):
        return TestQuerySet(self.model, using=self._db).not_deleted()


class AllTestManager(models.Manager):
    """Manager including deleted tests, see ``ActiveTestManager``."""

    def get_queryset(self) -> TestQuerySet:
        return TestQuerySet(self.model, using=self._db)

    def deleted(self) -> TestQuerySet:
        return self.get_queryset().deleted()

    def not_deleted(self) -> TestQuerySet:
        return self.get_queryset().not_deleted()


class Test(models.Model):
    visit = models.ForeignKey(Visit, on_delete=models.CASCADE, related_name="tests")
    test_kind = models.ForeignKey(
        TestKind, on_delete=models.CASCADE, related_name="test_results"
    )
    test_kind_id: int
    note = models.TextField(
        max_length=2000,
        blank=True,
        verbose_name=_("Note"),
        help_text=_("Additional notes about the test result"),
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Created At"))

    user = models.ForeignKey(
        "auth.User",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name=_("User"),
        help_text=_("The user who recorded the test"),
    )

    deleted_at = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        verbose_name=_("Deleted At"),
        help_text=_("Timestamp when the test was marked as deleted"),
    )
    deleted_by = models.ForeignKey(
        "auth.User",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="deleted_tests",
        verbose_name=_("Deleted By"),
        help_text=_("The user who marked the test as deleted"),
    )

    objects = ActiveTestManager()
    all_objects = AllTestManager()

    results: models.QuerySet["TestResult"]

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None

    def mark_deleted(self, user=None):
        """Mark the test as deleted without removing any data."""
        self.deleted_at = timezone.now()
        self.deleted_by = user
        self.save(update_fields=["deleted_at", "deleted_by"])

    def restore(self):
        """Undo a previous mark_deleted()."""
        self.deleted_at = None
        self.deleted_by = None
        self.save(update_fields=["deleted_at", "deleted_by"])

    class Meta:
        base_manager_name = "all_objects"
        constraints = [
            models.UniqueConstraint(
                fields=["visit", "test_kind"],
                name="unique_test_per_visit_and_kind",
            )
        ]


class FreeFormTest(models.Model):
    visit = models.ForeignKey(
        Visit, on_delete=models.CASCADE, related_name="free_form_tests"
    )

    name = models.CharField(max_length=255, verbose_name=_("Test Name"))

    result = models.CharField(
        max_length=255,
        verbose_name=_("Test Result"),
        help_text=_("Result of the free form test"),
        blank=True,
    )

    user = models.ForeignKey(
        "auth.User",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name=_("User"),
        help_text=_("The user who recorded the free form test"),
    )

    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Created At"))
    result_recorded_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Result Recorded At"),
        help_text=_("Timestamp when the result was recorded"),
    )

    history = HistoricalRecords()


class TestResult(models.Model):
    result_option = models.ForeignKey(
        TestResultOption, on_delete=models.CASCADE, related_name="test_results"
    )
    result_option_id: int
    test = models.ForeignKey(Test, on_delete=models.CASCADE, related_name="results")
    note = models.TextField(
        max_length=2000,
        blank=True,
        verbose_name=_("Note"),
        help_text=_("Additional notes about the test result"),
    )
    note_lab = models.TextField(
        max_length=2000,
        blank=True,
        verbose_name=_("Lab Note"),
        help_text=_("Additional notes from the lab about the test result"),
    )
    user = models.ForeignKey(
        "auth.User",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name=_("User"),
        help_text=_("The user who recorded the test result (consultant)"),
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Created At"))


class ExportStatus(models.TextChoices):
    """Status of a visit export."""

    PENDING = "pending", _("Pending")
    IN_PROGRESS = "in_progress", _("In Progress")
    COMPLETED = "completed", _("Completed")
    FAILED = "failed", _("Failed")


class VisitExport(models.Model):
    user = models.ForeignKey(
        "auth.User",
        on_delete=models.PROTECT,
        related_name="visit_exports",
    )

    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Created At"))
    status = models.CharField(
        max_length=20,
        choices=ExportStatus.choices,
        default=ExportStatus.PENDING,
        verbose_name=_("Status"),
    )

    start_date = models.DateField(verbose_name=_("Start Date"))
    end_date = models.DateField(verbose_name=_("End Date"))

    file = models.FileField(
        upload_to=visit_export_path,
        null=True,
        blank=True,
        verbose_name=_("Exported File"),
        help_text=_("The exported file containing visit data"),
    )
    filename = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("File Name"),
        help_text=_("Name of the exported file as shown to users"),
    )

    error_message = models.TextField(
        blank=True,
        verbose_name=_("Error Message"),
        help_text=_("Error message if the export failed"),
    )

    total_visits = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name=_("Total Visits"),
        help_text=_("Total number of visits included in the export"),
    )

    progress = models.PositiveIntegerField(
        default=0,
        verbose_name=_("Progress"),
        help_text=_("Progress of the export in percentage"),
    )

    def download_url(self):
        if self.file:
            link = reverse("sure:download_visit_export", args=[self.pk])
            return mark_safe(
                f'<a href="{link}" target="_blank">{escape(self.filename or self.file.name)}</a>'
            )  # nosec
        return None

    def __str__(self):
        return f"Visit Export {self.pk} by {self.user.get_full_name()} ({self.status})"


class VisitExportDownload(models.Model):
    visit_export = models.ForeignKey(
        VisitExport,
        on_delete=models.CASCADE,
        related_name="downloads",
    )
    downloaded_at = models.DateTimeField(
        auto_now_add=True, verbose_name=_("Downloaded At")
    )
    user = models.ForeignKey(
        "auth.User",
        on_delete=models.PROTECT,
        related_name="visit_export_downloads",
    )

    def __str__(self):
        return f"Download of Visit Export {self.visit_export.pk} by {self.user.get_full_name()} at {self.downloaded_at}"


class ReportForm(models.Model):
    """A clinical report form, e.g. the BAG report of an HIV infection.

    Consultants can download it prefilled with what SURE knows about a visit
    whenever the latest result of one of the visit's tests is one of
    ``result_options``. See ``sure.report_forms``."""

    name = models.CharField(max_length=255, verbose_name=_("Name"))
    result_options = models.ManyToManyField(
        TestResultOption,
        blank=True,
        related_name="report_forms",
        verbose_name=_("Result options"),
        help_text=_(
            "The form is offered for visits where the latest result of a test is one of these options."
        ),
    )

    files: models.QuerySet["ReportFormFile"]

    class Meta:
        verbose_name = _("Report form")
        verbose_name_plural = _("Report forms")
        ordering = ["name"]

    def __str__(self):
        return self.name


class ReportFormFile(models.Model):
    """The PDF of a report form in one language.

    Every language version has its own field mapping: the versions are separate
    PDFs and nothing guarantees that they share their field names."""

    form = models.ForeignKey(ReportForm, on_delete=models.CASCADE, related_name="files")
    language = models.CharField(
        max_length=10, choices=settings.LANGUAGES, verbose_name=_("Language")
    )
    pdf = models.FileField(
        upload_to="report_forms/",
        verbose_name=_("PDF"),
        help_text=_(
            "A fillable PDF. Its fields are read on upload; fields that keep their name in a new version keep their mapping."
        ),
        validators=[
            FileExtensionValidator(allowed_extensions=["pdf"]),
            MimeTypeValidator(allowed_mimetypes=["application/pdf"]),
            validate_fillable_pdf,
            validate_file_infection,
        ],
    )
    page_count = models.PositiveIntegerField(default=0, editable=False)
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_("Updated At"))

    report_fields: models.QuerySet["ReportField"]

    class Meta:
        verbose_name = _("Report form file")
        verbose_name_plural = _("Report form files")
        ordering = ["form__name", "language"]
        constraints = [
            models.UniqueConstraint(
                fields=["form", "language"], name="unique_report_form_file_language"
            )
        ]

    def __str__(self):
        return f"{self.form.name} ({self.language})"

    def save(self, *args, **kwargs):
        # A newly assigned upload stays uncommitted until the storage has it.
        pdf_replaced = bool(self.pdf) and not self.pdf._committed  # ty: ignore[missing-attribute]
        super().save(*args, **kwargs)
        if pdf_replaced:
            # The service module imports the models, so it cannot be imported at the top.
            from sure.report_forms import sync_fields

            sync_fields(self)


class ReportFieldKind(models.TextChoices):
    TEXT = "text", _("Text")
    CHECKBOX = "checkbox", _("Checkbox")
    UNSUPPORTED = "unsupported", _("Not supported")


class ReportSource(models.TextChoices):
    """Where the value of a report field comes from, see ``sure.report_forms``."""

    GENDER = "gender", _("Client gender (w, m, mtf, ftm)")
    CLIENT_ANSWER = "client_answer", _("Client answer")
    CONSULTANT_ANSWER = "consultant_answer", _("Consultant answer")
    RESULT_DATE = "result_date", _("Date of the result")
    RESULT_OPTION = "result_option", _("Result option (ID)")
    LABORATORY = "laboratory", _("Laboratory of the location")
    DOCTOR = "doctor", _("Doctor (location and user)")
    TODAY = "today", _("Today")
    FIXED = "fixed", _("Fixed value")


ANSWER_SOURCES = (ReportSource.CLIENT_ANSWER, ReportSource.CONSULTANT_ANSWER)


class ReportField(models.Model):
    """A field of a report form PDF and where its value comes from."""

    file = models.ForeignKey(
        ReportFormFile, on_delete=models.CASCADE, related_name="report_fields"
    )
    number = models.PositiveIntegerField(
        verbose_name=_("Number"), help_text=_("Number of the field in the preview")
    )
    name = models.CharField(max_length=255, verbose_name=_("Field name"))
    kind = models.CharField(
        max_length=20, choices=ReportFieldKind.choices, verbose_name=_("Kind")
    )
    date_format = models.CharField(
        max_length=30,
        blank=True,
        verbose_name=_("Date format"),
        help_text=_("Date format the PDF expects, e.g. dd/mm/yyyy"),
    )

    source = models.CharField(
        max_length=30,
        choices=ReportSource.choices,
        blank=True,
        verbose_name=_("Source"),
    )
    question_code = models.CharField(
        max_length=100,
        blank=True,
        verbose_name=_("Question code"),
        help_text=_("Answer sources: code of the question"),
    )
    value = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Value"),
        help_text=_(
            "Checkboxes: tick when the source has one of these comma-separated values "
            "(option codes, gender, result option IDs), leave empty to tick whenever the "
            "source has a value. Fixed value: the text to fill in."
        ),
    )

    class Meta:
        verbose_name = _("Report field")
        verbose_name_plural = _("Report fields")
        ordering = ["number"]
        constraints = [
            models.UniqueConstraint(
                fields=["file", "name"], name="unique_report_field_name"
            )
        ]

    def __str__(self):
        return self.name

    def clean(self):
        if self.source and self.kind == ReportFieldKind.UNSUPPORTED:
            raise ValidationError({"source": _("This kind of field cannot be filled.")})
        if self.source in ANSWER_SOURCES:
            questions = (
                ClientQuestion
                if self.source == ReportSource.CLIENT_ANSWER
                else ConsultantQuestion
            )
            if not self.question_code:
                raise ValidationError(
                    {"question_code": _("Answer sources need a question code.")}
                )
            if not questions.objects.filter(code=self.question_code).exists():
                raise ValidationError(
                    {"question_code": _("There is no question with this code.")}
                )
