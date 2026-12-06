# Artisan OS

A listing and pricing assistant for handmade sellers. Save your settings once, then upload a
product photo, enter your material cost and hours, and get a title, search tags, a caption in
your voice, and a price that covers your costs, your time, a margin and selling fees.

Status: Phase 1 (local, cloud-neutral). Cloud deployment comes later.

## Layout

```
core/    pure logic, no web or cloud code
         pricing.py   deterministic price calculation (no AI)
         listing.py   AI listing generator (model client is injected)
         profile.py   saved seller settings
         storage.py   Storage interface + SQLite implementation
api/     thin FastAPI layer that validates input and calls core/
tests/   unit tests; the AI model is always mocked
```

Keeping the logic in `core/` and storage behind an interface means the API layer and the
database can each be swapped for a cloud version later without rewriting the app.

## Run it

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env        # then add your GEMINI_API_KEY
export $(grep -v '^#' .env | xargs)
uvicorn api.main:app --reload
```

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
- [ ] Test the prompt on real product photos
- [ ] React UI with one-tap copy buttons
- [ ] Batch upload (with a size cap)
- [ ] Cloud deployment with Terraform and a CI/CD pipeline
- [ ] Cost guardrails, logging and dashboards
