"""Thin HTTP layer. All real logic lives in core/ so it can move to Lambda or Azure Functions
later by writing a small adapter instead of rewriting the app."""

from __future__ import annotations

import csv
import hmac
import io
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from core.auth import (
    DUMMY_HASH,
    SESSION_DAYS,
    AuthError,
    check_password_rules,
    clean_email,
    hash_password,
    load_secret,
    make_token,
    new_recovery_key,
    normalize_recovery_key,
    read_token,
    verify_password,
)
from core.changes import ChangeIn, ChangeMessage, add_change, agree_change, build_change_message
from core.costs import SuggestedCosts, suggest_other_costs
from core.limits import SlidingWindow
from core.listing import ALLOWED_MIME_TYPES, Listing, ListingError, generate_listing
from core.orders import (
    Order,
    OrderData,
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
from core.storage import SavedListing, SQLiteStorage, Storage, User, UserStorage
from core.voice import MAX_AUDIO_BYTES, VoiceError, VoiceOrder, parse_order_audio

MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB

app = FastAPI(title="Artisan OS")


SESSION_COOKIE = "artisan_session"
IST = timezone(timedelta(hours=5, minutes=30))  # sellers count days in India time

# Limits on the Gemini calls, which are the only ones that cost money. Override with env vars.
AI_PER_MINUTE = int(os.environ.get("ARTISAN_AI_PER_MINUTE", "6"))
AI_PER_DAY = int(os.environ.get("ARTISAN_AI_PER_DAY", "60"))
ai_burst = SlidingWindow(AI_PER_MINUTE, 60)
login_failures = SlidingWindow(8, 15 * 60)  # wrong passwords per person and address


def get_db() -> SQLiteStorage:
    return SQLiteStorage(os.environ.get("ARTISAN_DB", "artisan.db"))


def session_secret() -> bytes:
    return load_secret(os.environ.get("SESSION_SECRET"), os.environ.get("ARTISAN_DB", "artisan.db"))


def current_user(request: Request, db: SQLiteStorage = Depends(get_db)) -> User:
    token = request.cookies.get(SESSION_COOKIE)
    user_id = read_token(token, session_secret()) if token else None
    user = db.get_user(user_id) if user_id is not None else None
    if user is None:
        raise HTTPException(status_code=401, detail="Please log in")
    return user


def get_storage(user: User = Depends(current_user), db: SQLiteStorage = Depends(get_db)) -> Storage:
    return UserStorage(db, user.id)  # type: ignore[return-value]


def ai_guard(user: User = Depends(current_user), db: SQLiteStorage = Depends(get_db)) -> None:
    """Runs before every Gemini call: a short burst limit and a daily cap per person."""
    wait = ai_burst.take(str(user.id))
    if wait > 0:
        raise HTTPException(
            status_code=429,
            detail=f"That was a lot at once. Please wait {int(wait) + 1} seconds and try again.",
            headers={"Retry-After": str(int(wait) + 1)},
        )
    day = datetime.now(IST).date().isoformat()
    if not db.use_ai_today(str(user.id), day, AI_PER_DAY):
        raise HTTPException(
            status_code=429,
            detail=f"You have used today's {AI_PER_DAY} AI requests. They reset at midnight.",
            headers={"Retry-After": "3600"},
        )


class Credentials(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=500)
    invite: str = Field(default="", max_length=100)


def _start_session(response: Response, user: User) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        make_token(user.id, session_secret()),
        max_age=SESSION_DAYS * 86400,
        httponly=True,
        samesite="lax",
        secure=os.environ.get("ARTISAN_SECURE_COOKIES") == "1",  # set to 1 once it is on https
    )


@app.get("/auth/config")
def auth_config() -> dict[str, bool | int]:
    """What the cover and login pages need to tell people before they sign up."""
    return {
        "invite_required": bool(os.environ.get("ARTISAN_INVITE_CODE")),
        "ai_per_day": AI_PER_DAY,
        "ai_per_minute": AI_PER_MINUTE,
    }


class SignedUp(User):
    recovery_key: str


class ResetIn(BaseModel):
    email: str = Field(max_length=254)
    recovery_key: str = Field(max_length=60)
    new_password: str = Field(max_length=500)


class PasswordIn(BaseModel):
    password: str = Field(max_length=500)


@app.post(
    "/auth/signup",
    response_model=SignedUp,
    status_code=201,
    responses={
        403: {"description": "Wrong invite code"},
        409: {"description": "That email already has an account"},
        422: {"description": "Email or password not acceptable"},
    },
)
def signup(body: Credentials, response: Response, db: SQLiteStorage = Depends(get_db)) -> SignedUp:
    invite = os.environ.get("ARTISAN_INVITE_CODE")
    if invite and not hmac.compare_digest(body.invite.strip(), invite):
        raise HTTPException(status_code=403, detail="That invite code is not right")
    try:
        email = clean_email(body.email)
        check_password_rules(body.password)
    except AuthError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    key = new_recovery_key()
    user = db.create_user(
        email, hash_password(body.password), hash_password(normalize_recovery_key(key))
    )
    if user is None:
        raise HTTPException(
            status_code=409, detail="That email already has an account. Log in instead."
        )
    _start_session(response, user)
    return SignedUp(id=user.id, email=user.email, recovery_key=key)


@app.post(
    "/auth/login",
    response_model=User,
    responses={
        401: {"description": "Wrong email or password"},
        429: {"description": "Too many wrong passwords"},
    },
)
def login(
    body: Credentials,
    request: Request,
    response: Response,
    db: SQLiteStorage = Depends(get_db),
) -> User:
    email = body.email.strip().lower()
    key = f"{request.client.host if request.client else '?'}|{email}"
    wait = login_failures.blocked(key)
    if wait > 0:
        raise HTTPException(
            status_code=429,
            detail=f"Too many wrong passwords. Try again in {int(wait // 60) + 1} minutes.",
            headers={"Retry-After": str(int(wait) + 1)},
        )
    found = db.find_user(email)
    ok = verify_password(body.password, found[1] if found else DUMMY_HASH)
    if not found or not ok:
        login_failures.record(key)
        raise HTTPException(status_code=401, detail="Wrong email or password")
    login_failures.clear(key)
    _start_session(response, found[0])
    return found[0]


@app.post(
    "/auth/reset",
    response_model=SignedUp,
    responses={
        401: {"description": "Email and recovery key do not match"},
        422: {"description": "New password not acceptable"},
        429: {"description": "Too many wrong tries"},
    },
)
def reset_password(
    body: ResetIn,
    request: Request,
    response: Response,
    db: SQLiteStorage = Depends(get_db),
) -> SignedUp:
    """Set a new password with the recovery key. The key is replaced, so each one works once."""
    email = body.email.strip().lower()
    throttle_key = f"{request.client.host if request.client else '?'}|{email}"
    wait = login_failures.blocked(throttle_key)
    if wait > 0:
        raise HTTPException(
            status_code=429,
            detail=f"Too many wrong tries. Try again in {int(wait // 60) + 1} minutes.",
            headers={"Retry-After": str(int(wait) + 1)},
        )
    try:
        check_password_rules(body.new_password)
    except AuthError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    found = db.find_recovery(email)
    stored = found[1] if found and found[1] else DUMMY_HASH
    ok = verify_password(normalize_recovery_key(body.recovery_key), stored)
    if not found or not found[1] or not ok:
        login_failures.record(throttle_key)
        raise HTTPException(
            status_code=401,
            detail="That email and recovery key do not match. Check the key and try again.",
        )
    login_failures.clear(throttle_key)
    key = new_recovery_key()
    db.set_credentials(
        found[0].id, hash_password(body.new_password), hash_password(normalize_recovery_key(key))
    )
    _start_session(response, found[0])
    return SignedUp(id=found[0].id, email=found[0].email, recovery_key=key)


@app.post(
    "/auth/recovery-key",
    responses={401: {"description": "Wrong password"}, 429: {"description": "Too many tries"}},
)
def make_recovery_key(
    body: PasswordIn,
    request: Request,
    user: User = Depends(current_user),
    db: SQLiteStorage = Depends(get_db),
) -> dict[str, str]:
    """A signed-in person makes a fresh recovery key (the old one stops working)."""
    throttle_key = f"{request.client.host if request.client else '?'}|{user.email}"
    wait = login_failures.blocked(throttle_key)
    if wait > 0:
        raise HTTPException(
            status_code=429,
            detail=f"Too many wrong tries. Try again in {int(wait // 60) + 1} minutes.",
            headers={"Retry-After": str(int(wait) + 1)},
        )
    found = db.find_user(user.email)
    if not found or not verify_password(body.password, found[1]):
        login_failures.record(throttle_key)
        raise HTTPException(status_code=401, detail="That password is not right")
    login_failures.clear(throttle_key)
    key = new_recovery_key()
    db.set_credentials(user.id, None, hash_password(normalize_recovery_key(key)))
    return {"recovery_key": key}


@app.post("/auth/logout", status_code=204)
def logout() -> Response:
    response = Response(status_code=204)
    response.delete_cookie(SESSION_COOKIE)
    return response


@app.get("/auth/me", response_model=User | None)
def me(request: Request, db: SQLiteStorage = Depends(get_db)) -> User | None:
    """Who is signed in, or null. Always answers 200, so asking never shows up as an error."""
    try:
        return current_user(request, db)
    except HTTPException:
        return None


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
    # Extra work added to an order that already has its packaging and courier priced in.
    extra: bool = False


@app.post("/quote", response_model=Quote)
def make_quote(body: QuoteIn, storage: Storage = Depends(get_storage)) -> Quote:
    profile = storage.get_profile()
    if profile is None:
        raise HTTPException(status_code=422, detail="Save your shop settings first")
    values = body.model_dump()
    if values.pop("extra"):
        profile = profile.model_copy(
            update={"packaging_cost": 0, "courier_cost": 0, "fixed_fee": 0}
        )
    return build_quote(profile, **values)


@app.post(
    "/orders/voice",
    responses={502: {"description": "The AI model could not understand the recording"}},
)
async def voice_order(
    audio: UploadFile = File(...), _limit: None = Depends(ai_guard)
) -> VoiceOrder:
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


def _order_or_404(storage: Storage, order_id: int) -> Order:
    order = storage.get_order(order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="That order no longer exists")
    return order


def _save(storage: Storage, order_id: int, data: OrderData) -> Order:
    saved = storage.update_order(order_id, data)
    if saved is None:
        raise HTTPException(status_code=404, detail="That order no longer exists")
    return saved


@app.post(
    "/orders/{order_id}/changes",
    response_model=Order,
    status_code=201,
    responses={404: {"description": "No such order"}, 422: {"description": "Change not possible"}},
)
def change_order(order_id: int, body: ChangeIn, storage: Storage = Depends(get_storage)) -> Order:
    order = _order_or_404(storage, order_id)
    try:
        updated = add_change(order, body)
    except ValueError as exc:
        raise invalid(exc) from None
    return _save(storage, order_id, updated)


@app.post(
    "/orders/{order_id}/changes/{index}/agree",
    response_model=Order,
    responses={404: {"description": "No such order"}, 422: {"description": "No such change"}},
)
def agree_order_change(order_id: int, index: int, storage: Storage = Depends(get_storage)) -> Order:
    order = _order_or_404(storage, order_id)
    try:
        updated = agree_change(order, index)
    except ValueError as exc:
        raise invalid(exc) from None
    return _save(storage, order_id, updated)


@app.get(
    "/orders/{order_id}/changes/{index}/message",
    response_model=ChangeMessage,
    responses={404: {"description": "No such order"}, 422: {"description": "No such change"}},
)
def order_change_message(
    order_id: int, index: int, storage: Storage = Depends(get_storage)
) -> ChangeMessage:
    order = _order_or_404(storage, order_id)
    profile = storage.get_profile()
    try:
        return build_change_message(order, index, profile.currency if profile else "INR")
    except ValueError as exc:
        raise invalid(exc) from None


@app.get(
    "/orders/{order_id}/suggested-costs",
    response_model=SuggestedCosts,
    responses={404: {"description": "No such order"}},
)
def order_suggested_costs(order_id: int, storage: Storage = Depends(get_storage)) -> SuggestedCosts:
    order = _order_or_404(storage, order_id)
    profile = storage.get_profile()
    if profile is None:
        return SuggestedCosts(amount=0, summary="nothing set in Shop settings")
    return suggest_other_costs(profile, order.amount)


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
            "other_costs",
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
                "" if o.other_costs is None else o.other_costs,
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
    _limit: None = Depends(ai_guard),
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


@app.get("/login", include_in_schema=False)
def login_page() -> FileResponse:
    return FileResponse(WEB_DIR / "login.html")


@app.get("/app", include_in_schema=False)
def app_page() -> FileResponse:
    # The page itself is public; every call it makes to the API needs a signed-in session.
    return FileResponse(WEB_DIR / "app.html")


if WEB_DIR.is_dir():
    app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
