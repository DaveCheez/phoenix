"""Idempotent local Sprinter builder mapping.

This writes only to the dedicated local SQLite file
``local-unpaid-order.sqlite3``. Any other database is refused.
"""

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from builder.example import install_example_sprinter


DEDICATED_FILENAME = "local-unpaid-order.sqlite3"
_REFUSED = "Refusing to seed this database."


class Command(BaseCommand):
    help = "Create or update the local Sprinter builder mapping."

    def handle(self, *args, **options):
        _assert_dedicated_local_database()
        install_example_sprinter()
        self.stdout.write("local builder catalogue ready")


def _assert_dedicated_local_database():
    database = settings.DATABASES["default"]
    engine = str(database.get("ENGINE") or "")
    name = str(database.get("NAME") or "")
    host = str(database.get("HOST") or "")
    folded = f"{name} {host}".casefold()
    if "neon" in folded or "phoenixvanz.com" in folded or "ondigitalocean" in folded:
        raise CommandError(_REFUSED)
    if not engine.endswith("sqlite3"):
        raise CommandError(_REFUSED)
    if not name or name == ":memory:":
        raise CommandError(_REFUSED)
    if Path(name).name != DEDICATED_FILENAME:
        raise CommandError(_REFUSED)
