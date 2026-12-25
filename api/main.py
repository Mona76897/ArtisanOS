"""Thin HTTP layer. All real logic lives in core/ so it can move to Lambda or Azure Functions
later by writing a small adapter instead of rewriting the app."""

from __future__ import annotations

import csv
import io
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from core.listing import ALLOWED_MIME_TYPES, Listing, ListingError, generate_listing
from core.orders import (
    Order,
    OrderIn,
    OrderPatch,
    Summary,
    apply_patch,
    discount_given,
    new_order,
    summarize,
)
from core.pricing import PriceBreakdown, calculate_price
from core.products import Product, SavedProduct
from core.profile import SellerProfile
from core.quote import Quote, build_quote
from core.receipt import Receipt, build_receipt
from core.reminder import Reminder, build_reminder
from core.storage import SavedListing, SQLiteStorage, Storage
from core.voice import MAX_AUDIO_BYTES, VoiceError, VoiceOrder, parse_order_audio

MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB

app = FastAPI(title="Artisan OS")


def get_storage() -> Storage:
    return SQLiteStorage(os.environ.get("ARTISAN_DB", "artisan.db"))


class ListingResponse(BaseModel):
    id: int
    listing: Listing
    price: PriceBreakdown


def parse_optional(name: str, raw: str | None, below: float | None = None) -> float | None:
    """Blank or missing -> None (use the saved profile). Otherwise a non-negative number."""
    if raw is None or raw.strip() == "":
        return None
    try:
        value = float(raw)
    except ValueError:
        raise HTTPException(status_code=422, detail=f"{name} must be a number") from None
    if value < 0 or (below is not None and value >= below):
        limit = f" and below {below:g}" if below is not None else ""
        raise HTTPException(status_code=422, detail=f"{name} must be 0 or more{limit}")
    return value


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/profile", response_model=SellerProfile)
def read_profile(storage: Storage = Depends(get_storage)) -> SellerProfile:
    profile = storage.get_profile()
    if profile is None:
        raise HTTPException(status_code=404, detail="No profile saved yet")
    return profile


@app.put("/profile", response_model=SellerProfile)
def save_profile(profile: SellerProfile, storage: Storage = Depends(get_storage)) -> SellerProfile:
    storage.save_profile(profile)
    return profile


@app.get("/listings", response_model=list[SavedListing])
def read_listings(limit: int = 50, storage: Storage = Depends(get_storage)) -> list[SavedListing]:
    return storage.list_listings(limit=limit)


def csv_safe(value: str) -> str:
    """Stop a spreadsheet treating text as a formula (= + - @ at the start of a cell)."""
    return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


@app.get("/listings.csv")
def export_listings(storage: Storage = Depends(get_storage)) -> Response:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["id", "date", "title", "price", "currency", "tags", "caption", "notes"])
    for item in storage.list_listings(limit=200):
        writer.writerow(
            [
                item.id,
                item.created_at[:10],
                csv_safe(item.listing.title),
                item.price.price,
                item.price.currency,
                csv_safe(", ".join(item.listing.tags)),
                csv_safe(item.listing.caption),
                csv_safe(item.notes),
            ]
        )
    return Response(
        # The BOM makes Excel read the file as UTF-8, so the rupee sign and accents survive.
        content="\ufeff" + out.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="artisan-listings.csv"'},
    )


@app.put("/listings/{listing_id}", response_model=SavedListing)
def edit_listing(
    listing_id: int, listing: Listing, storage: Storage = Depends(get_storage)
) -> SavedListing:
    saved = storage.update_listing(listing_id, listing)
    if saved is None:
        raise HTTPException(status_code=404, detail="That listing no longer exists")
    return saved


@app.delete("/listings/{listing_id}", status_code=204)
def remove_listing(listing_id: int, storage: Storage = Depends(get_storage)) -> Response:
    if not storage.delete_listing(listing_id):
        raise HTTPException(status_code=404, detail="That listing no longer exists")
    return Response(status_code=204)


def invalid(exc: ValueError) -> HTTPException:
    """Turn a validation error into a short, readable 422."""
    errors = exc.errors() if hasattr(exc, "errors") else []
    if errors:
        first = errors[0]
        where = ".".join(str(p) for p in first.get("loc", ()) if p != "body")
        message = str(first.get("msg", "invalid value")).removeprefix("Value error, ")
        return HTTPException(status_code=422, detail=f"{where}: {message}" if where else message)
    return HTTPException(status_code=422, detail=str(exc))


class QuoteIn(BaseModel):
    item: str = Field(min_length=1, max_length=200)
    materials_cost: float = Field(ge=0, le=1_000_000)
    hours: float = Field(gt=0, le=1000)
    customer: str = Field(default="", max_length=100)
    days: int | None = Field(default=None, ge=1, le=365)
    deposit_pct: float = Field(default=0.0, ge=0, le=1)  # fraction: 0.5 means 50%


@app.post("/quote", response_model=Quote)
def make_quote(body: QuoteIn, storage: Storage = Depends(get_storage)) -> Quote:
    profile = storage.get_profile()
    if profile is None:
        raise HTTPException(status_code=422, detail="Save your shop settings first")
    return build_quote(profile, **body.model_dump())


@app.post(
    "/orders/voice",
    responses={502: {"description": "The AI model could not understand the recording"}},
)
async def voice_order(audio: UploadFile = File(...)) -> VoiceOrder:
    """Turn a recording into suggested order fields. Nothing is saved."""
    data = await audio.read(MAX_AUDIO_BYTES + 1)
    try:
        return parse_order_audio(data, audio.content_type or "")
    except VoiceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/orders", response_model=Order, status_code=201)
def create_order(order: OrderIn, storage: Storage = Depends(get_storage)) -> Order:
    try:
        data = new_order(order)
    except ValueError as exc:
        raise invalid(exc) from None
    return storage.add_order(data)


@app.get("/orders", response_model=list[Order])
def read_orders(storage: Storage = Depends(get_storage)) -> list[Order]:
    return storage.list_orders()


@app.get("/orders/summary", response_model=Summary)
def orders_summary(storage: Storage = Depends(get_storage)) -> Summary:
    profile = storage.get_profile()
    return summarize(storage.list_orders(), profile.hourly_rate if profile else None)


IST = timezone(timedelta(hours=5, minutes=30))  # sellers count days in India time


@app.get(
    "/orders/{order_id}/reminder",
    response_model=Reminder,
    responses={404: {"description": "No such order"}, 409: {"description": "Nothing is owed"}},
)
def order_reminder(order_id: int, storage: Storage = Depends(get_storage)) -> Reminder:
    order = storage.get_order(order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="That order no longer exists")
    profile = storage.get_profile()
    currency = profile.currency if profile else "INR"
    try:
        return build_reminder(
            order, currency, datetime.now(IST).date(), profile.upi_id if profile else ""
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@app.get(
    "/orders/{order_id}/receipt",
    response_model=Receipt,
    responses={404: {"description": "No such order"}, 409: {"description": "Not paid yet"}},
)
def order_receipt(order_id: int, storage: Storage = Depends(get_storage)) -> Receipt:
    order = storage.get_order(order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="That order no longer exists")
    profile = storage.get_profile()
    try:
        return build_receipt(order, profile.currency if profile else "INR")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@app.get("/products", response_model=list[SavedProduct])
def read_products(storage: Storage = Depends(get_storage)) -> list[SavedProduct]:
    return storage.list_products()


@app.post("/products", response_model=SavedProduct)
def save_product(product: Product, storage: Storage = Depends(get_storage)) -> SavedProduct:
    return storage.save_product(product)


@app.delete(
    "/products/{product_id}",
    status_code=204,
    responses={404: {"description": "No such item"}},
)
def remove_product(product_id: int, storage: Storage = Depends(get_storage)) -> Response:
    if not storage.delete_product(product_id):
        raise HTTPException(status_code=404, detail="That item no longer exists")
    return Response(status_code=204)


@app.get("/orders.csv")
def export_orders(storage: Storage = Depends(get_storage)) -> Response:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(
        [
            "id",
            "date",
            "customer",
            "items",
            "source",
            "status",
            "due_date",
            "quoted_price",
            "price_charged",
            "discount",
            "materials",
            "hours",
            "paid_on",
            "pay_method",
            "per_hour",
            "notes",
        ]
    )
    for o in storage.list_orders():
        writer.writerow(
            [
                o.id,
                o.created_at[:10],
                csv_safe(o.customer),
                csv_safe(o.item),
                o.source,
                o.status,
                o.due_date or "",
                o.quoted_price,
                "" if o.price_charged is None else o.price_charged,
                discount_given(o),
                o.materials_cost,
                "" if o.hours is None else o.hours,
                o.paid_at[:10] if o.paid_at else "",
                o.pay_method or "",
                "" if o.per_hour is None else o.per_hour,
                csv_safe(o.notes),
            ]
        )
    return Response(
        content="\ufeff" + out.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="artisan-orders.csv"'},
    )


@app.patch("/orders/{order_id}", response_model=Order)
def edit_order(order_id: int, patch: OrderPatch, storage: Storage = Depends(get_storage)) -> Order:
    current = storage.get_order(order_id)
    if current is None:
        raise HTTPException(status_code=404, detail="That order no longer exists")
    try:
        updated = apply_patch(current, patch)
    except ValueError as exc:
        raise invalid(exc) from None
    if patch.timer == "start":
        # You can only work on one thing at a time, so starting one timer pauses the others.
        for other in storage.list_orders():
            if other.id != order_id and other.running:
                storage.update_order(other.id, apply_patch(other, OrderPatch(timer="pause")))
    saved = storage.update_order(order_id, updated)
    if saved is None:
        raise HTTPException(status_code=404, detail="That order no longer exists")
    return saved


@app.delete("/orders/{order_id}", status_code=204)
def remove_order(order_id: int, storage: Storage = Depends(get_storage)) -> Response:
    if not storage.delete_order(order_id):
        raise HTTPException(status_code=404, detail="That order no longer exists")
    return Response(status_code=204)


@app.post("/listing", response_model=ListingResponse)
async def create_listing(
    image: UploadFile = File(...),
    materials_cost: float = Form(..., ge=0),
    hours: float = Form(..., ge=0),
    # The fields below are optional overrides. Anything left out comes from the saved profile.
    # Taken as text so that a blank box (what Swagger and HTML forms send) means "use profile".
    hourly_rate: str | None = Form(None),
    packaging_cost: str | None = Form(None),
    courier_cost: str | None = Form(None),
    margin_pct: str | None = Form(None),
    fee_pct: str | None = Form(None),
    fixed_fee: str | None = Form(None),
    notes: str = Form("", max_length=1000),
    voice: str = Form("", max_length=500),
    storage: Storage = Depends(get_storage),
) -> ListingResponse:
    if image.content_type not in ALLOWED_MIME_TYPES:
        raise HTTPException(status_code=415, detail="Image must be JPEG, PNG or WebP")

    data = await image.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="Image is larger than 5 MB")

    overrides = {
        "hourly_rate": parse_optional("hourly_rate", hourly_rate),
        "packaging_cost": parse_optional("packaging_cost", packaging_cost),
        "courier_cost": parse_optional("courier_cost", courier_cost),
        "margin_pct": parse_optional("margin_pct", margin_pct),
        "fee_pct": parse_optional("fee_pct", fee_pct, below=1),
        "fixed_fee": parse_optional("fixed_fee", fixed_fee),
    }

    profile = storage.get_profile()

    def pick(name, default):
        if overrides[name] is not None:
            return overrides[name]
        return getattr(profile, name) if profile is not None else default

    rate = pick("hourly_rate", None)
    if rate is None:
        raise HTTPException(
            status_code=422,
            detail="Save a profile with PUT /profile or pass hourly_rate",
        )

    try:
        price = calculate_price(
            materials_cost=materials_cost,
            hours=hours,
            hourly_rate=rate,
            fee_pct=pick("fee_pct", 0.0),
            fixed_fee=pick("fixed_fee", 0.0),
            round_to=profile.round_to if profile is not None else 1.0,
            currency=profile.currency if profile is not None else "INR",
            packaging_cost=pick("packaging_cost", 0.0),
            courier_cost=pick("courier_cost", 0.0),
            margin_pct=pick("margin_pct", 0.0),
        )
        listing = generate_listing(
            data,
            image.content_type,
            notes=notes,
            voice=voice or (profile.voice if profile is not None else ""),
        )
    except ListingError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    listing_id = storage.save_listing(listing, price, notes=notes)
    return ListingResponse(id=listing_id, listing=listing, price=price)


# The web page lives in web/. It is mounted last so it never hides an API route.
WEB_DIR = Path(__file__).resolve().parent.parent / "web"
if WEB_DIR.is_dir():
    app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
