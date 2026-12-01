"""Validate a builder mapping file, then preview it or apply it.

The default is a read-only preview. ``--apply`` is the only mode that writes,
and it writes builder configuration only.
"""

import sys
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from builder.mapping_file import MappingRejected, apply_mapping, load_mapping, preview_mapping


class Command(BaseCommand):
    help = "Preview or apply one vehicle family's builder mapping JSON."
    stealth_options = ("stdin",)

    def add_arguments(self, parser):
        parser.add_argument("--file", required=True, help="Mapping JSON path, or - to read standard input.")
        parser.add_argument("--dry-run", action="store_true", help="Validate and print the plan. Writes nothing.")
        parser.add_argument("--apply", action="store_true", help="Apply a valid file in one transaction.")

    def handle(self, *args, **options):
        if options["dry_run"] and options["apply"]:
            raise CommandError("Choose either --dry-run or --apply.")
        raw = self._read(options["file"], options.get("stdin"))
        try:
            payload = load_mapping(raw)
            plan = apply_mapping(payload) if options["apply"] else preview_mapping(payload)
        except MappingRejected as exc:
            self.stdout.write(exc.plan.render(applied=False), ending="")
            raise CommandError("Import rejected.") from exc
        if plan.errors:
            self.stdout.write(plan.render(applied=False), ending="")
            raise CommandError("Import rejected.")
        self.stdout.write(plan.render(applied=options["apply"]), ending="")

    def _read(self, source, stdin):
        if source == "-":
            return (stdin if stdin is not None else sys.stdin).read()
        path = Path(source)
        if not path.is_file():
            raise CommandError("The mapping file does not exist.")
        return path.read_text(encoding="utf-8")
