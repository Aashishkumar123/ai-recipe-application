# Deploying Recipe Chef on AWS EC2

One Ubuntu server runs everything: **nginx** (web server) → **gunicorn** (the Django app) → **PostgreSQL** (database), plus a daily job for notifications and chat auto-delete. `setup.sh` installs and configures all of it.

Time: about 20 minutes. Cost: roughly **$15–20/month** for a `t3.small` with a fixed IP (or within the free tier for the first year on `t3.micro`).

---

## 1. Launch the server (AWS Console)

**EC2 → Instances → Launch instances**

| Setting | Value |
|---|---|
| Name | `recipe-chef` |
| Image (AMI) | **Ubuntu Server 24.04 LTS** |
| Instance type | **t3.small** (2 GB). `t3.micro` (1 GB, free tier) works for light use. |
| Key pair | **Create new key pair** → name `recipe-chef`, type RSA, `.pem` → it downloads. Keep it safe. |
| Network → Security group | **Create security group**, allowing: **SSH** from **My IP**, **HTTP** from **Anywhere**, **HTTPS** from **Anywhere** |
| Storage | **20 GB** gp3 |

Click **Launch instance**.

## 2. Give it a fixed address (Elastic IP)

**EC2 → Elastic IPs → Allocate Elastic IP address → Allocate**, then **Actions → Associate Elastic IP address** → pick the `recipe-chef` instance → **Associate**.

Note the IP (e.g. `3.110.5.7`) — it's your app's address. Do this **before** step 4: the setup script writes this IP into the settings.

## 3. Upload your settings (on your Mac)

Your `.env` holds the API keys and email settings, and never goes into git. Copy it to the server:

```bash
cd ~/Desktop/ai_recipe_generator
chmod 400 ~/Downloads/recipe-chef.pem
scp -i ~/Downloads/recipe-chef.pem .env ubuntu@YOUR_IP:/tmp/recipe-chef.env
```

Make sure the email settings in it are real SMTP settings (`EMAIL_BACKEND=…smtp…`, host, user, password): sign-in codes are sent by email. The script sets `DEBUG`, `SECRET_KEY`, `ALLOWED_HOSTS`, `SITE_URL` and `DATABASE_URL` for production itself. See `deploy/env.production.example` for the full list.

## 4. Run the setup (on the server)

```bash
ssh -i ~/Downloads/recipe-chef.pem ubuntu@YOUR_IP
curl -fsSL https://raw.githubusercontent.com/Aashishkumar123/ai-recipe-application/master/deploy/setup.sh | sudo bash
```

It ends with `Recipe Chef is live: http://YOUR_IP/chat/`. Then make yourself an admin (unlimited plan, Django admin at `/admin/`):

```bash
sudo -u recipechef -H bash -c 'cd /srv/recipe-chef/app && .venv/bin/python manage.py createsuperuser'
```

## 5. Deploying updates

Push to GitHub as usual, then on the server:

```bash
sudo bash /srv/recipe-chef/app/deploy/update.sh
```

It pulls, installs dependencies, migrates, collects static files and restarts — a few seconds of downtime.

---

## Day to day

| Task | Command (on the server) |
|---|---|
| App logs (live) | `sudo journalctl -u recipe-chef -f` |
| App's own log files | `ls /srv/recipe-chef/app/logs/` |
| Restart the app | `sudo systemctl restart recipe-chef` |
| Change a setting | `sudo -u recipechef nano /srv/recipe-chef/app/.env` then restart |
| Daily jobs (08:00 UTC) | `systemctl list-timers recipe-chef-jobs` · run now: `sudo systemctl start recipe-chef-jobs` |
| Database backups | nightly at 03:30 to `/var/backups/recipe-chef/` (kept 14 days) |
| Restore a backup | `sudo -u postgres pg_restore -c -d recipechef /var/backups/recipe-chef/DATE.dump` |

Backups live on the same disk. For safety against losing the server, also turn on **EC2 → Elastic Block Store → Lifecycle Manager** snapshots of the volume.

## Running on an IP without HTTPS

The app works at `http://YOUR_IP`, but browsers limit some features on plain HTTP, and traffic (including sign-in codes) isn't encrypted:

- **Google / Apple sign-in** — need an HTTPS address for their redirect URLs. Email sign-in works.
- **Install as an app (PWA) and offline lists** — need HTTPS.
- **Voice input** (microphone) — needs HTTPS.
- **Copy link** buttons fall back to selecting the text.
- **Stripe** live-mode webhooks need HTTPS.

## Adding a domain and HTTPS later

1. At your domain registrar, add an **A record** pointing to the Elastic IP (e.g. `recipechef.example.com`). Wait until `dig +short recipechef.example.com` prints the IP.
2. On the server, give nginx the domain name (certbot looks for a `server_name` that matches; the default `_` doesn't), then get the certificate:
   ```bash
   sudo sed -i 's/server_name _;/server_name recipechef.example.com;/' /etc/nginx/sites-available/recipe-chef
   sudo nginx -t && sudo systemctl reload nginx
   sudo apt install -y certbot python3-certbot-nginx
   sudo certbot --nginx -d recipechef.example.com --redirect
   ```
   Do this in one go: until certbot has marked the file as its own, `update.sh` replaces it with `deploy/nginx.conf`.
3. In `/srv/recipe-chef/app/.env`:
   ```
   ALLOWED_HOSTS=recipechef.example.com,YOUR_IP,localhost
   SITE_URL=https://recipechef.example.com
   CSRF_TRUSTED_ORIGINS=https://recipechef.example.com
   HTTPS=true
   ```
   then `sudo systemctl restart recipe-chef`. `HTTPS=true` turns on secure-only cookies, HSTS (30 days) and the http → https redirect; `python manage.py check --deploy` should then report no issues.
4. **Google sign-in** (Google Cloud Console → APIs & Services → Credentials → your OAuth client, type *Web application*):
   - Authorized JavaScript origins: `https://recipechef.example.com`
   - Authorized redirect URIs: `https://recipechef.example.com/auth/google/callback/` (the app builds this from `SITE_URL`)
   - Put the client's ID and secret in `.env` as `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` and restart. If the consent screen is in *Testing*, only listed test users can sign in; publish it for everyone.
5. **Apple sign-in** (needs a paid Apple Developer account; developer.apple.com → Certificates, Identifiers & Profiles):
   - **Identifiers → App IDs**: an App ID with *Sign in with Apple* ticked (any bundle ID, e.g. `site.recipechef.app`).
   - **Identifiers → Services IDs**: a new one (e.g. `site.recipechef.signin`), tick *Sign in with Apple* → Configure: primary App ID above, domain `recipechef.example.com`, return URL `https://recipechef.example.com/auth/apple/callback/`.
   - **Keys**: a new key with *Sign in with Apple* (linked to that App ID); download the `.p8` (only once) and note its Key ID. Your Team ID is at the top right of the developer site.
   - Copy the key to the server (`/srv/recipe-chef/apple_key.p8`, owned by `recipechef`, mode 600) and set in `.env`: `APPLE_CLIENT_ID=<Services ID>`, `APPLE_TEAM_ID=<Team ID>`, `APPLE_KEY_ID=<Key ID>`, `APPLE_PRIVATE_KEY=/srv/recipe-chef/apple_key.p8`, then restart. The "Continue with Apple" button appears by itself.
6. **Stripe**: point the live webhook at `https://recipechef.example.com/billing/webhook/`.
7. Turn the HTTP rule in the security group down only if nothing else needs it: port 80 must stay open for the redirect and for certificate renewals.

Certificates renew automatically. `update.sh` leaves the certbot-managed nginx config alone.

## Troubleshooting

- **502 Bad Gateway** — the app isn't running: `sudo journalctl -u recipe-chef -n 50`.
- **400 Bad Request** — the address isn't in `ALLOWED_HOSTS` in `.env`.
- **Sign-in code never arrives** — check the email settings in `.env`; codes are also written to the app log.
- **Server unreachable** — check the security group allows HTTP (80) from anywhere and that the Elastic IP is associated.
