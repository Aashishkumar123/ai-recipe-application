import threading
import time
from unittest.mock import patch

from django.tasks import task
from django.test import SimpleTestCase

from config.tasks import ThreadPoolBackend

done = threading.Event()
seen = {}


@task
def slow_job(value):
    time.sleep(0.2)
    seen["value"] = value
    seen["thread"] = threading.current_thread().name
    done.set()


@task
def broken_job():
    done.set()
    raise RuntimeError("mail server down")


class ThreadPoolBackendTests(SimpleTestCase):
    def setUp(self):
        done.clear()
        seen.clear()
        self.backend = ThreadPoolBackend("default", {"OPTIONS": {"MAX_WORKERS": 2}})

    def test_enqueue_returns_before_the_task_finishes(self):
        start = time.monotonic()
        self.backend.enqueue(slow_job, ["hi"], {})
        self.assertLess(time.monotonic() - start, 0.1)
        self.assertTrue(done.wait(2))
        self.assertEqual(seen["value"], "hi")
        self.assertTrue(seen["thread"].startswith("task"))

    def test_failures_are_logged_not_raised(self):
        with patch("config.tasks.logger") as log:
            self.backend.enqueue(broken_job, [], {})
            self.assertTrue(done.wait(2))
            self.backend._pool.shutdown(wait=True)
        log.error.assert_called_once()
        self.assertIn("mail server down", log.error.call_args.args[-1])
