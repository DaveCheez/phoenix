"""Revalidate a basket's builder lines before the existing order snapshot."""

from .exceptions import BuildRejected, BuilderError
from .models import CartFitting, CartItemBuild
from .selection import _exclusions, missing_dependencies


def assert_order_matches_build(*, cart, customer):
    """Reject a builder basket that is incomplete or for a different vehicle.

    Ordinary baskets, and baskets whose builder lines were all removed, are
    left to the existing order path. Nothing is added or repriced here.
    """
    links = list(
        CartItemBuild.objects.filter(cart_item__cart=cart).select_related(
            "choice__product"
        )
    )
    if not links:
        return
    choices = [link.choice for link in links]
    _one_choice_per_area(choices)
    try:
        _exclusions(choices)
    except BuilderError as exc:
        raise BuildRejected("BUILD_INCOMPLETE", exc.message) from exc
    invalid = missing_dependencies(choices)
    if invalid:
        raise BuildRejected(
            "BUILD_INCOMPLETE",
            _incomplete_message(invalid),
            invalid=invalid,
        )
    fitting = (
        CartFitting.objects.filter(cart=cart)
        .select_related("family", "wheelbase")
        .first()
    )
    if fitting is None or not _vehicle_matches(fitting, customer):
        raise BuildRejected(
            "BUILD_VEHICLE_MISMATCH",
            "The vehicle details do not match the selected build.",
        )


def _one_choice_per_area(choices):
    seen = {}
    for choice in choices:
        previous = seen.get(choice.mounting_area)
        if previous is not None and previous.id != choice.id:
            raise BuildRejected(
                "BUILD_INCOMPLETE",
                "This basket has two choices for the same part of the van.",
            )
        seen[choice.mounting_area] = choice


def _vehicle_matches(fitting, customer):
    family = fitting.family
    year = customer["vehicle_year"]
    return (
        customer["vehicle_make"] == family.make
        and customer["vehicle_model"] == family.model
        and customer["vehicle_wheelbase"] == fitting.wheelbase.label
        and family.year_from <= year <= family.year_to
    )


def _incomplete_message(invalid):
    first = invalid[0]
    return f"{first['name']} is no longer a valid combination. Review the build before ordering."
