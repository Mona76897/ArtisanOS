"""AI listing generator: product photo + notes -> structured listing.

The model client is injected so tests never call the real API and so the provider can be
swapped later (Gemini now, Bedrock or Azure later) without touching callers.
"""

from __future__ import annotations

import os
from typing import Any

from pydantic import BaseModel, Field

DEFAULT_MODEL = "gemini-3.5-flash-lite"

ALLOWED_MIME_TYPES = {"image/jpeg", "image/png", "image/webp"}


class Listing(BaseModel):
    title: str = Field(min_length=3, max_length=100)
    tags: list[str] = Field(min_length=3, max_length=13)
    caption: str = Field(min_length=10, max_length=2200)


class ListingError(Exception):
    """Raised when the model output cannot be turned into a valid Listing."""


def build_prompt(notes: str = "", voice: str = "") -> str:
    parts = [
        "You write product listings for a small handmade seller (crochet, art, crafts).",
        "Look at the photo and return JSON with exactly these fields:",
        "- title: a clear, searchable product title, under 100 characters.",
        "- tags: 5 to 13 short lowercase search tags a buyer would actually type.",
        "- caption: a friendly social media caption that mentions what the item is, its "
        "materials or colours if visible, and ends with a simple call to action.",
        "Only describe what you can see or what the seller told you. Do not invent sizes, "
        "materials, prices or claims. If something is unclear, leave it out.",
    ]
    if notes.strip():
        parts.append(f"Seller notes (trust these over the photo): {notes.strip()}")
    if voice.strip():
        parts.append(f"Write the caption in this voice: {voice.strip()}")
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
                temperature=0.7,
            ),
        )
    except Exception as exc:  # bad key, unknown model, rate limit, network error
        raise ListingError(f"Model call failed ({type(exc).__name__}): {exc}") from exc

    try:
        return Listing.model_validate_json(response.text)
    except Exception as exc:  # invalid JSON or schema mismatch from the model
        raise ListingError(f"Model returned an invalid listing: {exc}") from exc