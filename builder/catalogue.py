"""Published builder catalogue. Prices are copied from the product records."""

from decimal import Decimal

from .models import BuilderChoice, BuilderPrerequisite, VehicleFamily
from .option_binding import resolved_dimension


def published_catalogue():
    families = list(
        VehicleFamily.objects.filter(published=True)
        .prefetch_related("wheelbases", "roof_variants")
        .order_by("display_order", "id")
    )
    family_ids = [family.id for family in families]
    choices = list(
        BuilderChoice.objects.filter(family_id__in=family_ids, published=True)
        .select_related("product")
        .prefetch_related(
            "wheelbases",
            "roof_variants",
            "product__option_groups__options",
            "product__option_groups__builder_bindings",
        )
        .order_by("display_order", "id")
    )
    prerequisites = list(
        BuilderPrerequisite.objects.filter(choice__in=choices).select_related("required_choice")
    )
    by_family = {family.id: [] for family in families}
    for choice in choices:
        by_family[choice.family_id].append(choice)
    grouped = {}
    for row in prerequisites:
        grouped.setdefault(row.choice_id, {}).setdefault(row.group, []).append(
            row.required_choice.slug
        )
    for groups in grouped.values():
        for slugs in groups.values():
            slugs.sort()
    return {
        "success": True,
        "vehicles": [
            _family(family, by_family[family.id], grouped) for family in families
        ],
    }


def _family(family, choices, prerequisites):
    return {
        "slug": family.slug,
        "name": family.name,
        "make": family.make,
        "model": family.model,
        "year_from": family.year_from,
        "year_to": family.year_to,
        "wheelbases": [
            {"code": wheelbase.code, "label": wheelbase.label}
            for wheelbase in family.wheelbases.all()
        ],
        "roof_variants": [
            {"slug": variant.slug, "label": variant.label}
            for variant in family.roof_variants.all()
        ],
        "choices": [
            _choice(choice, prerequisites.get(choice.id, {})) for choice in choices
        ],
    }


def _choice(choice, prerequisites):
    return {
        "slug": choice.slug,
        "name": choice.product.name,
        "mounting_area": choice.mounting_area,
        "illustration_key": choice.illustration_key,
        "wheelbases": [wheelbase.code for wheelbase in choice.wheelbases.all()],
        "roof_variants": [variant.slug for variant in choice.roof_variants.all()],
        "product_slug": choice.product.slug,
        "base_price": _money(choice.product.price),
        "option_groups": _groups(choice.product, choice.family_id),
        "prerequisites": [
            {"group": group, "choice_slugs": slugs}
            for group, slugs in sorted(prerequisites.items())
        ],
    }


def _groups(product, family_id):
    groups = [
        group
        for group in product.option_groups.all()
        if group.active
    ]
    rendered = []
    for group in groups:
        options = [
            option
            for option in group.options.all()
            if option.active and option.group_id is not None
        ]
        rendered.append(
            {
                "name": group.name,
                "required": group.required,
                "resolved_by": resolved_dimension(group, family_id),
                "options": [
                    {
                        "id": option.id,
                        "name": option.name,
                        "price_adjustment": _money(option.price_adjustment),
                        "is_default": option.is_default,
                    }
                    for option in options
                ],
            }
        )
    return rendered


def _money(value):
    amount = value if isinstance(value, Decimal) else Decimal("0.00")
    return format(amount.quantize(Decimal("0.01")), ".2f")
