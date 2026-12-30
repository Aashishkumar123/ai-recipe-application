# WhatsApp integration plan

Dec 29, 2026 · Living version: https://claude.ai/artifact/QBQNtWL9KJiTAyGzrDMeQ6

Recipe Chef users will chat with the recipe AI from WhatsApp, with the same account, chats, pantry, shopping lists and plan limits as the website. The work goes in four steps: a domain with HTTPS (needed by Meta), Meta Business setup, a first version with linked accounts and recipe chat, then buttons, photos and reminders. The first version is about 1.5–2 weeks of build time once the domain and Meta approval are in place.

The integration uses the **WhatsApp Cloud API** directly from Meta, not Twilio, to avoid a second per-message fee. It lives in the existing `integrations` app.

## Prerequisites

Nothing can be tested end to end until the site has a domain with HTTPS: Meta only delivers messages to an `https://` webhook, and production is plain HTTP on 52.64.45.87.

| Step | Where | Notes |
| --- | --- | --- |
| Buy a domain, point an A record at 52.64.45.87 | Domain registrar | Also unblocks Google/Apple sign-in, PWA install, voice input |
| certbot + `HTTPS=true`, `CSRF_TRUSTED_ORIGINS`, `SITE_URL` | EC2 server | Steps already in `deploy/README.md` |
| Meta Business account + business verification | business.facebook.com | Verification can take a few days; needs business documents |
| Meta app with the WhatsApp product | developers.facebook.com | Gives a test number for development straight away |
| A dedicated phone number for the bot | Meta app → WhatsApp → Phone numbers | Can't be a number already used in the WhatsApp app |
| Display name approval ("Recipe Chef") | Meta | Shown to users as the chat name |
| Permanent system-user access token | Meta Business settings | The temporary token expires in 24 hours |
| Webhook URL + verify token, subscribe to `messages` | Meta app → WhatsApp → Configuration | `https://<domain>/integrations/whatsapp/webhook/` |

For local development, Meta's test number works with up to 5 registered recipient numbers, and a tunnel (ngrok or cloudflared) gives localhost an HTTPS URL.

New `.env` keys: `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_APP_SECRET` (to check webhook signatures), `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_NUMBER` (for `wa.me` links). The feature is off until they are set, like Stripe.

## How a message flows

The webhook only checks and queues; the slow AI work runs in a background task, and the reply goes back through Meta's send API.

```
User on WhatsApp ──▶ Meta Cloud API ──▶ Webhook ──────────────────▶ Background task
(dish, button tap,   (posts it over     (checks signature,          (@task thread pool,
 or command)          HTTPS)             skips repeats, 200 OK)       per-number limits)
       ▲                                                                    │
       │                                                                    ▼
Meta send API ◀──── format.py ◀──────── run_turn ◀────────────────── Handler
(reply + buttons)   (WhatsApp text,     (plan limit, history,         (LINK code, STOP,
                     split, add link)    AI reply, saves chat)         command or recipe)
```

`run_turn` is shared with the website chat (same limits, history and saved chats). The webhook answers Meta within a second; the user sees "typing…" while the recipe is made (5–20 seconds), then the whole reply at once.

## Linking a phone number to an account

A number is linked by the user sending a one-time code from WhatsApp, so the app never has to trust a typed phone number.

1. Settings → Integrations → **Connect WhatsApp** creates a 6-character code (10-minute TTL, stored hashed) and shows a button and QR code for `https://wa.me/<WHATSAPP_NUMBER>?text=LINK%20<code>`.
2. On a phone the button opens WhatsApp with `LINK AB12CD` already typed; the user taps send.
3. The webhook matches the code, saves the sender's number (from Meta's `from` field, E.164) on the account, and replies: "Connected to Recipe Chef as <name>. Send a dish to start."
4. The Integrations card then shows the masked number (+61 •••• •• 123), with **Disconnect**.

Rules:

- One number per account and one account per number. Linking a number that belongs to another account moves it, after a confirmation reply ("This number is linked to another account. Reply YES to move it.").
- Sending **STOP** unlinks and stops all messages, as Meta requires an easy opt-out. **START** opts back in.
- Deleting an account deletes its link.
- A number that isn't linked gets `WHATSAPP_GUEST_MESSAGES` free recipes (default 2) per number, then a reply with a sign-up link carrying the code, so signing up and linking happen in one step.

## Data model

Two new tables in `integrations`, one field on `Chat`; nothing existing changes shape.

**`WhatsAppLink`** — one row per linked number

| Field | Type | Purpose |
| --- | --- | --- |
| `user` | OneToOne → User (CASCADE) | The account |
| `phone` | CharField, unique | E.164 number from Meta |
| `link_code_hash`, `link_code_expires` | CharField, DateTime | Pending link code |
| `opted_out` | Boolean | Set by STOP |
| `active_chat` | FK → Chat, nullable | The chat new messages continue |
| `last_inbound_at` | DateTime | Start of the 24-hour reply window |
| `linked_at` | DateTime | Shown in Settings |

**`WhatsAppMessage`** — a log of every message in and out

| Field | Type | Purpose |
| --- | --- | --- |
| `wa_message_id` | CharField, unique | Meta's id: makes retried webhooks safe to ignore |
| `phone` | CharField, indexed | Works for guests too |
| `direction` | `in` / `out` | |
| `kind` | text, image, audio, button, template | |
| `status` | received, sent, delivered, read, failed | Updated from Meta's status webhooks |
| `error` | CharField | Meta's error code for failed sends |
| `created_at` | DateTime, indexed | Used for per-number rate limits and the guest allowance |

The log keeps no message text; the chat itself lives in `Chat` / `ChatMessage` as usual. Rows older than 30 days are deleted by `purge_expired_chats`.

**`Chat.source`** — `web` (default) or `whatsapp`, so the sidebar can show a small WhatsApp mark on chats that started there.

## Endpoints and code layout

The web chat's logic is pulled out of the view into a function that takes a user instead of a request, so WhatsApp and the website share it.

| Path | Method | What it does |
| --- | --- | --- |
| `/integrations/whatsapp/webhook/` | GET | Meta's one-time verification (`hub.verify_token` → echo `hub.challenge`) |
| `/integrations/whatsapp/webhook/` | POST | Checks `X-Hub-Signature-256` with the app secret, logs the message, queues the task, returns 200 |
| `/integrations/api/whatsapp/link/` | POST | Makes a link code (signed in, rate-limited) |
| `/integrations/api/whatsapp/unlink/` | POST | Removes the link |

New and changed files:

- `ai_recipe_app/chat_core.py` — `run_turn(user, text, chat, language, model_key) -> (chat, reply_markdown)`: the history, limits and saving now inside `views.chat_message`. The web view keeps streaming and calls the same pieces.
- `billing/plans.py` — user-based `limit_reached_for(user)` / `record_recipe_for(user)`; the request versions become thin wrappers.
- `integrations/whatsapp/client.py` — `send_text`, `send_buttons`, `send_list`, `send_template`, `mark_read`, `typing_on`, `download_media` (Graph API over `httpx`, retries on 5xx and 429).
- `integrations/whatsapp/handler.py` — routes one inbound message: link codes, STOP/START, commands, button replies, then a normal recipe turn.
- `integrations/whatsapp/format.py` — recipe markdown → WhatsApp text (next section).
- `integrations/tasks.py` — `handle_whatsapp_message(message_id)` as a `@task`, so the webhook answers Meta within its time limit.
- `templates/integrations/` — the Connect WhatsApp card; all its text wrapped for translation and added to the four language files.

Bot replies are saved as HTML rendered server-side from the reply's markdown (Python `markdown` package), with the markdown in `ChatMessage.raw_content`, so WhatsApp chats open normally on the website. The `@task` thread pool is in memory, so a message being handled during a restart is lost; Meta's retry covers a webhook that never got its 200, but not one that did. That is acceptable for the first version; a database-backed queue can come later.

## Recipe format and buttons

Recipes arrive as one or two plain-text messages with a link to the full version on the website, because WhatsApp shows no HTML and caps a text message at 4,096 characters.

The system prompt gets a WhatsApp line ("short recipe: up to 10 ingredients, up to 8 steps, no tables"), and `format.py` converts what comes back:

| Web markdown | WhatsApp |
| --- | --- |
| `## Heading` | `*HEADING*` on its own line |
| `**bold**` | `*bold*` |
| `*italic*` | `_italic_` |
| Tables (nutrition, meal plans) | One line per row: `Calories — 420 kcal` |
| Links, images, videos | Dropped; one "Full recipe: <link>" line at the end |
| Flag and country line | Kept as text (emoji show fine) |

A reply over 4,000 characters is split at a heading or blank line, never mid-sentence. The link opens the chat on the website (`SITE_URL/chat/<id>/`), where the full card, photos, cook mode and PDF are.

After each recipe, up to three reply buttons (Meta's limit for reply buttons):

- **🛒 Add to list** — ingredients go to the user's newest shopping list (shared lists included, via `household.lists_for(user)`), with "Added 9 items to Weekly shop" back.
- **📖 Save** — saves to My Recipes.
- **🔄 Another idea** — a different dish in the same chat.

Typed commands, answered without an AI call (each also has its translated word):

| Command | Reply |
| --- | --- |
| `new` | Starts a new chat |
| `pantry` | Pantry list, items going off soon first |
| `cook` | "Cook with my pantry", same as the web button |
| `list` | The newest shopping list, items still to buy |
| `menu` | Today's menu (breakfast, lunch, snack, dinner) |
| `help` | These commands |
| `stop` / `start` | Opt out / back in |

A new chat starts after 6 hours of silence or on `new`; otherwise messages continue `active_chat`, with the same last-10-messages history as the web.

## Limits, billing and abuse protection

A WhatsApp recipe counts exactly like a website recipe: same daily limit, same trial, same model rules.

- `limit_reached_for(user)` runs before every AI call. When the limit is hit, the reply is the same message as the web plus a link to `/billing/`.
- WhatsApp chats use the user's saved model if their plan allows it, else the default.
- The user's language (`User.language`) picks the reply language and the fixed texts, via `translation.override(...)`, like notifications.
- Locked chats: a WhatsApp message never continues a locked chat; it starts a new one.
- Per number: at most 10 messages a minute and 200 a day (counted from `WhatsAppMessage`), then one "slow down" reply and silence for that window.
- Messages over `MAX_MESSAGE_CHARS` (2,000) get a short "too long" reply.
- Every webhook POST is checked against `X-Hub-Signature-256`; unsigned or wrong requests get 403.
- A repeated `wa_message_id` is ignored, since Meta retries webhooks.

**Plan decision.** WhatsApp chat could be open to every plan (it uses the existing recipe allowance, so cost is covered) or be a Plus/Pro feature in `billing/plans.py` `FEATURES`. The recommended choice is every plan, with reminders on Plus and Pro (see Open questions).

## Reminders via templates

Messages the app sends first need a Meta-approved template; free-form replies are only allowed within 24 hours of the user's last message.

| Template | Category | Sent when | Variables |
| --- | --- | --- | --- |
| `use_it_up` | Utility | Pantry items reach their use-by date (same rule as the email) | name, items, date |
| `todays_menu` | Marketing | Morning, if the user turned it on | name, breakfast, dinner |
| `link_confirmed` | Utility | Only if a link completes outside the 24-hour window | name |

- Each template is written in all five app languages and submitted for approval in Meta Business Manager; approval usually takes minutes to a day.
- `authentication/notify.py` `deliver()` gets a WhatsApp channel next to email and in-app, with a per-kind on/off switch in Settings → Notifications.
- Within an open 24-hour window, the same content goes out as a normal message instead of a template.
- Template messages cost money per message (Meta's per-country rates); utility messages are much cheaper than marketing ones. Check Meta's current price list before turning them on.

## Rollout

Four phases; each ships on its own, and phase 2 can be built against Meta's test number while verification for phase 1 is pending.

**Phase 1 — Domain and Meta setup** (about 1 day of work, plus Meta's verification wait)

- [ ] Buy the domain, A record to 52.64.45.87
- [ ] certbot, `HTTPS=true`, `CSRF_TRUSTED_ORIGINS`, `SITE_URL`; update Google/Apple redirect URLs
- [ ] Meta Business account and business verification
- [ ] Meta app with WhatsApp, bot phone number, display name, permanent token

**Phase 2 — First version** (about 1.5–2 weeks)

- [ ] `chat_core.run_turn` and user-based billing helpers; web chat still passes its tests
- [ ] `WhatsAppLink`, `WhatsAppMessage`, `Chat.source` + migrations
- [ ] Webhook: verification, signature check, dedupe, background task
- [ ] Graph API client with retries
- [ ] Connect / Disconnect card in Integrations, `LINK` code flow, STOP/START
- [ ] Recipe turn with WhatsApp prompt line, `format.py`, message splitting, "Full recipe" link
- [ ] Guest allowance for unlinked numbers, per-number rate limits
- [ ] All new text in the four translation files
- [ ] Tests: webhook signature, dedupe, linking, limits, formatting, splitting
- [ ] Settings in `.env.example`, CLAUDE.md and `deploy/README.md`

**Phase 3 — Buttons and commands** (about 3–4 days)

- [ ] Add to list / Save / Another idea buttons
- [ ] `pantry`, `cook`, `list`, `menu`, `help`, `new` commands in every language
- [ ] WhatsApp mark on sidebar chats with `source = whatsapp`

**Phase 4 — Photos, voice and reminders** (about 1 week)

- [ ] Photo → recipe (`download_media` → the existing image flow; follows `IMAGE_TO_RECIPE_ENABLED`)
- [ ] Voice notes → speech-to-text → normal turn
- [ ] `use_it_up` and `todays_menu` templates approved in five languages
- [ ] WhatsApp channel in `notify.deliver()` with per-kind switches
- [ ] Dashboard: WhatsApp-linked users and recipes per day from WhatsApp

## Open questions

- Which plans get WhatsApp chat: every plan (recommended), or Plus and Pro only?
- Domain name for the site, needed before phase 1 can finish.
- Which phone number becomes the bot's number (a new SIM or a virtual number that can receive one SMS or call for verification)?
- Is the business registered somewhere Meta can verify (business name, address, documents)?
- Should guests (unlinked numbers) get any free recipes, or always be asked to sign up first?
- Turn on the `todays_menu` marketing template, given its per-message cost, or keep reminders to the cheaper `use_it_up` utility template?
- Should WhatsApp chats count towards chat history auto-delete like web chats? (Default: yes.)
