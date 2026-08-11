"""Calendar-duration helpers shared by API and document output."""

from calendar import monthrange
from datetime import date, timedelta
from typing import Optional


def _add_months_clamped(value: date, months: int) -> date:
    month_index = value.year * 12 + value.month - 1 + months
    year, zero_based_month = divmod(month_index, 12)
    month = zero_based_month + 1
    day = min(value.day, monthrange(year, month)[1])
    return date(year, month, day)


def calculate_tenant_duration(
    start_date: Optional[date],
    end_date: Optional[date],
) -> tuple[Optional[int], Optional[int]]:
    """Return complete years (minimum one) and rounded-up total months."""
    if not start_date or not end_date or end_date < start_date:
        return None, None

    total_months = max(
        0,
        (end_date.year - start_date.year) * 12
        + end_date.month
        - start_date.month
        + 1,
    )

    def period_end(months: int) -> date:
        return _add_months_clamped(start_date, months) - timedelta(days=1)

    while total_months > 0 and period_end(total_months) > end_date:
        total_months -= 1
    while period_end(total_months + 1) <= end_date:
        total_months += 1

    # Any days beyond the last complete calendar month count as another month.
    if period_end(total_months) < end_date:
        total_months += 1

    years = max(1, total_months // 12) if total_months else 0
    return years, total_months


def resolve_tenant_duration(
    start_date: Optional[date],
    end_date: Optional[date],
    stored_years: Optional[int],
    stored_months: Optional[int],
) -> tuple[Optional[int], Optional[int]]:
    """Prefer a date-derived duration, falling back to stored legacy values."""
    years, months = calculate_tenant_duration(start_date, end_date)
    if years is None and months is None:
        return stored_years, stored_months
    return years, months
