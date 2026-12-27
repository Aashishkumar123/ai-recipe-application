import secrets

from django.contrib.auth.backends import BaseBackend
from django.contrib.auth import get_user_model
from django.db.models import F
from .models import EmailOTP


UserModel = get_user_model()


class EmailOTPBackend(BaseBackend):
    """Authenticate using email and a one-time code stored in EmailOTP.

    Expected credentials: {'email': 'user@example.com', 'otp': '123456'}

    Only the newest code for the address counts, and it allows EmailOTP.MAX_ATTEMPTS tries.
    Each try is claimed with one conditional UPDATE before the code is compared, so guesses
    sent in parallel can't get past the limit. The account is created here, on the first
    right code, never when a code is merely asked for.
    """

    def authenticate(self, request, email=None, otp=None, **kwargs):
        if email is None or otp is None:
            return None
        email = EmailOTP.normalise(email)

        current = EmailOTP.current_for(email)
        if current is None:
            return None
        live = EmailOTP.objects.filter(pk=current.pk, is_used=False)
        if not live.filter(attempts__lt=EmailOTP.MAX_ATTEMPTS).update(attempts=F('attempts') + 1):
            return None

        if not secrets.compare_digest(current.code, str(otp)):
            live.filter(attempts__gte=EmailOTP.MAX_ATTEMPTS).update(is_used=True)
            return None
        # The is_used filter makes sure a code can only sign in once
        if not live.update(is_used=True):
            return None
        user = UserModel.objects.filter(email__iexact=email).first()
        if user is None:
            user, _ = UserModel.objects.get_or_create(email=email)
        return user

    def get_user(self, user_id):
        try:
            return UserModel.objects.get(pk=user_id)
        except UserModel.DoesNotExist:
            return None
