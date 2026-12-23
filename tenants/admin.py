"""Admin configuration for the tenants app."""

import io
from typing import Any

import polars as pl
from django.conf import settings
from django.contrib import admin, messages
from django.contrib.auth.models import Group
from django.db.models.query import QuerySet
from django.http import HttpResponse
from django.http.request import HttpRequest
from django.shortcuts import redirect
from django.template.defaultfilters import linebreaksbr
from django.urls import URLPattern, path
from django.utils.html import format_html, format_html_join
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _
from modeltranslation.admin import TabbedTranslationAdmin
from simple_history.admin import SimpleHistoryAdmin
from unfold.admin import ModelAdmin, TabularInline
from unfold.decorators import action

from core.admin import ScopedChoicesMixin
from labor.models import LocationToLab
from sure.reminder import reminder_message
from tenants.account import reset_2fa, send_2fa_reset_mail, send_reset_mail
from tenants.models import (
    Advertisement,
    APIToken,
    Consultant,
    InformationBanner,
    Location,
    Tag,
    Tenant,
)
from tenants.views import ConsultantInviteView
from texts.translate import translate


class LocationToLabInline(ScopedChoicesMixin, TabularInline):
    model = LocationToLab
    extra = 0
    autocomplete_fields = ("labor",)


class LocationInline(ScopedChoicesMixin, TabularInline):
    """Inline admin for locations."""

    model = Location
    fields = ["name", "phone_number", "address", "hospital_mode"]
    extra = 0


@admin.register(
    Location,
)
class LocationAdmin(
    ScopedChoicesMixin, SimpleHistoryAdmin, ModelAdmin, TabbedTranslationAdmin
):
    """Admin for locations."""

    list_display = ("name", "tenant", "hospital_mode")
    list_filter = ("hospital_mode",)
    search_fields = ("name", "tenant__name")

    autocomplete_fields = ("tenant",)
    filter_horizontal = (
        "excluded_questions",
        "included_questions",
        "excluded_consultant_questions",
        "included_consultant_questions",
    )

    inlines = [LocationToLabInline]

    # Section for excluded and included questions with title ('visible questions')
    fieldsets = (
        (
            None,
            {
                "fields": (
                    "name",
                    "tenant",
                    "hospital_mode",
                    "opening_hours",
                    "address",
                    "phone_number",
                    "reminder_text",
                    "reminder_sms_preview",
                    "done_instructions",
                ),
            },
        ),
        (
            _("Visible questions"),
            {
                "fields": (
                    "excluded_questions",
                    "included_questions",
                    "excluded_consultant_questions",
                    "included_consultant_questions",
                ),
                "classes": ("tab",),
            },
        ),
    )

    readonly_fields = ("reminder_sms_preview",)

    def get_form(self, request, obj=None, **kwargs):
        """Show the general reminder text above the location's own, per language."""
        form = super().get_form(request, obj, **kwargs)
        for language, _name in settings.LANGUAGES:
            field = form.base_fields.get(f"reminder_text_{language}")
            if field is not None:
                field.help_text = format_html(
                    "{}<br>{}<br><em>{}</em>",
                    field.help_text,
                    gettext(
                        "The reminder SMS starts with this text, yours follows on a new line:"
                    ),
                    linebreaksbr(translate("reminder-notification", language)),
                )
        return form

    @admin.display(description=_("Reminder SMS preview"))
    def reminder_sms_preview(self, obj: Location | None) -> str:
        """The reminder SMS as clients get it, in each language, as last saved."""
        if obj is None or obj.pk is None:
            return gettext("Save the location to see the reminder SMS.")
        return format_html(
            "<p>{}</p><table>{}</table>",
            gettext(
                "As clients get it in each language, with the text saved above. "
                "Without a text in a language, the English one is used."
            ),
            format_html_join(
                "",
                '<tr><th style="padding:.5em 1em .5em 0;vertical-align:top">{}</th>'
                '<td style="padding:.5em 0">{}</td></tr>',
                (
                    (name, linebreaksbr(reminder_message(obj, language)))
                    for language, name in settings.LANGUAGES
                ),
            ),
        )

    def get_queryset(self, request: HttpRequest) -> QuerySet[Location]:
        if getattr(request.user, "is_superuser", False):
            return super().get_queryset(request)
        return super().get_queryset(request).filter(tenant__admins=request.user)


class AdminFilter(admin.SimpleListFilter):
    """Filter to show only objects related to the admin's tenant."""

    title = "Tenant Admin"
    parameter_name = "admin"

    def lookups(self, request, model_admin):
        """Return a list of tuples for the filter options."""
        return [("1", "Yes"), ("0", "No")]

    def queryset(self, request, queryset):
        """Filter the queryset based on the selected tenant."""
        if self.value() == "1":
            return queryset.filter(user__tenants__isnull=False).distinct()
        if self.value() == "0":
            return queryset.filter(user__tenants__isnull=True).distinct()
        return queryset


@admin.register(
    Consultant,
)
class ConsultantAdmin(ScopedChoicesMixin, SimpleHistoryAdmin, ModelAdmin):
    """Admin for consultants."""

    list_display = (
        "user",
        "tenant",
        "user__first_name",
        "user__last_name",
        "display_locations",
        "inactive",
    )
    search_fields = ("user__username", "user__email", "tenant__name")

    autocomplete_fields = ("user", "locations")

    readonly_fields = ("tenant", "user", "inactive")

    list_filter = ("inactive", "tenant", AdminFilter)

    actions = ["reset_password", "reset_2fa", "download_consultants"]

    actions_detail = ["reset_password_detail", "reset_2fa_detail", "deactivate_detail"]

    def get_queryset(self, request: HttpRequest) -> QuerySet[Consultant]:
        if getattr(request.user, "is_superuser", False):
            return super().get_queryset(request)
        return super().get_queryset(request).filter(tenant__admins=request.user)

    @action(description="Reset password")
    def reset_password_detail(self, request: HttpRequest, object_id: int):
        """Admin action to reset password for a single consultant."""
        consultant = self.get_queryset(request).get(pk=object_id)
        user = consultant.user
        user.set_unusable_password()
        user.save()
        send_reset_mail(request, consultant)
        return redirect("admin:tenants_consultant_change", object_id)

    @action(description="Reset 2FA")
    def reset_2fa_detail(self, request: HttpRequest, object_id: int):
        """Admin action to reset 2FA for a single consultant."""
        consultant = self.get_queryset(request).get(pk=object_id)
        user = consultant.user
        reset_2fa(user)
        send_2fa_reset_mail(request, user)
        return redirect("admin:tenants_consultant_change", object_id)

    @action(description="Deactivate consultant")
    def deactivate_detail(self, request: HttpRequest, object_id: int):
        """Admin action to deactivate a single consultant."""
        consultant = self.get_queryset(request).get(pk=object_id)
        consultant.inactive = True
        consultant.save()
        return redirect("admin:tenants_consultant_change", object_id)

    @admin.action(description="Reset passwords for selected consultants")
    def reset_password(
        self, request: HttpRequest, queryset: QuerySet[Consultant]
    ) -> None:
        """Admin action to reset passwords for selected consultants."""
        for consultant in queryset:
            user = consultant.user
            user.set_unusable_password()
            user.save()
            send_reset_mail(request, consultant)

    @admin.action(description="Reset 2FA for selected consultants")
    def reset_2fa(self, request: HttpRequest, queryset: QuerySet[Consultant]) -> None:
        """Admin action to reset 2FA for selected consultants."""
        for consultant in queryset:
            user = consultant.user
            reset_2fa(user)
            send_2fa_reset_mail(request, user)

    @admin.action(description="Download consultants")
    def download_consultants(
        self, request: HttpRequest, queryset: QuerySet[Consultant]
    ) -> HttpResponse:
        """Admin action to download consultants."""

        records = []
        for consultant in queryset:
            records.append(
                {
                    "email": consultant.user.email,
                    "first_name": consultant.user.first_name,
                    "last_name": consultant.user.last_name,
                    "tenant": consultant.tenant.name,
                    "locations": ", ".join(
                        location.name for location in consultant.locations.all()
                    ),
                }
            )
        df = pl.DataFrame(records)
        buffer = io.BytesIO()
        df.write_excel(buffer)
        buffer.seek(0)

        filename = "consultants.xlsx"
        response = HttpResponse(
            buffer.read(),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response["Content-Disposition"] = f"attachment; filename={filename}"
        return response

    def get_urls(self) -> list[URLPattern]:
        invite_view = self.admin_site.admin_view(
            ConsultantInviteView.as_view(model_admin=self)
        )
        return [
            path("add/", invite_view, name="tenants_consultant_add"),
        ] + [
            path
            for path in super().get_urls()
            if getattr(path.pattern, "name", None) != "tenants_consultant_add"
        ]

    def display_locations(self, obj: Consultant) -> str:
        """Display locations as a comma-separated list."""
        return ", ".join(location.name for location in obj.locations.all())

    display_locations.short_description = "Locations"  # ty: ignore[missing-attribute]


class ConsultantInline(ScopedChoicesMixin, TabularInline):
    """Inline admin for consultants."""

    model = Consultant
    extra = 0
    autocomplete_fields = ("locations",)
    readonly_fields = ("user",)


@admin.register(
    Tenant,
)
class TenantAdmin(ScopedChoicesMixin, SimpleHistoryAdmin, ModelAdmin):
    """Admin for tenants.

    Only superusers can see all tenants.
    Regular users can only see tenants where they are admins."""

    list_display = ("name", "owner")
    search_fields = ("name", "owner__username", "owner__email")
    inlines = [LocationInline, ConsultantInline]
    autocomplete_fields = ("owner", "admins")

    def get_queryset(self, request):
        """Limit queryset based on user permissions."""
        if getattr(request.user, "is_superuser", False):
            return super().get_queryset(request)
        return super().get_queryset(request).filter(admins=request.user)

    def save_related(
        self, request: HttpRequest, form: Any, formsets: Any, change: Any
    ) -> None:
        ret = super().save_related(request, form, formsets, change)
        for user in form.instance.admins.all():
            user.is_staff = True
            user.groups.add(Group.objects.get_or_create(name="Tenant Admins")[0])
            user.save()
        return ret


@admin.register(
    Tag,
)
class TagAdmin(ScopedChoicesMixin, ModelAdmin):
    """Admin for tags."""

    list_display = ("name", "owner")
    search_fields = ("name", "owner__username", "owner__email")

    actions_detail = ["clear_locations", "select_all_locations"]

    autocomplete_fields = ("owner", "available_in")

    @action(description="Clear locations")
    def clear_locations(self, request: HttpRequest, object_id: int) -> HttpResponse:
        """Admin action to clear locations for selected tags."""
        tag = self.get_queryset(request).get(pk=object_id)
        tag.available_in.clear()

        return redirect("admin:tenants_tag_change", object_id)

    @action(description="Select all locations")
    def select_all_locations(
        self, request: HttpRequest, object_id: int
    ) -> HttpResponse:
        """Admin action to select all locations for selected tags."""
        if getattr(request.user, "is_superuser", False):
            locations = Location.objects.all()
        else:
            locations = Location.objects.filter(tenant__admins=request.user)
        tag = self.get_queryset(request).get(pk=object_id)
        tag.available_in.set(locations)

        return redirect("admin:tenants_tag_change", object_id)

    def get_queryset(self, request):
        """Limit queryset based on user permissions."""
        if getattr(request.user, "is_superuser", False):
            return super().get_queryset(request)
        return (
            super()
            .get_queryset(request)
            .filter(owner__consultant__tenant__admins=request.user)
        )


class BaseTenantContentAdmin(
    ScopedChoicesMixin, SimpleHistoryAdmin, ModelAdmin, TabbedTranslationAdmin
):
    """Base admin class for tenant-specific content that can be assigned to locations."""

    list_display = ("name", "created_at", "published_at", "expires_at", "tenant")
    search_fields = ("content", "tenant__name")
    actions_detail = ["clear_locations", "select_all_locations"]
    autocomplete_fields = ("tenant", "locations")

    @action(description="Clear locations")
    def clear_locations(self, request: HttpRequest, object_id: int) -> HttpResponse:
        """Admin action to clear locations for the selected content."""
        obj = self.get_queryset(request).get(pk=object_id)
        obj.locations.clear()

        return redirect(
            f"admin:{self.opts.app_label}_{self.opts.model_name}_change", object_id
        )

    @action(description="Select all locations")
    def select_all_locations(
        self, request: HttpRequest, object_id: int
    ) -> HttpResponse:
        """Admin action to select all locations for the selected content."""
        if getattr(request.user, "is_superuser", False):
            locations = Location.objects.all()
        else:
            locations = Location.objects.filter(tenant__admins=request.user)
        obj = self.get_queryset(request).get(pk=object_id)
        obj.locations.set(locations)

        return redirect(
            f"admin:{self.opts.app_label}_{self.opts.model_name}_change", object_id
        )

    def get_queryset(self, request):
        """Limit queryset based on user permissions."""
        if getattr(request.user, "is_superuser", False):
            return super().get_queryset(request)
        return super().get_queryset(request).filter(tenant__admins=request.user)


@admin.register(InformationBanner)
class InformationBannerAdmin(BaseTenantContentAdmin):
    """Admin for information banners."""


@admin.register(Advertisement)
class AdvertisementAdmin(BaseTenantContentAdmin):
    """Admin for advertisements."""


@admin.register(APIToken)
class APITokenAdmin(ScopedChoicesMixin, ModelAdmin):
    """Admin for API tokens."""

    list_display = ("name", "tenant", "owner", "revoked", "created_at")
    search_fields = ("name", "tenant__name", "owner__username", "owner__email")

    autocomplete_fields = ("tenant", "owner")
    readonly_fields = ("created_at", "header")

    def header(self, obj: APIToken) -> str:
        """The token is only stored hashed, so all but its end is masked."""
        if not obj.pk:
            return "-"
        return f"{obj.name}:…{obj.token_hint}"

    header.short_description = "X-Tenant-Token"  # ty: ignore[missing-attribute]

    def save_model(self, request: HttpRequest, obj: Any, form: Any, change: Any):
        super().save_model(request, obj, form, change)
        if obj.raw_token:
            self.message_user(
                request,
                _("X-Tenant-Token: %(header)s — copy it now, it cannot be shown again.")
                % {"header": f"{obj.name}:{obj.raw_token}"},
                level=messages.WARNING,
            )

    def get_queryset(self, request):
        """Limit queryset based on user permissions."""
        if getattr(request.user, "is_superuser", False):
            return super().get_queryset(request)
        return super().get_queryset(request).filter(tenant__admins=request.user)
