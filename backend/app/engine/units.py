"""Unit conversions, applied at the input boundary (spec section 6.1).

All internal W&B/fuel math is in pounds and inches. Inputs may arrive in kg
(loads) or US gallons (fuel); convert here, once, and compute in lb/in.
"""

from __future__ import annotations

KG_TO_LB = 2.20462


def kg_to_lb(kg: float) -> float:
    return kg * KG_TO_LB


def lb_to_kg(lb: float) -> float:
    return lb / KG_TO_LB


def usg_to_lb(usg: float, density_lb_per_usg: float = 6.0) -> float:
    """US gallons of fuel -> pounds. AvGas 100LL ~6.0 lb/USG (configurable)."""
    return usg * density_lb_per_usg
