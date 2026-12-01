"""Add one reviewed build to the owning guest's basket, once per key."""

from django.db import IntegrityError, transaction

from cart.guest_access import get_guest_session
from cart.http_access import resolve_guest_cart
from cart.operations import add_product_to_cart
from orders.access import parse_idempotency_key
from orders.exceptions import OrderCreationError

from .exceptions import BuilderError
from .models import BuildAdditionAttempt, CartFitting, CartItemBuild
from .selection import parse_selection, price_selection, request_hash_for


ATTEMPT_CONSTRAINT = "build_addition_guest_key_uniq"
_VEHICLE_CONFLICT = (
    "This basket is already for a different vehicle. "
    "Remove the builder items before adding this one."
)


class BuildIdempotencyConflict(OrderCreationError):
    def __init__(self):
        super().__init__(
            "IDEMPOTENCY_CONFLICT",
            "This submission does not match the original request.",
        )


def add_reviewed_build(*, raw_token, idempotency_key, payload):
    """Validate, add every line, and record the outcome in one transaction.

    A committed matching key returns that outcome and does not add again,
    including after the order flow has cleared the basket lines.
    """
    selection = parse_selection(payload, require_token=True)
    digest = request_hash_for(selection)
    key = parse_idempotency_key(idempotency_key)
    try:
        with transaction.atomic():
            session = get_guest_session(raw_token=raw_token, for_update=True)
            existing = (
                BuildAdditionAttempt.objects.select_for_update()
                .filter(guest_session=session, idempotency_key=key)
                .first()
            )
            if existing is not None:
                return _recorded(existing, digest), True
            cart = resolve_guest_cart(
                raw_token=raw_token,
                asserted_cart_id=None,
                for_update=True,
            )
            existing_choices = [
                link.choice
                for link in CartItemBuild.objects.filter(cart_item__cart=cart).select_related(
                    "choice__product",
                    "choice__family",
                )
            ]
            priced = price_selection(selection, existing_choices=existing_choices)
            _require_same_vehicle(cart, priced)
            for line in priced.lines:
                item, _created = add_product_to_cart(
                    cart=cart,
                    product=line["choice"].product,
                    quantity=line["quantity"],
                    raw_options=[option.id for option in line["resolved"]],
                )
                CartItemBuild.objects.update_or_create(
                    cart_item=item,
                    defaults={"choice": line["choice"]},
                )
            CartFitting.objects.update_or_create(
                cart=cart,
                defaults={
                    "family": priced.family,
                    "wheelbase": priced.wheelbase,
                    "roof_variant": priced.roof,
                },
            )
            outcome = priced.outcome()
            BuildAdditionAttempt.objects.create(
                guest_session=session,
                idempotency_key=key,
                request_hash=digest,
                outcome=outcome,
            )
            return outcome, False
    except IntegrityError as exc:
        if not _is_attempt_conflict(exc):
            raise
    return _replay(raw_token, key, digest), True


def _require_same_vehicle(cart, priced):
    if not CartItemBuild.objects.filter(cart_item__cart=cart).exists():
        return
    fitting = CartFitting.objects.filter(cart=cart).first()
    if fitting is None:
        return
    same = (
        fitting.family_id == priced.family.id
        and fitting.wheelbase_id == priced.wheelbase.id
        and fitting.roof_variant_id == (priced.roof.id if priced.roof is not None else None)
    )
    if not same:
        raise BuilderError("BUILD_VEHICLE_CONFLICT", _VEHICLE_CONFLICT, status=409)


def _recorded(attempt, digest):
    if attempt.request_hash != digest:
        raise BuildIdempotencyConflict()
    return attempt.outcome


def _replay(raw_token, key, digest):
    with transaction.atomic():
        session = get_guest_session(raw_token=raw_token, for_update=True)
        attempt = BuildAdditionAttempt.objects.select_for_update().get(
            guest_session=session,
            idempotency_key=key,
        )
        return _recorded(attempt, digest)


def _is_attempt_conflict(exc):
    cause = getattr(exc, "__cause__", None)
    diag = getattr(cause, "diag", None) if cause is not None else None
    sqlstate = getattr(cause, "pgcode", None) if cause is not None else None
    if not sqlstate and cause is not None:
        sqlstate = getattr(cause, "sqlstate", None)
    if not sqlstate and diag is not None:
        sqlstate = getattr(diag, "sqlstate", None)
    constraint = getattr(diag, "constraint_name", None) if diag is not None else None
    if sqlstate == "23505" and constraint == ATTEMPT_CONSTRAINT:
        return True
    message = str(exc)
    marker = "UNIQUE constraint failed: "
    if marker not in message:
        return False
    detail = message.split(marker, 1)[1].strip()
    return detail == (
        "builder_buildadditionattempt.guest_session_id, "
        "builder_buildadditionattempt.idempotency_key"
    )
