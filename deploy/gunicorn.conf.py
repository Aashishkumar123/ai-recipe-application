# gunicorn settings for production (started by deploy/recipe-chef.service)
import multiprocessing
import os

bind = os.environ.get("GUNICORN_BIND", "127.0.0.1:8000")   # nginx proxies to this (Docker: 0.0.0.0:8000)
# Threads, not just processes: recipes stream for up to a minute over SSE, and a thread
# waiting on the AI is cheap. 2–3 processes × 8 threads suits a 1–2 GB instance.
workers = min(3, multiprocessing.cpu_count() * 2 + 1)
worker_class = "gthread"
threads = 8
timeout = 180                                  # long AI answers
graceful_timeout = 30
max_requests = 1000                            # recycle workers now and then
max_requests_jitter = 100
accesslog = "-"                                # to journald
errorlog = "-"
forwarded_allow_ips = os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1")
