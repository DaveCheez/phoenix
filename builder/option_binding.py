"""Resolve product options that the builder vehicle context already chose.

One binding names one product option. The same wheelbase on another product
is a separate row. Nothing here matches option names or reuses another
product's option id.
"""

from store.models import ProductOption

from .exceptions import BuilderError
from .models import BuilderOptionBinding


_LABELS = {
    BuilderOptionBinding.VEHICLE: "vehicle",
    BuilderOptionBinding.WHEELBASE: "wheelbase",
    BuilderOptionBinding.ROOF: "roof height",
}


def resolve_builder_options(
    *,
    product,
    choice_slug,
    family,
    wheelbase,
    roof,
    supplied_ids,
    bindings,
):
    """Return option ids for validation, and the source of each resolved id.

    Bound groups are supplied from ``bindings``. Matching ids in
    ``supplied_ids`` are accepted once. A different id for a bound group is
    rejected. Groups with no binding stay in ``supplied_ids`` for the
    existing option checks.
    """
    grouped = {}
    for binding in bindings:
        if binding.option_group.product_id != product.id:
            continue
        grouped.setdefault(binding.option_group_id, []).append(binding)

    matched = []
    for rows in grouped.values():
        applicable = [
            binding
            for binding in rows
            if _applies(binding, family=family, wheelbase=wheelbase, roof=roof)
        ]
        dimension = _single_dimension(rows)
        group = rows[0].option_group
        if len(applicable) == 0:
            raise _configuration(choice_slug, group, dimension, "missing", product)
        if len(applicable) > 1:
            raise _configuration(choice_slug, group, dimension, "ambiguous", product)
        binding = applicable[0]
        if not _usable(binding):
            reason = "inactive" if _inactive(binding) else "invalid"
            raise _configuration(choice_slug, group, binding.dimension, reason, product)
        matched.append(binding)

    found = _load_supplied(supplied_ids)
    extras = []
    for option_id in supplied_ids:
        option = found.get(option_id)
        if option is None:
            extras.append(option_id)
            continue
        binding = next(
            (row for row in matched if row.option_group_id == option.group_id),
            None,
        )
        if binding is None:
            extras.append(option_id)
            continue
        if option.id != binding.option_id:
            raise _conflict(choice_slug, binding, product)
    combined = [binding.option_id for binding in matched]
    combined.extend(extras)
    sources = {binding.option_id: binding.dimension for binding in matched}
    return combined, sources


def resolved_dimension(group, family_id):
    """Return the one builder dimension bound to this group, or None."""
    dimensions = {
        binding.dimension
        for binding in group.builder_bindings.all()
        if binding.family_id == family_id
    }
    if len(dimensions) == 1:
        return dimensions.pop()
    return None


def _applies(binding, *, family, wheelbase, roof):
    if binding.family_id != family.id:
        return False
    if binding.dimension == BuilderOptionBinding.VEHICLE:
        return binding.wheelbase_id is None and binding.roof_variant_id is None
    if binding.dimension == BuilderOptionBinding.WHEELBASE:
        return (
            binding.wheelbase_id == wheelbase.id
            and binding.roof_variant_id is None
            and binding.wheelbase is not None
            and binding.wheelbase.family_id == family.id
        )
    if binding.dimension == BuilderOptionBinding.ROOF:
        return (
            roof is not None
            and binding.roof_variant_id == roof.id
            and binding.wheelbase_id is None
            and binding.roof_variant is not None
            and binding.roof_variant.family_id == family.id
        )
    return False


def _usable(binding):
    option = binding.option
    group = binding.option_group
    return (
        option.group_id == group.id
        and group.product_id == option.group.product_id
        and option.active
        and group.active
        and option.price_adjustment is not None
        and option.price_adjustment >= 0
    )


def _inactive(binding):
    return not binding.option.active or not binding.option_group.active


def _single_dimension(rows):
    dimensions = {row.dimension for row in rows}
    if len(dimensions) == 1:
        return dimensions.pop()
    return None


def _load_supplied(option_ids):
    if not option_ids:
        return {}
    options = ProductOption.objects.select_related("group").filter(id__in=option_ids)
    return {option.id: option for option in options}


def _configuration(choice_slug, group, dimension, reason, product):
    label = _LABELS.get(dimension, "vehicle option")
    if reason == "ambiguous":
        message = f"More than one {label} option is configured for {product.name}."
    elif reason == "inactive":
        message = f"The configured {label} option for {product.name} is unavailable."
    elif reason == "invalid":
        message = f"The configured {label} option for {product.name} is not in its option group."
    else:
        message = f"The {label} option is not configured for {product.name}."
    raise BuilderError(
        "BUILD_CONFIGURATION",
        message,
        invalid=[
            {
                "choice_slug": choice_slug,
                "group_name": group.name,
                "dimension": dimension,
                "reason": reason,
            }
        ],
    )


def _conflict(choice_slug, binding, product):
    label = _LABELS.get(binding.dimension, "vehicle option")
    raise BuilderError(
        "BUILD_OPTION_CONFLICT",
        f"The {binding.option_group.name} option conflicts with the selected {label}.",
        invalid=[
            {
                "choice_slug": choice_slug,
                "group_name": binding.option_group.name,
                "dimension": binding.dimension,
            }
        ],
    )
