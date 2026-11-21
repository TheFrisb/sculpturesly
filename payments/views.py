import logging

from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from payments.providers import get_payment_provider
from payments.providers.base import WebhookSignatureError
from payments.services import record_webhook

logger = logging.getLogger(__name__)


@csrf_exempt
@require_POST
def webhook(request: HttpRequest) -> HttpResponse:
    """Receive a webhook from the payment provider.

    The request is trusted only once its signature verifies. The event is then
    stored and its processing queued, so the provider gets its answer at once.

    Returns:
        200 for a verified event, also one received before; 400 when the
        signature is missing or wrong.
    """
    try:
        notice = get_payment_provider().parse_webhook(
            payload=request.body, headers=request.headers
        )
    except WebhookSignatureError as exc:
        logger.warning("Payment webhook refused: %s", exc)
        return HttpResponseBadRequest()
    record_webhook(notice=notice)
    return HttpResponse()
