# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
# Install dependencies
uv sync

# Run development server
uv run python manage.py runserver

# Apply migrations
uv run python manage.py migrate

# Open Django shell
uv run python manage.py shell

# Lint
uv run ruff check .
uv run ruff format .
```

## Tailwind CSS

Tailwind uses the standalone CLI binary (`./tailwindcss`) — no Node.js required.

```bash
# One-off build (minified) — always use this path
./tailwindcss -i static/src/input.css -o static/output.css --minify

# Watch mode during development
./tailwindcss -i static/src/input.css -o static/output.css --watch
```

- Source: `static/src/input.css` (plain CSS + `@apply` directives + `@source` directives scanning `templates/` and `static/*.js`)
- Output: `static/output.css` — this is the file Django actually serves (`STATICFILES_DIRS = [BASE_DIR / 'static']`)
- **Always rebuild after editing `input.css`**; the compiled file is committed
- The `tailwindcss` binary is gitignored — re-download for macOS arm64 from the latest GitHub release

## Environment

Requires a `.env` file at the project root:

```
MISTRAL_API_KEY=<your_key>
MISTRAL_MODEL=mistral-large-latest
```

`config/settings.py` raises `KeyError` at startup if either is missing.

**Model picker (chat input):** the Azure OpenAI deployment is always the default. The other providers' models show as "Coming soon" (greyed, can't be picked or sent) until `OTHER_MODELS_ENABLED=true` is set in `.env`; after that, adding any of these keys to `.env` makes that provider's models selectable: `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GOOGLE_API_KEY`, `MISTRAL_API_KEY`. Model lists live in `ai_recipe_app/llm_models.py`; override one without a code change with e.g. `OPENAI_MODELS=gpt-6.2-sol=GPT-6.2 Sol,gpt-6-luna=GPT-6 Luna`. Claude is called through the official Anthropic SDK (`ai_recipe_app/providers/claude.py`); the others through LangChain. Only the main recipe chat uses the picked model — step tips, shopping-list helpers and notifications stay on the default.

**Subscriptions (Stripe):** billing is off until `STRIPE_SECRET_KEY` is set — until then everyone gets every feature. Plus and Pro also show as "Coming soon" on `/billing/` (dimmed cards, checkout returns 403, no plan step in the welcome setup) until `PAID_PLANS_ENABLED=true`. While it's off there's no trial either: the Free plan is just "Free" (10 recipes a day, no end date, no countdown, limit message without an upgrade link). To sell plans: create two recurring products (Plus, Pro) with a monthly and a yearly price each in Stripe, then set `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_PRICE_PLUS_MONTHLY`, `STRIPE_PRICE_PLUS_YEARLY`, `STRIPE_PRICE_PRO_MONTHLY`, `STRIPE_PRICE_PRO_YEARLY`. Point a Stripe webhook at `/billing/webhook/` with events `checkout.session.completed`, `customer.subscription.created`, `customer.subscription.updated`, `customer.subscription.deleted`, `invoice.payment_failed` (locally: `stripe listen --forward-to localhost:8000/billing/webhook/`). Turn on the Customer Portal in the Stripe dashboard. The Free plan is a trial: `FREE_TRIAL_DAYS` (default 7) of 10 recipes a day from `User.trial_started_at`, then new recipes need Plus or Pro (saved data stays usable; paid, comped and admin accounts aren't on the trial). What each plan includes (models, daily limits, gated features) lives in `billing/plans.py`; model tiers in `ai_recipe_app/llm_models.py`. Admins can give anyone a plan for free via Django admin → Subscriptions → "Comp plan". **Referrals** (`billing/referrals.py`, page `/billing/invite/`, profile menu → Invite friends): everyone has a link `/invite/<code>/` (`ReferralCode`). Opening it signed out stores the code in the session and shows a banner on the chat page. On the friend's first sign-in (any method: a `user_logged_in` receiver in `billing/apps.py`; account under 24h old, no recipes yet, not staff, not self) a `Referral` row is made and the friend gets a month of Plus. The referrer earns theirs on the friend's first recipe (`qualify()` from `record_recipe`), up to `MAX_EARNED` (12). A month = `Subscription.reward_until` +30 days (stacks; `effective_plan` treats it as Plus, never lowering a paid plan). Someone already paying through Stripe gets the Plus monthly price as Stripe customer-balance credit instead (`services.credit_plus_month`), falling back to free Plus time if Stripe fails.

**Household sharing (Pro)** (`shopping/household.py` rules, `shopping/household_views.py` pages, `/household/`, profile menu → Household): someone with the `household` feature (Pro) starts a `Household` and shares `/household/join/<invite_code>/`; members (up to `MAX_MEMBERS` = 6, one household each via `HouseholdMember`) don't need Pro. The pantry is shared (`PantryItem.household`; joining merges your pantry in, adding up same-unit amounts). Lists are shared one at a time (`ShoppingList.household`): new lists start shared, older ones stay private until shared from the list's ⋯ menu; only the list's maker can delete it or make it private. **Always scope with `household.lists_for(user)` / `household.pantry_for(user)`** — never `filter(user=...)`. Leaving: your lists come back to you private, the pantry stays (the owner leaving hands over to the longest-standing member; account deletion calls `leave()` first because cascades are collected before `pre_delete`). While the owner isn't on Pro, sharing pauses for the others (they keep their own lists). Live updates: post_save/post_delete signals bump `Household.version`; the sidebar polls `GET /lists/api/sync/` every 4 s while the page is visible and reloads lists/pantry when it changes (no SSE — it would hold a gunicorn thread per tab). Use-it-up reminders for a shared pantry go to every member once.

**Signed-out visitors** get `ANON_FREE_MESSAGES` (default 1) chat messages per browser session and `ANON_FREE_MESSAGES_PER_IP` (default 3) per IP address per day (so clearing cookies doesn't reset it), then `/chat/api/message/` and the image endpoint return 401 `{signin: true}` and the page asks them to sign in (the typed message is kept in sessionStorage and restored after sign-in). New step tips cost an AI call, so signed-out visitors get `ANON_STEP_TIPS_PER_IP` (20) a day; saved tips are free. Chat messages are capped at `MAX_MESSAGE_CHARS` (2,000; the box has a maxlength and "Cook with my pantry" trims the list to fit), step tips at 1,000/200 characters, saved replies at 400k, and each history message sent back to the model at 8,000. The per-IP limits are off in tests unless `RATE_LIMITS=True` is overridden.

**Chat ⋯ menu** (`#chat-menu-dropdown` in `base.html`, handlers in `static/sidebar.js`): Pin, Rename, Archive, Lock, Copy link, Share, Delete. **Archive** (`Chat.is_archived`, `POST /chat/api/archive-chat/`) hides a chat from the sidebar (the context processor skips archived chats) and unpins it; Settings → Privacy lists archived chats with Unarchive / Delete, and sending a new message in one unarchives it. **Copy link** copies `/chat/public/<id>/` if the chat is shared, else the private `/chat/<id>/`. **Share** opens the chat page's Share dialog (`window.openShareFor` in `static/share.js`; from other pages it goes to `/chat/<id>/#share`). **Lock** (`Chat.is_locked`, rules in `ai_recipe_app/chat_lock.py`, endpoints in `chat_lock_views.py`, dialog `partials/chat_lock_modal.html` + `static/chat_lock.js` → `window.ChatLock`): one 4-digit passcode per user (`User.chat_passcode`, hashed; set on the first lock or in Settings). A locked chat renders `chat_locked.html` instead of its messages, and messages, rename, delete, saving replies and sharing return 423 until the passcode is entered; entering it opens every locked chat for 15 minutes in that session (`session["chat_unlock_until"]`), and locking any chat closes that again. 5 wrong passcodes per 15 minutes per account → 429. Forgotten passcode: a 6-digit code emailed to the account (session-stored hash, 60 s cooldown) sets a new one. Locking makes the chat private; locked chats are skipped by auto-delete, hidden from the integrations API / calendar feed, and exported without messages unless unlocked. **Use `chat_lock.blocked(chat, request)` in any new view that shows or changes a chat's messages.**

**Incognito** (a "temporary chat" in the code; signed-in only; the ghost "Incognito" switch in the chat header, or `/chat/?incognito=1` — `?temporary=1` still works): turning it on adds `body.incognito`, which hides the sidebar (and its mobile toggle) so the chat fills the window, and swaps the greeting for "You're incognito"; the switch then reads "Exit incognito". `POST /chat/api/message/` with `temporary: true` creates no `Chat`/`ChatMessage`, ignores `chat_id`, doesn't log the message text, and sends no `chat_id` back, so the page never pushes a URL, adds a sidebar row or calls save-bot-message. The page keeps the turns (`tempHistory` in `static/chat.js`) and sends them as `history: [{role, content}]`; `temporary_history()` in `ai_recipe_app/views.py` applies the same limits as stored history (last 10, 8,000 chars each). Usage limits still count, preferences still apply, and saving a recipe to the cookbook still works. New chat or leaving the page ends it.

**Long chats:** a chat page renders only its newest `CHAT_PAGE_SIZE` (20) messages (`templates/partials/chat_messages.html`, shared with `GET /chat/api/older-messages/?chat_id=&before=<message id>`, which returns the page before as HTML). `static/chat.js` loads earlier pages when `#older-messages` nears the top of the list and keeps the view in place; the header's message count and question menu come from `chat_total` / `chat_prompts`, so they cover unloaded messages too. Saved replies fetch their photos and videos only when scrolled near (`observeRecipeMedia`), and off-screen messages use `content-visibility: auto`. The model gets the newest 10 messages as history.

**Meal plan mode** ("Plan my week", or the 🗓️ mode in the + menu): chips under the message box (`#meal-plan-options`; days 3/5/7, meals incl. snacks, quick / high-protein / budget / vegetarian / use my pantry) build the request in `mealPlanRequest()` (`static/chat.js`; it always starts with the English "Meal plan:" and "Start on <today>"), and the typed text is extra notes. The reply is JSON (`prompt/recipe_system_prompt.py`): per meal `name`, `note`, `time` (min), `kcal`, optional `snack`, and `prep` tips; `title` in the user's language but `days[].day` always English weekday names (the calendar feed maps them to dates; `localWeekday()` shows them translated). `buildMealPlanHtml()` tags columns with `data-meal` so `mealPlanDays()` (shopping list) doesn't depend on the translated headers; older saved plans fall back to the English label.

**Today's menu** (empty chat, signed in; `ai_recipe_app/daily_meals.py`, prompt `prompt/daily_meals_prompt.py`): breakfast, lunch, snack and dinner ideas made once a day per person with the default model and stored in `DailyMeals` (one row per user and day). `GET /chat/api/todays-meals/?day=<visitor's date>` returns the day's set (made on first ask, or again if the language changed); `POST` is "New ideas" (`MAX_SHUFFLES` = 3 a day, then 429). The prompt gets the user's preferences, pantry (items going off soon first) and the last 7 days of menus and chat titles so nothing repeats; "Uses …" only lists items really in the pantry. Switching language translates the same menu (`DailyMeals.translations`: one short AI call per language, then instant) instead of making a new one; "New ideas" clears the translations. Tapping a dish (or its "or …" backup) sends it as a chat message. If it can't load, the fixed ideas chips show instead.

**Recipe PDFs** ("Download as PDF" on a recipe, `POST /chat/api/download-pdf/` with the bubble's HTML): `ai_recipe_app/recipe_pdf.py` reads the HTML into data (title, country, meta, description, ingredients with the units/servings shown on screen, pantry have/buy, steps, tips, nutrition, allergens, meal-plan tables; several recipes → one page each; videos, photos and buttons are skipped) and draws it with fpdf2. Fonts are the Noto files in `ai_recipe_app/fonts/` (static Regular/Bold, OFL): Noto Sans for Latin, Noto Sans Devanagari for Hindi and Noto Sans JP for Japanese, loaded only when the text needs them; text shaping needs `uharfbuzz`. Emoji are stripped (no emoji font). A new app language in another script needs its Noto font added there.

**Interface language** (`ui/` app): the language setting ("English", "Hindi", "Spanish", "French", "Japanese"; session + `User.language`, so new browsers, emails and notifications follow it) picks the whole interface as well as the AI's replies; switching reloads the page (the typed message is kept). `ui.middleware.InterfaceLanguageMiddleware` activates it per request (Django dates follow — use `|date:"DATE_FORMAT"` / `"MONTH_DAY_FORMAT"`, not English patterns). English text is the key; translations live in `ui/locale/<code>.json` (re-read when the file changes; missing ones fall back to English). Templates: `{% t "Save" %}`, `{% t "Hi {name}" name=x %}`, `{% tn n "{n} item" "{n} items" %}`, `{% th "… <a>link</a> …" href=url %}` (keeps simple markup), `{{ value|t }}` for labels from Python (builtins, no `{% load %}`). Scripts: `_t("Save")`, `_tn(n, "{n} item", "{n} items")` from `static/i18n.js` (catalog at `/i18n/<code>.js`, loaded in each page head); country names come from ISO codes via `data-region="IT"` (`Intl.DisplayNames`, codes from the recipe's flag). Python: `from ui.i18n import gettext as _t` (request language); cron/background code uses `translation.override(user_code(user))` (see `authentication/notify.py`; the OTP email task takes `lang`). Recipe labels stay English in the saved HTML and are shown translated by `localizeLabels()` in chat.js (English kept in `data-i18n`, so code that looks for a label uses `labelKey(el)`; add new labels to `RECIPE_LABELS`). **Adding text:** wrap it, run `manage.py ui_strings` to list what's untranslated, add it to all four JSON files; `ui/tests.py` fails while any string is missing or a translation drops a `{placeholder}` or tag.

**Privacy Policy / Terms of Service** (`/privacy/`, `/terms/`; views in `config/legal.py`, templates in `templates/legal/`, English only): linked from the sign-in box and Settings → Privacy. The operator's name and contact email come from `LEGAL_NAME` / `LEGAL_EMAIL` in `.env` (placeholders until set). They describe what the app really does with data (AI providers, Stripe, AWS Sydney, 30-day logs, 14-day backups, no trackers) — **update them and `UPDATED` in `config/legal.py` when that changes** (new provider, analytics, data kept longer, paid plans going live).

**Image to Recipe** (photo → recipe, chat + menu) shows as "Coming soon" and `/chat/api/image-recipe/` returns 403 until `IMAGE_TO_RECIPE_ENABLED=true` is set in `.env`.

**Sign in with Apple** (`apple_login` / `apple_callback` / `apple_finish` in `authentication/views.py`): the button is hidden until `APPLE_SIGNIN_ENABLED` (settings: `APPLE_CLIENT_ID` = Services ID, `APPLE_TEAM_ID` and `APPLE_KEY_ID` = 10-character IDs, `APPLE_PRIVATE_KEY` = path to the .p8 file or its text, all real-looking). Apple returns with a cross-site form POST that doesn't carry the Lax session cookie, so state + nonce ride in a signed SameSite=None `apple_oauth` cookie; the callback verifies the id_token against Apple's JWKS (signature, issuer, audience, nonce, verified email) and redirects to `/auth/apple/finish/?t=<signed ticket>`, which signs in inside the visitor's own session (only in the browser that started it). Return URL to register: `SITE_URL/auth/apple/callback/` (built in settings, not read from `.env`); Apple needs HTTPS, so it can't be tried on localhost.

Links in notification emails and the Google sign-in callback use `SITE_URL` (default `http://localhost:8000`) — set it to the public URL in production. `GOOGLE_REDIRECT_URI` is built in `config/settings.py` as `SITE_URL + /auth/google/callback/` (not read from `.env`); register that exact URL in Google Cloud Console.

### Scheduled jobs (cron, daily)

```bash
uv run python manage.py send_notifications   # weekly digest (Sundays), recipe suggestions, cooking tip, use-it-up reminders (daily), unsent announcements
uv run python manage.py purge_expired_chats  # chat history auto-delete
```

`send_notifications` only sends each kind once a week per user (`*_sent_at` fields on User), except use-it-up reminders: daily, once per pantry item and use-by date (`PantryItem.expiry_notified_on`). Shelf-life estimates live in `shopping/expiry.py`; `--kind`, `--user` and `--force` help when testing. Announcements are written in Django admin (Authentication → Announcements).

Email defaults to the Django console backend (OTP codes print to terminal). For real email, add to `.env`:

```
EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
EMAIL_HOST=...
EMAIL_HOST_USER=...
EMAIL_HOST_PASSWORD=...
DEFAULT_FROM_EMAIL=...
```

## Deployment (AWS EC2)

`deploy/` holds everything for a single Ubuntu 24.04 server: `setup.sh` (one-time: nginx, PostgreSQL, uv, systemd, nightly backups), `update.sh` (pull + migrate + restart), gunicorn/nginx/systemd configs, and `README.md` with the AWS Console steps. Production runs gunicorn (`gthread` workers — recipes stream over SSE) on 127.0.0.1:8000 behind nginx, app in `/srv/recipe-chef/app` as user `recipechef`, settings in its `.env`. `DEBUG=False` refuses to start with the development `SECRET_KEY`; `HTTPS=true` + `CSRF_TRUSTED_ORIGINS` once a domain is added (secure cookies, HSTS, http → https redirect; steps incl. certbot and Google/Apple redirect URLs in `deploy/README.md`).

## Docker

```bash
docker compose up -d --build                                    # → http://localhost:8080
docker compose run --rm web python manage.py createsuperuser    # any manage.py command
docker compose logs -f web
```

`docker-compose.yml` runs four services: `db` (PostgreSQL 17), `web` (gunicorn; applies migrations on start), `jobs` (runs `send_notifications` + `purge_expired_chats` once a day) and `nginx` (port `HTTP_PORT`, default 8080; serves `/media/` from the shared volume and proxies the rest). Static files are collected into the image at build time and served by whitenoise. Settings come from `.env` (API keys, email, Stripe; Azure OpenAI keys are required or the app won't boot). Compose overrides `DATABASE_URL` and uses `DOCKER_DEBUG` (default `False`) instead of `.env`'s `DEBUG`, and takes `SECRET_KEY` from `DOCKER_SECRET_KEY` in `.env` (required; the dev key is refused with DEBUG off). Also overridable: `POSTGRES_PASSWORD`, `ALLOWED_HOSTS`, `SITE_URL`. Data lives in the `pgdata`, `media` and `logs` volumes. `docker/entrypoint.sh` takes `web`, `jobs` or any command. The EC2 setup in `deploy/` doesn't use Docker; `deploy/gunicorn.conf.py` is shared and reads `GUNICORN_BIND` / `FORWARDED_ALLOW_IPS` (the image sets them).

## Architecture

### Django apps

**`ai_recipe_app`** — recipe chat feature  
**`authentication`** — custom user model, email OTP login, settings (General / Privacy / Account), avatar upload  
**`integrations`** — calendar feed, Todoist, webhooks, personal API token (`/integrations/`)  
**`shopping`** — shopping lists (sidebar "Lists" tab) and the persistent pantry (sidebar "Pantry" tab), both under `/lists/api/`; aisle grouping in `shopping/aisles.py`, quantity/name splitting in `shopping/pantry.py`, use-by estimates in `shopping/expiry.py`, "Cooked it" ingredient → pantry matching and unit maths in `shopping/usage.py`  
**`cookbook`** — saved recipes ("My Recipes", `/cookbook/`): HTML snapshots of recipe cards that outlive their chat. Collections ("Weeknight dinners") and public share links: `/r/<code>/` (one recipe), `/c/<code>/` (a collection) in `cookbook/public_urls.py`; `cookbook/sharing.py` sanitizes recipe HTML for public pages (`|safe_recipe` filter — use it anywhere other people see saved HTML) and draws the 1200×630 link-preview image (cached in `media/previews/`). Preview URLs in `og:image` must be absolute and publicly reachable, so link previews only work once deployed
**`billing`** — Free / Plus / Pro subscriptions via Stripe (`/billing/`): plan rules and gating helpers in `billing/plans.py` (`effective_plan`, `can`, `requires_feature`, daily limits), Stripe Checkout/Portal/webhook in `billing/services.py`  
**`dashboard`** — staff-only metrics at `/dashboard/` (profile menu → Dashboard; `@staff_member_required`): signups and recipes per day, active cooks, conversion to paid (funnel + signup-week cohorts), most-cooked and most-saved dishes, over 7/30/90 days with change vs the previous period. Numbers in `dashboard/stats.py`; staff/superuser accounts are excluded everywhere. Recipes per day come from `billing.DailyUsage` (signed-in users only). Most-cooked comes from `cookbook.CookEvent`, written by `POST /cookbook/api/cooked/` when someone taps “✅ Cooked it” or finishes cook mode (`recordCooked()` in `static/chat.js`; the same dish within 6 hours counts once). Conversion = Stripe-paid Plus/Pro (comped plans excluded); Subscription has no paid-since date, so cohorts show who pays *now*  
**`pwa`** — installable app: `/manifest.webmanifest`, `/sw.js` (rendered from `templates/pwa/sw.js`, cache version = hash of that file), `/offline/`; icons in `static/icons/` (made from the logo in `branding/`; bump `ICON_VERSION` in `pwa/views.py` and the `?v=` on icon links in `partials/pwa_head.html`, `unsubscribe.html`, `pwa/offline.html` when they change — nginx caches `/static/` for 30 days), registration + install button in `static/pwa.js`. Shopping lists/pantry work offline via a queue in `static/lists.js`

### URL structure

```
/               → redirects to /chat/ (the chat page is the front page; no landing page)
/chat/          → chat interface (ai_recipe_app.urls)
/chat/<uuid>/   → load a specific chat from history
/auth/          → authentication (authentication.urls)
/integrations/  → integrations (integrations.urls)
/lists/         → shopping lists JSON API (shopping.urls)
/cookbook/      → My Recipes page, recipe pages and save/tag API (cookbook.urls)
```

All chat API endpoints live under `/chat/api/`:
- `POST api/message/` — streams SSE tokens for a recipe
- `POST api/save-bot-message/` — persists rendered bot HTML after streaming
- `POST api/rename-chat/` — renames a chat
- `POST api/delete-chat/` — deletes a chat and its messages

Auth API endpoints live under `/auth/`:
- `POST request-otp/`, `POST verify-otp/`, `POST logout/`
- `POST upload-avatar/`, `POST api/set-theme/`, `POST api/set-language/`

### JSON request bodies

`config.middleware.JsonBodyMiddleware` runs before every view: a POST/PUT/PATCH/DELETE with an empty body gets `{}`, and an `application/json` body that isn't valid JSON or isn't an object gets a 400 `{"error": "Invalid JSON"}` (the Stripe webhook is exempt). Views can rely on `json.loads(request.body)` being a dict, but still coerce values (`str(data.get("title") or "")`) and validate IDs (`_uuid_or_none`) — a client can send any type.

### Authentication

New accounts see a welcome setup (`templates/partials/onboarding.html`, included from `base.html` while `User.onboarded` is false): name → recipe preferences → theme (applied live) → plan (only when billing is on). It saves once via `POST /auth/api/onboarding/` (`{skip: true}` just closes it); `apply_preferences()` in `authentication/views.py` is shared with Settings. Existing users were marked onboarded by migration 0012.

Custom `authentication.User` model uses email as the unique identifier (no username). Login is passwordless — a 6-digit OTP is emailed and verified via `EmailOTPBackend`. OTP records live in `authentication.EmailOTP` (5-minute TTL), keyed by email address: asking for a code never creates an account, the backend creates it on the first right code. Sending is limited to one code a minute and `SENDS_PER_HOUR` (5) an hour per address (counted from the EmailOTP rows), and 3 a minute / 10 an hour per IP (`take_send_slot`); a 429 with `code_sent` lets the form jump to the code step. Only the newest code works (sending one cancels the older ones) and it allows `EmailOTP.MAX_ATTEMPTS` (5) tries; one IP address gets 20 wrong codes per 15 minutes, then 429 (`authentication/throttle.py`, client IP = last `X-Forwarded-For` entry, which nginx adds). Counters live in the default cache, which is file-based (`CACHE_DIR`, default the system temp dir) so all gunicorn workers share it. The per-IP limits are off in tests (`RATE_LIMITS`); the throttle tests switch them on with `override_settings`. Email sending is wrapped in a Django background task (`@task`, `.enqueue()`). Tasks run on a thread pool inside the web process (`config/tasks.ThreadPoolBackend`, 4 threads), so a slow mail server or webhook doesn't hold up the request; failures are logged as `task failed`. Tasks are in memory only (a queued one is lost if the process is killed), and tests use `ImmediateBackend` so they run in place.

### Recipe streaming flow

1. User submits a dish → `POST /chat/api/message/` → `views.chat_message`
2. View resolves/creates a `Chat` row, fetches the last 10 `ChatMessage` rows as LangChain history, then saves the user's message
3. `stream_recipe(dish_name, language, history)` in `ai_recipe_app/chat.py` builds a message list: `[SystemMessage, *history, HumanMessage]` and streams through `ChatMistralAI | StrOutputParser`
4. Tokens are yielded as SSE: `data: {"token": "..."}` followed by a final `data: {"done": true, "chat_id": "...", "chat_title": "..."}`
5. Frontend (`static/chat.js`) accumulates tokens, renders with `marked.parse()`, then on `done`: runs `applyRecipeStyles()`, pushes URL via `history.pushState`, updates the sidebar, and saves the rendered HTML via `api/save-bot-message/`

### Bot message HTML storage

Bot messages are stored as **rendered HTML** (output of `marked.parse()` + `applyRecipeStyles()`). When chat history loads, `{{ msg.content|safe }}` renders it identically to the live streaming view. `html_to_text()` in `ai_recipe_app/utils.py` strips HTML before passing bot content back to the LLM as `AIMessage` history.

### Context processor

`context_processors.context_processors` (registered in `settings.py`) runs on every request. For authenticated users it loads every pinned chat plus the newest `SIDEBAR_PAGE_SIZE` (30) others and buckets them into `chats_today / chats_yesterday / chats_week / chats_older` (also as `sidebar_sections`) — these drive the sidebar history without any extra view code. Rows come from `partials/sidebar_chat_item.html`; `GET /chat/api/sidebar-chats/?before=<chat id>` returns the next page and `?q=` searches titles, so `window.SidebarChats` in `static/sidebar.js` loads more when `#sidebar-more` scrolls into view and shows search matches that aren't loaded yet under "More results".

### Session-stored preferences

`language` (default: `"English"`) and `theme` (`"light"`, `"dark"`, `"system"`) are stored in the Django session and injected into every template via the context processor. The LLM uses `language` to respond in the user's chosen language.

### Static and template layout

All templates are in the root `templates/` directory (not inside apps). All static assets (`chat.js`, `sidebar.js`, `output.css`, `static/src/input.css`) are in the root `static/` directory. The app-level `ai_recipe_app/static/` directory exists but is **not served** — do not write output files there.

### Frontend JS split

- `static/sidebar.js` — loaded on every page via `base.html`; handles sidebar toggle/collapse, profile dropdown, sign-in modal, language selection, and the 3-dot chat context menu (rename/delete)
- `static/chat.js` — loaded only on the chat page; handles message submission, SSE streaming, markdown rendering, copy buttons, and sidebar updates for new chats
- `static/lists.js` — loaded on every page for signed-in users; renders the sidebar Chats/Lists tabs and the "Add to shopping list" picker. Wrapped in an IIFE and exposes only `window.ShoppingLists`. Lists and pantry are loaded whole (offline mode, household sync and "Cook with my pantry" need all of it) but long ones are drawn in part: `LIST_CARDS` (15) list cards, `TICKED_SHOWN` (20) ticked items per open list, `PANTRY_ROWS` (60) pantry rows, then a "Show N more" row (lists and pantry also draw the rest when it scrolls into view). Items still to buy, open lists, and pantry items just added are always drawn

All of these are classic scripts sharing one global scope: a top-level `const`/`let` with the same name in two of them (or in a template's inline `<script>`) is a SyntaxError that silently kills the whole later script. Prefer an IIFE for new page-wide scripts.

### Brand colour

The accent colour is a single `--color-brand-*` palette in the `@theme static` block at the top of `static/src/input.css` (currently Tailwind rose). Use `brand-*` utilities / `var(--color-brand-*)`, never hard-coded accent hex. Bump the `output.css?v=` query in the templates when the CSS changes, and the `?v=` on a script's `<script>` tag (`chat.js` in `chat.html` + `cookbook_recipe.html`, `sidebar.js` / `lists.js` in `base.html`, …) when that script changes — nginx caches `/static/` for 30 days.

### Loguru logging

Configured once in `ai_recipe_app/apps.py` `AppConfig.ready()`. Adds a colorized stderr sink and a rotating daily file sink at `logs/recipe_chef_YYYY-MM-DD.log` (30-day retention; DEBUG locally, INFO in production because DEBUG lines hold whole prompts and replies; no file sink during tests). Never log what a temporary chat asks or gets back (`stream_recipe(..., private=True)`). Use `from loguru import logger` anywhere — no per-module configuration needed.
