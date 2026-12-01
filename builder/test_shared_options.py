"""Vehicle, wheelbase, and roof options resolve from the builder context."""

from decimal import Decimal

from django.test import override_settings
from rest_framework.test import APITestCase

from cart.guest_access import issue_guest_cart
from cart.models import CartItemOption
from cart.test_application_client import TEST_APP_CREDENTIAL, CartAPIClient
from orders.models import OrderItemOption
from store.models import Category, Product, ProductOption, ProductOptionGroup

from .models import (
    BuilderChoice,
    BuilderOptionBinding,
    CartFitting,
    CartItemBuild,
    VehicleFamily,
    VehicleRoofVariant,
    VehicleWheelbase,
)


_CUSTOMER = {
    "customer_name": "Alex Farmer",
    "customer_email": "alex@example.com",
    "customer_phone": "01254 000000",
    "vehicle_make": "Mercedes",
    "vehicle_model": "Sprinter",
    "vehicle_year": 2012,
    "vehicle_wheelbase": "LWB",
}


@override_settings(CART_APP_CREDENTIAL=TEST_APP_CREDENTIAL)
class SharedOptionTests(APITestCase):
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
        self.mwb = VehicleWheelbase.objects.create(
            family=self.family, code="mwb", label="MWB", display_order=10
        )
        self.lwb = VehicleWheelbase.objects.create(
            family=self.family, code="lwb", label="LWB", display_order=20
        )
        self.low = VehicleRoofVariant.objects.create(
            family=self.family, slug="low", label="Low roof", display_order=10
        )
        self.medium = VehicleRoofVariant.objects.create(
            family=self.family, slug="medium", label="Medium roof", display_order=20
        )
        self.rack = self._product(category, "shared-rack", "Shared Rack", "100.00", BuilderChoice.ROOF, "roof-retro")
        self.steps = self._product(category, "shared-steps", "Shared Steps", "50.00", BuilderChoice.STEPS, "steps")
        self._bind_vehicle_context(self.rack, lwb_price="40.00", medium_price="15.00")
        self._bind_vehicle_context(self.steps, lwb_price="0.00", medium_price="0.00")
        self.rack["lights"] = self._option(self._group(self.rack["product"], "Lights", 40), "Spot", "10.00", 10)
        self.panel = self._bare_product(category)
        self.issued = issue_guest_cart()
        self.client = CartAPIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.issued.raw_token}")

    def test_each_product_resolves_its_own_vehicle_options_once(self):
        self.assertNotEqual(self.rack["vehicle"].id, self.steps["vehicle"].id)
        self.assertNotEqual(self.rack["lwb"].id, self.steps["lwb"].id)
        self.assertNotEqual(self.rack["medium"].id, self.steps["medium"].id)

        quoted = self._quote(self._lines())
        self.assertEqual(quoted.status_code, 200, quoted.content)
        self.assertEqual(quoted.data["full_total"], "215.00")
        rack, steps = self._lines_by_slug(quoted)
        self.assertEqual(rack["configured_unit_price"], "165.00")
        self.assertEqual(steps["configured_unit_price"], "50.00")
        self.assertEqual(
            [(row["source"], row["option_id"], row["price_adjustment"]) for row in rack["options"]],
            [
                ("vehicle", self.rack["vehicle"].id, "0.00"),
                ("wheelbase", self.rack["lwb"].id, "40.00"),
                ("roof", self.rack["medium"].id, "15.00"),
                ("customer", self.rack["lights"].id, "10.00"),
            ],
        )
        self.assertEqual(
            [row["option_id"] for row in steps["options"]],
            [self.steps["vehicle"].id, self.steps["lwb"].id, self.steps["medium"].id],
        )
        self.assertNotIn(self.rack["low"].id, [row["option_id"] for row in rack["options"]])

        echoed = self._quote(
            [
                {
                    "choice_slug": "shared-rack",
                    "option_ids": [
                        self.rack["vehicle"].id,
                        self.rack["lwb"].id,
                        self.rack["medium"].id,
                        self.rack["lights"].id,
                    ],
                },
                {"choice_slug": "shared-steps", "option_ids": []},
            ]
        )
        self.assertEqual(echoed.status_code, 200, echoed.content)
        self.assertEqual(echoed.data["full_total"], "215.00")
        echoed_rack = self._lines_by_slug(echoed)[0]
        self.assertEqual(
            [row["option_id"] for row in echoed_rack["options"]],
            [row["option_id"] for row in rack["options"]],
        )

    def test_a_required_extra_still_has_to_be_chosen(self):
        missing = self._quote(
            [
                {"choice_slug": "shared-rack", "option_ids": []},
                {"choice_slug": "shared-steps", "option_ids": []},
            ]
        )
        self.assertEqual(missing.status_code, 400, missing.content)
        self.assertEqual(missing.data["code"], "MISSING_REQUIRED_OPTION")

    def test_catalogue_exposes_roof_heights_and_resolved_groups(self):
        response = self.client.get("/api/builder/catalogue/")
        self.assertEqual(response.status_code, 200, response.content)
        vehicle = response.data["vehicles"][0]
        self.assertEqual(
            [row["slug"] for row in vehicle["roof_variants"]],
            ["low", "medium"],
        )
        choices = {row["slug"]: row for row in vehicle["choices"]}
        rack_groups = {row["name"]: row["resolved_by"] for row in choices["shared-rack"]["option_groups"]}
        self.assertEqual(
            rack_groups,
            {"Vehicle": "vehicle", "Wheelbase": "wheelbase", "Roof Height": "roof", "Lights": None},
        )
        panel_groups = {row["name"]: row["resolved_by"] for row in choices["shared-panel"]["option_groups"]}
        self.assertEqual(panel_groups, {"Finish": None})

    def test_missing_ambiguous_inactive_and_conflicting_mappings_fail(self):
        BuilderOptionBinding.objects.filter(
            option_group=self.steps["wheelbase_group"],
            wheelbase=self.lwb,
        ).delete()
        missing = self._quote(self._lines())
        self.assertEqual(missing.status_code, 400, missing.content)
        self.assertEqual(missing.data["code"], "BUILD_CONFIGURATION")
        self.assertEqual(missing.data["invalid"][0]["reason"], "missing")
        self.assertEqual(missing.data["invalid"][0]["choice_slug"], "shared-steps")
        self.assertFalse(self.issued.cart.items.exists())

        BuilderOptionBinding.objects.create(
            family=self.family,
            dimension=BuilderOptionBinding.WHEELBASE,
            wheelbase=self.lwb,
            option_group=self.steps["wheelbase_group"],
            option=self.steps["lwb"],
        )
        BuilderOptionBinding.objects.create(
            family=self.family,
            dimension=BuilderOptionBinding.VEHICLE,
            option_group=self.rack["wheelbase_group"],
            option=self.rack["lwb"],
        )
        ambiguous = self._quote(self._lines())
        self.assertEqual(ambiguous.status_code, 400, ambiguous.content)
        self.assertEqual(ambiguous.data["invalid"][0]["reason"], "ambiguous")
        BuilderOptionBinding.objects.filter(
            option_group=self.rack["wheelbase_group"],
            dimension=BuilderOptionBinding.VEHICLE,
        ).delete()

        self.rack["medium"].active = False
        self.rack["medium"].save(update_fields=["active"])
        inactive = self._quote(self._lines())
        self.assertEqual(inactive.status_code, 400, inactive.content)
        self.assertEqual(inactive.data["invalid"][0]["reason"], "inactive")
        self.assertNotEqual(inactive.data.get("full_total"), "215.00")
        self.rack["medium"].active = True
        self.rack["medium"].save(update_fields=["active"])

        conflict = self._quote(
            [
                {
                    "choice_slug": "shared-rack",
                    "option_ids": [self.rack["mwb"].id, self.rack["lights"].id],
                },
                {"choice_slug": "shared-steps", "option_ids": []},
            ]
        )
        self.assertEqual(conflict.status_code, 400, conflict.content)
        self.assertEqual(conflict.data["code"], "BUILD_OPTION_CONFLICT")
        self.assertEqual(conflict.data["invalid"][0]["dimension"], "wheelbase")
        self.assertFalse(self.issued.cart.items.exists())

    def test_changed_context_cannot_keep_the_previous_quote(self):
        quoted = self._quote(self._lines(), wheelbase="mwb", roof="low")
        self.assertEqual(quoted.status_code, 200, quoted.content)
        stale = self.client.post(
            "/api/cart/add-build/",
            {
                **self._body(self._lines(), wheelbase="lwb", roof="medium"),
                "build_review_token": quoted.data["build_review_token"],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="stale-context",
        )
        self.assertEqual(stale.status_code, 409, stale.content)
        self.assertEqual(stale.data["code"], "BUILD_CHANGED")
        self.assertFalse(self.issued.cart.items.exists())

    def test_quote_basket_and_unpaid_order_keep_the_specification(self):
        quoted = self._quote(
            [{"choice_slug": "shared-rack", "option_ids": [self.rack["lights"].id]}]
        )
        self.assertEqual(quoted.status_code, 200, quoted.content)
        added = self.client.post(
            "/api/cart/add-build/",
            {
                **self._body(
                    [{"choice_slug": "shared-rack", "option_ids": [self.rack["lights"].id]}]
                ),
                "build_review_token": quoted.data["build_review_token"],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="shared-order",
        )
        self.assertEqual(added.status_code, 201, added.content)
        stored = list(
            CartItemOption.objects.filter(cart_item__cart=self.issued.cart).values_list(
                "option_id",
                "option__price_adjustment",
            )
        )
        self.assertEqual(
            set(stored),
            {
                (self.rack["vehicle"].id, Decimal("0.00")),
                (self.rack["lwb"].id, Decimal("40.00")),
                (self.rack["medium"].id, Decimal("15.00")),
                (self.rack["lights"].id, Decimal("10.00")),
            },
        )
        cart = self.client.get("/api/cart/")
        created = self.client.post(
            "/api/orders/",
            {**_CUSTOMER, "cart_review_token": cart.data["cart"]["cart_review_token"]},
            format="json",
            HTTP_IDEMPOTENCY_KEY="shared-order-submit",
        )
        self.assertEqual(created.status_code, 201, created.content)
        snapshot = list(
            OrderItemOption.objects.values_list(
                "group_name",
                "option_name",
                "price_adjustment",
            )
        )
        self.assertEqual(
            snapshot,
            [
                ("Vehicle", "Sprinter", Decimal("0.00")),
                ("Wheelbase", "LWB", Decimal("40.00")),
                ("Roof Height", "Medium roof", Decimal("15.00")),
                ("Lights", "Spot", Decimal("10.00")),
            ],
        )

    def test_product_page_ordering_is_unchanged(self):
        refused = self.client.post(
            "/api/cart/add/",
            {"product_id": self.rack["product"].id, "quantity": 1, "options": []},
            format="json",
        )
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertEqual(refused.data["code"], "MISSING_REQUIRED_OPTION")
        added = self.client.post(
            "/api/cart/add/",
            {
                "product_id": self.rack["product"].id,
                "quantity": 1,
                "options": [
                    self.rack["vehicle"].id,
                    self.rack["lwb"].id,
                    self.rack["medium"].id,
                    self.rack["lights"].id,
                ],
            },
            format="json",
        )
        self.assertEqual(added.status_code, 201, added.content)
        self.assertFalse(CartFitting.objects.exists())
        self.assertFalse(CartItemBuild.objects.exists())
        self.assertEqual(
            set(self.issued.cart.items.get().selected_options.values_list("option_id", flat=True)),
            {
                self.rack["vehicle"].id,
                self.rack["lwb"].id,
                self.rack["medium"].id,
                self.rack["lights"].id,
            },
        )

    def test_a_product_without_a_vehicle_group_does_not_gain_one(self):
        quoted = self._quote(
            [
                {"choice_slug": "shared-panel", "option_ids": [self.panel["finish"].id]},
            ]
        )
        self.assertEqual(quoted.status_code, 200, quoted.content)
        line = quoted.data["lines"][0]
        self.assertEqual(line["configured_unit_price"], "80.00")
        self.assertEqual(
            [(row["source"], row["option_name"]) for row in line["options"]],
            [("customer", "Plain")],
        )

    def _product(self, category, slug, name, price, area, illustration):
        product = Product.objects.create(
            category=category,
            name=name,
            slug=slug,
            price=Decimal(price),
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
        record = {"product": product, "choice": choice}
        record["vehicle_group"] = self._group(product, "Vehicle", 10)
        record["wheelbase_group"] = self._group(product, "Wheelbase", 20)
        record["roof_group"] = self._group(product, "Roof Height", 30)
        record["vehicle"] = self._option(record["vehicle_group"], "Sprinter", "0.00", 10)
        record["mwb"] = self._option(record["wheelbase_group"], "MWB", "0.00", 10)
        record["lwb"] = self._option(record["wheelbase_group"], "LWB", "0.00", 20)
        record["low"] = self._option(record["roof_group"], "Low roof", "0.00", 10, default=True)
        record["medium"] = self._option(record["roof_group"], "Medium roof", "0.00", 20)
        return record

    def _bind_vehicle_context(self, record, *, lwb_price, medium_price):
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

    def _bare_product(self, category):
        product = Product.objects.create(
            category=category,
            name="Shared Panel",
            slug="shared-panel",
            price=Decimal("80.00"),
        )
        choice = BuilderChoice.objects.create(
            family=self.family,
            slug="shared-panel",
            product=product,
            mounting_area=BuilderChoice.RIGHT_REAR_DOOR,
            illustration_key="cargo-panel",
            published=True,
        )
        choice.wheelbases.set([self.mwb, self.lwb])
        group = self._group(product, "Finish", 10)
        return {"product": product, "finish": self._option(group, "Plain", "0.00", 10)}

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

    def _lines(self):
        return [
            {"choice_slug": "shared-rack", "option_ids": [self.rack["lights"].id]},
            {"choice_slug": "shared-steps", "option_ids": []},
        ]

    def _body(self, lines, wheelbase="lwb", roof="medium"):
        return {
            "vehicle_slug": "sprinter-shared",
            "wheelbase": wheelbase,
            "roof_variant": roof,
            "lines": lines,
        }

    def _quote(self, lines, wheelbase="lwb", roof="medium"):
        return self.client.post(
            "/api/builder/quote/",
            self._body(lines, wheelbase=wheelbase, roof=roof),
            format="json",
        )

    def _lines_by_slug(self, response):
        lines = {line["choice_slug"]: line for line in response.data["lines"]}
        return lines["shared-rack"], lines["shared-steps"]
