"""Reviewable JSON for one vehicle family's builder configuration.

The file names existing products and options. It does not recreate the
catalogue, change a price, or publish a family. Omitted records are left
in place. A choice's wheelbases, roof variants, prerequisites and
exclusions are membership sets when those keys are present.
"""

import json
import re

from django.db import transaction

from store.models import Product, ProductOptionGroup

from .models import (
    BuilderChoice,
    BuilderExclusion,
    BuilderOptionBinding,
    BuilderPrerequisite,
    CartItemBuild,
    VehicleFamily,
    VehicleRoofVariant,
    VehicleWheelbase,
)


VERSION = 1
KIND = "phoenix_vanz_builder_mapping"
_KEY = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
_TOP_LEVEL = {
    "version",
    "kind",
    "notice",
    "family",
    "wheelbases",
    "roof_variants",
    "choices",
    "option_bindings",
    "external_references",
    "catalogue_reference",
}
_FAMILY_FIELDS = {
    "slug",
    "name",
    "make",
    "model",
    "year_from",
    "year_to",
    "display_order",
    "published",
}
_WHEELBASE_FIELDS = {"code", "label", "display_order"}
_ROOF_FIELDS = {"slug", "label", "display_order"}
_CHOICE_FIELDS = {
    "slug",
    "product",
    "mounting_area",
    "illustration_key",
    "display_order",
    "published",
    "wheelbases",
    "roof_variants",
    "prerequisites",
    "exclusions",
}
_BINDING_FIELDS = {"dimension", "wheelbase", "roof_variant", "option_group", "option"}
_APPLIED_FAMILY = ("name", "make", "model", "year_from", "year_to", "display_order")
_MOUNTING = {code for code, _label in BuilderChoice.MOUNTING_AREAS}
_MEMBERSHIP_KEYS = ("wheelbases", "roof_variants", "prerequisites", "exclusions")


class MappingRejected(Exception):
    def __init__(self, plan):
        super().__init__("Import rejected.")
        self.plan = plan


class Plan:
    def __init__(self):
        self.actions = []
        self.errors = []
        self.resolved = None

    def create(self, text):
        self.actions.append(("create", text))

    def update(self, text):
        self.actions.append(("update", text))

    def unchanged(self, text):
        self.actions.append(("unchanged", text))

    def membership(self, text):
        self.actions.append(("membership", text))

    def note(self, text):
        self.actions.append(("note", text))

    def error(self, location, message):
        self.errors.append((location, message))

    def render(self, *, applied):
        lines = [f"{kind}: {text}" for kind, text in self.actions]
        for location, message in self.errors:
            lines.append(f"error {location}: {message}")
        counts = {kind: 0 for kind in ("create", "update", "unchanged", "membership")}
        for kind, _text in self.actions:
            if kind in counts:
                counts[kind] += 1
        lines.append(
            "creates={create} updates={update} unchanged={unchanged} "
            "memberships={membership} errors={errors}".format(errors=len(self.errors), **counts)
        )
        if self.errors:
            lines.append("rejected")
        elif applied:
            lines.append("applied")
        else:
            lines.append("dry-run")
            lines.append("no database writes")
        return "\n".join(lines) + "\n"


def export_family(family_slug):
    """Return deterministic mapping JSON for one family. Reads only."""
    if not isinstance(family_slug, str) or not _KEY.fullmatch(family_slug or ""):
        raise MappingRejected(_error_plan("family", "The family key is not valid."))
    family = VehicleFamily.objects.filter(slug=family_slug).first()
    if family is None:
        raise MappingRejected(_error_plan("family", f"No vehicle family {family_slug}."))
    choices = list(
        BuilderChoice.objects.filter(family=family)
        .select_related("product")
        .prefetch_related(
            "wheelbases",
            "roof_variants",
            "prerequisites__required_choice__family",
            "exclusions__other_choice__family",
        )
        .order_by("display_order", "slug", "id")
    )
    bindings = list(
        BuilderOptionBinding.objects.filter(family=family)
        .select_related(
            "option",
            "option__group",
            "option__group__product",
            "option_group",
            "option_group__product",
            "wheelbase",
            "roof_variant",
        )
        .order_by("dimension", "id")
    )
    external = []
    payload = {
        "catalogue_reference": _catalogue_reference(choices, bindings),
        "choices": [_choice_export(choice, family, external) for choice in choices],
        "external_references": _unique_external(external),
        "family": {
            "display_order": family.display_order,
            "make": family.make,
            "model": family.model,
            "name": family.name,
            "published": family.published,
            "slug": family.slug,
            "year_from": family.year_from,
            "year_to": family.year_to,
        },
        "kind": KIND,
        "notice": "Configuration record for one vehicle family. Not a database backup.",
        "option_bindings": [_binding_export(binding) for binding in bindings],
        "roof_variants": [
            {"display_order": roof.display_order, "label": roof.label, "slug": roof.slug}
            for roof in family.roof_variants.all()
        ],
        "version": VERSION,
        "wheelbases": [
            {"code": wheelbase.code, "display_order": wheelbase.display_order, "label": wheelbase.label}
            for wheelbase in family.wheelbases.all()
        ],
    }
    payload["choices"].sort(key=lambda row: (row["display_order"], row["slug"]))
    payload["option_bindings"].sort(key=_binding_sort)
    payload["roof_variants"].sort(key=lambda row: (row["display_order"], row["slug"]))
    payload["wheelbases"].sort(key=lambda row: (row["display_order"], row["code"]))
    return payload


def preview_mapping(payload):
    """Resolve and validate. This function does not write."""
    return _build_plan(payload)


def apply_mapping(payload):
    """Re-validate inside one transaction and commit only a clean plan."""
    with transaction.atomic():
        slug = payload.get("family", {}).get("slug") if isinstance(payload, dict) else None
        if isinstance(slug, str):
            list(VehicleFamily.objects.select_for_update().filter(slug=slug))
        plan = _build_plan(payload)
        if plan.errors:
            raise MappingRejected(plan)
        _persist(plan.resolved)
        return plan


def dump_mapping(payload):
    return json.dumps(payload, indent=2, sort_keys=True) + "\n"


def load_mapping(raw):
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        plan = Plan()
        plan.error("file", f"The mapping file is not valid JSON ({exc.msg}).")
        raise MappingRejected(plan) from exc
    if not isinstance(payload, dict):
        plan = Plan()
        plan.error("file", "The mapping file must be a JSON object.")
        raise MappingRejected(plan)
    return payload


def _build_plan(payload):
    plan = Plan()
    if not isinstance(payload, dict):
        plan.error("file", "The mapping file must be a JSON object.")
        return plan
    unknown = set(payload) - _TOP_LEVEL
    if unknown:
        plan.error("file", "Unsupported fields: " + ", ".join(sorted(unknown)) + ".")
        return plan
    if payload.get("version") != VERSION or payload.get("kind") != KIND:
        plan.error("file", f"Expected version {VERSION} and kind {KIND}.")
        return plan
    if "notice" in payload and not isinstance(payload["notice"], str):
        plan.error("notice", "Notice must be text.")
        return plan
    if "catalogue_reference" in payload and not isinstance(payload["catalogue_reference"], dict):
        plan.error("catalogue_reference", "Catalogue reference must be an object.")
        return plan
    if "external_references" in payload and not isinstance(payload["external_references"], list):
        plan.error("external_references", "External references must be a list.")
        return plan
    family_data = payload.get("family")
    if (
        not isinstance(family_data, dict)
        or set(family_data) - _FAMILY_FIELDS
        or not _KEY.fullmatch(str(family_data.get("slug") or ""))
    ):
        plan.error("family", "The family slug, name, make, model and years are required.")
        return plan
    for field, limit in (("name", 120), ("make", 100), ("model", 100)):
        value = family_data.get(field)
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            plan.error("family", f"{field} is required.")
            return plan
    if not _years(family_data, plan):
        return plan
    if "display_order" in family_data and not _order(family_data["display_order"], "family", plan):
        return plan
    if not _optional_bool(family_data, "published", "family", plan):
        return plan
    wheelbases = _records(payload.get("wheelbases", []), "wheelbases", _WHEELBASE_FIELDS, "code", 20, 50, plan)
    roofs = _records(payload.get("roof_variants", []), "roof_variants", _ROOF_FIELDS, "slug", 40, 80, plan)
    choices = _choice_records(payload.get("choices", []), plan)
    bindings = _binding_records(payload.get("option_bindings", []), plan)
    if plan.errors:
        return plan
    _duplicate(wheelbases, "code", "wheelbases", plan)
    _duplicate(roofs, "slug", "roof_variants", plan)
    _duplicate(choices, "slug", "choices", plan)
    _duplicate_bindings(bindings, plan)
    if plan.errors:
        return plan

    family = VehicleFamily.objects.filter(slug=family_data["slug"]).first()
    if family is None:
        plan.create(f"family {family_data['slug']} unpublished")
        plan.note(f"family {family_data['slug']} publication is not imported")
    else:
        _compare_family(family, family_data, plan)

    db_wheelbases = {row.code: row for row in (family.wheelbases.all() if family else [])}
    db_roofs = {row.slug: row for row in (family.roof_variants.all() if family else [])}
    for row in wheelbases:
        _compare_named(db_wheelbases.get(row["code"]), row, f"wheelbase {row['code']}", ("label", "display_order"), plan)
    for row in roofs:
        _compare_named(db_roofs.get(row["slug"]), row, f"roof {row['slug']}", ("label", "display_order"), plan)

    known_codes = {row["code"] for row in wheelbases} | set(db_wheelbases)
    known_roofs = {row["slug"] for row in roofs} | set(db_roofs)
    file_slugs = {row["slug"] for row in choices}
    choice_rows = []
    for row in choices:
        location = f"choices[{row['slug']}]"
        _validate_links(row, location, file_slugs, plan)
        for code in row.get("wheelbases", []):
            if code not in known_codes:
                plan.error(location, f"Wheelbase {code} is not on this family.")
        for slug in row.get("roof_variants", []):
            if slug not in known_roofs:
                plan.error(location, f"Roof variant {slug} is not on this family.")
        product = _resolve_product(row["product"], location, plan)
        if product is None:
            continue
        existing = BuilderChoice.objects.filter(slug=row["slug"]).select_related("family", "product").first()
        if existing is None:
            plan.create(f"choice {row['slug']} unpublished")
            plan.note(f"choice {row['slug']} publication is not imported")
        elif existing.family.slug != family_data["slug"]:
            plan.error(location, "This choice already belongs to a different vehicle family.")
        elif existing.product_id != product.id:
            in_use = CartItemBuild.objects.filter(choice=existing).exists()
            reason = "It is already in a basket." if in_use else "Its product is already set."
            plan.error(location, f"The product for {row['slug']} cannot be changed. {reason}")
        else:
            _compare_choice(existing, row, plan)
        choice_rows.append((row, existing, product))

    resolved_bindings = []
    for index, row in bindings:
        location = f"option_bindings[{index}]"
        group, option = _resolve_binding_option(row, location, plan)
        if group is None:
            continue
        if not group.active or not option.active:
            plan.error(location, "The option group or option is inactive.")
            continue
        if option.group_id != group.id:
            plan.error(location, "The option is not in the specified group.")
            continue
        if row["dimension"] == BuilderOptionBinding.WHEELBASE and row["wheelbase"] not in known_codes:
            plan.error(location, f"Wheelbase {row['wheelbase']} is not on this family.")
        if row["dimension"] == BuilderOptionBinding.ROOF and row["roof_variant"] not in known_roofs:
            plan.error(location, f"Roof variant {row['roof_variant']} is not on this family.")
        owned = any(item[2] is not None and item[2].id == group.product_id for item in choice_rows)
        if not owned and not BuilderChoice.objects.filter(family__slug=family_data["slug"], product_id=group.product_id).exists():
            plan.error(location, "The option's product is not a choice in this family.")
        resolved_bindings.append((row, group, option))

    if plan.errors:
        return plan
    _contradictions(family, resolved_bindings, plan)
    if plan.errors:
        return plan

    plan.resolved = {
        "family": family,
        "family_data": family_data,
        "wheelbases": wheelbases,
        "roofs": roofs,
        "choices": choice_rows,
        "bindings": resolved_bindings,
    }
    _membership_preview(plan)
    return plan


def _persist(resolved):
    family = resolved["family"]
    data = resolved["family_data"]
    if family is None:
        family = VehicleFamily(
            slug=data["slug"],
            name=data["name"],
            make=data["make"],
            model=data["model"],
            year_from=data["year_from"],
            year_to=data["year_to"],
            display_order=data.get("display_order", 0),
            published=False,
        )
        family.full_clean()
        family.save()
    elif _assign(family, data, _APPLIED_FAMILY):
        family.full_clean()
        family.save()
    for row in resolved["wheelbases"]:
        _save_named(VehicleWheelbase, {"family": family, "code": row["code"]}, row, ("label", "display_order"))
    for row in resolved["roofs"]:
        _save_named(VehicleRoofVariant, {"family": family, "slug": row["slug"]}, row, ("label", "display_order"))
    choices = {}
    for row, existing, product in sorted(resolved["choices"], key=lambda item: item[0]["slug"]):
        if existing is None:
            choice = BuilderChoice(
                family=family,
                slug=row["slug"],
                product=product,
                mounting_area=row["mounting_area"],
                illustration_key=row["illustration_key"],
                display_order=row.get("display_order", 0),
                published=False,
            )
            choice.full_clean()
            choice.save()
        else:
            choice = BuilderChoice.objects.select_for_update().get(pk=existing.pk)
            if _assign(choice, row, ("mounting_area", "illustration_key", "display_order")):
                choice.full_clean()
                choice.save()
        choices[choice.slug] = (choice, row)
    for choice, row in choices.values():
        if "wheelbases" in row:
            _sync_members(choice.wheelbases, VehicleWheelbase.objects.filter(family=family, code__in=row["wheelbases"]), "code", row["wheelbases"])
        if "roof_variants" in row:
            _sync_members(choice.roof_variants, VehicleRoofVariant.objects.filter(family=family, slug__in=row["roof_variants"]), "slug", row["roof_variants"])
        if "prerequisites" in row:
            _sync_prerequisites(choice, row["prerequisites"])
        if "exclusions" in row:
            _sync_exclusions(choice, row["exclusions"])
    for row, group, option in resolved["bindings"]:
        _save_binding(family, row, group, option)


def _save_named(model, lookup, row, fields):
    current = model.objects.filter(**lookup).first()
    if current is None:
        current = model(**lookup)
        for field in fields:
            if field in row:
                setattr(current, field, row[field])
        current.full_clean()
        current.save()
        return
    if _assign(current, row, fields):
        current.full_clean()
        current.save()


def _sync_members(relation, queryset, field, wanted_keys):
    current = set(relation.values_list(field, flat=True))
    if current == set(wanted_keys):
        return
    relation.set(list(queryset.order_by(field)))


def _save_binding(family, row, group, option):
    dimension = row["dimension"]
    wheelbase = None
    roof = None
    if dimension == BuilderOptionBinding.WHEELBASE:
        wheelbase = VehicleWheelbase.objects.get(family=family, code=row["wheelbase"])
        existing = BuilderOptionBinding.objects.filter(
            family=family,
            dimension=dimension,
            option_group=group,
            wheelbase=wheelbase,
        ).first()
    elif dimension == BuilderOptionBinding.ROOF:
        roof = VehicleRoofVariant.objects.get(family=family, slug=row["roof_variant"])
        existing = BuilderOptionBinding.objects.filter(
            family=family,
            dimension=dimension,
            option_group=group,
            roof_variant=roof,
        ).first()
    else:
        existing = BuilderOptionBinding.objects.filter(
            family=family,
            dimension=dimension,
            option_group=group,
        ).first()
    if existing is None:
        binding = BuilderOptionBinding(
            family=family,
            dimension=dimension,
            wheelbase=wheelbase,
            roof_variant=roof,
            option_group=group,
            option=option,
        )
    elif existing.option_id == option.id:
        return
    else:
        binding = existing
        binding.option = option
    binding.full_clean()
    binding.save()


def _sync_prerequisites(choice, groups):
    wanted = {}
    for group in groups:
        for slug in group["choice_slugs"]:
            wanted[slug] = group["group"]
    existing = {row.required_choice.slug: row for row in choice.prerequisites.select_related("required_choice")}
    for slug, row in existing.items():
        if slug not in wanted:
            row.delete()
    for slug, group_name in sorted(wanted.items()):
        required = BuilderChoice.objects.get(slug=slug)
        row = existing.get(slug)
        if row is None:
            created = BuilderPrerequisite(choice=choice, required_choice=required, group=group_name)
            created.full_clean()
            created.save()
        elif row.group != group_name:
            row.group = group_name
            row.full_clean()
            row.save()


def _sync_exclusions(choice, slugs):
    existing = {row.other_choice.slug: row for row in choice.exclusions.select_related("other_choice")}
    wanted = set(slugs)
    for slug, row in existing.items():
        if slug not in wanted:
            row.delete()
    for slug in sorted(wanted - set(existing)):
        created = BuilderExclusion(choice=choice, other_choice=BuilderChoice.objects.get(slug=slug))
        created.full_clean()
        created.save()


def _membership_preview(plan):
    resolved = plan.resolved
    family = resolved["family"]
    for row, existing, _product in resolved["choices"]:
        if existing is None:
            if row.get("wheelbases"):
                plan.membership(f"choice {row['slug']} wheelbases add " + ", ".join(row["wheelbases"]))
            if row.get("roof_variants"):
                plan.membership(f"choice {row['slug']} roofs add " + ", ".join(row["roof_variants"]))
            if row.get("prerequisites"):
                plan.membership(f"choice {row['slug']} prerequisites add " + ", ".join(_prerequisite_tokens(row)))
            if row.get("exclusions"):
                plan.membership(f"choice {row['slug']} exclusions add " + ", ".join(row["exclusions"]))
            continue
        if "wheelbases" in row:
            _membership_line(plan, existing.wheelbases.values_list("code", flat=True), row["wheelbases"], f"choice {row['slug']} wheelbases")
        if "roof_variants" in row:
            _membership_line(plan, existing.roof_variants.values_list("slug", flat=True), row["roof_variants"], f"choice {row['slug']} roofs")
        if "prerequisites" in row:
            current = [f"{item.group}:{item.required_choice.slug}" for item in existing.prerequisites.select_related("required_choice")]
            _membership_line(plan, current, _prerequisite_tokens(row), f"choice {row['slug']} prerequisites")
        if "exclusions" in row:
            _membership_line(plan, existing.exclusions.values_list("other_choice__slug", flat=True), row["exclusions"], f"choice {row['slug']} exclusions")
    for row, group, option in resolved["bindings"]:
        label = _binding_label(row, group, option)
        existing = _existing_binding(family, row, group) if family is not None else None
        if existing is None:
            plan.create(f"option binding {label}")
        elif existing.option_id != option.id:
            plan.update(f"option binding {label}")
        else:
            plan.unchanged(f"option binding {label}")


def _prerequisite_tokens(row):
    return [f"{group['group']}:{slug}" for group in row["prerequisites"] for slug in group["choice_slugs"]]


def _existing_binding(family, row, group):
    query = BuilderOptionBinding.objects.filter(family=family, dimension=row["dimension"], option_group=group)
    if row["dimension"] == BuilderOptionBinding.WHEELBASE:
        query = query.filter(wheelbase__code=row["wheelbase"], wheelbase__family=family)
    elif row["dimension"] == BuilderOptionBinding.ROOF:
        query = query.filter(roof_variant__slug=row["roof_variant"], roof_variant__family=family)
    return query.first()


def _contradictions(family, resolved_bindings, plan):
    by_group = {}
    if family is not None:
        for binding in BuilderOptionBinding.objects.filter(family=family).only("option_group_id", "dimension"):
            by_group.setdefault(binding.option_group_id, set()).add(binding.dimension)
    file_groups = {}
    labels = {}
    for row, group, _option in resolved_bindings:
        file_groups.setdefault(group.id, set()).add(row["dimension"])
        labels[group.id] = f"{group.product.slug} {group.name}"
    for group_id, dimensions in file_groups.items():
        combined = set(by_group.get(group_id, set())) | dimensions
        if len(combined) > 1:
            plan.error("option_bindings", f"{labels[group_id]} cannot be bound to more than one dimension.")


def _compare_family(family, data, plan):
    changes = [field for field in _APPLIED_FAMILY if field in data and getattr(family, field) != data[field]]
    if changes:
        plan.update(f"family {family.slug} " + ", ".join(changes))
    else:
        plan.unchanged(f"family {family.slug}")
    if "published" in data and data["published"] != family.published:
        plan.note(f"family {family.slug} publication is not imported")


def _compare_named(current, row, label, fields, plan):
    if current is None:
        plan.create(label)
        return
    changes = [field for field in fields if field in row and getattr(current, field) != row[field]]
    if changes:
        plan.update(f"{label} " + ", ".join(changes))
    else:
        plan.unchanged(label)


def _compare_choice(choice, row, plan):
    changes = [
        field
        for field in ("mounting_area", "illustration_key", "display_order")
        if field in row and getattr(choice, field) != row[field]
    ]
    if changes:
        plan.update(f"choice {choice.slug} " + ", ".join(changes))
    else:
        plan.unchanged(f"choice {choice.slug}")
    if "published" in row and row["published"] != choice.published:
        plan.note(f"choice {choice.slug} publication is not imported")


def _membership_line(plan, current, desired, label):
    current_set = set(current)
    desired_set = set(desired)
    if current_set == desired_set:
        plan.unchanged(label)
        return
    text = label
    added = sorted(desired_set - current_set)
    removed = sorted(current_set - desired_set)
    if added:
        text += " add " + ", ".join(added)
    if removed:
        text += " remove " + ", ".join(removed)
    plan.membership(text)


def _choice_export(choice, family, external):
    groups = {}
    for row in choice.prerequisites.all():
        groups.setdefault(row.group, []).append(row.required_choice.slug)
        if row.required_choice.family_id != family.id:
            external.append((row.required_choice.family.slug, row.required_choice.slug))
    exclusions = []
    for row in choice.exclusions.all():
        exclusions.append(row.other_choice.slug)
        if row.other_choice.family_id != family.id:
            external.append((row.other_choice.family.slug, row.other_choice.slug))
    _assert_product_selector(choice.product, f"choices[{choice.slug}].product")
    return {
        "display_order": choice.display_order,
        "exclusions": sorted(exclusions),
        "illustration_key": choice.illustration_key,
        "mounting_area": choice.mounting_area,
        "prerequisites": [
            {"choice_slugs": sorted(slugs), "group": group}
            for group, slugs in sorted(groups.items())
        ],
        "product": {"slug": choice.product.slug},
        "published": choice.published,
        "roof_variants": sorted(roof.slug for roof in choice.roof_variants.all()),
        "slug": choice.slug,
        "wheelbases": sorted(wheelbase.code for wheelbase in choice.wheelbases.all()),
    }


def _binding_export(binding):
    option = binding.option
    _assert_product_selector(option.group.product, "option_bindings")
    _assert_group_selector(option.group)
    selector = {
        "group": option.group.name,
        "name": option.name,
        "product": {"slug": option.group.product.slug},
    }
    others = list(option.group.options.filter(name=option.name).exclude(pk=option.pk))
    if others:
        sku = option.sku or ""
        if not sku or any((item.sku or "") == sku for item in others):
            raise MappingRejected(
                _error_plan(
                    "option_bindings",
                    f"Option {option.name} on {option.group.product.slug} is ambiguous.",
                )
            )
        selector["sku"] = sku
    return {
        "dimension": binding.dimension,
        "option": selector,
        "option_group": {
            "name": binding.option_group.name,
            "product": {"slug": binding.option_group.product.slug},
        },
        "roof_variant": binding.roof_variant.slug if binding.roof_variant_id else None,
        "wheelbase": binding.wheelbase.code if binding.wheelbase_id else None,
    }


def _catalogue_reference(choices, bindings):
    products = {}
    for choice in choices:
        products[choice.product_id] = choice.product
    for binding in bindings:
        products[binding.option.group.product_id] = binding.option.group.product
    rows = []
    for product in sorted(products.values(), key=lambda item: (item.slug, item.pk)):
        groups = []
        for group in ProductOptionGroup.objects.filter(product=product).order_by("display_order", "id"):
            groups.append(
                {
                    "name": group.name,
                    "options": [
                        {"name": option.name, "sku": option.sku or ""}
                        for option in group.options.all().order_by("display_order", "id")
                    ],
                }
            )
        rows.append({"groups": groups, "slug": product.slug})
    return {
        "importable": False,
        "note": "Selectors already in the target catalogue. Not applied by the importer.",
        "products": rows,
    }


def _unique_external(pairs):
    return [{"choice_slug": slug, "family_slug": family} for family, slug in sorted(set(pairs))]


def _binding_sort(row):
    option = row["option"]
    return (
        row["dimension"],
        option["product"]["slug"],
        option["group"],
        row["wheelbase"] or "",
        row["roof_variant"] or "",
        option["name"],
        option.get("sku") or "",
    )


def _binding_label(row, group, option):
    context = row["wheelbase"] or row["roof_variant"] or "vehicle"
    return f"{row['dimension']} {group.product.slug} {group.name} {context} {option.name}"


def _records(rows, location, fields, identity, identity_max, label_max, plan):
    if not isinstance(rows, list):
        plan.error(location, "This section must be a list.")
        return []
    parsed = []
    for index, row in enumerate(rows):
        where = f"{location}[{index}]"
        key = row.get(identity) if isinstance(row, dict) else None
        if (
            not isinstance(row, dict)
            or set(row) - fields
            or not isinstance(key, str)
            or not _KEY.fullmatch(key)
            or len(key) > identity_max
        ):
            plan.error(where, "The record identity or fields are not valid.")
            continue
        label = row.get("label")
        if not isinstance(label, str) or not label.strip() or len(label) > label_max:
            plan.error(where, "A label is required.")
            continue
        if "display_order" in row and not _order(row["display_order"], where, plan):
            continue
        parsed.append(row)
    return parsed


def _choice_records(rows, plan):
    if not isinstance(rows, list):
        plan.error("choices", "Choices must be a list.")
        return []
    parsed = []
    for index, row in enumerate(rows):
        where = f"choices[{index}]"
        slug = row.get("slug") if isinstance(row, dict) else None
        if not isinstance(row, dict) or set(row) - _CHOICE_FIELDS or not isinstance(slug, str) or not _KEY.fullmatch(slug):
            plan.error(where, "The choice identity or fields are not valid.")
            continue
        failed = False
        if row.get("mounting_area") not in _MOUNTING:
            plan.error(where, "The mounting area is not valid.")
            failed = True
        illustration = row.get("illustration_key")
        if not isinstance(illustration, str) or not _KEY.fullmatch(illustration):
            plan.error(where, "The illustration key is not valid.")
            failed = True
        if not isinstance(row.get("product"), dict):
            plan.error(where, "A product selector is required.")
            failed = True
        if "display_order" in row and not _order(row["display_order"], where, plan):
            failed = True
        if not _optional_bool(row, "published", where, plan):
            failed = True
        for key in _MEMBERSHIP_KEYS:
            if key not in row:
                continue
            if key == "prerequisites":
                row["prerequisites"] = _prerequisite_groups(row["prerequisites"], where, plan)
            else:
                row[key] = _key_list(row[key], f"{where}.{key}", plan)
        if failed or plan.errors:
            continue
        parsed.append(row)
    return parsed


def _binding_records(rows, plan):
    if not isinstance(rows, list):
        plan.error("option_bindings", "Option bindings must be a list.")
        return []
    parsed = []
    for index, row in enumerate(rows):
        where = f"option_bindings[{index}]"
        if not isinstance(row, dict) or set(row) - _BINDING_FIELDS:
            plan.error(where, "The binding fields are not valid.")
            continue
        dimension = row.get("dimension")
        if dimension not in {BuilderOptionBinding.VEHICLE, BuilderOptionBinding.WHEELBASE, BuilderOptionBinding.ROOF}:
            plan.error(where, "Dimension must be vehicle, wheelbase, or roof.")
            continue
        wheelbase = row.get("wheelbase")
        roof = row.get("roof_variant")
        failed = False
        if dimension == BuilderOptionBinding.VEHICLE and (wheelbase is not None or roof is not None):
            plan.error(where, "A vehicle binding has no wheelbase or roof height.")
            failed = True
        elif dimension == BuilderOptionBinding.WHEELBASE and (
            not isinstance(wheelbase, str) or not _KEY.fullmatch(wheelbase) or len(wheelbase) > 20 or roof is not None
        ):
            plan.error(where, "A wheelbase binding needs that family's wheelbase code.")
            failed = True
        elif dimension == BuilderOptionBinding.ROOF and (
            not isinstance(roof, str) or not _KEY.fullmatch(roof) or len(roof) > 40 or wheelbase is not None
        ):
            plan.error(where, "A roof binding needs that family's roof height.")
            failed = True
        if not isinstance(row.get("option_group"), dict) or not isinstance(row.get("option"), dict):
            plan.error(where, "The option group and option selectors are required.")
            failed = True
        if not failed:
            parsed.append((index, row))
    return parsed


def _prerequisite_groups(rows, where, plan):
    if not isinstance(rows, list):
        plan.error(f"{where}.prerequisites", "Prerequisites must be a list of groups.")
        return []
    parsed = []
    seen = set()
    for index, row in enumerate(rows):
        location = f"{where}.prerequisites[{index}]"
        group = row.get("group") if isinstance(row, dict) else None
        if (
            not isinstance(row, dict)
            or set(row) != {"group", "choice_slugs"}
            or not isinstance(group, str)
            or not _KEY.fullmatch(group)
            or len(group) > 40
        ):
            plan.error(location, "A prerequisite group needs a group name and choice slugs.")
            continue
        slugs = _key_list(row.get("choice_slugs"), f"{location}.choice_slugs", plan)
        if not slugs:
            plan.error(location, "A prerequisite group needs at least one choice.")
            continue
        for slug in slugs:
            if slug in seen:
                plan.error(location, f"{slug} is already required in another group.")
            seen.add(slug)
        parsed.append({"group": group, "choice_slugs": slugs})
    return parsed


def _validate_links(row, location, file_slugs, plan):
    for group in row.get("prerequisites", []):
        for slug in group["choice_slugs"]:
            if slug == row["slug"]:
                plan.error(location, "A choice cannot require itself.")
            elif slug not in file_slugs and not BuilderChoice.objects.filter(slug=slug).exists():
                plan.error(location, f"Required choice {slug} does not exist.")
    for slug in row.get("exclusions", []):
        if slug == row["slug"]:
            plan.error(location, "A choice cannot exclude itself.")
        elif slug not in file_slugs and not BuilderChoice.objects.filter(slug=slug).exists():
            plan.error(location, f"Excluded choice {slug} does not exist.")


def _resolve_product(selector, location, plan):
    if not isinstance(selector, dict) or set(selector) != {"slug"} or not isinstance(selector.get("slug"), str):
        plan.error(location, "The product selector must be a slug.")
        return None
    matches = list(Product.objects.filter(slug=selector["slug"]).order_by("id"))
    if not matches:
        plan.error(location, f"No product with slug {selector['slug']}.")
        return None
    if len(matches) != 1:
        plan.error(location, f"Product slug {selector['slug']} matches more than one product.")
        return None
    return matches[0]


def _resolve_binding_option(row, location, plan):
    group_selector = row.get("option_group")
    option_selector = row.get("option")
    if not isinstance(group_selector, dict) or not isinstance(option_selector, dict):
        plan.error(location, "The option selectors are not valid.")
        return None, None
    product = _resolve_product(group_selector.get("product"), f"{location}.option_group", plan)
    option_product = _resolve_product(option_selector.get("product"), f"{location}.option", plan)
    if product is None or option_product is None:
        return None, None
    if product.id != option_product.id:
        plan.error(location, "The option belongs to a different product.")
        return None, None
    group_name = group_selector.get("name")
    if group_name != option_selector.get("group") or not isinstance(group_name, str) or not group_name.strip():
        plan.error(location, "The option group name does not match the option selector.")
        return None, None
    if set(group_selector) - {"product", "name"}:
        plan.error(location, "The option group selector has an unsupported field.")
        return None, None
    groups = list(product.option_groups.filter(name=group_name).order_by("id"))
    if not groups:
        plan.error(location, f"No option group {group_name} on {product.slug}.")
        return None, None
    if len(groups) != 1:
        plan.error(location, f"Option group {group_name} on {product.slug} is ambiguous.")
        return None, None
    group = groups[0]
    name = option_selector.get("name")
    if not isinstance(name, str) or not name.strip():
        plan.error(location, "The option name is required.")
        return None, None
    options = list(group.options.filter(name=name).order_by("id"))
    allowed = {"product", "group", "name"}
    sku = option_selector.get("sku")
    if "sku" in option_selector:
        if not isinstance(sku, str):
            plan.error(location, "The option SKU must be text.")
            return None, None
        allowed.add("sku")
        options = [option for option in options if (option.sku or "") == sku]
    if set(option_selector) - allowed:
        plan.error(location, "The option selector has an unsupported field.")
        return None, None
    if not options:
        plan.error(location, f"No option {name} in {group_name} on {product.slug}.")
        return None, None
    if len(options) != 1:
        plan.error(location, f"Option {name} in {group_name} on {product.slug} is ambiguous.")
        return None, None
    return group, options[0]


def _assert_product_selector(product, location):
    if Product.objects.filter(slug=product.slug).exclude(pk=product.pk).exists():
        raise MappingRejected(_error_plan(location, f"Product slug {product.slug} is ambiguous."))


def _assert_group_selector(group):
    if ProductOptionGroup.objects.filter(product_id=group.product_id, name=group.name).exclude(pk=group.pk).exists():
        raise MappingRejected(
            _error_plan("option_bindings", f"Option group {group.name} on {group.product.slug} is ambiguous.")
        )


def _duplicate(rows, field, location, plan):
    seen = set()
    for row in rows:
        if row[field] in seen:
            plan.error(location, f"Duplicate {field} {row[field]}.")
        seen.add(row[field])


def _duplicate_bindings(rows, plan):
    seen = set()
    for _index, row in rows:
        identity = (
            row["dimension"],
            json.dumps(row.get("option_group"), sort_keys=True),
            row.get("wheelbase"),
            row.get("roof_variant"),
        )
        if identity in seen:
            plan.error("option_bindings", "The file repeats a binding for the same group and context.")
        seen.add(identity)


def _key_list(values, location, plan):
    if not isinstance(values, list):
        plan.error(location, "This value must be a list of keys.")
        return []
    parsed = []
    for value in values:
        if not isinstance(value, str) or not _KEY.fullmatch(value):
            plan.error(location, "A list entry is not a valid key.")
            continue
        if value in parsed:
            plan.error(location, f"Duplicate key {value}.")
            continue
        parsed.append(value)
    return parsed


def _years(data, plan):
    start = data.get("year_from")
    end = data.get("year_to")
    if isinstance(start, bool) or isinstance(end, bool) or not isinstance(start, int) or not isinstance(end, int):
        plan.error("family", "Years must be whole numbers.")
        return False
    if start > end:
        plan.error("family", "The first year cannot be after the last year.")
        return False
    return True


def _order(value, location, plan):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        plan.error(location, "Display order must be a whole number.")
        return False
    return True


def _optional_bool(data, field, location, plan):
    if field not in data:
        return True
    if not isinstance(data[field], bool):
        plan.error(location, f"{field} must be true or false.")
        return False
    return True


def _assign(instance, data, fields):
    changed = False
    for field in fields:
        if field in data and getattr(instance, field) != data[field]:
            setattr(instance, field, data[field])
            changed = True
    return changed


def _error_plan(location, message):
    plan = Plan()
    plan.error(location, message)
    return plan
