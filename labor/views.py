import base64
import binascii
import os

from crispy_forms.helper import FormHelper
from crispy_forms.layout import Div, Fieldset, Layout
from django import forms
from django.contrib import messages
from django.core.exceptions import ImproperlyConfigured
from django.http import Http404, HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.views.generic.edit import FormView
from unfold import widgets
from unfold.layout import Submit
from unfold.views import UnfoldModelAdminViewMixin

from labor.mapping import apply_import, plan_import
from labor.models import Laboratory

#: Generous for a sheet of a few hundred rows, small enough to keep a
#: zip bomb or a wrong upload from tying up the worker.
MAX_UPLOAD_SIZE = 5 * 1024 * 1024


class MappingImportForm(forms.Form):
    mapping_file = forms.FileField(
        label="Edited mapping (.xlsx)",
        required=False,
        widget=widgets.UnfoldAdminFileFieldWidget(),
    )
    #: The uploaded file, carried from the preview to the confirmation so
    #: nothing is kept on the server in between.
    payload = forms.CharField(required=False, widget=forms.HiddenInput())
    filename = forms.CharField(
        required=False, max_length=255, widget=forms.HiddenInput()
    )
    confirm = forms.BooleanField(required=False, widget=forms.HiddenInput())

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.helper = FormHelper()
        self.helper.form_method = "post"
        self.helper.layout = Layout(
            Fieldset("Upload the edited mapping", "mapping_file"),
            Div(Submit("submit", "Show changes"), css_class="mt-4"),
        )

    def clean(self):
        cleaned_data = super().clean() or {}
        upload = cleaned_data.get("mapping_file")
        if upload:
            if upload.size > MAX_UPLOAD_SIZE:
                raise forms.ValidationError("The file is too large.")
            cleaned_data["content"] = upload.read()
            cleaned_data["filename"] = os.path.basename(upload.name)[:255]
            cleaned_data["confirm"] = False
        elif cleaned_data.get("payload"):
            try:
                cleaned_data["content"] = base64.b64decode(
                    cleaned_data["payload"], validate=True
                )
            except (binascii.Error, ValueError):
                raise forms.ValidationError("Upload the file again.") from None
        else:
            raise forms.ValidationError("Choose the file to import.")
        return cleaned_data


class MappingImportView(UnfoldModelAdminViewMixin, FormView):
    """Imports the edited mapping export of a laboratory.

    The first post shows every change and leaves the data alone, only the
    confirmation applies it, after checking the file again against the data
    as it is then.
    """

    title = "Import test mapping"
    permission_required = (
        "labor.add_testprofile",
        "labor.change_testprofile",
        "labor.delete_testprofile",
        "labor.add_resultmapping",
        "labor.change_resultmapping",
        "labor.delete_resultmapping",
    )
    form_class = MappingImportForm
    template_name = "admin/labor/mapping_import.html"
    laboratory: Laboratory

    def dispatch(self, request, *args, **kwargs):
        # Scoped to the laboratories the user manages by the admin queryset.
        model_admin = self.model_admin
        if model_admin is None:
            raise ImproperlyConfigured("Create the view with as_view(model_admin=...)")
        laboratory = model_admin.get_object(request, kwargs["object_id"])
        if laboratory is None:
            raise Http404
        self.laboratory = laboratory
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["laboratory"] = self.laboratory
        context["title"] = f"Import test mapping: {self.laboratory.name}"
        return context

    def form_valid(self, form) -> HttpResponse:
        content = form.cleaned_data["content"]
        plan = plan_import(content, self.laboratory)

        filename = form.cleaned_data["filename"] or "mapping.xlsx"

        if form.cleaned_data["confirm"] and plan.can_apply:
            apply_import(
                plan, content=content, filename=filename, user=self.request.user
            )
            messages.success(
                self.request,
                f"Mapping of {len(plan.changes)} tests updated. The file is kept "
                "under Mapping Imports.",
            )
            return redirect(
                reverse("admin:labor_laboratory_change", args=[self.laboratory.pk])
            )

        return self.render_to_response(
            self.get_context_data(
                form=MappingImportForm(),
                plan=plan,
                payload=base64.b64encode(content).decode(),
                filename=filename,
                problems=[
                    (number, plan.setup[number].kind.name, found)
                    for number, found in plan.problems.items()
                ],
            )
        )
