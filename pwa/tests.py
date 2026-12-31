from django.test import Client, TestCase
from django.urls import reverse

from authentication.models import User


class PwaEndpointTests(TestCase):
    def test_manifest(self):
        response = self.client.get(reverse("pwa_manifest"))
        self.assertEqual(response["Content-Type"], "application/manifest+json")
        data = response.json()
        self.assertEqual(data["start_url"], "/chat/")
        self.assertEqual(data["display"], "standalone")
        purposes = {icon["purpose"] for icon in data["icons"]}
        self.assertEqual(purposes, {"any", "maskable"})
        self.assertTrue(all(icon["src"].startswith("/static/icons/") for icon in data["icons"]))

    def test_service_worker_served_from_root_with_versioned_caches(self):
        response = self.client.get("/sw.js")
        self.assertEqual(response["Content-Type"], "application/javascript")
        self.assertEqual(response["Service-Worker-Allowed"], "/")
        self.assertEqual(response["Cache-Control"], "no-cache")
        body = response.content.decode()
        self.assertRegex(body, r'const VERSION = "[0-9a-f]{12}";')
        self.assertIn('const PRECACHE = ["/offline/", "/static/icons/icon-192.png?v=', body)
        self.assertNotIn("{{", body)

    def test_offline_page(self):
        response = self.client.get(reverse("pwa_offline"))
        self.assertContains(response, "You're offline")


class PwaHeadTests(TestCase):
    def test_pages_link_manifest_and_register_worker(self):
        user = User.objects.create_user(email="pwa@example.com")
        client = Client()
        for url in ["/", "/chat/"]:
            response = client.get(url, follow=True)   # "/" redirects to the chat page
            self.assertContains(response, 'rel="manifest" href="/manifest.webmanifest"')
            self.assertContains(response, "pwa.js")
            self.assertContains(response, 'data-signed-in="0"')
        client.force_login(user)
        response = client.get("/chat/")
        self.assertContains(response, 'data-signed-in="1"')
        self.assertContains(response, 'id="pwa-install-btn"')
        self.assertContains(response, "apple-touch-icon.png")


class FaviconTests(TestCase):
    def test_root_favicon_redirects_to_the_static_icon(self):
        response = Client().get("/favicon.ico")
        self.assertEqual(response.status_code, 301)
        self.assertTrue(response["Location"].endswith("/static/icons/favicon.ico"))
