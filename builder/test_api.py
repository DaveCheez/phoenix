"""Builder catalogue, quote, basket transfer, and the existing unpaid order."""

import threading
import unittest
from decimal import Decimal
from unittest.mock import patch

from django.db import connection
from django.test import TransactionTestCase, override_settings
from rest_framework.test import APITestCase

from cart.guest_access import issue_guest_cart
from cart.models import CartItem
from cart.operations import add_product_to_cart
from cart.test_application_client import TEST_APP_CREDENTIAL, CartAPIClient
from store.models import ProductOption

from orders.models import Order
from orders.money import calculate_deposit

from .example import install_example_sprinter
from .models import BuildAdditionAttempt, BuilderChoice, VehicleFamily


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
class BuilderApiTests(APITestCase):
    def setUp(self):
        install_example_sprinter()
        self.issued = issue_guest_cart()
        self.client = CartAPIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.issued.raw_token}")

    def _line(self, slug, quantity=1):
        choice = BuilderChoice.objects.select_related("product").get(slug=slug)
        option = ProductOption.objects.get(group__product=choice.product, name="Standard")
        return {
            "choice_slug": slug,
            "option_ids": [option.id],
            "quantity": quantity,
        }

    def _body(self, slugs, **extra):
        body = {
            "vehicle_slug": "sprinter-2006-2018",
            "wheelbase": "lwb",
            "lines": [self._line(slug) for slug in slugs],
        }
        body.update(extra)
        return body

    def _quote(self, slugs, **extra):
        return self.client.post("/api/builder/quote/", self._body(slugs, **extra), format="json")

    def _add(self, slugs, *, key, token=None, wheelbase="lwb"):
        quoted = self._quote(slugs, wheelbase=wheelbase)
        self.assertEqual(quoted.status_code, 200, quoted.content)
        body = self._body(
            slugs,
            wheelbase=wheelbase,
            build_review_token=token or quoted.data["build_review_token"],
        )
        return self.client.post(
            "/api/cart/add-build/",
            body,
            format="json",
            HTTP_IDEMPOTENCY_KEY=key,
        )

    def test_catalogue_publishes_only_the_sprinter_mapping(self):
        VehicleFamily.objects.create(
            slug="crafter-2017",
            name="Volkswagen Crafter",
            make="Volkswagen",
            model="Crafter",
            year_from=2017,
            year_to=2030,
            published=False,
        )
        response = self.client.get("/api/builder/catalogue/")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual([row["slug"] for row in response.data["vehicles"]], ["sprinter-2006-2018"])
        vehicle = response.data["vehicles"][0]
        self.assertEqual([row["code"] for row in vehicle["wheelbases"]], ["mwb", "lwb"])
        self.assertEqual(vehicle["roof_variants"], [])
        choices = {row["slug"]: row for row in vehicle["choices"]}
        self.assertEqual(choices["retro-roof-rack"]["base_price"], "1200.00")
        self.assertEqual(choices["retro-roof-rack"]["illustration_key"], "roof-retro")
        self.assertEqual(choices["retro-roof-rack"]["product_slug"], "local-builder-retro-roof-rack")
        self.assertEqual(choices["retro-roof-rack"]["option_groups"][0]["options"][0]["price_adjustment"], "0.00")
        ladder = choices["side-ladder"]
        self.assertEqual(
            {group["group"]: group["choice_slugs"] for group in ladder["prerequisites"]},
            {
                "rack": ["retro-roof-rack", "trailblazer-roof-rack"],
                "steps": ["side-steps"],
            },
        )
        self.assertEqual(BuilderChoice.objects.get(slug="retro-roof-rack").product.price, Decimal("1200.00"))

    def test_quote_prices_from_the_catalogue_and_stores_nothing(self):
        quoted = self._quote(["retro-roof-rack", "side-steps", "side-ladder"])
        self.assertEqual(quoted.status_code, 200, quoted.content)
        self.assertEqual(quoted.data["full_total"], "1800.00")
        self.assertEqual(quoted.data["lines"][0]["configured_unit_price"], "1200.00")
        self.assertEqual(len(quoted.data["build_review_token"]), 64)
        self.assertEqual(quoted["Cache-Control"], "no-store")
        self.assertFalse(CartItem.objects.exists())
        self.assertFalse(Order.objects.exists())
        denied = self._quote(["side-ladder"])
        self.assertEqual(denied.status_code, 400, denied.content)
        self.assertEqual(denied.data["code"], "BUILD_DEPENDENCY")
        self.assertEqual(denied.data["invalid"][0]["choice_slug"], "side-ladder")
        priced = self.client.post(
            "/api/builder/quote/",
            {**self._body(["retro-roof-rack"]), "full_total": "1.00"},
            format="json",
        )
        self.assertEqual(priced.status_code, 400)
        self.assertEqual(priced.data["code"], "BUILD_REQUEST_INVALID")
        missing = self._quote(["retro-roof-rack"], vehicle_slug="crafter-2017")
        self.assertEqual(missing.status_code, 400)
        self.assertEqual(missing.data["code"], "BUILD_NOT_AVAILABLE")

    def test_add_build_reaches_an_unpaid_order_and_history(self):
        plain = self.client.post(
            "/api/cart/add/",
            {
                "product_id": BuilderChoice.objects.get(slug="cargo-panel").product_id,
                "quantity": 1,
                "options": [ProductOption.objects.get(group__product__slug="local-builder-cargo-panel").id],
            },
            format="json",
        )
        self.assertEqual(plain.status_code, 201, plain.content)
        added = self._add(["retro-roof-rack", "side-steps", "side-ladder"], key="build-key-1")
        self.assertEqual(added.status_code, 201, added.content)
        self.assertEqual(added.data["full_total"], "1800.00")
        self.assertEqual(self.issued.cart.items.count(), 4)
        cart = self.client.get("/api/cart/")
        self.assertEqual(cart.data["cart"]["builder"]["make"], "Mercedes")
        self.assertEqual(cart.data["cart"]["builder"]["wheelbase_label"], "LWB")
        self.assertEqual(cart.data["cart"]["builder"]["year_from"], 2006)
        quoted = self._quote(["retro-roof-rack", "side-steps", "side-ladder"])
        mismatched = self.client.post(
            "/api/orders/",
            {
                **_CUSTOMER,
                "vehicle_make": "Ford",
                "cart_review_token": cart.data["cart"]["cart_review_token"],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="wrong-vehicle",
        )
        self.assertEqual(mismatched.status_code, 409, mismatched.content)
        self.assertEqual(mismatched.data["code"], "BUILD_VEHICLE_MISMATCH")
        self.assertEqual(self.issued.cart.items.count(), 4)
        created = self.client.post(
            "/api/orders/",
            {**_CUSTOMER, "cart_review_token": cart.data["cart"]["cart_review_token"]},
            format="json",
            HTTP_IDEMPOTENCY_KEY="order-key-1",
        )
        self.assertEqual(created.status_code, 201, created.content)
        order = Order.objects.get()
        split = calculate_deposit(order.full_total)
        self.assertEqual(order.deposit_required, split.deposit)
        self.assertEqual(order.balance_on_completion, split.balance)
        self.assertEqual(order.payment_status, "pending_deposit")
        self.assertEqual(
            set(order.items.values_list("product_name", flat=True)),
            {
                "LOCAL TEST Retro Roof Rack",
                "LOCAL TEST Side Steps",
                "LOCAL TEST Side Ladder",
                "LOCAL TEST Cargo Panel",
            },
        )
        self.assertEqual(self.issued.cart.items.count(), 0)
        listed = self.client.get("/api/orders/?page=1")
        self.assertEqual(listed.data["orders"][0]["reference"], created.data["order"]["reference"])
        replay = self.client.post(
            "/api/cart/add-build/",
            {
                **self._body(["retro-roof-rack", "side-steps", "side-ladder"]),
                "build_review_token": quoted.data["build_review_token"],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="build-key-1",
        )
        self.assertEqual(replay.status_code, 200, replay.content)
        self.assertEqual(replay.data["full_total"], "1800.00")
        self.assertEqual(self.issued.cart.items.count(), 0)
        self.assertEqual(Order.objects.count(), 1)

    def test_a_failed_line_and_a_vehicle_conflict_leave_the_basket(self):
        original = add_product_to_cart
        calls = {"count": 0}

        def fail_second(*args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 2:
                raise RuntimeError("second line failed")
            return original(*args, **kwargs)

        self.client.raise_request_exception = False
        with patch("builder.transfer.add_product_to_cart", side_effect=fail_second):
            failed = self._add(["retro-roof-rack", "side-steps"], key="partial-key")
        self.assertEqual(failed.status_code, 500)
        self.assertEqual(self.issued.cart.items.count(), 0)
        self.assertFalse(BuildAdditionAttempt.objects.exists())
        self.client.raise_request_exception = True

        first = self._add(["retro-roof-rack"], key="vehicle-key")
        self.assertEqual(first.status_code, 201, first.content)
        conflict = self._add(["side-steps"], key="other-vehicle", wheelbase="mwb")
        self.assertEqual(conflict.status_code, 409, conflict.content)
        self.assertEqual(conflict.data["code"], "BUILD_VEHICLE_CONFLICT")
        self.assertEqual(
            list(self.issued.cart.items.values_list("product__slug", flat=True)),
            ["local-builder-retro-roof-rack"],
        )

    def test_the_same_key_is_applied_once_and_a_change_conflicts(self):
        first = self._add(["side-steps"], key="once-key")
        self.assertEqual(first.status_code, 201, first.content)
        second = self._add(["side-steps"], key="once-key")
        self.assertEqual(second.status_code, 200, second.content)
        self.assertEqual(self.issued.cart.items.get().quantity, 1)
        changed = self.client.post(
            "/api/cart/add-build/",
            {
                **self._body(["retro-roof-rack"]),
                "build_review_token": self._quote(["retro-roof-rack"]).data["build_review_token"],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="once-key",
        )
        self.assertEqual(changed.status_code, 409)
        self.assertEqual(changed.data["code"], "IDEMPOTENCY_CONFLICT")
        self.assertEqual(self.issued.cart.items.count(), 1)

    def test_removing_steps_blocks_the_order_and_keeps_the_ladder(self):
        added = self._add(["retro-roof-rack", "side-steps", "side-ladder"], key="depend-key")
        self.assertEqual(added.status_code, 201, added.content)
        steps = self.issued.cart.items.get(product__slug="local-builder-side-steps")
        removed = self.client.delete("/api/cart/remove/", {"item_id": steps.id}, format="json")
        self.assertEqual(removed.status_code, 200, removed.content)
        cart = self.client.get("/api/cart/")
        order = self.client.post(
            "/api/orders/",
            {**_CUSTOMER, "cart_review_token": cart.data["cart"]["cart_review_token"]},
            format="json",
            HTTP_IDEMPOTENCY_KEY="depend-order",
        )
        self.assertEqual(order.status_code, 409, order.content)
        self.assertEqual(order.data["code"], "BUILD_INCOMPLETE")
        self.assertEqual(order.data["invalid"][0]["choice_slug"], "side-ladder")
        self.assertFalse(Order.objects.exists())
        self.assertTrue(
            self.issued.cart.items.filter(product__slug="local-builder-side-ladder").exists()
        )


@unittest.skipUnless(
    connection.vendor == "postgresql",
    "PostgreSQL add-build race only. Skipped on the normal SQLite run.",
)
@override_settings(CART_APP_CREDENTIAL=TEST_APP_CREDENTIAL)
class BuilderPostgresTests(TransactionTestCase):
    def test_concurrent_same_key_adds_the_build_once(self):
        install_example_sprinter()
        issued = issue_guest_cart()
        client = CartAPIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {issued.raw_token}")
        choice = BuilderChoice.objects.select_related("product").get(slug="side-steps")
        option = ProductOption.objects.get(group__product=choice.product, name="Standard")
        quoted = client.post(
            "/api/builder/quote/",
            {
                "vehicle_slug": "sprinter-2006-2018",
                "wheelbase": "lwb",
                "lines": [{"choice_slug": "side-steps", "option_ids": [option.id], "quantity": 1}],
            },
            format="json",
        )
        self.assertEqual(quoted.status_code, 200, quoted.content)
        body = {
            "vehicle_slug": "sprinter-2006-2018",
            "wheelbase": "lwb",
            "lines": [{"choice_slug": "side-steps", "option_ids": [option.id], "quantity": 1}],
            "build_review_token": quoted.data["build_review_token"],
        }
        barrier = threading.Barrier(2)
        results = []
        errors = []
        lock = threading.Lock()

        def worker():
            from django.db import connection as thread_connection

            thread_connection.close()
            try:
                barrier.wait(15)
                response = CartAPIClient().post(
                    "/api/cart/add-build/",
                    body,
                    format="json",
                    HTTP_AUTHORIZATION=f"Bearer {issued.raw_token}",
                    HTTP_IDEMPOTENCY_KEY="build-race-1",
                )
                with lock:
                    results.append(response.status_code)
            except Exception as exc:
                with lock:
                    errors.append(exc)
            finally:
                thread_connection.close()

        workers = [threading.Thread(target=worker) for _ in range(2)]
        for thread in workers:
            thread.start()
        for thread in workers:
            thread.join(20)
        self.assertEqual(errors, [])
        self.assertEqual(sorted(results), [200, 201])
        self.assertEqual(issued.cart.items.get().quantity, 1)
        self.assertEqual(BuildAdditionAttempt.objects.count(), 1)
