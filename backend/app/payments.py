"""Tenancy payment balance shared by writes and API responses."""
from decimal import Decimal, ROUND_HALF_UP

TENANT_CHARGE_FIELDS = (
    "tenant_rental", "tenant_deposit", "tenant_utilities_deposit",
    "tenant_key_deposit", "tenant_agent_fee", "tenant_stamping_fee",
)
TENANT_PAYMENT_FIELDS = (*TENANT_CHARGE_FIELDS, "tenant_booking_fee")


def calculate_outstanding(values):
    def value(key):
        return values.get(key) if isinstance(values, dict) else getattr(values, key, None)

    if all(value(key) is None for key in TENANT_PAYMENT_FIELDS):
        return None
    total = sum((Decimal(str(value(key) or 0)) for key in TENANT_CHARGE_FIELDS), Decimal(0))
    return (total - Decimal(str(value("tenant_booking_fee") or 0))).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
