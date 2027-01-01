# Artisan OS

[![CI](https://github.com/Mona76897/ArtisanOS/actions/workflows/ci.yml/badge.svg)](https://github.com/Mona76897/ArtisanOS/actions/workflows/ci.yml)

A listing and pricing assistant for handmade sellers. Save your settings once, then upload a
product photo, enter your material cost and hours, and get a title, search tags, a caption in
your voice, and a price that covers your costs, your time, a margin and selling fees.

Status: Phase 1 (local, cloud-neutral) with a working web UI. Cloud deployment comes later.

## Layout

```
core/    pure logic, no web or cloud code
         pricing.py   deterministic price calculation (no AI)
         listing.py   AI listing generator (model client is injected)
         profile.py   saved seller settings
         storage.py   Storage interface + SQLite implementation
api/     thin FastAPI layer that validates input and calls core/
web/     the UI: plain HTML, CSS and JS (no build step), served by the API
         (app.js = listings, orders.js = orders)
tests/   unit tests; the AI model is always mocked
```

Keeping the logic in `core/` and storage behind an interface means the API layer and the
database can each be swapped for a cloud version later without rewriting the app.

## Run it

Windows (PowerShell):

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
$env:GEMINI_API_KEY="your-key-here"     # never put the real key in a file you commit
python -m uvicorn api.main:app --reload
```

macOS / Linux: same, but `source .venv/bin/activate` and `export GEMINI_API_KEY=...`.

Open http://127.0.0.1:8000 for the UI (API docs are at `/docs`). On first visit the
Shop settings box opens so you can save your hourly rate once. Then drop in a photo, enter
materials and hours, and copy the title, caption, tags and price with one tap.

### Accounts, the cover page and the AI limit

- `/` is the cover page, `/login` signs in or up, and the app itself is at `/app`. The first time you
  start the app, make an account on `/login?mode=signup`. The first account adopts anything you saved
  before accounts existed, so earlier orders and listings are not lost.
- Passwords are hashed with scrypt. The login is a signed, HttpOnly cookie (30 days). Each account
  only ever sees its own orders, listings, items and settings. Repeated wrong passwords are slowed
  down (8 tries per 15 minutes per email and address).
- Gemini is the only thing that costs money, so listings and voice orders are limited per account:
  `ARTISAN_AI_PER_MINUTE` (default 6) and `ARTISAN_AI_PER_DAY` (default 60, counted in India time and
  kept in the database). A batch of photos waits out the per-minute limit by itself. Prices, orders,
  reminders and exports are never limited.
- Settings (environment variables): `ARTISAN_INVITE_CODE` closes sign-ups to people who know the
  code, `SESSION_SECRET` sets the cookie signing key (otherwise a random one is kept beside the
  database), and `ARTISAN_SECURE_COOKIES=1` makes the cookie https-only once it is online.
- The limits are counted inside one process. That is right for one container; several servers would
  need a shared store such as DynamoDB or Redis. Behind a proxy or load balancer, the login throttle
  sees the proxy's address, so it needs the real client address passed on before it can tell visitors apart.

### Run it with Docker

```powershell
$env:GEMINI_API_KEY="your-key-here"     # in the same terminal, never in a committed file
docker compose up --build
```

Then open http://localhost:8000. The database lives in a Docker volume called `artisan-data`,
so your orders survive restarts and rebuilds (`docker compose down -v` deletes them).
The image is small (`python:3.12-slim`), runs as a normal user rather than root, and has a health
check on `/health`. Without a `GEMINI_API_KEY` everything that needs Gemini returns a clear error,
and the rest (orders, quotes, timer, reminders) still works.

The image installs from `requirements.lock`, which pins every package version with a checksum, so
every build is identical and pip never has to search through old versions. When you change
`requirements.txt`, regenerate it with Python 3.12:
`pip install pip-tools && pip-compile --generate-hashes --strip-extras --allow-unsafe -o requirements.lock requirements.txt`.

GitHub Actions builds the image on every pull request, starts it, waits for the health check,
and calls the page and API before the PR can be merged.

The same thing from the command line:

Save your settings once:

```bash
curl -X PUT http://127.0.0.1:8000/profile -H "Content-Type: application/json" -d '{
  "hourly_rate": 100, "packaging_cost": 15, "courier_cost": 0, "margin_pct": 0.15,
  "fee_pct": 0.0, "voice": "warm, minimalist, no hype, ships across India"
}'
```

Then each listing only needs the photo and the per-item numbers:

```bash
curl -X POST http://127.0.0.1:8000/listing \
  -F image=@photo.jpg -F materials_cost=150 -F hours=3 -F notes="cotton yarn, 20cm"
```

Any field you also send (for example `-F hourly_rate=120`) overrides the profile for that one
item. See past listings with `GET /listings`.

## Orders and real earnings

The Orders tab tracks each order from "being made" to "paid":

- Who ordered what, where it came from (Instagram, WhatsApp, in person) and the due date
- **Owed to you**: everything delivered but not yet paid, and how long it has been waiting
- **Friend prices**: enter what they really paid; the difference is recorded as a discount
- **Real earnings per hour**: (price paid - materials - packaging, courier and fees) / hours, compared with the hourly rate in your settings. Hours can be a rough guess, added when you mark the order as paid or later.
- The orders that earn the least per hour
- **Look**: a stitched-cloth design (boro indigo cloth, running stitches, yarn-ball drawing). Fonts are bundled in `web/fonts` (Young Serif, Figtree, Caveat, Newsreader, Noto Sans Tamil; all SIL OFL) so nothing loads from Google. Pick a colour theme (linen, boro, sage, rose, clay, ocean, or match the device) from the header; it is remembered in the browser.
- **Speak an order**: on New order, press Speak and say it in Tamil, English or a mix. Gemini listens and fills the form (customer, item, source, price, due date); you check it and save. Nothing is saved from the voice note itself, prices and dates are left empty unless said, and a date in the past is dropped. `POST /orders/voice` (needs GEMINI_API_KEY).
- **Several items in one order**: press Add another item for each extra piece (for example a keychain and a bouquet). Each item has its own price, materials and hours (the hours box sits next to the price), with its own Suggest a price, or press Suggest all prices once. The order total, materials and hours are added up for you, and earnings per hour use the totals. Voice can read several items too; costs said once for the whole order are shared equally, and the page says so.
- **Suggest a price**: on an order, enter the materials cost and hours and press Suggest a price. It fills the price from your shop settings (same maths as listings); you can change it.
- **Quote a customer**: type the item, materials and hours; the price uses the same maths as listings and a ready message (with optional days and advance) is written to copy into WhatsApp or Instagram. The wording is a fixed template, not AI, so the number is always the calculated one. `POST /quote`.
- **Work timer**: press Start on an order, Pause for a break, Resume later. Only one timer runs at a time, it keeps counting if you close the page, and the total is offered as the hours when you mark the order paid. A reminder appears if it has been running for 4 hours.
- **Payment reminder**: on an order that is handed over but unpaid, press Reminder to see a polite WhatsApp message you can edit and copy with the customer, item and amount. After 14 days the wording gets a little firmer. It is a fixed template, not AI.
- **Due dates**: each order says due today, due tomorrow, due in N days or late by N days (late in red). A "Needs you first" box at the top lists unpaid-for-a-week, late and due-soon orders.
- **Customer changes the order**: press Changed on an unpaid order, say what changed, and enter the extra materials, hours and price (use a minus sign to lower it; Suggest a price works it out from your settings). The order keeps a history of every change and what the price was before. A fixed-wording message tells the customer the new price and ready date and asks them to confirm; tick "agreed" once they do. Unagreed changes show up in the "Needs you first" box. Paid orders cannot be changed; make a new order for extra work.
- **Other costs**: the Paid window fills in packaging, courier and fees from your settings (you can edit it), and they are taken off your earnings per hour. Older paid orders keep the old calculation.
- **Orders CSV**: Download CSV on the Orders page gives every order (price, discount, materials, other costs, hours, paid date, per hour) for Excel or Google Sheets.
- **My items**: save what you make (keychain, bouquet) with the usual materials cost and hours. Typing the name in an order, an extra item or a quote fills them in, and "Remember this item" in the order form saves a new one.
- **UPI ID and receipt**: save your UPI ID in Shop settings and it is added to payment reminders and advance requests. On a paid order, Receipt gives a thank-you message with the amount really received, how they paid and the date. Both are fixed templates, not AI.

Tags are AI guesses, not real Etsy search data.

The money maths lives in `core/orders.py` and is covered by tests. Hours that were never entered are left out of the hourly figure, and the page says so.

## What the UI can do

- One item or several (up to 10 photos at once, made one at a time; failed items can be retried)
- Copy title, caption, tags, hashtags and price, or shop-ready formats: Instagram post, Etsy title, Etsy tags (13 tags, 20 characters each)
- Edit the text of a saved listing, or delete it (the price never changes when you edit text)
- Download all past listings as a CSV file (newest 200)

API routes: `GET /health`, `GET/PUT /profile`, `GET /listings`, `PUT/DELETE /listings/{id}`,
`GET /listings.csv`, `POST /listing`,
`GET/POST /orders`, `PATCH/DELETE /orders/{id}`, `GET /orders/summary`.

## Test

```bash
ruff check .
pytest -q
```

## Pricing formula

```
labour    = hours * hourly_rate
cost_base = materials + packaging + labour
margin    = cost_base * margin_pct          (profit on top of your own pay)
subtotal  = cost_base + margin + courier    (courier = 0 if you charge shipping separately)
price     = (subtotal + fixed_fee) / (1 - fee_pct)    rounded up
```

Fees are charged on the sale price, so the price is grossed up. Adding the fee percentage on
top of the subtotal would under-charge. The calculation is plain code, so the same inputs always
give the same price and every line can be checked.

## Roadmap

- [x] Pricing with line items, tested
- [x] Gemini listing generator with schema validation
- [x] Saved seller profile and listing history (SQLite)
- [x] API with input validation and CI
- [x] Web UI with one-tap copy buttons
- [x] Orders: owed money, friend prices, real earnings per hour
- [ ] Custom-order quote helper for WhatsApp and Instagram
- [ ] Voice input (Tamil and English)
- [ ] Test the prompt on real product photos
- [x] Edit and delete listings, Instagram and Etsy formats, CSV export, batch upload
- [ ] Terraform, CI/CD deploy, cost guardrails, monitoring
- [ ] React UI with one-tap copy buttons
- [ ] Batch upload (with a size cap)
- [ ] Cloud deployment with Terraform and a CI/CD pipeline
- [ ] Cost guardrails, logging and dashboards
