#!/usr/bin/env bash
# One-time setup of Recipe Chef on a fresh Ubuntu 24.04 EC2 instance. Safe to run again.
#
#   1. (on your Mac)  scp -i KEY.pem .env ubuntu@SERVER_IP:/tmp/recipe-chef.env     ← your API keys
#   2. (on the server) curl -fsSL https://raw.githubusercontent.com/Aashishkumar123/ai-recipe-application/master/deploy/setup.sh | sudo bash
#
# Installs nginx, PostgreSQL and uv, puts the app in /srv/recipe-chef/app (run as user "recipechef"),
# creates the database, writes production settings into .env, and starts everything.
set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/Aashishkumar123/ai-recipe-application.git}"
BRANCH="${BRANCH:-master}"
APP_USER="recipechef"
HOME_DIR="/srv/recipe-chef"
APP_DIR="$HOME_DIR/app"
DB_NAME="recipechef"
ENV_FILE="$APP_DIR/.env"
UPLOADED_ENV="/tmp/recipe-chef.env"

say()  { printf '\n\033[1;35m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m!!  %s\033[0m\n' "$*"; }
as_app() { sudo -u "$APP_USER" -H bash -c "cd '$APP_DIR' && $*"; }

# Everything runs inside main(), which bash reads completely before starting. When this script
# is piped in (curl … | sudo bash), commands that read input (package installers) would
# otherwise swallow the rest of the script and it would stop silently half-way.
main() {
[[ $EUID -eq 0 ]] || { echo "Run with sudo."; exit 1; }

# ── Server address (attach the Elastic IP before running this) ──
TOKEN=$(curl -s -m 3 -X PUT http://169.254.169.254/latest/api/token -H "X-aws-ec2-metadata-token-ttl-seconds: 60" || true)
PUBLIC_IP=$(curl -s -m 3 -H "X-aws-ec2-metadata-token: $TOKEN" http://169.254.169.254/latest/meta-data/public-ipv4 || true)
[[ -n "$PUBLIC_IP" ]] || PUBLIC_IP=$(curl -s -m 5 https://checkip.amazonaws.com | tr -d '[:space:]')
say "Setting up Recipe Chef for http://$PUBLIC_IP"

# ── Swap: small instances need it for installs and spikes ──
if ! swapon --show | grep -q .; then
    say "Adding 2 GB swap"
    fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile
    grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

say "Installing packages (nginx, PostgreSQL, git)"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq </dev/null
apt-get install -y -qq nginx postgresql git curl ca-certificates unattended-upgrades </dev/null >/dev/null
systemctl enable --now postgresql nginx >/dev/null

if ! command -v uv >/dev/null; then
    say "Installing uv"
    curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh >/dev/null
fi

# ── App user and code ──
id "$APP_USER" >/dev/null 2>&1 || useradd --system --create-home --home-dir "$HOME_DIR" --shell /bin/bash "$APP_USER"
chmod 755 "$HOME_DIR"
if [[ -d "$APP_DIR/.git" ]]; then
    say "Updating code"
    sudo -u "$APP_USER" -H git -C "$APP_DIR" pull --ff-only
else
    say "Downloading code"
    sudo -u "$APP_USER" -H git clone --branch "$BRANCH" "$REPO_URL" "$APP_DIR"
fi

# ── Settings (.env) ──
say "Writing production settings"
if [[ -f "$UPLOADED_ENV" ]]; then
    cp "$UPLOADED_ENV" "$ENV_FILE" && rm -f "$UPLOADED_ENV"
    echo "Using the .env you uploaded"
elif [[ ! -f "$ENV_FILE" ]]; then
    cp "$APP_DIR/deploy/env.production.example" "$ENV_FILE"
    warn "No .env uploaded — fill in your API keys in $ENV_FILE afterwards"
fi
# ── Database: create it, or (re)set the password when .env doesn't have it yet ──
say "Preparing PostgreSQL"
DB_PASSWORD=""
if ! grep -q '^DATABASE_URL=postgres' "$ENV_FILE"; then
    DB_PASSWORD=$(python3 -c 'import secrets; print(secrets.token_hex(24))')
    if sudo -u postgres psql -tAc "SELECT 1 FROM pg_roles WHERE rolname='$APP_USER'" | grep -q 1; then
        sudo -u postgres psql -qc "ALTER ROLE $APP_USER WITH LOGIN PASSWORD '$DB_PASSWORD'"
    else
        sudo -u postgres psql -qc "CREATE ROLE $APP_USER LOGIN PASSWORD '$DB_PASSWORD'"
    fi
fi
sudo -u postgres psql -tAc "SELECT 1 FROM pg_database WHERE datname='$DB_NAME'" | grep -q 1 \
    || sudo -u postgres createdb -O "$APP_USER" "$DB_NAME"

# Set production values; keeps an existing SECRET_KEY and database password when re-run
DB_PASSWORD="$DB_PASSWORD" PUBLIC_IP="$PUBLIC_IP" DB_NAME="$DB_NAME" APP_USER="$APP_USER" python3 - "$ENV_FILE" <<'PY'
import os, re, secrets, sys
path = sys.argv[1]
lines = open(path).read().splitlines()
current = dict(l.split("=", 1) for l in lines if "=" in l and not l.lstrip().startswith("#"))
ip = os.environ["PUBLIC_IP"]
values = {
    "DEBUG": "False",
    "ALLOWED_HOSTS": f"{ip},localhost,127.0.0.1",
    "SITE_URL": f"http://{ip}",
}
key = current.get("SECRET_KEY", "")
if not key or key.startswith("django-insecure"):
    values["SECRET_KEY"] = secrets.token_urlsafe(50)
if os.environ["DB_PASSWORD"]:
    values["DATABASE_URL"] = f"postgres://{os.environ['APP_USER']}:{os.environ['DB_PASSWORD']}@localhost:5432/{os.environ['DB_NAME']}"
for k, v in values.items():
    pattern = re.compile(rf"^{re.escape(k)}=.*$")
    for i, line in enumerate(lines):
        if pattern.match(line):
            lines[i] = f"{k}={v}"
            break
    else:
        lines.append(f"{k}={v}")
open(path, "w").write("\n".join(lines) + "\n")
PY
chown "$APP_USER:$APP_USER" "$ENV_FILE" && chmod 600 "$ENV_FILE"

# ── Python environment, database tables, static files ──
say "Installing Python dependencies (first run takes a few minutes)"
as_app "uv sync --frozen --no-dev"
mkdir -p "$APP_DIR/media/avatars" "$APP_DIR/logs"
[[ -f "$APP_DIR/media/avatars/default.png" ]] || cp "$APP_DIR/deploy/default-avatar.png" "$APP_DIR/media/avatars/default.png"
chown -R "$APP_USER:$APP_USER" "$APP_DIR/media" "$APP_DIR/logs"
chmod 755 "$APP_DIR" "$APP_DIR/media"
say "Setting up database tables"
as_app ".venv/bin/python manage.py migrate --noinput"
as_app ".venv/bin/python manage.py collectstatic --noinput -v 0"

# ── Services ──
say "Starting services"
cp "$APP_DIR/deploy/recipe-chef.service" "$APP_DIR/deploy/recipe-chef-jobs.service" "$APP_DIR/deploy/recipe-chef-jobs.timer" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now recipe-chef.service recipe-chef-jobs.timer >/dev/null
systemctl restart recipe-chef.service

grep -q "managed by Certbot" /etc/nginx/sites-available/recipe-chef 2>/dev/null \
    || cp "$APP_DIR/deploy/nginx.conf" /etc/nginx/sites-available/recipe-chef
ln -sf /etc/nginx/sites-available/recipe-chef /etc/nginx/sites-enabled/recipe-chef
rm -f /etc/nginx/sites-enabled/default
nginx -t -q && systemctl reload nginx

# ── Nightly database backup (kept 14 days) ──
install -d -o postgres -g postgres -m 700 /var/backups/recipe-chef
cat > /etc/cron.d/recipe-chef-backup <<CRON
30 3 * * * postgres pg_dump -Fc $DB_NAME > /var/backups/recipe-chef/\$(date +\%F).dump && find /var/backups/recipe-chef -name '*.dump' -mtime +14 -delete
CRON

# ── Check it answers ──
sleep 2
if curl -fs -o /dev/null -H "Host: $PUBLIC_IP" http://127.0.0.1/chat/; then
    say "Recipe Chef is live: http://$PUBLIC_IP/chat/"
else
    warn "The app didn't answer yet — see: sudo journalctl -u recipe-chef -n 50"
fi
cat <<NEXT

Next steps
  • Make yourself an admin:   sudo -u $APP_USER -H bash -c 'cd $APP_DIR && .venv/bin/python manage.py createsuperuser'
  • Edit settings:            sudo -u $APP_USER nano $ENV_FILE   then   sudo systemctl restart recipe-chef
  • Deploy new code later:    sudo bash $APP_DIR/deploy/update.sh
  • Logs:                     sudo journalctl -u recipe-chef -f
NEXT
}

main "$@" </dev/null
