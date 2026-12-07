"""Money is always integer paise. Formatting uses Indian digit grouping (1,23,456)."""

from __future__ import annotations


def line_total_paise(unit_price_paise: int, quantity: int) -> int:
    if not isinstance(unit_price_paise, int) or not isinstance(quantity, int):
        raise TypeError("money arithmetic requires integers (paise, units)")
    if unit_price_paise < 0 or quantity < 0:
        raise ValueError("price and quantity must be non-negative")
    return unit_price_paise * quantity


def _group_indian(n: int) -> str:
    s = str(n)
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join(groups + [tail])


def format_inr(paise: int) -> str:
    """₹1,680 for whole rupees; ₹1,680.50 otherwise; negative amounts keep a leading minus."""
    if not isinstance(paise, int):
        raise TypeError("format_inr expects integer paise")
    sign = "-" if paise < 0 else ""
    rupees, rem = divmod(abs(paise), 100)
    text = f"₹{_group_indian(rupees)}"
    if rem:
        text += f".{rem:02d}"
    return sign + text
