import json
from datetime import date
from types import SimpleNamespace

import pytest

from core import listing as listing_module
from core.voice import VoiceError, VoiceOrder, parse_order_audio

TODAY = date(2026, 12, 17)  # a Thursday


class FakeClient:
    def __init__(self, text=None, errors=()):
        self.text, self.errors, self.calls = text, list(errors), 0
        self.models = SimpleNamespace(generate_content=self._call)

    def _call(self, **kwargs):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return SimpleNamespace(text=self.text)


def parse(text, **kw):
    return parse_order_audio(
        b"audio", "audio/webm;codecs=opus", today=TODAY, client=FakeClient(text), **kw
    )


def test_fills_fields_from_a_good_answer():
    o = parse(
        '{"heard":"Priya ku daisy bouquet 700","customer":"Priya","item":"daisy bouquet",'
        '"source":"instagram","quoted_price":700,"due_date":"2026-12-20"}'
    )
    assert (o.customer, o.item, o.quoted_price, o.due_date, o.source) == (
        "Priya",
        "daisy bouquet",
        700,
        "2026-12-20",
        "instagram",
    )
    assert o.materials_cost is None


def test_missing_fields_stay_empty_not_guessed():
    o = parse('{"heard":"bouquet venum","item":"bouquet"}')
    assert o.quoted_price is None
    assert o.customer is None
    assert o.due_date is None


def test_bad_or_past_dates_are_dropped():
    assert parse('{"item":"x","due_date":"next saturday"}').due_date is None
    assert parse('{"item":"x","due_date":"2026-12-10"}').due_date is None  # in the past
    assert parse('{"item":"x","due_date":"2026-12-17"}').due_date == "2026-12-17"  # today is fine


def test_negative_price_is_rejected():
    with pytest.raises(VoiceError):
        parse('{"item":"x","quoted_price":-5}')


def test_rejects_bad_input_before_calling_the_model():
    client = FakeClient("{}")
    for audio, mime in [
        (b"", "audio/webm"),
        (b"x", "image/png"),
        (b"x" * (5 * 1024 * 1024 + 1), "audio/webm"),
    ]:
        with pytest.raises(VoiceError):
            parse_order_audio(audio, mime, today=TODAY, client=client)
    assert client.calls == 0


def test_retries_when_google_is_busy(monkeypatch):
    monkeypatch.setattr(listing_module, "_sleep", lambda s: None)
    busy = type("Busy", (Exception,), {"code": 503})()
    client = FakeClient('{"item":"keychain"}', errors=[busy])
    o = parse_order_audio(b"a", "audio/webm", today=TODAY, client=client)
    assert o.item == "keychain"
    assert client.calls == 2


def test_garbage_answer_is_a_clear_error():
    with pytest.raises(VoiceError):
        parse("not json")


def test_hours_are_read_and_zero_means_not_said():
    assert parse('{"item":"x","hours":8}').hours == 8
    assert parse('{"item":"x","hours":0}').hours is None


def test_schema_only_uses_keywords_gemini_accepts():
    # Gemini rejects keywords such as exclusiveMinimum; that once broke real voice orders.
    text = json.dumps(VoiceOrder.model_json_schema())
    for banned in ("exclusiveMinimum", "exclusiveMaximum", "multipleOf", "pattern"):
        assert banned not in text


def test_several_items_come_back_as_lines():
    o = parse(
        '{"customer":"Monah","lines":[{"name":"nazar key chain"},'
        '{"name":"heart key chain","price":120,"hours":0}],"materials_cost":80,"hours":2}'
    )
    assert [line.name for line in o.lines] == ["nazar key chain", "heart key chain"]
    assert o.lines[1].price == 120
    assert o.lines[1].hours is None
    assert o.materials_cost == 80
    assert o.hours == 2


def test_a_single_item_has_no_lines():
    assert parse('{"item":"bouquet"}').lines == []


def test_the_prompt_explains_days_la_and_lines():
    from core.voice import build_prompt

    text = build_prompt(TODAY)
    assert "days-la" in text
    assert "DIFFERENT items" in text
