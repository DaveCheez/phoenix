"""Drop a vehicle fitting once none of its builder lines remain."""

from .models import CartFitting, CartItemBuild


def release_unused_fitting(cart):
    if CartItemBuild.objects.filter(cart_item__cart_id=cart.id).exists():
        return
    CartFitting.objects.filter(cart_id=cart.id).delete()


def builder_context(cart):
    """Vehicle prefill for checkout. Null when this basket has no builder lines."""
    fitting = (
        CartFitting.objects.filter(
            cart_id=cart.id,
            cart__items__build_selection__isnull=False,
        )
        .distinct()
        .select_related("family", "wheelbase", "roof_variant")
        .first()
    )
    if fitting is None:
        return None
    family = fitting.family
    return {
        "vehicle_slug": family.slug,
        "vehicle_name": family.name,
        "make": family.make,
        "model": family.model,
        "year_from": family.year_from,
        "year_to": family.year_to,
        "wheelbase": fitting.wheelbase.code,
        "wheelbase_label": fitting.wheelbase.label,
        "roof_variant": fitting.roof_variant.slug if fitting.roof_variant_id else None,
    }
