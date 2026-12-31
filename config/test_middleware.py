import json

from django.test import Client, TestCase

from authentication.models import User


class JsonBodyMiddlewareTests(TestCase):
    """config.middleware.JsonBodyMiddleware: views get a JSON object, or the client gets a clean 400."""

    def setUp(self):
        self.client = Client()
        self.client.force_login(User.objects.create_user(email="json@example.com"))

    def post(self, body, content_type="application/json"):
        return self.client.post("/auth/api/set-theme/", data=body, content_type=content_type)

    def test_bad_json_and_non_objects_get_400_not_500(self):
        for body in (b"not json", b"[]", b"null", b'"dark"', b"5", b"\xff\xfe"):
            response = self.post(body)
            self.assertEqual(response.status_code, 400, body)
            self.assertIn("error", response.json())

    def test_empty_body_is_an_empty_object(self):
        self.assertEqual(self.post(b"").status_code, 200)
        self.assertEqual(self.post(b"", content_type="").status_code, 200)

    def test_objects_pass_through(self):
        self.assertEqual(self.post(json.dumps({"theme": "dark"})).status_code, 200)
        self.assertEqual(self.client.session["theme"], "dark")

    def test_wrong_value_types_dont_crash(self):
        self.assertEqual(self.client.post("/chat/api/rename-chat/", data={"chat_id": "nope", "title": 5},
                                          content_type="application/json").status_code, 404)
        self.assertEqual(self.client.post("/auth/api/notifications/mark-read/", data={"id": ["x"]},
                                          content_type="application/json").status_code, 200)
