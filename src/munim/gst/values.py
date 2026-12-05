"""The six amounts every GST document carries, in one fixed order, summed exactly."""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal
from typing import Final, Literal, NamedTuple

from munim.books import ZERO
from munim.util import total

AmountField = Literal["value", "taxable_value", "igst", "cgst", "sgst", "cess"]
AMOUNT_FIELDS: Final[tuple[AmountField, ...]] = ("value", "taxable_value", "igst", "cgst", "sgst", "cess")


class Values(NamedTuple):
    """Document value, taxable value and the four taxes. ``value`` is what the document totals."""

    value: Decimal
    taxable_value: Decimal
    igst: Decimal
    cgst: Decimal
    sgst: Decimal
    cess: Decimal

    @property
    def tax(self) -> Decimal:
        return total((self.igst, self.cgst, self.sgst, self.cess))

    def get(self, name: AmountField) -> Decimal:
        return {
            "value": self.value,
            "taxable_value": self.taxable_value,
            "igst": self.igst,
            "cgst": self.cgst,
            "sgst": self.sgst,
            "cess": self.cess,
        }[name]

    def negated(self) -> Values:
        return Values(-self.value, -self.taxable_value, -self.igst, -self.cgst, -self.sgst, -self.cess)


ZERO_VALUES: Final = Values(ZERO, ZERO, ZERO, ZERO, ZERO, ZERO)


def sum_values(items: Iterable[Values]) -> Values:
    rows = tuple(items)
    return Values(
        value=total(r.value for r in rows),
        taxable_value=total(r.taxable_value for r in rows),
        igst=total(r.igst for r in rows),
        cgst=total(r.cgst for r in rows),
        sgst=total(r.sgst for r in rows),
        cess=total(r.cess for r in rows),
    )
