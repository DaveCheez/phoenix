"""Idempotent local Sprinter mapping. Not loaded in production.

The prices are the accepted prototype's example prices, stored on the
product rows. The command that calls this refuses every other database.
"""

from decimal import Decimal

from django.db import transaction

from store.models import Category, Product, ProductOption, ProductOptionGroup

from .models import (
    BuilderChoice,
    BuilderPrerequisite,
    VehicleFamily,
    VehicleWheelbase,
)


FAMILY_SLUG = "sprinter-2006-2018"
CATEGORY_SLUG = "local-builder-demo"

_CHOICES = (
    ("retro-roof-rack", "LOCAL TEST Retro Roof Rack", "local-builder-retro-roof-rack", "1200.00", BuilderChoice.ROOF, "roof-retro", 10),
    ("trailblazer-roof-rack", "LOCAL TEST Trailblazer Roof Rack", "local-builder-trailblazer-roof-rack", "1650.00", BuilderChoice.ROOF, "roof-trail", 20),
    ("wheel-carrier", "LOCAL TEST Wheel Carrier", "local-builder-wheel-carrier", "480.00", BuilderChoice.LEFT_REAR_DOOR, "spare-wheel", 30),
    ("wheel-carrier-ladder", "LOCAL TEST Wheel Carrier and Ladder", "local-builder-wheel-carrier-ladder", "720.00", BuilderChoice.LEFT_REAR_DOOR, "wheel-carrier-ladder", 40),
    ("rear-door-ladder", "LOCAL TEST Rear Door Ladder", "local-builder-rear-door-ladder", "390.00", BuilderChoice.RIGHT_REAR_DOOR, "rear-ladder", 50),
    ("storage-box", "LOCAL TEST Storage Box with Frame", "local-builder-storage-box", "560.00", BuilderChoice.RIGHT_REAR_DOOR, "storage-box", 60),
    ("cargo-panel", "LOCAL TEST Cargo Panel", "local-builder-cargo-panel", "340.00", BuilderChoice.RIGHT_REAR_DOOR, "cargo-panel", 70),
    ("side-steps", "LOCAL TEST Side Steps", "local-builder-side-steps", "290.00", BuilderChoice.STEPS, "steps", 80),
    ("side-ladder", "LOCAL TEST Side Ladder", "local-builder-side-ladder", "310.00", BuilderChoice.SIDE_LADDER, "side-ladder", 90),
)


def install_example_sprinter():
    """Create or update the local Sprinter 2006–2018 builder mapping."""
    with transaction.atomic():
        category, _created = Category.objects.get_or_create(
            slug=CATEGORY_SLUG,
            defaults={"name": "LOCAL TEST Builder", "type": "product"},
        )
        family, _created = VehicleFamily.objects.get_or_create(
            slug=FAMILY_SLUG,
            defaults={
                "name": "Mercedes Sprinter",
                "make": "Mercedes",
                "model": "Sprinter",
                "year_from": 2006,
                "year_to": 2018,
                "published": True,
            },
        )
        family.name = "Mercedes Sprinter"
        family.make = "Mercedes"
        family.model = "Sprinter"
        family.year_from = 2006
        family.year_to = 2018
        family.published = True
        family.save()
        wheelbases = {}
        for order, code, label in ((10, "mwb", "MWB"), (20, "lwb", "LWB")):
            wheelbase, _created = VehicleWheelbase.objects.get_or_create(
                family=family,
                code=code,
                defaults={"label": label, "display_order": order},
            )
            wheelbase.label = label
            wheelbase.display_order = order
            wheelbase.save()
            wheelbases[code] = wheelbase
        choices = {}
        for slug, name, product_slug, price, area, illustration, order in _CHOICES:
            product = Product.objects.filter(slug=product_slug).order_by("id").first()
            if product is None:
                product = Product(slug=product_slug, category=category)
            product.category = category
            product.name = name
            product.description = "Local builder test product. Not a production catalogue record."
            product.price = Decimal(price)
            product.save()
            group, _created = ProductOptionGroup.objects.get_or_create(
                product=product,
                name="Specification",
                defaults={"required": True, "display_order": 10, "active": True},
            )
            group.required = True
            group.active = True
            group.save()
            option, _created = ProductOption.objects.get_or_create(
                group=group,
                name="Standard",
                defaults={
                    "price_adjustment": Decimal("0.00"),
                    "is_default": True,
                    "display_order": 10,
                    "active": True,
                },
            )
            option.price_adjustment = Decimal("0.00")
            option.is_default = True
            option.active = True
            option.save()
            choice, _created = BuilderChoice.objects.get_or_create(
                slug=slug,
                defaults={
                    "family": family,
                    "product": product,
                    "mounting_area": area,
                    "illustration_key": illustration,
                    "published": True,
                    "display_order": order,
                },
            )
            choice.family = family
            choice.product = product
            choice.mounting_area = area
            choice.illustration_key = illustration
            choice.published = True
            choice.display_order = order
            choice.save()
            choice.wheelbases.set(wheelbases.values())
            choices[slug] = choice
        _prerequisite(choices["side-ladder"], choices["retro-roof-rack"], "rack")
        _prerequisite(choices["side-ladder"], choices["trailblazer-roof-rack"], "rack")
        _prerequisite(choices["side-ladder"], choices["side-steps"], "steps")
    return family


def _prerequisite(choice, required, group):
    row, _created = BuilderPrerequisite.objects.get_or_create(
        choice=choice,
        required_choice=required,
        defaults={"group": group},
    )
    row.group = group
    row.save(update_fields=["group"])
