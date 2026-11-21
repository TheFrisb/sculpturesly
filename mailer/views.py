import logging

from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from mailer.providers import get_email_provider
from mailer.providers.base import EmailWebhookError
from mailer.services import record_delivery_notice
from newsletter.services import remove_subscriber

logger = logging.getLogger(__name__)


@csrf_exempt
@require_POST
def webhook(request: HttpRequest) -> HttpResponse:
    """Receive a bounce or spam complaint from the email provider.

    The request is trusted only once the provider finds its secret. The email is
    marked, and when the provider stopped sending to its address, the address
    leaves the newsletter list.

    Returns:
        200 for a webhook with the secret, also one that changes nothing; 400
        when the secret is missing or wrong or the body cannot be read.
    """
    try:
        notice = get_email_provider().parse_webhook(
            payload=request.body, headers=request.headers
        )
    except EmailWebhookError as exc:
        logger.warning("Email webhook refused: %s", exc)
        return HttpResponseBadRequest()
    if notice is not None:
        email = record_delivery_notice(notice=notice)
        if email is not None and notice.is_address_lost:
            remove_subscriber(email=email.to)
    return HttpResponse()
