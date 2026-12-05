"""Numbers in a Tally export: amounts, quantities and GST rates. See docs/formats/tally.md."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from munim.books import q2

# A currency code or symbol. The minus sign is not a symbol: "₹-5.00" keeps its sign.
_CURRENCY_PREFIX = re.compile(r"^(?:[A-Za-z]{2,3}\.?|[^\w\s.\-]{1,2})\s*")
# A plain decimal: no sign, no exponent, no "Infinity" or "NaN". Anything else is refused.
_PLAIN = re.compile(r"[0-9]{1,24}(?:\.[0-9]{0,12})?|\.[0-9]{1,12}", re.ASCII)
# Sane maxima. An export beyond them is corrupt or hostile, so the voucher is refused.
MAX_AMOUNT = Decimal("999999999999999.99")  # just under 10^15 rupees
MAX_QUANTITY = Decimal("999999999999")  # just under 10^12 units
MAX_GST_RATE = Decimal("100")  # percent


def _amount(text: str) -> Decimal | None:
    """The number in an AMOUNT, or None when empty. Raises ValueError when it is not a number.

    Tally writes foreign-currency amounts as "-$1,000.00 @ ₹83.10/$ = -₹83,100.00": the value in the
    company's base currency, after "=", is used. A leading currency symbol or code ("₹", "$", "USD")
    is dropped, and a rate after "@" without "=" is ignored."""
    t = text.replace(",", "").strip()
    if not t:
        return None
    negative = t.startswith("-")
    if "=" in t:
        t = t.rsplit("=", 1)[1].strip()
        negative = negative or t.startswith("-")
    elif "@" in t:
        t = t.split("@", 1)[0].strip()
    t = _CURRENCY_PREFIX.sub("", t.lstrip("-").strip()).strip()
    negative = negative or t.startswith("-")  # "₹-5.00": the sign after the currency symbol
    t = t.lstrip("-").strip()
    word = t.split()[0] if t else ""
    if not _PLAIN.fullmatch(word):
        raise ValueError(f"amount {text!r} is not a number")
    value = q2(Decimal(word))
    if value > MAX_AMOUNT:
        raise ValueError(f"amount {text!r} is above {MAX_AMOUNT}")
    return -value if negative else value


def _is_decimal(word: str) -> bool:
    """True when Decimal reads ``word`` at all, including exponent and non-finite forms."""
    try:
        Decimal(word)
    except InvalidOperation:
        return False
    return True


def _quantity(text: str) -> tuple[Decimal | None, str | None]:
    """' 1,200 Nos' -> (1200, 'Nos'); ' 10 Nos = 2 Box' -> (10, 'Nos'). The number is made positive:
    Tally gives the direction by ISDEEMEDPOSITIVE. A first word that is no number gives (None, None),
    since a quantity is not money. An exponent, a non-finite value or one above MAX_QUANTITY raises
    ValueError."""
    parts = text.split(None, 1)
    if not parts:
        return None, None
    word = parts[0].replace(",", "")
    digits = word.lstrip("-")
    if not _PLAIN.fullmatch(digits):
        if _is_decimal(word):
            raise ValueError(f"quantity {text.strip()!r} is not a plain number")
        return None, None
    number = Decimal(digits)
    if number > MAX_QUANTITY:
        raise ValueError(f"quantity {text.strip()!r} is above {MAX_QUANTITY}")
    # Only the primary quantity: "Nos = 2 Box" keeps "Nos".
    unit = parts[1].split("=", 1)[0].strip() if len(parts) > 1 else ""
    return number, unit or None


def _rate(text: str) -> Decimal:
    if text.startswith("-"):
        raise ValueError(f"GST rate {text!r} is negative")
    if not _PLAIN.fullmatch(text):
        raise ValueError(f"GST rate {text!r} is not a number")
    rate = Decimal(text)
    if rate > MAX_GST_RATE:
        raise ValueError(f"GST rate {text!r} is above {MAX_GST_RATE}")
    return rate
