"""Thin HTTP layer. All real logic lives in core/ so it can move to Lambda or Azure Functions
later by writing a small adapter instead of rewriting the app."""

from __future__ import annotations

import os

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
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


@app.post("/listing", response_model=ListingResponse)
async def create_listing(
    image: UploadFile = File(...),
    materials_cost: float = Form(..., ge=0),
    hours: float = Form(..., ge=0),
    # The fields below are optional overrides. Anything left out comes from the saved profile.
    hourly_rate: float | None = Form(None, ge=0),
    packaging_cost: float | None = Form(None, ge=0),
    courier_cost: float | None = Form(None, ge=0),
    margin_pct: float | None = Form(None, ge=0),
    fee_pct: float | None = Form(None, ge=0, lt=1),
    fixed_fee: float | None = Form(None, ge=0),
    notes: str = Form("", max_length=1000),
    voice: str = Form("", max_length=500),
    storage: Storage = Depends(get_storage),
) -> ListingResponse:
    if image.content_type not in ALLOWED_MIME_TYPES:
        raise HTTPException(status_code=415, detail="Image must be JPEG, PNG or WebP")

    data = await image.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="Image is larger than 5 MB")

    profile = storage.get_profile()

    def pick(value, attr, default):
        if value is not None:
            return value
        return getattr(profile, attr) if profile is not None else default

    rate = pick(hourly_rate, "hourly_rate", None)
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
            fee_pct=pick(fee_pct, "fee_pct", 0.0),
            fixed_fee=pick(fixed_fee, "fixed_fee", 0.0),
            round_to=profile.round_to if profile is not None else 1.0,
            currency=profile.currency if profile is not None else "INR",
            packaging_cost=pick(packaging_cost, "packaging_cost", 0.0),
            courier_cost=pick(courier_cost, "courier_cost", 0.0),
            margin_pct=pick(margin_pct, "margin_pct", 0.0),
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
