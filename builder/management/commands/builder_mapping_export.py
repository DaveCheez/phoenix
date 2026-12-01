"""Write one vehicle family's builder mapping as JSON.

The command reads the builder configuration. It does not write to the database.
"""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from builder.mapping_file import MappingRejected, dump_mapping, export_family


class Command(BaseCommand):
    help = "Write one vehicle family's builder mapping as JSON. Reads only."

    def add_arguments(self, parser):
        parser.add_argument("--family", required=True, help="Vehicle family slug.")
        parser.add_argument("--output", required=True, help="Output path, or - for standard output.")

    def handle(self, *args, **options):
        try:
            payload = export_family(options["family"])
        except MappingRejected as exc:
            self.stdout.write(exc.plan.render(applied=False), ending="")
            raise CommandError("Export rejected.") from exc
        text = dump_mapping(payload)
        if options["output"] == "-":
            self.stdout.write(text, ending="")
            return
        path = Path(options["output"])
        path.write_text(text, encoding="utf-8", newline="\n")
        self.stdout.write(f"wrote {path}")
