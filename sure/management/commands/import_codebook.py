from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from sure.codebook_import import CodebookImportError, import_variant, read_codebook
from sure.models import ClientOption, Questionnaire


class Command(BaseCommand):
    help = (
        "Create a questionnaire from a variant of a workbook in the layout of the AHS "
        "codebook (sheet 'Variables'). Without --commit, it only reports what it "
        "would create."
    )

    def add_arguments(self, parser):
        parser.add_argument("file", type=Path)
        parser.add_argument(
            "--variant", required=True, help="Column of the variant, e.g. VCT or APIS."
        )
        parser.add_argument(
            "--name", required=True, help="Name of the new questionnaire."
        )
        parser.add_argument(
            "--list-from",
            default="BIRTHCOUNTRY",
            help="Code of an existing client question whose drop-down list (e.g. the "
            "countries) is copied to questions of the format 'Single selection from "
            "list'; the longest list is taken. Default: BIRTHCOUNTRY.",
        )
        parser.add_argument(
            "--consultant-from",
            type=int,
            help="ID of a questionnaire whose consultant questions are copied, when "
            "the workbook has none.",
        )
        parser.add_argument(
            "--location",
            type=int,
            action="append",
            dest="locations",
            help="ID of a location to enable the questionnaire for; can be repeated.",
        )
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Save the questionnaire, without it everything is rolled back.",
        )

    def handle(self, *args, **options):
        # The longest list, e.g. the one where Kosovo was added; the newest of equals
        list_source = max(
            ClientOption.objects.filter(question__code=options["list_from"])
            .exclude(choices_en=[])
            .order_by("-question__section__questionnaire_id"),
            key=lambda option: len(getattr(option, "choices_en", None) or []),
            default=None,
        )
        consultant_source = None
        if options["consultant_from"]:
            consultant_source = Questionnaire.objects.filter(
                pk=options["consultant_from"]
            ).first()
            if consultant_source is None:
                raise CommandError(
                    f"There is no questionnaire {options['consultant_from']}"
                )
        try:
            report = import_variant(
                read_codebook(options["file"]),
                options["variant"],
                options["name"],
                list_source=list_source,
                consultant_source=consultant_source,
                location_ids=options["locations"],
                commit=options["commit"],
            )
        except CodebookImportError as error:
            raise CommandError(
                "The workbook cannot be imported:\n" + "\n".join(error.problems)
            ) from error
        self.stdout.write("\n".join(report))
