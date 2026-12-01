"""Validate one builder selection against the published mapping.

Prices are read from the product and its options. This module does not
write a basket or an order.
"""

import hashlib
import hmac
import json
from decimal import Decimal

from cart.operations import MAX_CART_QUANTITY
from cart.option_selection import parse_requested_options, validate_product_options
from orders.review import _money

from .exceptions import BuilderError
from .models import (
    BuilderChoice,
    BuilderExclusion,
    BuilderOptionBinding,
    BuilderPrerequisite,
    VehicleFamily,
    VehicleWheelbase,
)
from .option_binding import resolve_builder_options


_AREA_ORDER = {
    BuilderChoice.ROOF: 0,
    BuilderChoice.LEFT_REAR_DOOR: 1,
    BuilderChoice.RIGHT_REAR_DOOR: 2,
    BuilderChoice.STEPS: 3,
    BuilderChoice.SIDE_LADDER: 4,
}
_SELECTION_FIELDS = {"vehicle_slug", "wheelbase", "roof_variant", "lines"}
_LINE_FIELDS = {"choice_slug", "option_ids", "quantity"}
_TOKEN_FIELDS = _SELECTION_FIELDS | {"build_review_token"}


class PricedBuild:
    def __init__(self, *, family, wheelbase, roof, lines, total, token, request_hash):
        self.family = family
        self.wheelbase = wheelbase
        self.roof = roof
        self.lines = lines
        self.total = total
        self.token = token
        self.request_hash = request_hash

    def public_lines(self):
        return [_public_line(line) for line in self.lines]

    def outcome(self):
        return {
            "success": True,
            "vehicle_slug": self.family.slug,
            "wheelbase": self.wheelbase.code,
            "roof_variant": self.roof.slug if self.roof is not None else None,
            "lines": self.public_lines(),
            "full_total": _money(self.total),
            "currency": "GBP",
        }

    def quote(self):
        body = self.outcome()
        body.update(
            {
                "wheelbase_label": self.wheelbase.label,
                "make": self.family.make,
                "model": self.family.model,
                "year_from": self.family.year_from,
                "year_to": self.family.year_to,
                "build_review_token": self.token,
            }
        )
        return body


def parse_selection(data, *, require_token):
    allowed = _TOKEN_FIELDS if require_token else _SELECTION_FIELDS
    if not isinstance(data, dict) or set(data) - allowed:
        raise BuilderError("BUILD_REQUEST_INVALID", "The build request is not valid.")
    vehicle_slug = _slug(data.get("vehicle_slug"), "The vehicle is not available.")
    wheelbase_code = _slug(data.get("wheelbase"), "The wheelbase is not available.")
    roof_slug = data.get("roof_variant", None)
    if roof_slug is not None:
        roof_slug = _slug(roof_slug, "The roof is not available.")
    raw_lines = data.get("lines")
    if not isinstance(raw_lines, list) or not raw_lines:
        raise BuilderError("BUILD_REQUEST_INVALID", "The build request is not valid.")
    lines = [_parse_line(line) for line in raw_lines]
    slugs = [line["choice_slug"] for line in lines]
    if len(slugs) != len(set(slugs)):
        raise BuilderError("BUILD_REQUEST_INVALID", "Each builder choice can be selected once.")
    token = None
    if require_token:
        token = data.get("build_review_token")
        if not isinstance(token, str) or len(token) != 64:
            raise BuilderError(
                "BUILD_REVIEW_REQUIRED",
                "Review the build before adding it to the basket.",
            )
    return {
        "vehicle_slug": vehicle_slug,
        "wheelbase": wheelbase_code,
        "roof_variant": roof_slug,
        "lines": lines,
        "token": token,
    }


def price_selection(selection, *, existing_choices=()):
    """Price ``selection`` and require its dependencies, including existing lines."""
    family = (
        VehicleFamily.objects.filter(slug=selection["vehicle_slug"], published=True)
        .first()
    )
    if family is None:
        raise BuilderError("BUILD_NOT_AVAILABLE", "The vehicle is not available.")
    wheelbase = VehicleWheelbase.objects.filter(
        family=family,
        code=selection["wheelbase"],
    ).first()
    if wheelbase is None:
        raise BuilderError("BUILD_NOT_AVAILABLE", "The wheelbase is not available.")
    roof = _roof(family, selection["roof_variant"])
    requested = _load_choices(family, [line["choice_slug"] for line in selection["lines"]])
    _applicable(requested.values(), wheelbase, roof)
    existing = [choice for choice in existing_choices if choice.family_id == family.id]
    combined = {choice.slug: choice for choice in existing}
    for slug, choice in requested.items():
        current = combined.get(slug)
        if current is not None and current.id != choice.id:
            raise BuilderError("BUILD_EXCLUSION", _area_message(choice))
        occupant = next(
            (
                other
                for other in combined.values()
                if other.mounting_area == choice.mounting_area and other.id != choice.id
            ),
            None,
        )
        if occupant is not None:
            raise BuilderError("BUILD_EXCLUSION", _area_message(choice))
        combined[slug] = choice
    _exclusions(combined.values())
    _dependencies(combined.values())
    bindings = _bindings_for(family, requested.values())
    priced = []
    by_slug = {line["choice_slug"]: line for line in selection["lines"]}
    for choice in sorted(requested.values(), key=_choice_sort):
        incoming = by_slug[choice.slug]
        combined_ids, sources = resolve_builder_options(
            product=choice.product,
            choice_slug=choice.slug,
            family=family,
            wheelbase=wheelbase,
            roof=roof,
            supplied_ids=incoming["option_ids"],
            bindings=bindings.get(choice.product_id, ()),
        )
        resolved = validate_product_options(choice.product, combined_ids)
        base = _exact_money(choice.product.price)
        options_total = _exact_money(
            sum((_exact_money(option.price_adjustment) for option in resolved), Decimal("0.00"))
        )
        unit = _exact_money(base + options_total)
        line_total = _exact_money(unit * incoming["quantity"])
        priced.append(
            {
                "choice": choice,
                "quantity": incoming["quantity"],
                "option_ids": incoming["option_ids"],
                "resolved": resolved,
                "sources": sources,
                "base": base,
                "options_total": options_total,
                "unit": unit,
                "line_total": line_total,
            }
        )
    total = _exact_money(sum((line["line_total"] for line in priced), Decimal("0.00")))
    token = _token(_token_document(family, wheelbase, roof, priced, total))
    presented = selection["token"]
    if presented is not None and not _same_token(token, presented):
        raise BuilderError(
            "BUILD_CHANGED",
            "The build has changed. Review it again before adding it to the basket.",
            status=409,
        )
    return PricedBuild(
        family=family,
        wheelbase=wheelbase,
        roof=roof,
        lines=priced,
        total=total,
        token=token,
        request_hash=_request_hash(selection),
    )


def missing_dependencies(choices):
    """Return published choices whose prerequisite groups are not selected."""
    selected = {choice.id: choice for choice in choices}
    rows = BuilderPrerequisite.objects.filter(choice_id__in=selected).select_related(
        "required_choice"
    )
    grouped = {}
    for row in rows:
        grouped.setdefault(row.choice_id, {}).setdefault(row.group, []).append(row)
    invalid = []
    for choice_id, groups in grouped.items():
        missing = []
        for group, alternatives in sorted(groups.items()):
            if any(row.required_choice_id in selected for row in alternatives):
                continue
            missing.append(
                {
                    "group": group,
                    "choice_slugs": [row.required_choice.slug for row in alternatives],
                }
            )
        if missing:
            choice = selected[choice_id]
            invalid.append(
                {
                    "choice_slug": choice.slug,
                    "name": choice.product.name,
                    "missing": missing,
                }
            )
    return invalid


def request_hash_for(selection):
    return _request_hash(selection)


def _request_hash(selection):
    document = {
        "lines": [
            {
                "choice_slug": line["choice_slug"],
                "option_ids": list(line["option_ids"]),
                "quantity": line["quantity"],
            }
            for line in sorted(selection["lines"], key=lambda line: line["choice_slug"])
        ],
        "roof_variant": selection["roof_variant"] or "",
        "vehicle_slug": selection["vehicle_slug"],
        "wheelbase": selection["wheelbase"],
    }
    encoded = json.dumps(document, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _roof(family, slug):
    variants = list(family.roof_variants.all())
    if slug is None:
        if variants:
            raise BuilderError("BUILD_NOT_AVAILABLE", "The roof is not available.")
        return None
    match = next((variant for variant in variants if variant.slug == slug), None)
    if match is None:
        raise BuilderError("BUILD_NOT_AVAILABLE", "The roof is not available.")
    return match


def _load_choices(family, slugs):
    choices = {
        choice.slug: choice
        for choice in BuilderChoice.objects.filter(
            family=family,
            slug__in=slugs,
            published=True,
        ).select_related("product").prefetch_related("wheelbases", "roof_variants")
    }
    if set(choices) != set(slugs):
        raise BuilderError("BUILD_NOT_AVAILABLE", "One or more choices are not available.")
    return choices


def _applicable(choices, wheelbase, roof):
    for choice in choices:
        if wheelbase.id not in {item.id for item in choice.wheelbases.all()}:
            raise BuilderError(
                "BUILD_NOT_AVAILABLE",
                "One or more choices are not available for this wheelbase.",
            )
        roofs = list(choice.roof_variants.all())
        if roof is not None and roofs:
            if roof.id not in {item.id for item in roofs}:
                raise BuilderError(
                    "BUILD_NOT_AVAILABLE",
                    "One or more choices are not available for this roof.",
                )


def _exclusions(choices):
    ids = {choice.id for choice in choices}
    pairs = BuilderExclusion.objects.filter(choice_id__in=ids, other_choice_id__in=ids)
    if pairs.exists():
        raise BuilderError(
            "BUILD_EXCLUSION",
            "Two of the selected choices cannot be fitted together.",
        )


def _dependencies(choices):
    invalid = missing_dependencies(choices)
    if not invalid:
        return
    raise BuilderError(
        "BUILD_DEPENDENCY",
        _dependency_message(invalid),
        invalid=invalid,
    )


def _dependency_message(invalid):
    first = invalid[0]
    groups = []
    for group in first["missing"]:
        names = list(
            BuilderChoice.objects.filter(slug__in=group["choice_slugs"]).values_list(
                "product__name",
                flat=True,
            )
        )
        groups.append(" or ".join(names) if names else group["group"])
    if len(groups) == 1:
        return f"{first['name']} needs {groups[0]}."
    return f"{first['name']} needs {' and '.join(groups)}."


def _area_message(choice):
    label = dict(BuilderChoice.MOUNTING_AREAS).get(choice.mounting_area, "that area")
    return f"This basket already has a choice for the {label.lower()}."


def _parse_line(line):
    if not isinstance(line, dict) or set(line) - _LINE_FIELDS:
        raise BuilderError("BUILD_REQUEST_INVALID", "The build request is not valid.")
    if "choice_slug" not in line:
        raise BuilderError("BUILD_REQUEST_INVALID", "The build request is not valid.")
    quantity = line.get("quantity", 1)
    if isinstance(quantity, bool) or not isinstance(quantity, int):
        raise BuilderError("BUILD_REQUEST_INVALID", "The build request is not valid.")
    if quantity < 1 or quantity > MAX_CART_QUANTITY:
        raise BuilderError("BUILD_REQUEST_INVALID", "The build request is not valid.")
    return {
        "choice_slug": _slug(line.get("choice_slug"), "One or more choices are not available."),
        "option_ids": parse_requested_options(line.get("option_ids")),
        "quantity": quantity,
    }


def _slug(value, message):
    if not isinstance(value, str) or not value or len(value) > 80:
        raise BuilderError("BUILD_NOT_AVAILABLE", message)
    return value


def _exact_money(value):
    if isinstance(value, bool) or not isinstance(value, Decimal) or not value.is_finite():
        raise BuilderError("BUILD_NOT_AVAILABLE", "The build could not be priced.")
    if value < Decimal("0.00") or value != value.quantize(Decimal("0.01")):
        raise BuilderError("BUILD_NOT_AVAILABLE", "The build could not be priced.")
    return value


def _public_line(line):
    choice = line["choice"]
    return {
        "choice_slug": choice.slug,
        "product_slug": choice.product.slug,
        "product_name": choice.product.name,
        "mounting_area": choice.mounting_area,
        "illustration_key": choice.illustration_key,
        "quantity": line["quantity"],
        "configured_unit_price": _money(line["unit"]),
        "line_total": _money(line["line_total"]),
        "options": [
            {
                "option_id": option.id,
                "group_name": option.group.name,
                "option_name": option.name,
                "price_adjustment": _money(option.price_adjustment),
                "source": line["sources"].get(option.id, "customer"),
            }
            for option in line["resolved"]
        ],
    }


def _token_document(family, wheelbase, roof, lines, total):
    return {
        "currency": "GBP",
        "full_total": _money(total),
        "lines": [
            {
                "base_unit_price": _money(line["base"]),
                "choice_slug": line["choice"].slug,
                "configured_unit_price": _money(line["unit"]),
                "illustration_key": line["choice"].illustration_key,
                "line_total": _money(line["line_total"]),
                "mounting_area": line["choice"].mounting_area,
                "options": [
                    {
                        "option_id": option.id,
                        "price_adjustment": _money(option.price_adjustment),
                    }
                    for option in line["resolved"]
                ],
                "product_id": line["choice"].product_id,
                "quantity": line["quantity"],
            }
            for line in lines
        ],
        "roof_variant": roof.slug if roof is not None else "",
        "vehicle_slug": family.slug,
        "wheelbase": wheelbase.code,
    }


def _token(document):
    encoded = json.dumps(document, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _same_token(actual, presented):
    if len(actual) != len(presented):
        return False
    return hmac.compare_digest(actual, presented)


def _bindings_for(family, choices):
    product_ids = [choice.product_id for choice in choices]
    grouped = {}
    rows = BuilderOptionBinding.objects.filter(
        family=family,
        option_group__product_id__in=product_ids,
    ).select_related("option", "option__group", "option_group", "wheelbase", "roof_variant")
    for binding in rows:
        grouped.setdefault(binding.option_group.product_id, []).append(binding)
    return grouped


def _choice_sort(choice):
    return (_AREA_ORDER.get(choice.mounting_area, 99), choice.slug)
