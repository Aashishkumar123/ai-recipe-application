from django.conf import settings
from django.core.mail import send_mail
from django.tasks import task
from django.utils import translation


@task
def email_users(email, otp, lang="en"):
    """The sign-in / passcode-reset code, in the language of the page that asked for it."""
    from ui.i18n import gettext as _t

    with translation.override(lang or "en"):
        send_mail(
            subject=_t("Your Recipe Chef verification code"),
            message="\n\n".join([
                _t("Hi,"),
                _t("Your verification code is: {code}", code=otp),
                _t("This code expires in 5 minutes. If you didn't request this, you can ignore this email."),
                "— Recipe Chef",
            ]),
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[email],
            fail_silently=False,
        )
