"""Demo master data: SKUs, pack hierarchies, retailers.

Prices, pack sizes and GST rates here are DEMO values. In production they come
from the distributor's item master / HSN rate table, not from this file.

Every SKU declares which trade units are *valid for it* and what each unit is
worth in the SKU's base unit. That table is what lets the code reject
"2 bori Maggi" or "1 tin Parle-G" instead of letting a language model guess.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction

HOME_STATE = "27"  # distributor's GST state code (Maharashtra, demo)


@dataclass(frozen=True)
class Sku:
    sku_id: str
    name: str
    aliases: tuple[str, ...]
    hsn: str
    gst_rate: Decimal            # percent, demo value
    base_unit: str               # smallest sellable unit (never fractional)
    price: Decimal               # taxable price per base unit, INR
    units: dict[str, Fraction]   # canonical trade unit -> base units
    default_unit: str            # assumed when the speaker gives no unit
    typical_max: int             # in default_unit; above this we force a digit read-back


@dataclass(frozen=True)
class Retailer:
    retailer_id: str
    name: str
    aliases: tuple[str, ...]
    state_code: str
    credit_limit: Decimal
    vpa: str = "demo@upi"


F = Fraction
SKUS: tuple[Sku, ...] = (
    Sku("PARLEG", "Parle-G Gluco 56g", ("parle", "parleg", "parle-g", "parle g", "glucose"),
        "1905", Decimal("18"), "packet", Decimal("4.24"),
        {"packet": F(1), "dozen": F(12), "carton": F(144)}, "carton", 40),
    Sku("MAGGI", "Maggi Masala 70g", ("maggi", "magi", "noodles", "maggie"),
        "1902", Decimal("12"), "packet", Decimal("12.50"),
        {"packet": F(1), "dozen": F(12), "carton": F(96)}, "carton", 30),
    Sku("OIL1L", "Fortune Sunflower Oil 1L pouch", ("fortune", "tel", "oil", "sunflower", "refined"),
        "1512", Decimal("5"), "pouch", Decimal("128.00"),
        {"pouch": F(1), "dozen": F(12), "carton": F(12)}, "carton", 40),
    Sku("OIL15T", "Fortune Sunflower Oil 15L tin", ("tin tel", "tin oil", "dabba tel", "tel", "oil", "fortune", "sunflower"),
        "1512", Decimal("5"), "tin", Decimal("1890.00"),
        {"tin": F(1)}, "tin", 15),
    Sku("ATTA10", "Aashirvaad Atta 10kg", ("atta", "aata", "aashirvaad", "ashirvad", "flour"),
        "1101", Decimal("0"), "bag", Decimal("385.00"),
        {"bag": F(1)}, "bag", 60),
    Sku("SALT1", "Tata Salt 1kg", ("salt", "namak", "tata namak", "tata salt"),
        "2501", Decimal("0"), "packet", Decimal("26.00"),
        {"packet": F(1), "carton": F(25), "bori": F(25)}, "carton", 40),
    Sku("SUGAR", "Sugar loose (S30)", ("sugar", "chini", "cheeni", "shakkar"),
        "1701", Decimal("5"), "kg", Decimal("43.00"),
        {"kg": F(1), "bori": F(50), "quintal": F(100)}, "bori", 40),
)

RETAILERS: tuple[Retailer, ...] = (
    Retailer("R001", "Sharma General Store", ("sharma", "sharma store", "sharma general", "sharma ji"),
             "27", Decimal("50000"), "sharmastore@upi"),
    Retailer("R002", "Gupta Kirana", ("gupta", "gupta kirana", "gupta ji"),
             "27", Decimal("20000"), "guptakirana@upi"),
    Retailer("R003", "Raj Traders", ("raj", "raj traders", "raj trader"),
             "24", Decimal("100000"), "rajtraders@upi"),
    Retailer("R004", "Verma Super Mart", ("verma", "verma mart", "verma super", "verma ji"),
             "27", Decimal("30000"), "vermamart@upi"),
)

SKU_BY_ID = {s.sku_id: s for s in SKUS}
RETAILER_BY_ID = {r.retailer_id: r for r in RETAILERS}
