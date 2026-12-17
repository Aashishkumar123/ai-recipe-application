#!/usr/bin/env bash
# Deploy the latest code from GitHub:  sudo bash /srv/recipe-chef/app/deploy/update.sh
set -euo pipefail
APP_DIR="/srv/recipe-chef/app"
as_app() { sudo -u recipechef -H bash -c "cd '$APP_DIR' && $*"; }
[[ $EUID -eq 0 ]] || { echo "Run with sudo."; exit 1; }

as_app "git pull --ff-only"
as_app "uv sync --frozen --no-dev"
as_app ".venv/bin/python manage.py migrate --noinput"
as_app ".venv/bin/python manage.py collectstatic --noinput -v 0"
# Pick up changes to the service / nginx files too
cp "$APP_DIR/deploy/recipe-chef.service" "$APP_DIR/deploy/recipe-chef-jobs.service" "$APP_DIR/deploy/recipe-chef-jobs.timer" /etc/systemd/system/
# Once certbot has added HTTPS to the nginx site, leave it alone (copying would drop the certificate)
grep -q "managed by Certbot" /etc/nginx/sites-available/recipe-chef 2>/dev/null \
    || cp "$APP_DIR/deploy/nginx.conf" /etc/nginx/sites-available/recipe-chef
systemctl daemon-reload
systemctl restart recipe-chef.service
nginx -t -q && systemctl reload nginx
echo "Updated to $(as_app 'git log --oneline -1')"
