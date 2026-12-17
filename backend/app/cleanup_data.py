"""Safely fill missing party details from records with the same stable identity.

Personal parties are matched by IC/passport number and companies by registration
number.  Names are deliberately not used as identity keys because unrelated
people and companies can share them.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from typing import Any, Iterable

from app.database import SessionLocal
from app import models


def _norm(value: Any) -> str:
    return "".join(str(value or "").strip().lower().split())


LANDLORD_FIELDS = [
    "landlord", "landlord_rep_name", "landlord_rep_ic", "address", "l_company",
    "owner_phone", "email", "bank", "account_no", "alternate_owner",
    "alternate_owner_ic", "a_owner_bank", "a_owner_bank_ac",
]

TENANT_FIELDS = [
    "tenant", "tenant_rep_name", "tenant_rep_ic", "tenant_company",
    "tenant_address", "tenant_phone", "tenant_email", "tenant_emergency_phone",
    "tenant_emergency_name", "tenant_emergency_relationship", "tenant_race",
    "tenant_nationality", "tenant_job", "tenant_employer", "tenant_bank", "tenant_b_no",
]


@dataclass(frozen=True)
class ProposedChange:
    agreement_id: int
    party: str
    identity: str
    field: str
    previous: Any
    replacement: Any


@dataclass(frozen=True)
class AmbiguousField:
    party: str
    identity: str
    field: str
    distinct_values: int


def _landlord_key(row: models.Agreement) -> tuple[str, str] | None:
    party_type = _norm(row.landlord_type) or "personal"
    identifier = _norm(row.l_co_no if party_type == "company" else row.landlord_ic)
    return (party_type, identifier) if identifier else None


def _tenant_key(row: models.Agreement) -> tuple[str, str] | None:
    party_type = _norm(row.tenant_type) or "personal"
    identifier = _norm(row.tenant_co_no if party_type == "company" else row.tenant_ic)
    return (party_type, identifier) if identifier else None


def _build_best(
    rows: Iterable[models.Agreement],
    fields: Iterable[str],
) -> tuple[dict[str, Any], dict[str, int]]:
    best: dict[str, Any] = {}
    conflicts: dict[str, int] = {}
    for field in fields:
        candidates: dict[str, Any] = {}
        for row in rows:
            value = getattr(row, field, None)
            if value is not None and str(value).strip():
                candidates.setdefault(_norm(value), value)
        if len(candidates) == 1:
            best[field] = next(iter(candidates.values()))
        elif len(candidates) > 1:
            conflicts[field] = len(candidates)
    return best, conflicts


def _collect_changes(
    rows: list[models.Agreement],
    fields: list[str],
    best: dict[str, Any],
    *,
    party: str,
    identity: str,
) -> list[ProposedChange]:
    changes: list[ProposedChange] = []
    for row in rows:
        for field in fields:
            current = getattr(row, field, None)
            if (current is None or not str(current).strip()) and field in best:
                changes.append(ProposedChange(
                    agreement_id=row.id,
                    party=party,
                    identity=identity,
                    field=field,
                    previous=current,
                    replacement=best[field],
                ))
    return changes


def _plan_cleanup(
    rows: list[models.Agreement],
) -> tuple[list[ProposedChange], list[AmbiguousField]]:
    planned: list[ProposedChange] = []
    ambiguous: list[AmbiguousField] = []
    specifications = (
        ("landlord", _landlord_key, LANDLORD_FIELDS),
        ("tenant", _tenant_key, TENANT_FIELDS),
    )
    for party, key_fn, fields in specifications:
        groups: dict[tuple[str, str], list[models.Agreement]] = {}
        for row in rows:
            key = key_fn(row)
            if key:
                groups.setdefault(key, []).append(row)
        for key, group in groups.items():
            if len(group) < 2:
                continue
            best, conflicts = _build_best(group, fields)
            ambiguous.extend(
                AmbiguousField(
                    party=party,
                    identity=f"{key[0]}:{key[1]}",
                    field=field,
                    distinct_values=count,
                )
                for field, count in conflicts.items()
            )
            planned.extend(_collect_changes(
                group,
                fields,
                best,
                party=party,
                identity=f"{key[0]}:{key[1]}",
            ))
    return planned, ambiguous


def plan_changes(rows: list[models.Agreement]) -> list[ProposedChange]:
    """Return only unambiguous missing-field updates (compatibility API)."""
    return _plan_cleanup(rows)[0]


def _redact(value: Any) -> str:
    rendered = str(value or "")
    if not rendered:
        return "<empty>"
    if len(rendered) <= 4:
        return "*" * len(rendered)
    return f"{rendered[:2]}…{rendered[-2:]}"


def _redact_identity(value: str) -> str:
    party_type, separator, identifier = value.partition(":")
    if not separator:
        return _redact(value)
    return f"{party_type}:{_redact(identifier)}"


def _print_plan(changes: list[ProposedChange], *, show_values: bool) -> None:
    if not changes:
        print("No safe missing-field updates found.")
        return
    print(f"Proposed field updates: {len(changes)}")
    for change in changes[:500]:
        replacement = repr(change.replacement) if show_values else _redact(change.replacement)
        identity = change.identity if show_values else _redact_identity(change.identity)
        print(
            f"  agreement #{change.agreement_id} {change.party} "
            f"[{identity}] {change.field}: <empty> -> {replacement}"
        )
    if len(changes) > 500:
        print(f"  … and {len(changes) - 500} more")


def _print_conflicts(conflicts: list[AmbiguousField], *, show_values: bool) -> None:
    if not conflicts:
        return
    print(f"Skipped ambiguous party fields: {len(conflicts)}")
    for conflict in conflicts[:500]:
        identity = conflict.identity if show_values else _redact_identity(conflict.identity)
        print(
            f"  {conflict.party} [{identity}] {conflict.field}: "
            f"{conflict.distinct_values} conflicting nonblank values"
        )
    if len(conflicts) > 500:
        print(f"  … and {len(conflicts) - 500} more")


def main(*, apply: bool = False, show_values: bool = False) -> list[ProposedChange]:
    db = SessionLocal()
    try:
        rows = db.query(models.Agreement).order_by(models.Agreement.id).all()
        print(f"Total rows: {len(rows)}")
        changes, conflicts = _plan_cleanup(rows)
        _print_plan(changes, show_values=show_values)
        _print_conflicts(conflicts, show_values=show_values)

        if apply and changes:
            by_id = {row.id: row for row in rows}
            for change in changes:
                setattr(by_id[change.agreement_id], change.field, change.replacement)
            db.commit()
            print(f"Committed {len(changes)} field updates.")
        else:
            db.rollback()
            if changes:
                print("Preview only. Take a backup, review the row-level plan, then rerun with --apply.")
        return changes
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Preview or apply party cleanup using stable IC/company identifiers."
    )
    parser.add_argument("--apply", action="store_true", help="Commit the displayed updates.")
    parser.add_argument(
        "--show-values",
        action="store_true",
        help="Show full replacement values in the local preview instead of redacted values.",
    )
    options = parser.parse_args()
    main(apply=options.apply, show_values=options.show_values)
