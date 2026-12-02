from typing import Literal

from django.utils import timezone
from ninja import Field, ModelSchema
from ninja.schema import Schema
from pydantic import field_validator

from labor.models import Laboratory, LabOrder, TestProfile

#: Oldest birth year accepted for a lab order. Anything earlier is a typo
#: (``200`` for ``2000``) that the lab would otherwise turn into a date.
MIN_BIRTH_YEAR = 1900

#: Administrative sex as HL7 table 0001 defines it: male, female, other,
#: unknown. The lab picks its reference ranges by it, so free text such as
#: ``"man"`` or ``"male"`` is not accepted.
LabSex = Literal["M", "F", "O", "U"]


class PatientDataSchema(Schema):
    birth_year: int
    sex: LabSex
    note: str = ""

    @field_validator("birth_year")
    @classmethod
    def _plausible_birth_year(cls, value: int) -> int:
        this_year = timezone.localdate().year
        if not MIN_BIRTH_YEAR <= value <= this_year:
            raise ValueError(
                f"Birth year must be between {MIN_BIRTH_YEAR} and {this_year}"
            )
        return value


class LabOrderSchema(ModelSchema):
    class Meta:
        model = LabOrder
        fields = [
            "order_number",
            "created_at",
            "codes",
            "profiles",
            "materials",
            "status",
            "note",
        ]

    codes: list[str] = Field(...)
    materials: list[str] = Field(...)


class TestProfileSetSchema(ModelSchema):
    class Meta:
        model = TestProfile
        fields = [
            "test_kind",
            "profile_name",
            "profile_code",
            "result_label",
            "materials",
            "material_codes",
            "price_vct",
            "price_kk",
            "note",
            "n_materials",
        ]

    materials: list[str] = Field(default_factory=list)
    material_codes: list[str] = Field(default_factory=list)


class LaboratorySchema(ModelSchema):
    class Meta:
        model = Laboratory
        fields = ["id", "name"]

    profiles: list[TestProfileSetSchema] = Field(..., alias="testprofile_set")
