from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from sure.models import Questionnaire
from sure.remap import (
    RemapError,
    collect_rows,
    read_mapping,
    remap,
    write_mapping_workbook,
)


class Command(BaseCommand):
    help = (
        "Recode questionnaires from an Excel sheet. 'template' writes the sheet with "
        "every question and answer code, 'apply' changes the codes as the sheet "
        "says. Without --commit, apply only reports what it would change."
    )

    def add_arguments(self, parser):
        subcommands = parser.add_subparsers(dest="subcommand", required=True)

        template = subcommands.add_parser(
            "template", help="Write the mapping sheet with the current codes."
        )
        template.add_argument("file", type=Path)
        template.add_argument(
            "--questionnaire",
            type=int,
            action="append",
            dest="questionnaires",
            help="ID of a questionnaire to include, all of them by default.",
        )

        apply = subcommands.add_parser("apply", help="Recode as the sheet says.")
        apply.add_argument("file", type=Path)
        apply.add_argument(
            "--commit",
            action="store_true",
            help="Save the changes, without it everything is rolled back.",
        )

    def handle(self, *args, **options):
        if options["subcommand"] == "template":
            questionnaires = Questionnaire.objects.order_by("order", "name")
            if options["questionnaires"]:
                questionnaires = questionnaires.filter(pk__in=options["questionnaires"])
            options["file"].write_bytes(
                write_mapping_workbook(*collect_rows(questionnaires))
            )
            self.stdout.write(f"Wrote {options['file']}")
            return

        try:
            lines = remap(read_mapping(options["file"]), commit=options["commit"])
        except RemapError as error:
            raise CommandError(
                "The sheet cannot be applied:\n" + "\n".join(error.problems)
            ) from error
        for line in lines:
            self.stdout.write(line)
        if options["commit"]:
            self.stdout.write(self.style.SUCCESS("Saved."))
        else:
            self.stdout.write(self.style.WARNING("Dry run, nothing was saved."))
