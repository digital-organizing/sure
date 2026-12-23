from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any

import phonenumbers
from django.conf import settings
from django.db.models import Q
from django.utils.timezone import localtime, make_aware
from ninja import Field, ModelSchema, Schema
from pydantic import BeforeValidator

from sure.models import (
    Case,
    ClientAnswer,
    ClientOption,
    ClientQuestion,
    ConsultantAnswer,
    ConsultantOption,
    ConsultantQuestion,
    FreeFormTest,
    Questionnaire,
    ResultInformation,
    Section,
    Test,
    TestBundle,
    TestCategory,
    TestKind,
    TestResult,
    TestResultOption,
    Visit,
    VisitDocument,
    VisitLog,
    VisitNote,
)
from tenants.schema import UserSchema


class StatusSchema(Schema):
    success: bool
    message: str | list[str] | None = None
    warnings: list[str] | None = None


class LabOrderSchema(Schema):
    first_name: str
    last_name: str
    gender: str = Field(pattern="^[MFO]$")
    year_of_birth: int


class LabOrderResponseSchema(Schema):
    success: bool
    barcodes: list[str]
    warnings: list[str] | None = None


class ClientOptionSchema(ModelSchema):
    class Meta:
        model = ClientOption
        fields = [
            "id",
            "order",
            "text",
            "code",
            "choices",
            "allow_text",
            "exclusive",
            "text_for_consultant",
        ]


class QuestionConditionSchema(Schema):
    """Shown when the answer to `depends_on` selects one of `option_codes` or chose
    one of `entries` of its list (in all languages); with `negate`, when it does
    neither. Without an answer, no condition holds."""

    depends_on: int
    negate: bool
    option_codes: list[str]
    entries: list[str]


class ClientQuestionSchema(ModelSchema):
    class Meta:
        model = ClientQuestion
        fields = [
            "id",
            "order",
            "code",
            "question_text",
            "format",
            "label",
            "validation",
            "show_for_options",
            "copy_paste",
            "use_textarea",
            "do_not_show_directly",
        ]

    options: list[ClientOptionSchema]

    @staticmethod
    def resolve_options(question: ClientQuestion) -> list[ClientOption]:
        return list(question.options.all())

    conditions: list[QuestionConditionSchema]

    @staticmethod
    def resolve_conditions(question: ClientQuestion) -> list[QuestionConditionSchema]:
        return [
            QuestionConditionSchema(
                depends_on=condition.depends_on_id,
                negate=condition.negate,
                option_codes=[option.code for option in condition.options.all()],
                entries=condition.entries_in_all_languages(),
            )
            for condition in question.conditions.all()
        ]


class SectionSchema(ModelSchema):
    class Meta:
        model = Section
        fields = [
            "id",
            "order",
            "title",
            "description",
            "label",
        ]

    client_questions: list[ClientQuestionSchema]

    @staticmethod
    def resolve_client_questions(section: Section) -> list[ClientQuestion]:
        return list(section.client_questions.all())


class QuestionnaireSchema(ModelSchema):
    class Meta:
        model = Questionnaire
        fields = [
            "id",
            "name",
        ]

    sections: list[SectionSchema]

    @staticmethod
    def resolve_sections(questionnaire: Questionnaire) -> list[Section]:
        return list(questionnaire.sections.all())


class QuestionnaireListingSchema(ModelSchema):
    class Meta:
        model = Questionnaire
        fields = [
            "id",
            "name",
        ]


class ConsultantOptionSchema(ModelSchema):
    class Meta:
        model = ConsultantOption
        fields = [
            "id",
            "order",
            "text",
            "code",
            "choices",
            "allow_text",
            "exclusive",
        ]


class ConsultantQuestionSchema(ModelSchema):
    class Meta:
        model = ConsultantQuestion
        fields = [
            "id",
            "order",
            "code",
            "question_text",
            "label",
            "format",
            "validation",
            "copy_paste",
            "use_textarea",
        ]

    options: list[ConsultantOptionSchema]

    @staticmethod
    def resolve_options(question: ConsultantQuestion) -> list[ConsultantOption]:
        return list(question.options.all())


class InternalQuestionnaireSchema(QuestionnaireSchema):
    consultant_questions: list[ConsultantQuestionSchema]

    @staticmethod
    def resolve_consultant_questions(
        questionnaire: Questionnaire,
    ) -> list[ConsultantQuestion]:
        return list(questionnaire.consultant_questions.all())


def validate_phone_number(value: Any) -> str | None:
    if value is None or value == "":
        return value
    if isinstance(value, phonenumbers.PhoneNumber):
        phone_number = value
    else:
        try:
            phone_number = phonenumbers.parse(value, settings.DEFAULT_REGION)
        except phonenumbers.NumberParseException as exc:
            raise ValueError("Invalid phone number") from exc
        if not phonenumbers.is_valid_number(phone_number):
            raise ValueError("Invalid phone number")

    if str(phone_number.country_code) not in settings.SUPPORTED_SMS_CODES:
        raise ValueError(
            f"Phone number country code not supported ({phone_number.country_code})"
        )
    return phonenumbers.format_number(phone_number, phonenumbers.PhoneNumberFormat.E164)


class CreateCaseSchema(Schema):
    location_id: int
    questionnaire_id: int
    phone: Annotated[str | None, BeforeValidator(validate_phone_number)] = None
    external_id: Annotated[str | None, BeforeValidator(str.strip)] = None
    language: str = "en"


class CreateCaseResponse(Schema):
    link: str
    case_id: str


class ChoiceSchema(Schema):
    code: str
    text: str


class AnswerSchema(Schema):
    questionId: int
    choices: list[ChoiceSchema]


class ClientAnswerSchema(ModelSchema):
    class Meta:
        model = ClientAnswer
        fields = [
            "id",
            "question",
            "choices",
            "texts",
            "created_at",
            "user",
        ]

    choices: list[int]
    texts: list[str]


class FlatClientAnswerSchema(ModelSchema):
    class Meta:
        model = ClientAnswer
        fields = [
            "id",
            "texts",
            "created_at",
            "user",
        ]

    label: str = Field(..., alias="question.question_text")


class ConsultantAnswerSchema(ModelSchema):
    class Meta:
        model = ConsultantAnswer
        fields = [
            "id",
            "question",
            "choices",
            "texts",
            "created_at",
            "user",
        ]

    choices: list[int]
    texts: list[str]


class FlatConsultantAnswerSchema(ModelSchema):
    class Meta:
        model = ConsultantAnswer
        fields = [
            "id",
            "texts",
            "created_at",
            "user",
        ]

    label: str = Field(..., alias="question.question_text")


class SubmitCaseSchema(Schema):
    answers: list[AnswerSchema]


class SubmitCaseResponse(Schema):
    success: bool
    warnings: list[str] | None = None


class CaseSchema(ModelSchema):
    class Meta:
        model = Case
        fields = [
            "id",
            "location",
        ]


class VisitSchema(ModelSchema):
    class Meta:
        model = Visit
        fields = [
            "created_at",
            "questionnaire",
            "status",
            "case",
        ]

    language: str = Field(..., alias="case.language")
    client_answers: list[ClientAnswerSchema]


class MatchModes(StrEnum):
    STARTS_WITH = "startsWith"
    CONTAINS = "contains"
    NOT_CONTAINS = "notContains"
    ENDS_WITH = "endsWith"
    EQUALS = "equals"
    NOT_EQUALS = "notEquals"
    IN = "in"
    LESS_THAN = "lt"
    LESS_THAN_EQUAL = "lte"
    GREATER_THAN = "gt"
    GREATER_THAN_EQUAL = "gte"
    BETWEEN = "between"
    DATE_IS = "dateIs"
    DATE_IS_NOT = "dateIsNot"
    DATE_BEFORE = "dateBefore"
    DATE_AFTER = "dateAfter"


def to_date(value: str) -> str | None:
    date = datetime.fromisoformat(value)
    aware_date = make_aware(date) if date.tzinfo is None else date
    local_date = localtime(aware_date)
    return local_date.date().isoformat()


def get_filter_for_mode(
    field_name: str, match_mode: MatchModes, value: Any
) -> dict[str, Any]:
    if not value:
        return {}

    if match_mode.startswith("date"):
        value = to_date(value)

    lookup_map = {
        MatchModes.STARTS_WITH: "__istartswith",
        MatchModes.CONTAINS: "__contains",
        MatchModes.NOT_CONTAINS: "__icontains__not",
        MatchModes.ENDS_WITH: "__iendswith",
        MatchModes.EQUALS: "",
        MatchModes.NOT_EQUALS: "__ne",
        MatchModes.IN: "__in",
        MatchModes.LESS_THAN: "__lt",
        MatchModes.LESS_THAN_EQUAL: "__lte",
        MatchModes.GREATER_THAN: "__gt",
        MatchModes.GREATER_THAN_EQUAL: "__gte",
        MatchModes.BETWEEN: "__range",
        MatchModes.DATE_IS: "__date",
        MatchModes.DATE_IS_NOT: "__date__ne",
        MatchModes.DATE_BEFORE: "__lt",
        MatchModes.DATE_AFTER: "__gt",
    }

    if match_mode in lookup_map:
        suffix = lookup_map[match_mode]
        return {f"{field_name}{suffix}": value}

    raise ValueError(f"Unsupported match mode: {match_mode}")


class FilterData(Schema):
    value: Any | None
    matchMode: MatchModes

    class Meta:
        use_enum_values = True

    def get_filter(self, field_name: str) -> Q:
        filter_dict = get_filter_for_mode(field_name, self.matchMode, self.value)
        return Q(**filter_dict)


class Operator(StrEnum):
    AND = "and"
    OR = "or"


class FilterOperator(Schema):
    operator: Operator
    constraints: list[FilterData]

    class Meta:
        use_enum_values = True

    def get_filter(self, field_name: str) -> Q:
        filters = [constraint.get_filter(field_name) for constraint in self.constraints]

        q_objects = Q()

        for q in filters:
            if self.operator == Operator.AND:
                q_objects &= q
            else:
                q_objects |= q

        return q_objects


class CaseFilters(Schema):
    search: FilterData
    case: FilterData
    external_id: FilterData
    client_id: FilterData
    tags: FilterOperator
    location: FilterData
    status: FilterData
    last_modified_at: FilterOperator
    created_at: FilterOperator

    def get_django_filters(self) -> Q:
        q_objects = Q()

        q_objects &= self.case.get_filter("case__id")
        q_objects &= self.external_id.get_filter("case__external_id")
        q_objects &= self.client_id.get_filter("case__connection__client__id")
        q_objects &= self.tags.get_filter("tags")
        q_objects &= self.location.get_filter("case__location_id")
        q_objects &= self.status.get_filter("status")
        q_objects &= self.last_modified_at.get_filter("last_modified_at")
        q_objects &= self.created_at.get_filter("created_at")

        if self.search.value:
            if self.search.value.lower().startswith("suf-"):
                self.search.value = self.search.value[4:]
                q_objects &= self.search.get_filter("case__id")
            elif self.search.value.lower().startswith("suc-"):
                self.search.value = self.search.value[4:]
                q_objects &= self.search.get_filter("case__connection__client__id")
            elif self.search.value.lower().startswith("ext-"):
                self.search.value = self.search.value[4:]
                q_objects &= self.search.get_filter("case__external_id")
            else:
                q_objects &= (
                    self.search.get_filter("case__id")
                    | self.search.get_filter("case__connection__client__id")
                    | self.search.get_filter("case__external_id")
                )

        return q_objects


class OptionSchema(Schema):
    label: str
    value: str


class CaseListingSchema(ModelSchema):
    location: str
    client: str | None
    last_modified_at: str
    external_id: str
    tags: list[str]
    language: str = Field(..., alias="case.language")
    hospital_mode: bool = Field(..., alias="case.location.hospital_mode")

    class Meta:
        model = Visit
        fields = [
            "case",
            "id",
            "tags",
            "status",
            "created_at",
        ]

    @staticmethod
    def resolve_case_id(visit: Visit) -> int:
        return visit.case.human_id

    @staticmethod
    def resolve_external_id(visit: Visit) -> str:
        return visit.case.show_external_id

    @staticmethod
    def resolve_location(visit: Visit) -> str:
        return visit.case.location.name

    @staticmethod
    def resolve_client(visit: Visit) -> str:
        connection = getattr(visit.case, "connection", None)
        if not connection:
            return ""
        return connection.client.human_id

    @staticmethod
    def resolve_last_modified_at(visit: Visit) -> str:
        return getattr(visit, "last_modified_at", visit.created_at).isoformat()


class VisitDetailSchema(CaseListingSchema):
    #: The case belongs to another tenant than the requesting consultant's.
    #: Set by the view, as it depends on who is asking.
    other_tenant: bool = False
    location_id: int = Field(..., alias="case.location_id")
    tenant_id: int = Field(..., alias="case.location.tenant_id")


class TestBundleSchema(ModelSchema):
    class Meta:
        model = TestBundle
        fields = [
            "id",
            "name",
        ]


class TestResultOptionSchema(ModelSchema):
    class Meta:
        model = TestResultOption
        fields = [
            "id",
            "test_kind",
            "label",
            "color",
            "information_text",
        ]


class TestKindSchema(ModelSchema):
    class Meta:
        model = TestKind
        fields = [
            "id",
            "number",
            "name",
            "note",
            "interpretation_needed",
        ]

    test_bundles: list[TestBundleSchema]
    result_options: list[TestResultOptionSchema]


class TestResultInputSchema(Schema):
    number: int
    label: str
    note: str


class FreeFormResultSchema(Schema):
    id: int
    result: str


class SubmitTestResultsSchema(Schema):
    test_results: list[TestResultInputSchema]
    free_form_results: list[FreeFormResultSchema]


class TestCategorySchema(ModelSchema):
    class Meta:
        model = TestCategory
        fields = [
            "number",
            "id",
            "name",
        ]

    test_kinds: list[TestKindSchema]


class TestResultSchema(ModelSchema):
    class Meta:
        model = TestResult
        fields = [
            "result_option",
            "note",
            "note_lab",
            "user",
            "created_at",
        ]


class TestSchema(ModelSchema):
    class Meta:
        model = Test
        fields = [
            "id",
            "test_kind",
            "note",
            "user",
            "created_at",
            "deleted_at",
        ]

    results: list[TestResultSchema]
    test_kind: TestKindSchema


class FlatTestSchema(ModelSchema):
    class Meta:
        model = Test
        fields = [
            "id",
            "test_kind",
            "note",
            "user",
            "created_at",
            "deleted_at",
        ]

    label: str = Field(..., alias="test_kind.name")


class FlatTestResultSchema(ModelSchema):
    class Meta:
        model = TestResult
        fields = [
            "id",
            "result_option",
            "test",
            "note",
            "user",
            "created_at",
        ]

    label: str = Field(..., alias="result_option.label")
    test: FlatTestSchema


class SendTokenResponse(StatusSchema):
    #: How long the client has to wait before a new token can be requested.
    resend_after_seconds: int


class PhoneNumberSchema(Schema):
    phone_number: Annotated[str, BeforeValidator(validate_phone_number)]


class ConnectSchema(Schema):
    token: str
    consent: str
    phone_number: Annotated[str, BeforeValidator(validate_phone_number)]


class VisitLightSchema(ModelSchema):
    location: str = Field(..., alias="case.location.name")

    class Meta:
        model = Visit
        fields = [
            "created_at",
        ]


class ConnectResponse(Schema):
    last_visits: list[VisitLightSchema]
    connection_id: int


class RelatedCaseSchema(ModelSchema):
    case_id: str

    class Meta:
        model = Case
        fields = [
            "created_at",
        ]

    @staticmethod
    def resolve_case_id(case: Case) -> str:
        return case.human_id


class FreeFormTestSchema(ModelSchema):
    class Meta:
        model = FreeFormTest
        fields = [
            "id",
            "name",
            "user",
            "created_at",
            "result",
        ]


class SubmitTestsSchema(Schema):
    test_kind_ids: list[int]
    free_form_tests: list[str]


class DocumentSchema(ModelSchema):
    class Meta:
        model = VisitDocument
        fields = [
            "id",
            "name",
            "uploaded_at",
            "hidden",
        ]

    # Documents ingested from HL7 lab results have no uploading user.
    user: UserSchema | None = None
    link: str

    @staticmethod
    def resolve_link(document: VisitDocument) -> str:
        return document.download_link()


class DocumentAccessSchema(Schema):
    link: str


class NoteSchema(ModelSchema):
    class Meta:
        model = VisitNote
        fields = [
            "id",
            "note",
            "hidden",
            "created_at",
            "user",
        ]

    user: UserSchema


class ResultInformationSchema(ModelSchema):
    class Meta:
        model = ResultInformation
        fields = [
            "option",
            "information_text",
        ]


class LogEntrySchema(ModelSchema):
    class Meta:
        model = VisitLog
        fields = [
            "id",
            "user",
        ]

    created_at: datetime = Field(..., alias="timestamp")
    label: str = Field(..., alias="action")


class CaseHistory(Schema):
    client_answers: list[FlatClientAnswerSchema]
    consultant_answers: list[FlatConsultantAnswerSchema]
    tests: list[FlatTestSchema]
    test_results: list[FlatTestResultSchema]
    log: list[LogEntrySchema]


class AvailableReportFormSchema(Schema):
    id: int
    name: str
    languages: list[str]
