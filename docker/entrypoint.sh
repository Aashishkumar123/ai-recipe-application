#!/usr/bin/env bash
# Container entrypoint.
#   web   (default) apply migrations, then serve with gunicorn
#   jobs  run the daily jobs (notifications, chat auto-delete) once a day, forever
#   anything else is run as-is, e.g. `docker compose run --rm web python manage.py createsuperuser`
set -euo pipefail

case "${1:-web}" in
    web)
        python manage.py migrate --noinput
        exec gunicorn -c deploy/gunicorn.conf.py config.wsgi:application
        ;;
    jobs)
        # Each job is safe to repeat: send_notifications only sends each kind once a week per user
        while true; do
            python manage.py send_notifications || echo "send_notifications failed" >&2
            python manage.py purge_expired_chats || echo "purge_expired_chats failed" >&2
            sleep "${JOBS_INTERVAL_SECONDS:-86400}"
        done
        ;;
    *)
        exec "$@"
        ;;
esac
