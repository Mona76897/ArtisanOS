"""A starting guess for what packaging, courier and fees cost on one sale.

It comes from the Shop settings, so the seller only corrects it when the real cost was different.
"""

from __future__ import annotations

from pydantic import BaseModel

from core.profile import SellerProfile
from core.quote import money


class SuggestedCosts(BaseModel):
    amount: float
    summary: str


def suggest_other_costs(profile: SellerProfile, price: float) -> SuggestedCosts:
    fees = round(price * profile.fee_pct + profile.fixed_fee, 2)
    parts = {"packaging": profile.packaging_cost, "courier": profile.courier_cost, "fees": fees}
    shown = [f"{name} {money(value, profile.currency)}" for name, value in parts.items() if value]
    return SuggestedCosts(
        amount=round(sum(parts.values()), 2),
        summary=", ".join(shown) if shown else "nothing set in Shop settings",
    )
