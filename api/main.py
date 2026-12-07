"""Thin HTTP layer. All real logic lives in core/ so it can move to Lambda or Azure Functions
later by writing a small adapter instead of rewriting the app."""

from __future__ import annotations

import csv
import io
import os
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from core.listing import ALLOWED_MIME_TYPES, Listing, ListingError, generate_listing
from core.pricing import PriceBreakdown, calculate_price
from core.profile import SellerProfile
from core.storage import SavedListing, SQLiteStorage, Storage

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
