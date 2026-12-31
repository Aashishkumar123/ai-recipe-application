"""Sign in with Apple: login → Apple's form_post callback → same-site finish. Apple's servers are mocked."""
import json
import time
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from django.test import TestCase, override_settings

from . import views
from .models import User

_EC_KEY = ec.generate_private_key(ec.SECP256R1()).private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
_APPLE_SIGNING_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)

APPLE = dict(APPLE_SIGNIN_ENABLED=True, APPLE_CLIENT_ID="site.recipechef.signin", APPLE_TEAM_ID="ABCDE12345",
             APPLE_KEY_ID="KEY1234567", APPLE_PRIVATE_KEY=_EC_KEY,
             APPLE_REDIRECT_URI="http://testserver/auth/apple/callback/")


def _id_token(nonce, email="cook@privaterelay.appleid.com", aud="site.recipechef.signin", verified="true", key=None):
    now = int(time.time())
    claims = {"iss": "https://appleid.apple.com", "aud": aud, "sub": "001234.abcd", "iat": now, "exp": now + 600,
              "nonce": nonce, "email": email, "email_verified": verified}
    return jwt.encode(claims, key or _APPLE_SIGNING_KEY, algorithm="RS256")


@override_settings(**APPLE)
class AppleSignInTests(TestCase):
    def start(self):
        response = self.client.get("/auth/apple/login/")
        self.assertEqual(response.status_code, 302)
        params = parse_qs(urlparse(response["Location"]).query)
        self.assertEqual(params["client_id"], ["site.recipechef.signin"])
        self.assertEqual(params["response_mode"], ["form_post"])
        return params["state"][0], params["nonce"][0]

    def callback(self, state, token, extra=None):
        jwk = MagicMock(key=_APPLE_SIGNING_KEY.public_key())
        token_res = MagicMock(status_code=200, json=lambda: {"id_token": token})
        with patch.object(views.httpx, "post", return_value=token_res) as post, \
             patch.object(views._apple_jwks, "get_signing_key_from_jwt", return_value=jwk):
            response = self.client.post("/auth/apple/callback/", {"code": "c0de", "state": state, **(extra or {})})
        return response, post

    def finish(self, response):
        self.assertTrue(response["Location"].startswith("/auth/apple/finish/?t="))
        return self.client.get(response["Location"])

    def test_new_user_signs_in_with_name(self):
        state, nonce = self.start()
        user_field = json.dumps({"name": {"firstName": "Ada", "lastName": "Cook"}})
        response, post = self.callback(state, _id_token(nonce), {"user": user_field})
        # client_secret is an ES256 JWT for our team and Services ID
        secret = post.call_args.kwargs["data"]["client_secret"]
        self.assertEqual(jwt.get_unverified_header(secret)["kid"], "KEY1234567")
        self.assertEqual(jwt.decode(secret, options={"verify_signature": False})["sub"], "site.recipechef.signin")
        done = self.finish(response)
        self.assertRedirects(done, "/chat/", fetch_redirect_response=False)
        user = User.objects.get(email="cook@privaterelay.appleid.com")
        self.assertEqual(user.name, "Ada Cook")
        self.assertEqual(int(self.client.session["_auth_user_id"]), user.pk)
        self.assertEqual(self.client.session["auth_method"], "apple")

    def test_existing_account_matched_case_insensitively(self):
        user = User.objects.create_user(email="cook@example.com", name="Existing")
        state, nonce = self.start()
        response, _ = self.callback(state, _id_token(nonce, email="Cook@Example.com"))
        self.finish(response)
        self.assertEqual(int(self.client.session["_auth_user_id"]), user.pk)
        self.assertEqual(User.objects.filter(email__iexact="cook@example.com").count(), 1)

    def test_signin_keeps_the_existing_session(self):
        session = self.client.session
        session["referral_code"] = "FRIEND"
        session.save()
        state, nonce = self.start()
        response, _ = self.callback(state, _id_token(nonce))
        self.finish(response)
        self.assertIn("_auth_user_id", self.client.session)
        self.assertEqual(self.client.session.get("referral_code"), "FRIEND")   # e.g. a referral survives

    def test_wrong_state_is_refused(self):
        _, nonce = self.start()
        response, post = self.callback("forged", _id_token(nonce))
        self.assertRedirects(response, "/chat/", fetch_redirect_response=False)
        post.assert_not_called()
        self.assertFalse(User.objects.exists())

    def test_wrong_nonce_audience_signature_or_unverified_email_is_refused(self):
        other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        for bad in (lambda n: _id_token("other"), lambda n: _id_token(n, aud="someone.else"),
                    lambda n: _id_token(n, key=other_key), lambda n: _id_token(n, verified="false")):
            state, nonce = self.start()
            response, _ = self.callback(state, bad(nonce))
            self.assertRedirects(response, "/chat/", fetch_redirect_response=False)
        self.assertFalse(User.objects.exists())

    def test_finish_ticket_only_works_in_the_starting_browser(self):
        state, nonce = self.start()
        response, _ = self.callback(state, _id_token(nonce))
        stranger = self.client_class()
        stranger.get(response["Location"])
        self.assertNotIn("_auth_user_id", stranger.session)

    def test_callback_does_not_need_the_session_cookie(self):
        # Apple's cross-site POST doesn't carry the Lax session cookie; only the apple_oauth one
        state, nonce = self.start()
        self.client.cookies.pop("sessionid", None)
        response, _ = self.callback(state, _id_token(nonce))
        self.finish(response)
        self.assertIn("_auth_user_id", self.client.session)


class AppleSignInOffTests(TestCase):
    @override_settings(APPLE_SIGNIN_ENABLED=False)
    def test_hidden_until_configured(self):
        self.assertRedirects(self.client.get("/auth/apple/login/"), "/chat/", fetch_redirect_response=False)
        page = self.client.get("/chat/")
        self.assertNotContains(page, "Continue with Apple")
        self.assertContains(page, "Continue with Google")

    @override_settings(**APPLE)
    def test_button_is_live_when_configured(self):
        page = self.client.get("/chat/")
        self.assertContains(page, 'href="/auth/apple/login/"')
