"""Voice orders: a short recording (Tamil, English or a mix) -> suggested order fields.

Nothing is saved here. The suggestion fills the New order form and the seller checks it.
The model client is injected so tests never call the real API.
"""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from core import listing as _listing
from core.listing import DEFAULT_MODEL, RETRY_DELAYS, RETRYABLE_CODES, _make_gemini_client

# MediaRecorder gives audio/webm in Chrome and Edge, audio/mp4 in Safari.
ALLOWED_AUDIO_TYPES = {
    "audio/webm",
    "audio/ogg",
    "audio/mp4",
    "audio/mpeg",
    "audio/wav",
    "audio/x-m4a",
}
MAX_AUDIO_BYTES = 5 * 1024 * 1024  # a few minutes of speech; orders are a sentence or two
INDIA = timezone(timedelta(hours=5, minutes=30))


class VoiceError(Exception):
    """The recording could not be turned into an order suggestion."""


class VoiceLine(BaseModel):
    """One item of several the customer asked for."""

    name: str = Field(max_length=80)
    price: float | None = Field(default=None, ge=0, le=1_000_000)
    materials_cost: float | None = Field(default=None, ge=0, le=1_000_000)
    hours: float | None = Field(default=None, ge=0, le=1000)

    @field_validator("hours")
    @classmethod
    def _zero_hours_means_unsaid(cls, value: float | None) -> float | None:
        return value or None


class VoiceOrder(BaseModel):
    heard: str = Field(default="", max_length=1000)  # what the model understood, as spoken
    customer: str | None = Field(default=None, max_length=100)
    item: str | None = Field(default=None, max_length=200)
    source: Literal["instagram", "whatsapp", "in_person", "other"] | None = None
    quoted_price: float | None = Field(default=None, ge=0, le=1_000_000)
    materials_cost: float | None = Field(default=None, ge=0, le=1_000_000)
    hours: float | None = Field(
        default=None, ge=0, le=1000
    )  # ge, not gt: Gemini's schema has no exclusiveMinimum
    due_date: str | None = None
    notes: str | None = Field(default=None, max_length=500)
    lines: list[VoiceLine] = Field(default_factory=list, max_length=20)

    @field_validator("hours")
    @classmethod
    def _zero_means_unsaid(cls, value: float | None) -> float | None:
        return value or None

    @field_validator("due_date")
    @classmethod
    def _real_date(cls, value: str | None) -> str | None:
        if not value:
            return None
        try:
            date.fromisoformat(value)
        except ValueError:
            return None  # a date the model got wrong is dropped, never guessed at
        return value


def today_in_india() -> date:
    return datetime.now(INDIA).date()


def build_prompt(today: date) -> str:
    return "\n".join(
        [
            "You listen to a short voice note from a seller of handmade items in India. They speak "
            "Tamil, English, or a mix of both (Tanglish) while describing a customer order.",
            "Return JSON with exactly these fields. Use null for anything not clearly said.",
            "- heard: what you understood, written as the seller said it (Tamil words in Tamil "
            "script or in English letters, whichever is clearer). Keep it short.",
            "- customer: the customer's name only.",
            "- item: what they want, as a short English name such as 'daisy bouquet'.",
            "- source: where the order came from: instagram, whatsapp, in_person or other. "
            "null if not said.",
            "- quoted_price: the price in rupees, as a number, only if a price was said.",
            "- materials_cost: the materials cost in rupees, only if said.",
            "- hours: how many hours the work takes or took, as a number, only if said "
            "('8 hours aachu' means 8).",
            "- due_date: when it is needed, as YYYY-MM-DD, only if a day or date was said. "
            f"Today is {today.isoformat()}, a {today.strftime('%A')}. 'Tomorrow' is the next day. "
            "A weekday name means the next time that day comes. 'N days-la', 'N naal-la' or "
            "'within N days' means N days from today. Never pick a date in the past.",
            "- lines: only when the customer ordered two or more DIFFERENT items. One entry per "
            "item with its own name (short English name) and, only if said for that item, its "
            "price, materials_cost and hours. Leave lines empty for a single item (several of "
            "the same item are still one item: put the count in notes). When there are lines, "
            "put in materials_cost and hours above only totals that were said for the whole "
            "order, and leave item empty.",
            "- notes: colours, size or other requests, in the seller's own words.",
            "Never invent a name, price or date. If a number is unclear, use null.",
        ]
    )


def _check_audio(audio: bytes, mime_type: str) -> str:
    mime = mime_type.split(";")[0].strip().lower()
    if mime not in ALLOWED_AUDIO_TYPES:
        raise VoiceError(f"Unsupported audio type: {mime_type}")
    if not audio:
        raise VoiceError("The recording is empty")
    if len(audio) > MAX_AUDIO_BYTES:
        raise VoiceError("The recording is too long. Keep it to a sentence or two.")
    return mime


def _ask_model(client: Any, model: str, audio: bytes, mime: str, today: date) -> Any:
    """Send the recording to the model, retrying while Google is busy."""
    from google.genai import types

    for attempt in range(len(RETRY_DELAYS) + 1):
        try:
            return client.models.generate_content(
                model=model,
                contents=[types.Part.from_bytes(data=audio, mime_type=mime), build_prompt(today)],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=VoiceOrder,
                    temperature=0.1,  # transcription: be literal, not creative
                ),
            )
        except Exception as exc:
            code = getattr(exc, "code", None)
            if code in RETRYABLE_CODES and attempt < len(RETRY_DELAYS):
                _listing._sleep(RETRY_DELAYS[attempt])
                continue
            raise VoiceError(f"Model call failed ({type(exc).__name__}): {exc}") from exc
    raise VoiceError("Model call failed")  # not reached: the last attempt returns or raises


def _drop_past_due_date(order: VoiceOrder, today: date) -> VoiceOrder:
    # A due date in the past is a misheard day, not a real request.
    if order.due_date and date.fromisoformat(order.due_date) < today:
        return order.model_copy(update={"due_date": None})
    return order


def parse_order_audio(
    audio: bytes,
    mime_type: str,
    today: date | None = None,
    client: Any | None = None,
    model: str | None = None,
) -> VoiceOrder:
    mime = _check_audio(audio, mime_type)
    try:
        client = client or _make_gemini_client()
    except _listing.ListingError as exc:
        raise VoiceError(str(exc)) from exc
    model = model or os.environ.get("GEMINI_MODEL", DEFAULT_MODEL)
    today = today or today_in_india()

    response = _ask_model(client, model, audio, mime, today)
    try:
        order = VoiceOrder.model_validate_json(response.text)
    except Exception as exc:
        raise VoiceError(f"Model returned an invalid order: {exc}") from exc
    return _drop_past_due_date(order, today)
