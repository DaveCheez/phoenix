"""JSON export and import for one vehicle family's builder configuration."""

import copy
import json
import re
from decimal import Decimal
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test.utils import CaptureQueriesContext, override_settings
from rest_framework.test import APITestCase

from cart.guest_access import issue_guest_cart
from cart.models import Cart, CartItem, GuestSession
from cart.test_application_client import TEST_APP_CREDENTIAL, CartAPIClient
from orders.factories import create_snapshot_order
from orders.models import Order
from store.models import Category, Product, ProductOption, ProductOptionGroup

from .mapping_file import dump_mapping, export_family
from .models import (
    BuildAdditionAttempt,
    BuilderChoice,
    BuilderExclusion,
    BuilderOptionBinding,
    BuilderPrerequisite,
    CartFitting,
    CartItemBuild,
    VehicleFamily,
    VehicleRoofVariant,
    VehicleWheelbase,
)


EXAMPLE_NOTICE = (
    "LOCAL TEST EXAMPLE ONLY. Names come from the shared-option test fixture, "
    "not from production. This file is not a database backup."
)
_WRITE_SQL = re.compile(r"^\s*(INSERT|UPDATE|DELETE|REPLACE)\b", re.IGNORECASE)


@override_settings(CART_APP_CREDENTIAL=TEST_APP_CREDENTIAL)
class MappingImportTests(APITestCase):
    def setUp(self):
        category = Category.objects.create(name="Shared options", slug="shared-options", type="product")
        self.family = VehicleFamily.objects.create(
            slug="sprinter-shared",
            name="Mercedes Sprinter",
            make="Mercedes",
            model="Sprinter",
            year_from=2006,
            year_to=2018,
            published=True,
        )
        self.mwb = VehicleWheelbase.objects.create(family=self.family, code="mwb", label="MWB", display_order=10)
        self.lwb = VehicleWheelbase.objects.create(family=self.family, code="lwb", label="LWB", display_order=20)
        self.low = VehicleRoofVariant.objects.create(family=self.family, slug="low", label="Low roof", display_order=10)
        self.medium = VehicleRoofVariant.objects.create(
            family=self.family, slug="medium", label="Medium roof", display_order=20
        )
        self.rack = self._context_product(category, "shared-rack", "Shared Rack", "100.00", BuilderChoice.ROOF, "roof-retro")
        self.steps = self._context_product(category, "shared-steps", "Shared Steps", "50.00", BuilderChoice.STEPS, "steps")
        self._bind(self.rack, lwb_price="40.00", medium_price="15.00")
        self._bind(self.steps, lwb_price="0.00", medium_price="0.00")
        self.rack["lights"] = self._option(self._group(self.rack["product"], "Lights", 40), "Spot", "10.00", 10)
        self.panel = self._panel(category)
        self.issued = issue_guest_cart()
        self.order = create_snapshot_order(finalise=False)
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.shop = self._shop_snapshot()

    def test_round_trip_keeps_choices_bindings_and_grouped_prerequisites(self):
        other_family = VehicleFamily.objects.create(
            slug="other-family",
            name="Other Van",
            make="Other",
            model="Van",
            year_from=2019,
            year_to=2024,
            published=False,
        )
        other_product = Product.objects.create(
            category=self.rack["product"].category,
            name="Other Rack",
            slug="other-product",
            price=Decimal("10.00"),
        )
        other_choice = BuilderChoice.objects.create(
            family=other_family,
            slug="other-choice",
            product=other_product,
            mounting_area=BuilderChoice.ROOF,
            illustration_key="roof-trail",
            published=False,
        )
        ladder = self._bare_choice("shared-ladder", "Shared Ladder", BuilderChoice.SIDE_LADDER, "side-ladder")
        BuilderPrerequisite.objects.create(choice=ladder, required_choice=self.rack["choice"], group="rack")
        BuilderPrerequisite.objects.create(choice=ladder, required_choice=self.steps["choice"], group="steps")
        BuilderPrerequisite.objects.create(choice=ladder, required_choice=self.panel["choice"], group="steps")
        BuilderPrerequisite.objects.create(choice=ladder, required_choice=other_choice, group="other")
        BuilderExclusion.objects.create(choice=self.rack["choice"], other_choice=self.panel["choice"])

        payload = export_family(self.family.slug)
        ladder_groups = next(row for row in payload["choices"] if row["slug"] == "shared-ladder")
        self.assertEqual(
            ladder_groups["prerequisites"],
            [
                {"choice_slugs": ["other-choice"], "group": "other"},
                {"choice_slugs": ["shared-rack"], "group": "rack"},
                {"choice_slugs": ["shared-panel", "shared-steps"], "group": "steps"},
            ],
        )
        self.assertEqual(
            payload["external_references"],
            [{"choice_slug": "other-choice", "family_slug": "other-family"}],
        )
        self.assertNotIn("price", dump_mapping(payload))
        first = dump_mapping(payload)
        self.assertEqual(dump_mapping(export_family(self.family.slug)), first)

        BuilderOptionBinding.objects.filter(family=self.family).delete()
        BuilderPrerequisite.objects.filter(choice__family=self.family).delete()
        BuilderExclusion.objects.filter(choice__family=self.family).delete()
        self.rack["choice"].wheelbases.clear()
        self.shop = self._shop_snapshot()
        self._apply(payload)
        self.assertEqual(dump_mapping(export_family(self.family.slug)), first)
        self._assert_shop_unchanged()

    def test_dry_run_and_default_mode_write_nothing(self):
        payload = self._new_family_payload()
        for label, arguments in (
            ("default", []),
            ("dry-run", ["--dry-run"]),
        ):
            with self.subTest(mode=label):
                with self._writes() as writes:
                    output = self._import(payload, *arguments)
                self.assertEqual(writes.writes, [])
                self.assertTrue(output.endswith("dry-run\nno database writes\n"))
                self.assertFalse(VehicleFamily.objects.filter(slug="sprinter-dry").exists())
                self._assert_shop_unchanged()

    def test_apply_is_repeat_safe(self):
        payload = export_family(self.family.slug)
        BuilderOptionBinding.objects.filter(family=self.family).delete()
        self._apply(payload)
        self.assertEqual(BuilderOptionBinding.objects.filter(family=self.family).count(), 10)
        with self._writes() as writes:
            output = self._import(payload, "--apply")
        self.assertEqual(writes.writes, [])
        self.assertIn("applied", output)
        self.assertEqual(BuilderOptionBinding.objects.filter(family=self.family).count(), 10)
        self.assertTrue(self.family.published)
        self._assert_shop_unchanged()

    def test_missing_option_selector_writes_nothing(self):
        self._assert_rejected(self._with_option_name("No Such Option"))

    def test_duplicate_option_selector_writes_nothing(self):
        payload = export_family(self.family.slug)
        payload["family"]["name"] = "Changed Sprinter"
        self._option(self.rack["vehicle_group"], "Sprinter", "0.00", 99)
        self.shop = self._shop_snapshot()
        output = self._assert_rejected(payload)
        self.assertIn("ambiguous", output)

    def test_ambiguous_product_selector_writes_nothing(self):
        payload = export_family(self.family.slug)
        Product.objects.create(
            category=self.rack["product"].category,
            name="Second rack",
            slug="shared-rack",
            price=Decimal("1.00"),
        )
        payload["family"]["name"] = "Changed Sprinter"
        self.shop = self._shop_snapshot()
        output = self._assert_rejected(payload)
        self.assertIn("more than one product", output)

    def test_wrong_product_selector_writes_nothing(self):
        output = self._assert_rejected(self._with_wrong_product())
        self.assertIn("different product", output)

    def test_duplicate_binding_writes_nothing(self):
        output = self._assert_rejected(self._with_duplicate_binding())
        self.assertIn("repeats a binding", output)

    def test_inactive_option_writes_nothing(self):
        self.rack["vehicle"].active = False
        self.rack["vehicle"].save(update_fields=["active"])
        payload = export_family(self.family.slug)
        payload["family"]["name"] = "Changed Sprinter"
        self.shop = self._shop_snapshot()
        output = self._assert_rejected(payload)
        self.assertIn("inactive", output)

    def test_contradictory_binding_writes_nothing(self):
        payload = export_family(self.family.slug)
        payload["family"]["name"] = "Changed Sprinter"
        payload["option_bindings"].append(
            {
                "dimension": "vehicle",
                "option": {
                    "group": "Wheelbase",
                    "name": "MWB",
                    "product": {"slug": "shared-rack"},
                },
                "option_group": {"name": "Wheelbase", "product": {"slug": "shared-rack"}},
                "roof_variant": None,
                "wheelbase": None,
            }
        )
        output = self._assert_rejected(payload)
        self.assertIn("more than one dimension", output)

    def test_choice_product_reassignment_writes_nothing(self):
        item = CartItem.objects.create(cart=self.issued.cart, product=self.rack["product"], quantity=1)
        CartItemBuild.objects.create(cart_item=item, choice=self.rack["choice"])
        payload = export_family(self.family.slug)
        payload["family"]["name"] = "Changed Sprinter"
        for row in payload["choices"]:
            if row["slug"] == "shared-rack":
                row["product"] = {"slug": "shared-steps"}
        self.shop = self._shop_snapshot()
        output = self._assert_rejected(payload)
        self.assertIn("already in a basket", output)

    def test_invalid_late_entry_and_mid_apply_failure_leave_no_changes(self):
        payload = export_family(self.family.slug)
        payload["family"]["name"] = "Changed Sprinter"
        payload["option_bindings"][-1]["option"] = {
            **payload["option_bindings"][-1]["option"],
            "name": "Missing",
        }
        before = self._configuration_signature()
        with self._writes() as writes:
            output = self._import(payload, "--apply", expect_error=True)
        self.assertEqual(writes.writes, [])
        self.assertIn("option_bindings[", output)
        self.assertIn("rejected", output)
        self.assertEqual(self._configuration_signature(), before)

        payload = export_family(self.family.slug)
        payload["family"]["name"] = "Changed Sprinter"
        payload["wheelbases"][0]["label"] = "Changed"
        BuilderOptionBinding.objects.filter(family=self.family).delete()
        with patch.object(BuilderOptionBinding, "save", side_effect=RuntimeError("forced")):
            with self.assertRaises(RuntimeError):
                self._import(payload, "--apply")
        self.family.refresh_from_db()
        self.mwb.refresh_from_db()
        self.assertEqual(self.family.name, "Mercedes Sprinter")
        self.assertEqual(self.mwb.label, "MWB")
        self.assertFalse(BuilderOptionBinding.objects.filter(family=self.family).exists())
        self._assert_shop_unchanged()

    def test_recreated_products_resolve_by_selector(self):
        payload = export_family(self.family.slug)
        old_option_id = self.rack["vehicle"].id
        BuilderOptionBinding.objects.filter(family=self.family).delete()
        BuilderChoice.objects.filter(family=self.family).delete()
        Product.objects.filter(slug__in=["shared-rack", "shared-steps", "shared-panel"]).delete()
        category = Category.objects.get(slug="shared-options")
        self.rack = self._context_product(category, "shared-rack", "Shared Rack", "100.00", None, None)
        self.steps = self._context_product(category, "shared-steps", "Shared Steps", "50.00", None, None)
        self.rack["lights"] = self._option(self._group(self.rack["product"], "Lights", 40), "Spot", "10.00", 10)
        self.panel = self._panel(category, choice=False)
        self.assertNotEqual(self.rack["vehicle"].id, old_option_id)
        self.shop = self._shop_snapshot()
        self._apply(payload)
        binding = BuilderOptionBinding.objects.get(
            family=self.family,
            dimension=BuilderOptionBinding.VEHICLE,
            option_group__product__slug="shared-rack",
        )
        self.assertEqual(binding.option_id, self.rack["vehicle"].id)
        choice = BuilderChoice.objects.get(slug="shared-rack")
        self.assertEqual(choice.product_id, self.rack["product"].id)
        self.assertFalse(choice.published)
        self.assertTrue(VehicleFamily.objects.get(slug="sprinter-shared").published)
        self._assert_shop_unchanged()

    def test_omitted_records_and_publication_stay(self):
        VehicleWheelbase.objects.create(family=self.family, code="xlwb", label="XLWB", display_order=30)
        ladder_product = Product.objects.create(
            category=self.rack["product"].category,
            name="Shared Ladder",
            slug="shared-ladder",
            price=Decimal("70.00"),
        )
        payload = export_family(self.family.slug)
        payload["family"]["published"] = False
        payload["choices"] = [row for row in payload["choices"] if row["slug"] != "shared-panel"]
        for row in payload["choices"]:
            if row["slug"] == "shared-rack":
                row["published"] = False
        payload["option_bindings"] = [
            row
            for row in payload["option_bindings"]
            if not (row["dimension"] == "roof" and row["option"]["product"]["slug"] == "shared-steps")
        ]
        payload["choices"].append(
            {
                "slug": "shared-ladder",
                "product": {"slug": "shared-ladder"},
                "mounting_area": "side_ladder",
                "illustration_key": "side-ladder",
                "display_order": 30,
                "published": True,
                "wheelbases": ["lwb", "mwb"],
                "roof_variants": [],
                "prerequisites": [],
                "exclusions": [],
            }
        )
        self.shop = self._shop_snapshot()
        self._apply(payload)
        self.family.refresh_from_db()
        self.rack["choice"].refresh_from_db()
        self.panel["choice"].refresh_from_db()
        ladder = BuilderChoice.objects.get(slug="shared-ladder")
        self.assertTrue(self.family.published)
        self.assertTrue(self.rack["choice"].published)
        self.assertTrue(self.panel["choice"].published)
        self.assertFalse(ladder.published)
        self.assertEqual(ladder.product_id, ladder_product.id)
        self.assertTrue(VehicleWheelbase.objects.filter(family=self.family, code="xlwb").exists())
        self.assertEqual(
            BuilderOptionBinding.objects.filter(
                family=self.family,
                dimension=BuilderOptionBinding.ROOF,
                option_group__product__slug="shared-steps",
            ).count(),
            2,
        )
        self._assert_shop_unchanged()

    def test_imported_bindings_quote_without_repeating_vehicle_options(self):
        payload = export_family(self.family.slug)
        BuilderOptionBinding.objects.filter(family=self.family).delete()
        self._apply(payload)
        self.assertTrue(BuilderChoice.objects.get(slug="shared-rack").published)
        client = CartAPIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.issued.raw_token}")
        catalogue = client.get("/api/builder/catalogue/")
        self.assertEqual(catalogue.status_code, 200, catalogue.content)
        choices = {row["slug"]: row for row in catalogue.data["vehicles"][0]["choices"]}
        resolved = {row["name"]: row["resolved_by"] for row in choices["shared-rack"]["option_groups"]}
        self.assertEqual(
            resolved,
            {"Vehicle": "vehicle", "Wheelbase": "wheelbase", "Roof Height": "roof", "Lights": None},
        )
        quoted = client.post(
            "/api/builder/quote/",
            {
                "vehicle_slug": "sprinter-shared",
                "wheelbase": "lwb",
                "roof_variant": "medium",
                "lines": [
                    {"choice_slug": "shared-rack", "option_ids": [self.rack["lights"].id]},
                    {"choice_slug": "shared-steps", "option_ids": []},
                ],
            },
            format="json",
        )
        self.assertEqual(quoted.status_code, 200, quoted.content)
        self.assertEqual(quoted.data["full_total"], "215.00")
        rack = next(line for line in quoted.data["lines"] if line["choice_slug"] == "shared-rack")
        self.assertEqual(
            [(row["source"], row["option_id"]) for row in rack["options"]],
            [
                ("vehicle", self.rack["vehicle"].id),
                ("wheelbase", self.rack["lwb"].id),
                ("roof", self.rack["medium"].id),
                ("customer", self.rack["lights"].id),
            ],
        )
        self.assertEqual(len([row["option_id"] for row in rack["options"]]), len({row["option_id"] for row in rack["options"]}))
        self.assertEqual(self.issued.cart.items.count(), 0)
        self._assert_shop_unchanged()

    def test_example_file_matches_the_local_fixture(self):
        exported = export_family(self.family.slug)
        exported["notice"] = EXAMPLE_NOTICE
        text = dump_mapping(exported)
        path = Path(settings.BASE_DIR) / "builder-mappings.example.json"
        self.assertIn("LOCAL TEST EXAMPLE ONLY", path.read_text(encoding="utf-8"))
        self.assertEqual(path.read_text(encoding="utf-8"), text)
        self.assertNotIn("price", text)
        with self._writes() as writes:
            output = self._import(json.loads(text), "--apply")
        self.assertEqual(writes.writes, [])
        self.assertIn("unchanged", output)
        self._assert_shop_unchanged()

    def test_stdin_export_and_conflicting_modes(self):
        payload = export_family(self.family.slug)
        output = StringIO()
        call_command("builder_mapping_export", "--family", self.family.slug, "--output", "-", stdout=output)
        self.assertEqual(json.loads(output.getvalue()), payload)
        preview = StringIO()
        with self._writes() as writes:
            call_command(
                "builder_mapping_import",
                "--file",
                "-",
                "--dry-run",
                stdin=StringIO(dump_mapping(payload)),
                stdout=preview,
            )
        self.assertEqual(writes.writes, [])
        self.assertIn("no database writes", preview.getvalue())
        with self.assertRaisesMessage(CommandError, "Choose either --dry-run or --apply."):
            call_command(
                "builder_mapping_import",
                "--file",
                "-",
                "--dry-run",
                "--apply",
                stdin=StringIO("{}"),
            )

    def _context_product(self, category, slug, name, price, area, illustration):
        product = Product.objects.create(category=category, name=name, slug=slug, price=Decimal(price))
        record = {"product": product}
        if area is not None:
            choice = BuilderChoice.objects.create(
                family=self.family,
                slug=slug,
                product=product,
                mounting_area=area,
                illustration_key=illustration,
                published=True,
            )
            choice.wheelbases.set([self.mwb, self.lwb])
            record["choice"] = choice
        record["vehicle_group"] = self._group(product, "Vehicle", 10)
        record["wheelbase_group"] = self._group(product, "Wheelbase", 20)
        record["roof_group"] = self._group(product, "Roof Height", 30)
        record["vehicle"] = self._option(record["vehicle_group"], "Sprinter", "0.00", 10)
        record["mwb"] = self._option(record["wheelbase_group"], "MWB", "0.00", 10)
        record["lwb"] = self._option(record["wheelbase_group"], "LWB", "0.00", 20)
        record["low"] = self._option(record["roof_group"], "Low roof", "0.00", 10, default=True)
        record["medium"] = self._option(record["roof_group"], "Medium roof", "0.00", 20)
        return record

    def _panel(self, category, choice=True):
        product = Product.objects.create(category=category, name="Shared Panel", slug="shared-panel", price=Decimal("80.00"))
        record = {"product": product}
        if choice:
            created = BuilderChoice.objects.create(
                family=self.family,
                slug="shared-panel",
                product=product,
                mounting_area=BuilderChoice.RIGHT_REAR_DOOR,
                illustration_key="cargo-panel",
                published=True,
            )
            created.wheelbases.set([self.mwb, self.lwb])
            record["choice"] = created
        group = self._group(product, "Finish", 10)
        record["finish"] = self._option(group, "Plain", "0.00", 10)
        return record

    def _bare_choice(self, slug, name, area, illustration):
        product = Product.objects.create(
            category=self.rack["product"].category,
            name=name,
            slug=slug,
            price=Decimal("70.00"),
        )
        choice = BuilderChoice.objects.create(
            family=self.family,
            slug=slug,
            product=product,
            mounting_area=area,
            illustration_key=illustration,
            published=True,
        )
        choice.wheelbases.set([self.mwb, self.lwb])
        return choice

    def _bind(self, record, *, lwb_price, medium_price):
        record["lwb"].price_adjustment = Decimal(lwb_price)
        record["lwb"].save(update_fields=["price_adjustment"])
        record["medium"].price_adjustment = Decimal(medium_price)
        record["medium"].save(update_fields=["price_adjustment"])
        BuilderOptionBinding.objects.create(
            family=self.family,
            dimension=BuilderOptionBinding.VEHICLE,
            option_group=record["vehicle_group"],
            option=record["vehicle"],
        )
        for wheelbase, option in ((self.mwb, record["mwb"]), (self.lwb, record["lwb"])):
            BuilderOptionBinding.objects.create(
                family=self.family,
                dimension=BuilderOptionBinding.WHEELBASE,
                wheelbase=wheelbase,
                option_group=record["wheelbase_group"],
                option=option,
            )
        for roof, option in ((self.low, record["low"]), (self.medium, record["medium"])):
            BuilderOptionBinding.objects.create(
                family=self.family,
                dimension=BuilderOptionBinding.ROOF,
                roof_variant=roof,
                option_group=record["roof_group"],
                option=option,
            )

    def _group(self, product, name, order):
        return ProductOptionGroup.objects.create(
            product=product,
            name=name,
            required=True,
            display_order=order,
            active=True,
        )

    def _option(self, group, name, price, order, default=False):
        return ProductOption.objects.create(
            group=group,
            name=name,
            price_adjustment=Decimal(price),
            display_order=order,
            is_default=default,
            active=True,
        )

    def _new_family_payload(self):
        payload = export_family(self.family.slug)
        payload["family"] = {**payload["family"], "slug": "sprinter-dry", "published": True}
        for row in payload["choices"]:
            row["slug"] = f"dry-{row['slug']}"
            for group in row["prerequisites"]:
                group["choice_slugs"] = [f"dry-{slug}" for slug in group["choice_slugs"]]
            row["exclusions"] = [f"dry-{slug}" for slug in row["exclusions"]]
        return payload

    def _with_option_name(self, name):
        payload = export_family(self.family.slug)
        payload["family"]["name"] = "Changed Sprinter"
        payload["option_bindings"][-1]["option"] = {**payload["option_bindings"][-1]["option"], "name": name}
        return payload

    def _with_wrong_product(self):
        payload = export_family(self.family.slug)
        payload["family"]["name"] = "Changed Sprinter"
        payload["option_bindings"][0]["option"] = {
            **payload["option_bindings"][0]["option"],
            "product": {"slug": "shared-steps"},
        }
        return payload

    def _with_duplicate_binding(self):
        payload = export_family(self.family.slug)
        payload["family"]["name"] = "Changed Sprinter"
        payload["option_bindings"].append(copy.deepcopy(payload["option_bindings"][0]))
        return payload

    def _assert_rejected(self, payload):
        before = self._configuration_signature()
        with self._writes() as writes:
            output = self._import(payload, "--apply", expect_error=True)
        self.assertEqual(writes.writes, [])
        self.assertTrue(output.endswith("rejected\n"))
        self.assertIn("error ", output)
        self.assertEqual(self._configuration_signature(), before)
        self.family.refresh_from_db()
        self.assertEqual(self.family.name, "Mercedes Sprinter")
        self._assert_shop_unchanged()
        return output

    def _configuration_signature(self):
        return (
            list(VehicleFamily.objects.order_by("id").values_list("slug", "name", "published")),
            list(VehicleWheelbase.objects.order_by("id").values_list("code", "label")),
            list(BuilderChoice.objects.order_by("id").values_list("slug", "product_id", "published")),
            list(BuilderOptionBinding.objects.order_by("id").values_list("option_id", "dimension")),
        )

    def _import(self, payload, *arguments, expect_error=False):
        path = Path(self.directory.name) / "mapping.json"
        path.write_text(dump_mapping(payload), encoding="utf-8", newline="\n")
        output = StringIO()
        if expect_error:
            with self.assertRaises(CommandError):
                call_command("builder_mapping_import", "--file", str(path), *arguments, stdout=output)
        else:
            call_command("builder_mapping_import", "--file", str(path), *arguments, stdout=output)
        return output.getvalue()

    def _apply(self, payload):
        output = self._import(payload, "--apply")
        self.assertIn("applied", output)
        return output

    def _writes(self):
        return _WriteCapture()

    def _shop_snapshot(self):
        return {
            "products": list(Product.objects.order_by("id").values_list("id", "slug", "name", "price", "updated_at")),
            "options": list(
                ProductOption.objects.order_by("id").values_list("id", "name", "price_adjustment", "sku", "active")
            ),
            "groups": list(
                ProductOptionGroup.objects.order_by("id").values_list("id", "name", "product_id", "required", "active")
            ),
            "orders": list(
                Order.objects.order_by("id").values_list(
                    "id",
                    "customer_email",
                    "full_total",
                    "deposit_required",
                    "balance_on_completion",
                    "payment_status",
                )
            ),
            "guests": list(GuestSession.objects.order_by("created_at").values_list("id", "token_hash", "expires_at")),
            "carts": list(Cart.objects.order_by("created_at").values_list("id", "updated_at")),
            "fittings": CartFitting.objects.count(),
            "builds": CartItemBuild.objects.count(),
            "attempts": BuildAdditionAttempt.objects.count(),
        }

    def _assert_shop_unchanged(self):
        current = self._shop_snapshot()
        self.assertEqual(current["products"], self.shop["products"])
        self.assertEqual(current["options"], self.shop["options"])
        self.assertEqual(current["groups"], self.shop["groups"])
        self.assertEqual(current["orders"], self.shop["orders"])
        self.assertEqual(current["guests"], self.shop["guests"])
        self.assertEqual(current["carts"], self.shop["carts"])
        self.assertEqual(current["fittings"], self.shop["fittings"])
        self.assertEqual(current["attempts"], self.shop["attempts"])


class _WriteCapture:
    def __enter__(self):
        self.context = CaptureQueriesContext(connection)
        self.context.__enter__()
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.context.__exit__(exc_type, exc, traceback)
        return False

    def __iter__(self):
        return iter(self.writes)

    def __eq__(self, other):
        return self.writes == other

    @property
    def writes(self):
        return [query["sql"] for query in self.context.captured_queries if _WRITE_SQL.match(query["sql"])]
