import re

from django.contrib.postgres.fields import ArrayField
from django.core.exceptions import ValidationError
from django.db import models
from simple_history.models import HistoricalRecords

# Create your models here.


class ImlementationChoices(models.TextChoices):
    TEAM_W = "team_w", "Team W"
    UNILABS = "unilabs", "Unilabs"


class Laboratory(models.Model):
    name = models.CharField(max_length=255)
    implementation = models.CharField(
        max_length=20,
        choices=ImlementationChoices.choices,
        default=ImlementationChoices.TEAM_W,
    )
    managers = models.ManyToManyField(
        "auth.User", blank=True, related_name="managed_laboratories"
    )

    def __str__(self):
        return self.name

    class Meta:
        verbose_name = "Laboratory"
        verbose_name_plural = "Laboratories"


class FTPConnection(models.Model):
    laboratory = models.OneToOneField(Laboratory, on_delete=models.CASCADE)

    sftp = models.BooleanField(default=True)

    host = models.CharField(max_length=255)
    user = models.CharField(max_length=255)
    password = models.CharField(max_length=255)
    upload_directory = models.CharField(max_length=255)
    results_directory = models.CharField(max_length=255)

    history = HistoricalRecords()

    def __str__(self):
        return f"SFTP Settings for {self.laboratory.name}"

    class Meta:
        verbose_name = "FTP Connection"
        verbose_name_plural = "FTP Connections"


class APIConnection(models.Model):
    laboratory = models.OneToOneField(Laboratory, on_delete=models.CASCADE)

    api_url = models.URLField()
    api_key = models.CharField(max_length=255)

    history = HistoricalRecords()

    def __str__(self):
        return f"API Settings for {self.laboratory.name}"

    class Meta:
        verbose_name = "API Connection"
        verbose_name_plural = "API Connections"


def validate_nr_kreis(value):
    if not value.isdigit():
        raise ValidationError("Nr Kreis must be numeric")
    if not LabOrderCounter.objects.filter(nr_kreis=value).exists():
        raise ValidationError(f"No LabOrderCounter found for Nr Kreis {value}")


class LocationToLab(models.Model):
    labor = models.ForeignKey(Laboratory, on_delete=models.CASCADE)
    location = models.ForeignKey("tenants.Location", on_delete=models.CASCADE)

    client_code = models.CharField(max_length=100)
    nr_kreis = models.CharField(
        max_length=10, blank=True, help_text="e.g. 9610", validators=[validate_nr_kreis]
    )

    def __str__(self):
        return f"{self.location.name} -> {self.labor.name}"

    class Meta:
        verbose_name = "Location to Laboratory Mapping"
        verbose_name_plural = "Location to Laboratory Mappings"

    history = HistoricalRecords()


class LabOrderCounter(models.Model):
    nr_kreis = models.CharField(
        max_length=10, blank=True, help_text="e.g. 9610", unique=True
    )
    base_number = models.CharField(max_length=50, help_text="e.g. 0001297740")
    last_index = models.PositiveIntegerField(default=0)

    def __str__(self):
        return f"{self.base_number}"

    class Meta:
        verbose_name = "Lab Order Counter"

        verbose_name_plural = "Lab Order Counters"


class OrderStatus(models.TextChoices):
    GENERATED = "generated", "Generated"
    SENT = "sent", "Sent"
    CANCELLED = "cancelled", "Cancelled"
    COMPLETED = "completed", "Completed"


class LabOrder(models.Model):
    visit = models.ForeignKey(
        "sure.Visit", on_delete=models.CASCADE, related_name="lab_orders"
    )
    lab_order_counter = models.ForeignKey(LabOrderCounter, on_delete=models.CASCADE)
    order_number = models.CharField(max_length=255, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    status = models.CharField(
        max_length=20, choices=OrderStatus.choices, default=OrderStatus.GENERATED
    )

    content = models.TextField(blank=True, help_text="HL7 Order content")
    profiles = ArrayField(
        models.CharField(max_length=255),
        blank=True,
        default=list,
        help_text="List of test profiles included in the order",
    )
    codes = ArrayField(
        models.CharField(max_length=50),
        blank=True,
        default=list,
        help_text="List of material codes",
    )
    materials = ArrayField(
        models.CharField(max_length=50),
        blank=True,
        default=list,
        help_text="List of materials required for the order",
    )
    note = models.TextField(blank=True, help_text="Additional notes for the lab order")

    history = HistoricalRecords()

    def __str__(self):
        return self.order_number

    class Meta:
        verbose_name = "Lab Order"
        verbose_name_plural = "Lab Orders"


class HL7Result(models.Model):
    content = models.TextField(blank=True, help_text="HL7 Result content")
    created_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    laboratory = models.ForeignKey(
        Laboratory, on_delete=models.CASCADE, related_name="hl7_results"
    )

    attempts = models.PositiveIntegerField(
        default=0,
        help_text="Number of failed processing attempts. Once the limit is "
        "reached the result is left alone until someone retries it.",
    )

    logs = models.TextField(blank=True, help_text="Processing logs and errors")

    def __str__(self):
        return f"HL7 result #{self.pk} ({self.laboratory})"

    @property
    def is_abandoned(self) -> bool:
        from labor.tasks import MAX_PROCESSING_ATTEMPTS

        return self.processed_at is None and self.attempts >= MAX_PROCESSING_ATTEMPTS

    class Meta:
        verbose_name = "HL7 Result"
        verbose_name_plural = "HL7 Results"
        ordering = ["-created_at"]


class LabResult(models.Model):
    visit = models.ForeignKey(
        "sure.Visit", on_delete=models.CASCADE, related_name="lab_results"
    )
    received_at = models.DateTimeField(auto_now_add=True)

    order = models.ForeignKey(
        LabOrder,
        on_delete=models.CASCADE,
        related_name="lab_results",
        null=True,
        blank=True,
    )

    content = models.TextField(blank=True, help_text="HL7 Result content")

    def __str__(self):
        return f"Lab Result for Visit {self.visit.id}"

    class Meta:
        verbose_name = "Lab Result"
        verbose_name_plural = "Lab Results"


#: HL7 delimiters, whitespace and list separators cannot be part of an OBX-3 code.
_RESULT_CODE = re.compile(r"^[^\s,;|^~\\&]+$")


def is_single_result_code(code: str) -> bool:
    """Whether ``code`` is one OBX-3 code and not a list of them."""
    return bool(_RESULT_CODE.match(code))


class TestProfile(models.Model):
    laboratory = models.ForeignKey(
        Laboratory,
        on_delete=models.CASCADE,
        help_text="Laboratory offering this test profile",
    )
    test_kind = models.ForeignKey(
        "sure.TestKind",
        on_delete=models.CASCADE,
        help_text="Test kind associated with this profile",
    )
    laboratory_id: int
    test_kind_id: int
    result_mappings: models.QuerySet["ResultMapping"]

    profile_name = models.CharField(
        max_length=255, help_text="Name of the test profile (lab)"
    )
    profile_code = models.CharField(
        max_length=50, help_text="Code of the test profile (lab)"
    )
    result_label = models.CharField(
        max_length=100, blank=True, help_text="Label in HL7 result (OBX-3)"
    )
    fallback_result_option = models.ForeignKey(
        "sure.TestResultOption",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fallback_profiles",
        help_text="Result option used when no ResultMapping exact match is found",
    )

    materials = ArrayField(
        models.CharField(max_length=50),
        blank=True,
        default=list,
        help_text="List of required materials (e.g. Serum, EDTA)",
    )

    material_codes = ArrayField(
        models.CharField(max_length=10),
        blank=True,
        default=list,
        help_text="List of material codes (e.g. S, EDTA)",
    )

    n_materials = models.PositiveIntegerField(
        default=1, help_text="Number of materials required for this test profile"
    )

    require_additional = models.BooleanField(
        default=False,
        help_text="Whether additional information is required for this test profile",
    )

    price_vct = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Price for private patients (VCT)",
    )
    price_kk = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Price for statutory health insurance (KK)",
    )
    note = models.TextField(
        blank=True, help_text="Additional notes about the test profile"
    )

    def __str__(self):
        return f"{self.profile_name} ({self.laboratory.name})"

    def clean(self):
        errors = {}
        if self.materials:
            if any("\n" in m or "\r" in m for m in self.materials):
                errors["materials"] = (
                    "Materials must be comma-separated without line breaks (e.g. 'Serum, EDTA')."
                )
            else:
                self.materials = [m.strip() for m in self.materials]

        if self.material_codes:
            if any("\n" in c or "\r" in c for c in self.material_codes):
                errors["material_codes"] = (
                    "Material codes must be comma-separated without line breaks (e.g. 'S, E')."
                )
            else:
                self.material_codes = [c.strip() for c in self.material_codes]

        self.result_label = self.result_label.strip()
        if self.result_label:
            if not is_single_result_code(self.result_label):
                errors["result_label"] = (
                    "Enter the single code the laboratory sends in OBX-3, e.g. "
                    "'CMT'. Results are matched on the exact code, so a list "
                    "such as 'CMT, TRES' never matches."
                )
            elif self.laboratory_id:
                other = (
                    TestProfile.objects.filter(
                        laboratory_id=self.laboratory_id,
                        result_label=self.result_label,
                    )
                    .exclude(pk=self.pk)
                    .select_related("test_kind")
                    .first()
                )
                if other:
                    errors["result_label"] = (
                        f"Result code {self.result_label} is already used by "
                        f"{other.test_kind}; a result can only reach one test."
                    )

        if errors:
            raise ValidationError(errors)

        if (
            self.materials
            and self.material_codes
            and len(self.materials) != len(self.material_codes)
        ):
            raise ValidationError(
                "Number of materials must match number of material codes"
            )

    history = HistoricalRecords()

    class Meta:
        verbose_name = "Test Profile"
        verbose_name_plural = "Test Profiles"

        constraints = [
            models.UniqueConstraint(
                fields=["laboratory", "test_kind"],
                name="unique_test_profile_per_laboratory_and_test_kind",
            )
        ]


class ResultMapping(models.Model):
    profile = models.ForeignKey(
        TestProfile, on_delete=models.CASCADE, related_name="result_mappings"
    )

    result_text = models.TextField()

    result_option = models.ForeignKey("sure.TestResultOption", on_delete=models.CASCADE)
    result_option_id: int


def mapping_import_path(instance, filename: str) -> str:
    from sure.models import _unique_key

    return _unique_key(f"lab_mapping_imports/{instance.laboratory_id}", filename)


class MappingImport(models.Model):
    """An applied import of a laboratory's test mapping, kept as an audit trail.

    The uploaded file is stored as it was, together with who imported it and
    the changes it made, so a mapping can always be traced back to its source.
    Profile changes also appear in the profile history with this import as
    the reason; value mappings have no history of their own.
    """

    laboratory = models.ForeignKey(
        Laboratory, on_delete=models.PROTECT, related_name="mapping_imports"
    )
    file = models.FileField(upload_to=mapping_import_path)
    filename = models.CharField(max_length=255, help_text="Name of the uploaded file")
    imported_by = models.ForeignKey(
        "auth.User",
        on_delete=models.PROTECT,
        null=True,
        related_name="lab_mapping_imports",
    )
    imported_at = models.DateTimeField(auto_now_add=True)
    changes = models.TextField(help_text="Changes the import made, one per line")

    def __str__(self):
        return f"{self.laboratory} mapping import of {self.imported_at:%d.%m.%Y %H:%M}"

    class Meta:
        verbose_name = "Mapping Import"
        verbose_name_plural = "Mapping Imports"
        ordering = ["-imported_at"]
