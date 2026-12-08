"""Volume requests ("10 litres of Saffola Gold") to explicit pack options.

README rule: Saffola Gold is represented as 1-litre packs, so 10 litres = 10 units by
default. Other pack combinations are offered only as explicit alternatives; nothing here
adds to the cart. Boxes/cartons are never converted (no conversion data is supplied).
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from app.business.scope import RetailerScope
from app.domain.money import line_total_paise

DEFAULT_PACK_ML = 1000.0  # README: 1-litre packs are the default interpretation


class PackOption(BaseModel):
    model_config = ConfigDict(frozen=True)

    lines: list[tuple[str, int]]  # (sku_id, units)
    total_paise: int
    is_default: bool
    feasible: bool                # every line within mapped distributor stock


def volume_options(scope: RetailerScope, product_name: str, total_ml: float,
                   unit: str = "ml") -> list[PackOption]:
    """Exact pack combinations for a total volume (ml) or weight (g) of one product line.

    Only liquids have a README default (1-litre packs); weights are always offered as
    explicit options. Default first, then by total price.
    """
    packs = sorted((p for p in scope._catalogue.all()
                    if p.product_name == product_name and p.pack_unit == unit and p.pack_amount),
                   key=lambda p: p.pack_amount, reverse=True)
    if not packs or total_ml <= 0:
        return []
    stock = {s.sku_id: s.available_units for s in scope.stock([p.sku_id for p in packs])}

    combos: list[list[tuple[str, int]]] = []
    for p in packs:  # single-pack combinations
        n = total_ml / p.pack_amount
        if n == int(n):
            combos.append([(p.sku_id, int(n))])
    if len(packs) >= 2:  # mixed: k large packs plus the remainder in the next size down
        large, small = packs[0], packs[1]
        for k in range(1, int(total_ml // large.pack_amount) + 1):
            rest = total_ml - k * large.pack_amount
            if rest > 0 and (rest / small.pack_amount) == int(rest / small.pack_amount):
                combos.append([(large.sku_id, k), (small.sku_id, int(rest / small.pack_amount))])

    price = {p.sku_id: p.billing_price_paise for p in packs}
    pack_ml = {p.sku_id: p.pack_amount for p in packs}
    options = []
    for lines in combos:
        is_default = unit == "ml" and len(lines) == 1 and pack_ml[lines[0][0]] == DEFAULT_PACK_ML
        options.append(PackOption(
            lines=lines,
            total_paise=sum(line_total_paise(price[s], n) for s, n in lines),
            is_default=is_default,
            feasible=all(n <= stock.get(s, 0) for s, n in lines)))
    return sorted(options, key=lambda o: (not o.is_default, o.total_paise))
