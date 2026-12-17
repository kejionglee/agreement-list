"""CRUD operations for agreements."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import sqlite3
import time
from typing import Optional
from sqlalchemy.orm import Session
from sqlalchemy import or_, func, case, cast, String, update as sql_update
from sqlalchemy.exc import OperationalError, SQLAlchemyError

from app import models, schemas
from app.duration import resolve_tenant_duration
from app.payments import calculate_outstanding
from app.party_identity import (
    active_party_name,
    identity_normalization_updates,
    party_type,
    visible_identity_value,
)

_AGREEMENT_COLUMN_NAMES = set(models.Agreement.__table__.columns.keys())

_LANDLORD_IS_COMPANY = (
    func.lower(func.trim(func.coalesce(models.Agreement.landlord_type, "")))
    == "company"
)
_TENANT_IS_COMPANY = (
    func.lower(func.trim(func.coalesce(models.Agreement.tenant_type, "")))
    == "company"
)
_LANDLORD_DISPLAY = case(
    (_LANDLORD_IS_COMPANY, models.Agreement.l_company),
    else_=models.Agreement.landlord,
)
_TENANT_DISPLAY = case(
    (_TENANT_IS_COMPANY, models.Agreement.tenant_company),
    else_=models.Agreement.tenant,
)
_VISIBLE_IDENTITY_COLUMNS = {
    "landlord_type": case((_LANDLORD_IS_COMPANY, "company"), else_="personal"),
    "landlord": case((_LANDLORD_IS_COMPANY, None), else_=models.Agreement.landlord),
    "landlord_ic": case((_LANDLORD_IS_COMPANY, None), else_=models.Agreement.landlord_ic),
    "l_company": case((_LANDLORD_IS_COMPANY, models.Agreement.l_company), else_=None),
    "l_co_no": case((_LANDLORD_IS_COMPANY, models.Agreement.l_co_no), else_=None),
    "landlord_rep_name": case(
        (_LANDLORD_IS_COMPANY, models.Agreement.landlord_rep_name), else_=None
    ),
    "landlord_rep_ic": case(
        (_LANDLORD_IS_COMPANY, models.Agreement.landlord_rep_ic), else_=None
    ),
    "tenant_type": case((_TENANT_IS_COMPANY, "company"), else_="personal"),
    "tenant": case((_TENANT_IS_COMPANY, None), else_=models.Agreement.tenant),
    "tenant_ic": case((_TENANT_IS_COMPANY, None), else_=models.Agreement.tenant_ic),
    "tenant_company": case(
        (_TENANT_IS_COMPANY, models.Agreement.tenant_company), else_=None
    ),
    "tenant_co_no": case((_TENANT_IS_COMPANY, models.Agreement.tenant_co_no), else_=None),
    "tenant_rep_name": case(
        (_TENANT_IS_COMPANY, models.Agreement.tenant_rep_name), else_=None
    ),
    "tenant_rep_ic": case(
        (_TENANT_IS_COMPANY, models.Agreement.tenant_rep_ic), else_=None
    ),
}
_DISPLAY_FILTERS = {
    **_VISIBLE_IDENTITY_COLUMNS,
    "landlord_display": _LANDLORD_DISPLAY,
    "tenant_display": _TENANT_DISPLAY,
}

# All visible text columns for wide search. Inactive legacy identity branches
# are represented as NULL CASE arms so their hidden values cannot match.
_TEXT_COLS = [
    *[
        _VISIBLE_IDENTITY_COLUMNS[field_name]
        for field_name in (
            "landlord", "landlord_ic", "landlord_rep_name", "landlord_rep_ic",
            "l_company", "l_co_no", "tenant", "tenant_ic", "tenant_company",
            "tenant_co_no", "tenant_rep_name", "tenant_rep_ic",
        )
    ],
    models.Agreement.address,
    models.Agreement.tenant_address,
    models.Agreement.tenant_emergency_phone,
    models.Agreement.tenant_emergency_name,
    models.Agreement.tenant_emergency_relationship,
    models.Agreement.tenant_race,
    models.Agreement.tenant_nationality,
    models.Agreement.tenant_job,
    models.Agreement.tenant_employer,
    models.Agreement.demised_premises,
    models.Agreement.demised_type,
    models.Agreement.demised_block_building,
    models.Agreement.demised_unit_level,
    models.Agreement.room_no,
    models.Agreement.carplate,
    models.Agreement.demised_street,
    models.Agreement.demised_city,
    models.Agreement.demised_state,
    models.Agreement.demised_postcode,
    models.Agreement.authorised_name,
    models.Agreement.authorised_ic,
    models.Agreement.authorised_add,
    models.Agreement.relationship,
    models.Agreement.rent_or_sale,
    models.Agreement.bank,
    models.Agreement.account_no,
    models.Agreement.owner_phone,
    models.Agreement.email,
    models.Agreement.tenant_phone,
    models.Agreement.tenant_email,
    models.Agreement.alternate_owner,
    models.Agreement.alternate_owner_ic,
]

_SORTABLE = {
    "id": models.Agreement.id,
    "landlord": _LANDLORD_DISPLAY,
    "tenant": _TENANT_DISPLAY,
    "start_date": models.Agreement.start_date,
    "end_date": models.Agreement.end_date,
    "seller_closed_amount": models.Agreement.seller_closed_amount,
    "buyer_closed_amount": models.Agreement.buyer_closed_amount,
    "total_receivable": models.Agreement.total_receivable,
    "rent_or_sale": models.Agreement.rent_or_sale,
    "year": models.Agreement.year,
    "month": models.Agreement.month,
    "demised_premises": models.Agreement.demised_premises,
    "demised_city": models.Agreement.demised_city,
    "demised_state": models.Agreement.demised_state,
    "demised_postcode": models.Agreement.demised_postcode,
}
SORTABLE_COLUMNS = frozenset(_SORTABLE)


def _apply_search(q, search: Optional[str]):
    if not search or not search.strip():
        return q
    term = f"%{search.strip()}%"
    return q.filter(or_(*[col.ilike(term) for col in _TEXT_COLS]))


def get_agreement(db: Session, id: int) -> Optional[models.Agreement]:
    return db.query(models.Agreement).filter(models.Agreement.id == id).first()


def _apply_filters(q, year: Optional[int] = None, month: Optional[int] = None, rent_or_sale: Optional[str] = None):
    if year is not None:
        q = q.filter(models.Agreement.year == year)
    if month is not None:
        q = q.filter(models.Agreement.month == month)
    if rent_or_sale and rent_or_sale.strip():
        q = q.filter(
            func.lower(func.trim(func.coalesce(models.Agreement.rent_or_sale, "")))
            == rent_or_sale.strip().lower()
        )
    return q


def _apply_column_filters(q, col_filters: Optional[dict] = None):
    if not col_filters:
        return q
    for col_name, term in col_filters.items():
        if col_name not in _AGREEMENT_COLUMN_NAMES and col_name not in _DISPLAY_FILTERS:
            continue
        col_attr = (
            _DISPLAY_FILTERS[col_name]
            if col_name in _DISPLAY_FILTERS
            else getattr(models.Agreement, col_name)
        )
        if isinstance(term, str):
            # Compatibility with the original delimiter-based query contract.
            values = [v.strip() for v in term.split("||") if v.strip()]
        elif isinstance(term, (list, tuple)):
            # JSON-array filters are already validated by the API parser. Keep
            # their strings byte-for-byte so delimiters and whitespace remain
            # meaningful column values.
            values = [value for value in term if isinstance(value, str)]
        else:
            values = []
        if values:
            q = q.filter(cast(col_attr, String).in_(values))
    return q


def get_distinct_column_values(db: Session, col_name: str) -> list:
    if col_name not in _AGREEMENT_COLUMN_NAMES and col_name not in _DISPLAY_FILTERS:
        return []
    col_attr = (
        _DISPLAY_FILTERS[col_name]
        if col_name in _DISPLAY_FILTERS
        else getattr(models.Agreement, col_name)
    )
    rows = (
        db.query(cast(col_attr, String))
        .filter(col_attr.isnot(None))
        .filter(cast(col_attr, String) != "")
        .distinct()
        .all()
    )
    vals = [r[0] for r in rows if r[0] and r[0].strip()]
    def sort_key(v: str):
        try:
            return (0, float(v), "")
        except ValueError:
            return (1, 0.0, v.lower())
    return sorted(set(vals), key=sort_key)


def get_agreements(
    db: Session,
    skip: int = 0,
    limit: int = 100,
    search: Optional[str] = None,
    sort_by: str = "id",
    sort_dir: str = "desc",
    year: Optional[int] = None,
    month: Optional[int] = None,
    rent_or_sale: Optional[str] = None,
    col_filters: Optional[dict] = None,
) -> list[models.Agreement]:
    q = _apply_search(db.query(models.Agreement), search)
    q = _apply_filters(q, year=year, month=month, rent_or_sale=rent_or_sale)
    q = _apply_column_filters(q, col_filters)
    col = _SORTABLE.get(sort_by, models.Agreement.id)
    q = q.order_by(
        col.desc() if sort_dir == "desc" else col.asc(),
        models.Agreement.id.desc() if sort_dir == "desc" else models.Agreement.id.asc(),
    )
    return q.offset(skip).limit(limit).all()


def get_agreements_export_chunk(
    db: Session,
    *,
    before_id: Optional[int] = None,
    limit: int = 500,
    search: Optional[str] = None,
    year: Optional[int] = None,
    month: Optional[int] = None,
    rent_or_sale: Optional[str] = None,
    col_filters: Optional[dict] = None,
) -> list[models.Agreement]:
    """Return one stable ID-keyset page for a streamed export."""
    q = _apply_search(db.query(models.Agreement), search)
    q = _apply_filters(q, year=year, month=month, rent_or_sale=rent_or_sale)
    q = _apply_column_filters(q, col_filters)
    if before_id is not None:
        q = q.filter(models.Agreement.id < before_id)
    return q.order_by(models.Agreement.id.desc()).limit(limit).all()


def get_agreements_count(
    db: Session,
    search: Optional[str] = None,
    year: Optional[int] = None,
    month: Optional[int] = None,
    rent_or_sale: Optional[str] = None,
    col_filters: Optional[dict] = None,
) -> int:
    q = _apply_search(db.query(models.Agreement), search)
    q = _apply_filters(q, year=year, month=month, rent_or_sale=rent_or_sale)
    q = _apply_column_filters(q, col_filters)
    return q.count()


def _landlord_key(r: models.Agreement) -> tuple:
    t = party_type(r, "landlord")
    name = str(active_party_name(r, "landlord") or "").strip()
    return (t, name)


def _tenant_key(r: models.Agreement) -> tuple:
    t = party_type(r, "tenant")
    name = str(active_party_name(r, "tenant") or "").strip()
    return (t, name)


def get_distinct_landlords(db: Session) -> list[dict]:
    """Return unique landlords (by type + name/company), each with full landlord fields from latest agreement."""
    rows = db.query(models.Agreement).order_by(models.Agreement.id.desc()).all()
    seen = set()
    out = []
    for r in rows:
        key = _landlord_key(r)
        if not key[1]:
            continue
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "landlord_type": party_type(r, "landlord"),
            "landlord": visible_identity_value(r, "landlord"),
            "landlord_ic": visible_identity_value(r, "landlord_ic"),
            "landlord_rep_name": visible_identity_value(r, "landlord_rep_name"),
            "landlord_rep_ic": visible_identity_value(r, "landlord_rep_ic"),
            "address": r.address,
            "l_company": visible_identity_value(r, "l_company"),
            "l_co_no": visible_identity_value(r, "l_co_no"),
            "owner_phone": r.owner_phone,
            "email": r.email,
            "bank": r.bank,
            "account_no": r.account_no,
        })
    return out


def get_distinct_tenants(db: Session) -> list[dict]:
    """Return unique tenants (by type + name/company), each with full tenant fields from latest agreement."""
    rows = db.query(models.Agreement).order_by(models.Agreement.id.desc()).all()
    seen = set()
    out = []
    for r in rows:
        key = _tenant_key(r)
        if not key[1]:
            continue
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "tenant_type": party_type(r, "tenant"),
            "tenant": visible_identity_value(r, "tenant"),
            "tenant_ic": visible_identity_value(r, "tenant_ic"),
            "tenant_company": visible_identity_value(r, "tenant_company"),
            "tenant_co_no": visible_identity_value(r, "tenant_co_no"),
            "tenant_rep_name": visible_identity_value(r, "tenant_rep_name"),
            "tenant_rep_ic": visible_identity_value(r, "tenant_rep_ic"),
            "tenant_address": r.tenant_address,
            "tenant_phone": r.tenant_phone,
            "tenant_email": r.tenant_email,
            "tenant_emergency_phone": r.tenant_emergency_phone,
            "tenant_emergency_name": r.tenant_emergency_name,
            "tenant_emergency_relationship": r.tenant_emergency_relationship,
            "tenant_race": r.tenant_race,
            "tenant_nationality": r.tenant_nationality,
            "tenant_duration_months": r.tenant_duration_months,
            "tenant_duration_years": r.tenant_duration_years,
            "tenant_rental": r.tenant_rental,
            "tenant_deposit": r.tenant_deposit,
            "tenant_utilities_deposit": r.tenant_utilities_deposit,
            "tenant_key_deposit": r.tenant_key_deposit,
            "tenant_agent_fee": r.tenant_agent_fee,
            "tenant_stamping_fee": r.tenant_stamping_fee,
            "tenant_job": r.tenant_job,
            "tenant_employer": r.tenant_employer,
            "tenant_booking_fee": r.tenant_booking_fee,
            "tenant_outstanding": calculate_outstanding(r),
            "pba": r.pba,
            "meter": r.meter,
            "tenant_bank": r.tenant_bank,
            "tenant_b_no": r.tenant_b_no,
        })
    return out


def get_report_by_month(
    db: Session,
    year: Optional[int] = None,
) -> list[dict]:
    """Aggregate amounts by year/month. Returns list of { year, month, count, total_receivable, total_closed, ... }."""
    q = (
        db.query(
            models.Agreement.year,
            models.Agreement.month,
            func.count(models.Agreement.id).label("count"),
            func.coalesce(func.sum(models.Agreement.total_receivable), 0).label("total_receivable"),
            func.coalesce(func.sum(models.Agreement.seller_closed_amount), 0).label("seller_closed"),
            func.coalesce(func.sum(models.Agreement.buyer_closed_amount), 0).label("buyer_closed"),
            func.coalesce(func.sum(models.Agreement.inland_amt), 0).label("inland_amt"),
            func.coalesce(func.sum(models.Agreement.agent_amt), 0).label("agent_amt"),
            func.coalesce(func.sum(models.Agreement.owner_com), 0).label("owner_com"),
            func.coalesce(func.sum(models.Agreement.tenant_comm), 0).label("tenant_comm"),
        )
        .filter(
            models.Agreement.year.isnot(None),
            models.Agreement.month.isnot(None),
        )
        .group_by(models.Agreement.year, models.Agreement.month)
        .order_by(models.Agreement.year.desc(), models.Agreement.month.desc())
    )
    if year is not None:
        q = q.filter(models.Agreement.year == year)
    rows = q.all()
    return [
        {
            "year": r.year,
            "month": r.month,
            "count": r.count,
            "total_receivable": float(r.total_receivable),
            "seller_closed": float(r.seller_closed),
            "buyer_closed": float(r.buyer_closed),
            "inland_amt": float(r.inland_amt),
            "agent_amt": float(r.agent_amt),
            "owner_com": float(r.owner_com),
            "tenant_comm": float(r.tenant_comm),
        }
        for r in rows
    ]


def get_stats(
    db: Session,
    search: Optional[str] = None,
    year: Optional[int] = None,
    month: Optional[int] = None,
    rent_or_sale: Optional[str] = None,
    col_filters: Optional[dict] = None,
) -> dict:
    base = _apply_column_filters(
        _apply_filters(_apply_search(db.query(models.Agreement), search),
                       year=year, month=month, rent_or_sale=rent_or_sale),
        col_filters,
    )

    total = base.count()
    pbb_yes_expr = func.lower(func.trim(func.coalesce(models.Agreement.pbb, ""))).in_(
        ("yes", "y", "true", "1")
    )
    pbb_count = (
        base.with_entities(
            func.coalesce(
                func.sum(
                    case(
                        (pbb_yes_expr, 1),
                        else_=0,
                    )
                ),
                0,
            )
        ).scalar()
        or 0
    )

    def _breakdown(kind: str) -> dict:
        q = base.filter(
            func.lower(func.trim(func.coalesce(models.Agreement.rent_or_sale, "")))
            == kind
        )
        agg = q.with_entities(
            func.sum(
                case(
                    (pbb_yes_expr, 1),
                    else_=0,
                )
            ).label("pbb_count"),
            func.count(models.Agreement.id).label("closed_qty"),
            func.coalesce(
                func.sum(
                    case(
                        (
                            (models.Agreement.seller_closed_amount.isnot(None))
                            & (models.Agreement.seller_closed_amount != 0)
                            & (models.Agreement.buyer_closed_amount.isnot(None))
                            & (models.Agreement.buyer_closed_amount != 0),
                            (func.coalesce(models.Agreement.seller_closed_amount, 0) + func.coalesce(models.Agreement.buyer_closed_amount, 0)) / 2,
                        ),
                        else_=func.coalesce(models.Agreement.seller_closed_amount, models.Agreement.buyer_closed_amount, 0),
                    )
                ),
                0,
            ).label("closed_amount"),
            func.coalesce(func.sum(models.Agreement.total_receivable), 0).label("total_commission"),
            func.coalesce(func.sum(models.Agreement.agent_amt), 0).label("agent_commission"),
            func.coalesce(func.sum(models.Agreement.inland_amt), 0).label("inland_commission"),
        ).first()
        return {
            "pbb_count": int(agg.pbb_count or 0) if agg else 0,
            "closed_qty": int(agg.closed_qty or 0) if agg else 0,
            "closed_amount": float(agg.closed_amount or 0) if agg else 0.0,
            "total_commission": float(agg.total_commission or 0) if agg else 0.0,
            "agent_commission": float(agg.agent_commission or 0) if agg else 0.0,
            "inland_commission": float(agg.inland_commission or 0) if agg else 0.0,
        }

    return {
        "total": total,
        "pbb_count": pbb_count,
        "sales": _breakdown("sale"),
        "rent": _breakdown("rent"),
    }


_MONEY_QUANT = Decimal("0.01")

_DERIVED_FINANCIAL_FIELDS = {
    "listed_com", "owner_com", "tenant_comm", "total_receivable",
    "inland_amt", "agent_amt",
}
_FINANCIAL_INPUT_FIELDS = {
    "seller_closed_amount", "buyer_closed_amount", "rent_or_sale", "pbb",
    "listed", "listed_pct", "seller_pct", "buyer_pct",
    "inland_pct", "agent_pct", "inland_pct_buyer", "agent_pct_buyer",
    "seller_adjustment", "buyer_adjustment",
}
_PBB_NORMALIZED_FIELDS = {
    "listed", "listed_pct", "inland_pct", "agent_pct",
    "inland_pct_buyer", "agent_pct_buyer",
}
_UPDATE_RETRIES = 5


class ConcurrentAgreementUpdateError(RuntimeError):
    """Raised when a heavily contended agreement could not be updated safely."""


def _is_sqlite_contention(error: OperationalError) -> bool:
    """Distinguish transient SQLite writer contention from other DB failures."""
    original = getattr(error, "orig", None)
    error_code = getattr(original, "sqlite_errorcode", None)
    if isinstance(error_code, int) and error_code & 0xFF in {
        sqlite3.SQLITE_BUSY,
        sqlite3.SQLITE_LOCKED,
    }:
        return True
    message = str(original or error).casefold()
    return "database is locked" in message or "database table is locked" in message


def _decimal(value) -> Decimal:
    if value in (None, ""):
        return Decimal("0")
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0")


def _money(value: Decimal) -> Decimal:
    return value.quantize(_MONEY_QUANT, rounding=ROUND_HALF_UP)


def _is_affirmative(value) -> bool:
    """Recognize current and historical affirmative values."""
    return str(value or "").strip().casefold() in {"yes", "y", "true", "1"}


def _allocation(total: Decimal, inland_pct, agent_pct) -> tuple[Decimal, Decimal]:
    """Split money without allowing independent cent rounding to over-allocate."""
    if inland_pct is None and agent_pct is None:
        return Decimal("0"), Decimal("0")
    inland = _money(total * _decimal(inland_pct) / Decimal("100"))
    # Validated pairs total exactly 100, so assigning the rounded remainder to
    # the agent side guarantees the two persisted amounts equal ``total``.
    agent = _money(total - inland)
    return inland, agent


def _financial_values(values: dict) -> dict:
    """Calculate persisted financial fields from the authoritative inputs."""
    is_rent = str(values.get("rent_or_sale") or "").strip().lower() == "rent"
    is_pbb = _is_affirmative(values.get("pbb"))

    if is_pbb:
        values["listed"] = "No"
        values["listed_pct"] = None
        values["inland_pct"] = Decimal("0")
        values["agent_pct"] = Decimal("100")
        values["inland_pct_buyer"] = Decimal("0")
        values["agent_pct_buyer"] = Decimal("100")

    seller_closed = _decimal(values.get("seller_closed_amount"))
    seller_rate = _decimal(values.get("seller_pct"))
    seller_adjustment = _decimal(values.get("seller_adjustment"))
    buyer_closed = _decimal(values.get("buyer_closed_amount"))
    buyer_rate = _decimal(values.get("buyer_pct"))
    buyer_adjustment = _decimal(values.get("buyer_adjustment"))

    seller_gross = (
        seller_closed * seller_rate + seller_adjustment
        if is_rent
        else seller_closed * seller_rate / Decimal("100") + seller_adjustment
    )
    seller_gross = _money(seller_gross)
    owner_commission = seller_gross if is_pbb else _money(seller_gross * Decimal("0.9"))

    listed_rate = (
        _decimal(values.get("listed_pct"))
        if _is_affirmative(values.get("listed"))
        else Decimal("0")
    )
    listed_commission = _money(seller_gross * listed_rate / Decimal("100"))

    tenant_commission = (
        buyer_closed * buyer_rate + buyer_adjustment
        if is_rent
        else buyer_closed * buyer_rate / Decimal("100") + buyer_adjustment
    )
    tenant_commission = _money(tenant_commission)

    seller_inland, seller_agent = _allocation(
        owner_commission, values.get("inland_pct"), values.get("agent_pct")
    )
    buyer_inland, buyer_agent = _allocation(
        tenant_commission,
        values.get("inland_pct_buyer"),
        values.get("agent_pct_buyer"),
    )

    calculated = {
        "owner_com": owner_commission,
        "listed_com": listed_commission,
        "tenant_comm": tenant_commission,
        "inland_amt": _money(seller_inland + buyer_inland),
        "agent_amt": _money(seller_agent + listed_commission + buyer_agent),
        "total_receivable": _money(owner_commission + listed_commission + tenant_commission),
    }
    return {
        key: value if value != 0 else None
        for key, value in calculated.items()
    }


def create_agreement(db: Session, data: schemas.AgreementCreate) -> models.Agreement:
    values = data.model_dump()
    values.update(identity_normalization_updates(values))
    values.update(_financial_values(values))
    values["tenant_outstanding"] = calculate_outstanding(values)
    schemas.AgreementStorageValidation.model_validate({"values": values})
    obj = models.Agreement(**values)
    db.add(obj)
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise
    db.refresh(obj)
    return obj


def update_agreement(
    db: Session, id: int, data: schemas.AgreementUpdate
) -> Optional[models.Agreement]:
    patch = data.model_dump(exclude_unset=True)
    # Derived amounts are server-owned. A client cannot overwrite them without
    # also changing an authoritative financial input that triggers recalculation.
    requested_updates = {
        key: value for key, value in patch.items()
        if key not in _DERIVED_FINANCIAL_FIELDS and key != "tenant_outstanding"
    }

    for attempt in range(_UPDATE_RETRIES):
        obj = get_agreement(db, id)
        if not obj:
            return None
        stored = {
            column.name: getattr(obj, column.name)
            for column in models.Agreement.__table__.columns
            if column.name != "id"
        }
        merged = {**stored, **requested_updates}
        identity_updates = identity_normalization_updates(
            merged,
            touched_fields=set(requested_updates),
        )
        merged.update(identity_updates)

        date_changed = bool({"start_date", "end_date"} & requested_updates.keys())
        financial_changed = bool(_FINANCIAL_INPUT_FIELDS & requested_updates.keys())
        if date_changed or financial_changed:
            # This intentionally validates only cross-field invariants. Legacy
            # rows may predate required create fields or contain old enum forms;
            # an unrelated edit must still remain possible and lossless.
            cross_values = {}
            if date_changed:
                cross_values.update({
                    "start_date": merged.get("start_date"),
                    "end_date": merged.get("end_date"),
                })
            if financial_changed:
                cross_values.update({
                    "pbb": merged.get("pbb"),
                    "inland_pct": merged.get("inland_pct"),
                    "agent_pct": merged.get("agent_pct"),
                    "inland_pct_buyer": merged.get("inland_pct_buyer"),
                    "agent_pct_buyer": merged.get("agent_pct_buyer"),
                    "seller_closed_amount": merged.get("seller_closed_amount"),
                    "seller_pct": merged.get("seller_pct"),
                    "buyer_closed_amount": merged.get("buyer_closed_amount"),
                    "buyer_pct": merged.get("buyer_pct"),
                })
            schemas.AgreementMergedValidation.model_validate(cross_values)

        updates = {**requested_updates, **identity_updates}
        updates["tenant_outstanding"] = calculate_outstanding(merged)
        if date_changed:
            years, months = resolve_tenant_duration(
                merged.get("start_date"),
                merged.get("end_date"),
                merged.get("tenant_duration_years"),
                merged.get("tenant_duration_months"),
            )
            updates["tenant_duration_years"] = years
            updates["tenant_duration_months"] = months
        if financial_changed:
            derived = _financial_values(merged)
            updates.update(derived)
            # _financial_values normalizes these inputs for PBB agreements.
            updates.update({key: merged[key] for key in _PBB_NORMALIZED_FIELDS})

        schemas.AgreementStorageValidation.model_validate({"values": updates})

        if not updates:
            db.refresh(obj)
            return obj

        predicates = [models.Agreement.id == id]
        for key, original_value in stored.items():
            column = getattr(models.Agreement, key)
            predicates.append(
                column.is_(None) if original_value is None else column == original_value
            )

        try:
            result = db.execute(
                sql_update(models.Agreement)
                .where(*predicates)
                .values(**updates)
                .execution_options(synchronize_session=False)
            )
            if result.rowcount == 1:
                db.commit()
                updated = get_agreement(db, id)
                if updated is not None:
                    db.refresh(updated)
                return updated
            # Another request changed the snapshot. Retry against its committed
            # values so both patches survive and derived totals use the final row.
            db.rollback()
        except OperationalError as exc:
            db.rollback()
            if db.get_bind().dialect.name != "sqlite" or not _is_sqlite_contention(exc):
                raise
            if attempt + 1 >= _UPDATE_RETRIES:
                raise ConcurrentAgreementUpdateError(
                    "Agreement is busy with another update; please retry"
                ) from exc
            # SQLite can briefly report a busy snapshot instead of a zero-row
            # compare-and-swap; a bounded backoff gives the writer time to finish.
            time.sleep(0.005 * (attempt + 1))
        except SQLAlchemyError:
            db.rollback()
            raise

    raise ConcurrentAgreementUpdateError(
        "Agreement was updated repeatedly by another request; please retry"
    )


def delete_agreement(db: Session, id: int) -> bool:
    obj = get_agreement(db, id)
    if not obj:
        return False
    db.delete(obj)
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise
    return True
