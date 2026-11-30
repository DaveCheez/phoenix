"""The local builder seed refuses every database except its local file."""

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings


class SeedBuilderLocalDemoTests(TestCase):
    def test_refuses_the_test_database(self):
        with self.assertRaises(CommandError):
            call_command("seed_builder_local_demo")

    @override_settings(
        DATABASES={
            "default": {
                "ENGINE": "django.db.backends.postgresql",
                "NAME": "phoenix",
                "HOST": "ep-example.neon.tech",
            }
        }
    )
    def test_refuses_a_remote_database(self):
        with self.assertRaises(CommandError):
            call_command("seed_builder_local_demo")
