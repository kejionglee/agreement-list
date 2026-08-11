"""Canonical personal/company identity-branch handling for agreements."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Optional


PARTY_IDENTITY_FIELDS = {
    "landlord": {
        "type": "landlord_type",
        "personal": ("landlord", "landlord_ic"),
        "company": ("l_company", "l_co_no", "landlord_rep_name", "landlord_rep_ic"),
        "personal_name": "landlord",
        "company_name": "l_company",
    },
    "tenant": {
        "type": "tenant_type",
        "personal": ("tenant", "tenant_ic"),
        "company": ("tenant_company", "tenant_co_no", "tenant_rep_name", "tenant_rep_ic"),
        "personal_name": "tenant",
        "company_name": "tenant_company",
    },
}


def _value(source: Any, field_name: str) -> Any:
    if isinstance(source, Mapping):
        return source.get(field_name)
    return getattr(source, field_name, None)


def party_type(source: Any, party: str) -> str:
    """Return the canonical party type; legacy blank/unknown values are personal."""
    fields = PARTY_IDENTITY_FIELDS[party]
    raw = str(_value(source, fields["type"]) or "").strip().casefold()
    return "company" if raw == "company" else "personal"


def identity_normalization_updates(
    source: Any,
    *,
    touched_fields: Optional[set[str]] = None,
) -> dict[str, Any]:
    """Return canonical type/inactive-field updates for touched party branches.

    ``touched_fields=None`` normalizes both parties, as used for CREATE. On a
    sparse PATCH, an untouched party is deliberately left unchanged so an
    unrelated edit does not rewrite legacy data.
    """
    updates: dict[str, Any] = {}
    for party, fields in PARTY_IDENTITY_FIELDS.items():
        branch_fields = {
            fields["type"],
            *fields["personal"],
            *fields["company"],
        }
        if touched_fields is not None and not branch_fields.intersection(touched_fields):
            continue
        active_type = party_type(source, party)
        updates[fields["type"]] = active_type
        inactive_fields = fields["personal"] if active_type == "company" else fields["company"]
        updates.update({field_name: None for field_name in inactive_fields})
    return updates


def apply_identity_normalization(
    target: Any,
    *,
    touched_fields: Optional[set[str]] = None,
) -> None:
    """Apply canonical identity updates to a Pydantic/model-like object."""
    for field_name, value in identity_normalization_updates(
        target, touched_fields=touched_fields
    ).items():
        setattr(target, field_name, value)


def visible_identity_value(source: Any, field_name: str) -> Any:
    """Return a field value with the inactive identity branch masked."""
    for party, fields in PARTY_IDENTITY_FIELDS.items():
        if field_name == fields["type"]:
            return party_type(source, party)
        active_type = party_type(source, party)
        inactive_fields = fields["personal"] if active_type == "company" else fields["company"]
        if field_name in inactive_fields:
            return None
        if field_name in fields[active_type]:
            return _value(source, field_name)
    return _value(source, field_name)


def active_party_name(source: Any, party: str) -> Any:
    """Return only the selected branch's name, without legacy fallback leakage."""
    fields = PARTY_IDENTITY_FIELDS[party]
    active_type = party_type(source, party)
    return _value(source, fields[f"{active_type}_name"])
