"""Public builder catalogue, quote, and one-shot basket transfer."""

from django.views.decorators.debug import sensitive_variables
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from cart.exceptions import CartOptionError
from cart.guest_access import GuestAccessError
from cart.http_access import GuestCartMissing
from cart.views import _prepare_guest_budget
from orders.access import parse_idempotency_key
from orders.exceptions import OrderCreationError

from .catalogue import published_catalogue
from .exceptions import BuilderError
from .selection import parse_selection, price_selection
from .transfer import BuildIdempotencyConflict, add_reviewed_build


def _finish(response):
    response["Cache-Control"] = "no-store"
    return response


def _builder_error(exc):
    body = {"success": False, "code": exc.code, "error": exc.message}
    if getattr(exc, "invalid", None):
        body["invalid"] = exc.invalid
    code = getattr(exc, "status", status.HTTP_400_BAD_REQUEST)
    return _finish(Response(body, status=code))


def _option_error(exc):
    return _finish(
        Response(
            {"success": False, "code": exc.code, "error": exc.error},
            status=exc.http_status,
        )
    )


@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
def builder_catalogue(request):
    return Response(published_catalogue())


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def builder_quote(request):
    try:
        selection = parse_selection(request.data, require_token=False)
        priced = price_selection(selection)
    except BuilderError as exc:
        return _builder_error(exc)
    except CartOptionError as exc:
        return _option_error(exc)
    return _finish(Response(priced.quote()))


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
@sensitive_variables()
def add_build(request):
    _token, blocked = _prepare_guest_budget(request)
    if blocked is not None:
        return blocked
    try:
        key = parse_idempotency_key(request.headers.get("Idempotency-Key"))
        outcome, replayed = add_reviewed_build(
            raw_token=_token,
            idempotency_key=key,
            payload=request.data,
        )
    except BuildIdempotencyConflict as exc:
        return _finish(
            Response(
                {"success": False, "code": exc.code, "error": exc.message},
                status=status.HTTP_409_CONFLICT,
            )
        )
    except OrderCreationError as exc:
        return _finish(
            Response(
                {"success": False, "code": exc.code, "error": exc.message},
                status=status.HTTP_400_BAD_REQUEST,
            )
        )
    except BuilderError as exc:
        return _builder_error(exc)
    except CartOptionError as exc:
        return _option_error(exc)
    except (GuestAccessError, GuestCartMissing):
        from cart.views import _access_denied

        return _access_denied()
    code = status.HTTP_200_OK if replayed else status.HTTP_201_CREATED
    return _finish(Response(outcome, status=code))
