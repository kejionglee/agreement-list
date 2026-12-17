"""Import agreement rows from a CSV export with row-scoped validation.

The legacy ``Book1.csv`` export does not contain agreement type and leaves PBB
blank on many rows.  Those values must be supplied explicitly through CLI
defaults; they are never guessed silently.
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, Iterable

from app.database import SessionLocal
from app import models, schemas


DEFAULT_CSV_PATH = Path("Book1.csv")


def _norm_header(name: str) -> str:
    """Normalize header names from the CSV (trim and collapse spaces)."""
    return " ".join((name or "").strip().split())


# Map Excel headers -> Agreement model field names
COLUMN_MAP: Dict[str, str] = {
    "Landlord": "landlord",
    "Landlord IC": "landlord_ic",
    "Adderess": "address",  # note: header is misspelled in source
    "L. Company": "l_company",
    "L. Co No": "l_co_no",
    "Tenant": "tenant",
    "Tenant IC": "tenant_ic",
    "Tenant Address": "tenant_address",
    "Emergency HP": "tenant_emergency_phone",
    "Emergency Name": "tenant_emergency_name",
    "Emergency Relationship": "tenant_emergency_relationship",
    "Race": "tenant_race",
    "Nationality": "tenant_nationality",
    "Duration (M)": "tenant_duration_months",
    "Duration (Y)": "tenant_duration_years",
    "Tenant Rental": "tenant_rental",
    "Deposit": "tenant_deposit",
    "Utilities Deposit": "tenant_utilities_deposit",
    "Key Deposit": "tenant_key_deposit",
    "Agent Fee": "tenant_agent_fee",
    "Stamping Fee": "tenant_stamping_fee",
    "Job": "tenant_job",
    "Tenant Company (Employer)": "tenant_employer",
    "Booking fee": "tenant_booking_fee",
    "Booking Fee": "tenant_booking_fee",
    "Outstanding": "tenant_outstanding",
    "Demised Premises": "demised_premises",
    "Start Date": "start_date",
    "End Date": "end_date",
    "Authorised Name": "authorised_name",
    "Authorised IC": "authorised_ic",
    "Authorised Add": "authorised_add",
    "Relationship": "relationship",
    # "Close Month" is parsed as a fallback for Year/Month below.
    "Closed Amount": "seller_closed_amount",
    "Rental": "seller_closed_amount",
    "Rent or Sale": "rent_or_sale",
    "Listed ?": "listed",
    "Listed Com.": "listed_com",
    "Owner Com.": "owner_com",
    "A.Owner Com.": "owner_com",
    "Tenant Comm": "tenant_comm",
    "A .Tenant Comm": "tenant_comm",
    "Total Receivable": "total_receivable",
    "Inland Amt": "inland_amt",
    "Agent Amt": "agent_amt",
    "Inland % (Seller)": "inland_pct",
    "Inland %": "inland_pct",
    "Agent % (Seller)": "agent_pct",
    "Agent %": "agent_pct",
    "Inland % (Buyer)": "inland_pct_buyer",
    "Agent % (Buyer)": "agent_pct_buyer",
    "Bank": "bank",
    "account No": "account_no",
    "Owner Phone": "owner_phone",
    "PBB": "pbb",
    "Email": "email",
    "Tenant Phone": "tenant_phone",
    "Tenant Email": "tenant_email",
    "PBA": "pba",
    "Meter": "meter",
    "Tenant Bank": "tenant_bank",
    "Tenant B. No": "tenant_b_no",
    "Alternate Owner": "alternate_owner",
    "Alternate Owner IC": "alternate_owner_ic",
    "A. Owner Bank": "a_owner_bank",
    "A. Owner Bank AC": "a_owner_bank_ac",
    "Year": "year",
    "Month": "month",
}

DECIMAL_FIELDS = {
    "seller_closed_amount", "buyer_closed_amount", "listed_com", "owner_com",
    "tenant_comm", "total_receivable", "inland_amt", "agent_amt", "listed_pct",
    "seller_pct", "buyer_pct", "inland_pct", "agent_pct", "inland_pct_buyer",
    "agent_pct_buyer", "tenant_rental", "tenant_deposit",
    "tenant_utilities_deposit", "tenant_key_deposit", "tenant_agent_fee",
    "tenant_stamping_fee", "tenant_booking_fee", "tenant_outstanding",
}
INTEGER_FIELDS = {"year", "month", "tenant_duration_months", "tenant_duration_years"}


@dataclass(frozen=True)
class ImportResult:
    agreements: list[models.Agreement]
    errors: list[str]


def parse_date(value: str):
    value = (value or "").strip()
    if not value:
        return None
    for fmt in (
        "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%m/%d/%y", "%m/%d/%Y",
        "%d/%m/%y", "%d-%b-%y", "%d-%b-%Y", "%d-%B-%y", "%d-%B-%Y",
    ):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"unrecognized date format: {value!r}")


def parse_number(value: str):
    value = (value or "").strip()
    if not value or value in {"-", "–"}:
        return None
    value = value.replace(",", "")
    if value.endswith("%"):
        value = value[:-1].strip()
    return Decimal(value)


def _parse_row(
    row: dict[str, str],
    *,
    default_rent_or_sale: str | None,
    default_pbb: str | None,
) -> dict[str, Any]:
    normalized_row = {_norm_header(key): value for key, value in row.items() if key is not None}
    data: Dict[str, Any] = {}

    for excel_col, model_field in COLUMN_MAP.items():
        raw = normalized_row.get(excel_col, "") or ""
        if not raw.strip() and data.get(model_field) is not None:
            continue
        if model_field in {"start_date", "end_date"}:
            data[model_field] = parse_date(raw)
        elif model_field in DECIMAL_FIELDS:
            data[model_field] = parse_number(raw)
        elif model_field in INTEGER_FIELDS:
            data[model_field] = int(raw.strip()) if raw.strip() else None
        else:
            data[model_field] = raw.strip() or None

    close_month = (normalized_row.get("Close Month") or "").strip()
    if close_month and (data.get("year") is None or data.get("month") is None):
        parsed_close_month = datetime.strptime(close_month, "%b-%y")
        data["year"] = data.get("year") or parsed_close_month.year
        data["month"] = data.get("month") or parsed_close_month.month

    data["rent_or_sale"] = data.get("rent_or_sale") or default_rent_or_sale
    data["pbb"] = data.get("pbb") or default_pbb
    # Historical exports contain already-calculated commission columns but no
    # seller/buyer rate columns. Preserve those records without weakening the
    # live POST /api/agreements validation contract.
    return schemas.AgreementCreate.model_validate(
        data, context={"historical_import": True}
    ).model_dump()


def read_import_rows(
    rows: Iterable[dict[str, str]],
    *,
    default_rent_or_sale: str | None = None,
    default_pbb: str | None = None,
) -> ImportResult:
    agreements: list[models.Agreement] = []
    errors: list[str] = []
    for row_number, row in enumerate(rows, start=2):
        try:
            values = _parse_row(
                row,
                default_rent_or_sale=default_rent_or_sale,
                default_pbb=default_pbb,
            )
            agreements.append(models.Agreement(**values))
        except Exception as exc:  # row boundary intentionally includes conversion and validation
            errors.append(f"Row {row_number}: {exc}")
    return ImportResult(agreements=agreements, errors=errors)


def _print_errors(errors: list[str]) -> None:
    if not errors:
        return
    print(f"Rejected {len(errors)} row(s):")
    for message in errors[:50]:
        print(f"  {message}")
    if len(errors) > 50:
        print(f"  … and {len(errors) - 50} more")


def main(
    csv_path: Path = DEFAULT_CSV_PATH,
    *,
    default_rent_or_sale: str | None = None,
    default_pbb: str | None = None,
    skip_invalid: bool = False,
    dry_run: bool = False,
) -> ImportResult:
    with csv_path.open(newline="", encoding="utf-8-sig") as source:
        result = read_import_rows(
            csv.DictReader(source),
            default_rent_or_sale=default_rent_or_sale,
            default_pbb=default_pbb,
        )

    _print_errors(result.errors)
    if result.errors and not skip_invalid:
        raise ValueError(
            "Import validation failed. No rows were written. "
            "Fix the reported rows or rerun with --skip-invalid."
        )
    if not result.agreements:
        raise ValueError("No valid agreement rows were found.")

    if dry_run:
        print(f"Dry run: {len(result.agreements)} valid agreement(s); database unchanged.")
        return result

    db = SessionLocal()
    try:
        db.add_all(result.agreements)
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
    print(f"Imported {len(result.agreements)} agreements from {csv_path}")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Validate and import agreement rows from CSV.")
    parser.add_argument("csv_path", nargs="?", type=Path, default=DEFAULT_CSV_PATH)
    parser.add_argument("--default-rent-or-sale", choices=("Rent", "Sale"))
    parser.add_argument("--default-pbb", choices=("Yes", "No"))
    parser.add_argument(
        "--skip-invalid",
        action="store_true",
        help="Commit valid rows and report rejected rows instead of aborting the whole import.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Validate without writing to the database.")
    args = parser.parse_args()
    main(
        args.csv_path,
        default_rent_or_sale=args.default_rent_or_sale,
        default_pbb=args.default_pbb,
        skip_invalid=args.skip_invalid,
        dry_run=args.dry_run,
    )
