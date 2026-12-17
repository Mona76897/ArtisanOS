import json
from types import SimpleNamespace

import pytest

import core.listing as listing_module
from core.listing import Listing, ListingError, build_prompt, generate_listing


class FakeModels:
    def __init__(self, text):
        self._text = text
        self.calls = []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(text=self._text)


class FakeClient:
    def __init__(self, text):
        self.models = FakeModels(text)


GOOD = {
    "title": "Handmade Crochet Book Sleeve",
    "tags": ["crochet", "book sleeve", "handmade", "bookish gift"],
    "caption": "A cosy crochet book sleeve made to keep your favourite read safe. DM to order!",
}


def test_returns_validated_listing():
    client = FakeClient(json.dumps(GOOD))
    result = generate_listing(b"fake-image", "image/jpeg", client=client)
    assert isinstance(result, Listing)
    assert result.title == GOOD["title"]
    assert len(client.models.calls) == 1


def test_model_name_comes_from_argument():
    client = FakeClient(json.dumps(GOOD))
    generate_listing(b"x", "image/png", client=client, model="some-model")
    assert client.models.calls[0]["model"] == "some-model"


def test_invalid_json_raises_listing_error():
    client = FakeClient("not json at all")
    with pytest.raises(ListingError):
        generate_listing(b"x", "image/jpeg", client=client)


def test_schema_violation_raises_listing_error():
    bad = dict(GOOD, tags=["only", "two"])
    client = FakeClient(json.dumps(bad))
    with pytest.raises(ListingError):
        generate_listing(b"x", "image/jpeg", client=client)


def test_rejects_unsupported_image_type_without_calling_model():
    client = FakeClient(json.dumps(GOOD))
    with pytest.raises(ListingError):
        generate_listing(b"x", "application/pdf", client=client)
    assert client.models.calls == []


def test_rejects_empty_image():
    client = FakeClient(json.dumps(GOOD))
    with pytest.raises(ListingError):
        generate_listing(b"", "image/jpeg", client=client)


def test_prompt_includes_notes_and_voice_only_when_given():
    plain = build_prompt()
    assert "Seller notes" not in plain
    assert "writing voice" not in plain

    rich = build_prompt(notes="made with cotton yarn", voice="warm and playful")
    assert "made with cotton yarn" in rich
    assert "warm and playful" in rich


def test_provider_errors_become_listing_errors():
    class BrokenModels:
        def generate_content(self, **kwargs):
            raise RuntimeError("429 quota exceeded")

    client = SimpleNamespace(models=BrokenModels())
    with pytest.raises(ListingError) as excinfo:
        generate_listing(b"x", "image/jpeg", client=client)
    assert "429 quota exceeded" in str(excinfo.value)


class FlakyModels:
    """Fails with an HTTP-style code a set number of times, then succeeds."""

    def __init__(self, failures, code):
        self.failures = failures
        self.code = code
        self.calls = 0

    def generate_content(self, **kwargs):
        self.calls += 1
        if self.calls <= self.failures:
            err = RuntimeError(f"{self.code} UNAVAILABLE")
            err.code = self.code
            raise err
        return SimpleNamespace(text=json.dumps(GOOD))


def test_busy_server_503_is_retried_then_succeeds(monkeypatch):
    waits = []
    monkeypatch.setattr(listing_module, "_sleep", waits.append)
    models = FlakyModels(failures=2, code=503)
    result = generate_listing(b"x", "image/jpeg", client=SimpleNamespace(models=models))
    assert result.title == GOOD["title"]
    assert models.calls == 3
    assert waits == list(listing_module.RETRY_DELAYS)


def test_gives_up_after_the_retries_with_a_clear_error(monkeypatch):
    monkeypatch.setattr(listing_module, "_sleep", lambda s: None)
    models = FlakyModels(failures=99, code=503)
    with pytest.raises(ListingError) as excinfo:
        generate_listing(b"x", "image/jpeg", client=SimpleNamespace(models=models))
    assert models.calls == len(listing_module.RETRY_DELAYS) + 1
    assert "503" in str(excinfo.value)


def test_permanent_errors_such_as_404_are_not_retried(monkeypatch):
    monkeypatch.setattr(listing_module, "_sleep", lambda s: None)
    models = FlakyModels(failures=99, code=404)
    with pytest.raises(ListingError):
        generate_listing(b"x", "image/jpeg", client=SimpleNamespace(models=models))
    assert models.calls == 1


def test_prompt_treats_item_as_finished_product_and_keeps_voice_as_style():
    prompt = build_prompt(voice="warm, minimalist, ships across India")
    assert "FINISHED PRODUCT" in prompt
    assert "diy" in prompt  # listed as a tag to avoid
    assert "do not copy these words" in prompt


def test_prompt_pushes_plain_wording_single_maker_and_no_guessing():
    prompt = build_prompt()
    assert "never 'we'" in prompt
    assert "praise filler" in prompt
    assert "only if it is clearly visible or in the seller notes" in prompt
    assert "crochet item" in prompt  # listed as a vague tag to avoid
