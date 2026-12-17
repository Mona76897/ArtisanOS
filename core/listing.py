"""AI listing generator: product photo + notes -> structured listing.

The model client is injected so tests never call the real API and so the provider can be
swapped later (Gemini now, Bedrock or Azure later) without touching callers.
"""

from __future__ import annotations

import os
import time
from typing import Any

from pydantic import BaseModel, Field

DEFAULT_MODEL = "gemini-3.5-flash-lite"  # override with the GEMINI_MODEL environment variable

# Google sometimes answers 503 ("high demand") or 429 for a moment. Retry a couple of times.
RETRYABLE_CODES = {429, 500, 502, 503, 504}
RETRY_DELAYS = (1.5, 4.0)  # seconds to wait before retry 1 and retry 2
_sleep = time.sleep  # replaced in tests so they do not wait

ALLOWED_MIME_TYPES = {"image/jpeg", "image/png", "image/webp"}


class Listing(BaseModel):
    title: str = Field(min_length=3, max_length=100)
    tags: list[str] = Field(min_length=3, max_length=13)
    caption: str = Field(min_length=10, max_length=2200)


class ListingError(Exception):
    """Raised when the model output cannot be turned into a valid Listing."""


def build_prompt(notes: str = "", voice: str = "") -> str:
    parts = [
        "You write listings for a small seller of finished handmade items "
        "(crochet, art, crafts) sold to buyers on Instagram and similar shops.",
        "The photo shows a FINISHED PRODUCT FOR SALE. It is not a craft supply, a pattern, "
        "a tutorial or a DIY kit, so never describe it that way.",
        "Return JSON with exactly these fields:",
        "- title: a clear, searchable product title under 100 characters. Say what the item "
        "is, then the key colour or material if visible.",
        "- tags: 8 to 13 lowercase search tags a BUYER would type. Mix specific multi-word "
        "tags (for example 'crochet lavender sprig', 'handmade home decor') with "
        "buyer-intent tags (for example 'gift for her', 'handmade gift'). No # symbol, no "
        "single generic words like 'craft' or 'yarn', no vague filler like 'crochet item' or "
        "'accessory', and never 'diy', 'supplies', 'pattern', 'tutorial' or 'applique' "
        "unless the seller notes say so.",
        "- caption: 2 to 4 short sentences. Open by plainly saying what the item is and its "
        "visible colours or materials. Do not open with a command or a stock phrase such as "
        "'Brighten', 'Add', 'Bring', 'Elevate' or 'Transform'; vary the first words each time "
        "(for example start with the colours, the item, or how it is made). Mention what it suits "
        "(a gift, home decor, a desk) only if it is natural, and end with a simple call "
        "to action such as asking buyers to DM to order. Use plain, specific words and avoid "
        "praise filler such as lovely, charming, delicate, perfect, stunning, adorable or "
        "beautiful. The seller is one person: write 'I' or use no pronoun, never 'we'.",
        "Only describe what you can see or what the seller told you. Name a specific kind of "
        "flower, animal or object only if it is clearly visible or in the seller notes; "
        "otherwise stay general, for example 'flowers'. Do not invent sizes, "
        "materials, prices, care instructions or claims. If something is unclear, leave it out.",
    ]
    if notes.strip():
        parts.append(f"Seller notes (trust these over the photo): {notes.strip()}")
    if voice.strip():
        parts.append(
            "Seller's writing voice, which describes HOW the caption should sound: "
            f"{voice.strip()}. Write in that style, but do not copy these words into the "
            "caption. Any fact in it, such as where the seller ships, may be mentioned "
            "once, briefly, near the end."
        )
    return "\n".join(parts)


def _make_gemini_client() -> Any:
    from google import genai  # imported lazily so tests and linting do not need a key

    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise ListingError("GEMINI_API_KEY is not set")
    return genai.Client(api_key=api_key)


def generate_listing(
    image_bytes: bytes,
    mime_type: str,
    notes: str = "",
    voice: str = "",
    client: Any | None = None,
    model: str | None = None,
) -> Listing:
    """Generate a Listing from a photo.

    `client` must expose `client.models.generate_content(...)` returning an object with a
    `.text` attribute holding JSON. The real google-genai client does.
    """
    if mime_type not in ALLOWED_MIME_TYPES:
        raise ListingError(f"Unsupported image type: {mime_type}")
    if not image_bytes:
        raise ListingError("Image is empty")

    from google.genai import types

    client = client or _make_gemini_client()
    model = model or os.environ.get("GEMINI_MODEL", DEFAULT_MODEL)

    response = None
    for attempt in range(len(RETRY_DELAYS) + 1):
        try:
            response = client.models.generate_content(
                model=model,
                contents=[
                    types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
                    build_prompt(notes, voice),
                ],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=Listing,
                    temperature=0.9,
                ),
            )
            break
        except Exception as exc:  # bad key, unknown model, rate limit, busy server, network
            code = getattr(exc, "code", None)
            if code in RETRYABLE_CODES and attempt < len(RETRY_DELAYS):
                _sleep(RETRY_DELAYS[attempt])
                continue
            raise ListingError(f"Model call failed ({type(exc).__name__}): {exc}") from exc

    try:
        return Listing.model_validate_json(response.text)
    except Exception as exc:  # invalid JSON or schema mismatch from the model
        raise ListingError(f"Model returned an invalid listing: {exc}") from exc
