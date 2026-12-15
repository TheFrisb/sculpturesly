from django.apps import AppConfig
from django.core.checks import register


class MailerConfig(AppConfig):
    name = "mailer"

    def ready(self) -> None:
        from mailer.checks import check_email_backend, check_postmark_token

        register(check_postmark_token)
        register(check_email_backend)
