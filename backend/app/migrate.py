"""
Create missing tables and add newer agreement columns when they are absent.
Safe for first-time SQLite/PostgreSQL databases and existing deployments.
"""
from sqlalchemy import text

from app import models as _models  # noqa: F401 - registers tables on Base.metadata
from app.database import Base, engine

# Columns added for party types (personal/company) and rep details; demised premises split
NEW_COLUMNS = [
    ("landlord_type", "VARCHAR(20)"),
    ("landlord_rep_name", "VARCHAR(255)"),
    ("landlord_rep_ic", "VARCHAR(50)"),
    ("tenant_type", "VARCHAR(20)"),
    ("tenant_company", "VARCHAR(255)"),
    ("tenant_co_no", "VARCHAR(100)"),
    ("tenant_rep_name", "VARCHAR(255)"),
    ("tenant_rep_ic", "VARCHAR(50)"),
    ("tenant_emergency_phone", "VARCHAR(50)"),
    ("tenant_emergency_name", "VARCHAR(255)"),
    ("tenant_emergency_relationship", "VARCHAR(100)"),
    ("tenant_race", "VARCHAR(100)"),
    ("tenant_nationality", "VARCHAR(100)"),
    ("tenant_duration_months", "INTEGER"),
    ("tenant_duration_years", "INTEGER"),
    ("tenant_rental", "NUMERIC(15,2)"),
    ("tenant_deposit", "NUMERIC(15,2)"),
    ("tenant_utilities_deposit", "NUMERIC(15,2)"),
    ("tenant_key_deposit", "NUMERIC(15,2)"),
    ("tenant_agent_fee", "NUMERIC(15,2)"),
    ("tenant_stamping_fee", "NUMERIC(15,2)"),
    ("tenant_job", "VARCHAR(255)"),
    ("tenant_employer", "VARCHAR(255)"),
    ("tenant_booking_fee", "NUMERIC(15,2)"),
    ("tenant_outstanding", "NUMERIC(15,2)"),
    ("demised_type", "VARCHAR(50)"),
    ("demised_block_building", "VARCHAR(255)"),
    ("demised_unit_level", "VARCHAR(100)"),
    ("room_no", "VARCHAR(100)"),
    ("carplate", "VARCHAR(100)"),
    ("demised_street", "VARCHAR(255)"),
    ("demised_city", "VARCHAR(100)"),
    ("demised_state", "VARCHAR(100)"),
    ("demised_postcode", "VARCHAR(20)"),
    ("seller_closed_amount", "NUMERIC(15,2)"),
    ("buyer_closed_amount", "NUMERIC(15,2)"),
    ("listed_pct", "NUMERIC(10,2)"),
    ("seller_pct", "NUMERIC(10,2)"),
    ("buyer_pct", "NUMERIC(10,2)"),
    ("inland_pct_buyer", "NUMERIC(10,2)"),
    ("agent_pct_buyer", "NUMERIC(10,2)"),
    ("seller_adjustment", "NUMERIC(15,2)"),
    ("buyer_adjustment", "NUMERIC(15,2)"),
]


USER_PREFS_COLUMNS = [
    ("col_widths", "TEXT"),
    ("room_options", "TEXT"),
]

DOCUMENT_TEMPLATE_COLUMNS = [
    ("file_kind", "VARCHAR(20) NOT NULL DEFAULT 'docx'"),
    ("category", "VARCHAR(60)"),
]

_MIGRATION_ADVISORY_LOCK_ID = 0x4147524D49475241


def run_migrations() -> None:
    """Create missing tables, then add columns to existing legacy tables."""
    dialect_name = engine.dialect.name
    if dialect_name == "sqlite":
        _migrate_sqlite()
    elif dialect_name == "postgresql":
        _migrate_postgresql()
    else:
        Base.metadata.create_all(bind=engine)


def _migrate_sqlite() -> None:
    with engine.begin() as conn:
        # Use the same write transaction for the schema bootstrap and additive
        # changes so concurrent local processes cannot interleave check/create.
        Base.metadata.create_all(bind=conn)
        agreement_columns = {
            row[1] for row in conn.execute(text("PRAGMA table_info(agreements)"))
        }
        for col, typ in NEW_COLUMNS:
            if col not in agreement_columns:
                conn.execute(text(f"ALTER TABLE agreements ADD COLUMN {col} {typ}"))
                agreement_columns.add(col)

        prefs_columns = {
            row[1] for row in conn.execute(text("PRAGMA table_info(user_prefs)"))
        }
        for col, typ in USER_PREFS_COLUMNS:
            if col not in prefs_columns:
                conn.execute(text(f"ALTER TABLE user_prefs ADD COLUMN {col} {typ}"))

        template_columns = {
            row[1] for row in conn.execute(text("PRAGMA table_info(document_templates)"))
        }
        for col, typ in DOCUMENT_TEMPLATE_COLUMNS:
            if col not in template_columns:
                conn.execute(text(f"ALTER TABLE document_templates ADD COLUMN {col} {typ}"))

        # Preserve the historical single closed-amount field when upgrading.
        if "closed_amount" in agreement_columns and "seller_closed_amount" in agreement_columns:
            conn.execute(text(
                "UPDATE agreements "
                "SET seller_closed_amount = closed_amount "
                "WHERE seller_closed_amount IS NULL AND closed_amount IS NOT NULL"
            ))

        _backfill_diverged_templates(conn)


def _migrate_postgresql() -> None:
    with engine.begin() as conn:
        # Cloud Run may start several instances of a new revision together.
        # Serialize their check/create/alter sequence across processes.
        conn.execute(
            text("SELECT pg_advisory_xact_lock(:lock_id)"),
            {"lock_id": _MIGRATION_ADVISORY_LOCK_ID},
        )
        Base.metadata.create_all(bind=conn)
        for col, typ in NEW_COLUMNS:
            conn.execute(text(f"ALTER TABLE agreements ADD COLUMN IF NOT EXISTS {col} {typ}"))
        for col, typ in USER_PREFS_COLUMNS:
            conn.execute(text(f"ALTER TABLE user_prefs ADD COLUMN IF NOT EXISTS {col} {typ}"))
        for col, typ in DOCUMENT_TEMPLATE_COLUMNS:
            conn.execute(text(f"ALTER TABLE document_templates ADD COLUMN IF NOT EXISTS {col} {typ}"))

        # Legacy deployments may still have the former closed_amount column.
        legacy_exists = conn.execute(text(
            "SELECT EXISTS ("
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_name = 'agreements' AND column_name = 'closed_amount'"
            ")"
        )).scalar()
        if legacy_exists:
            conn.execute(text(
                "UPDATE agreements "
                "SET seller_closed_amount = closed_amount "
                "WHERE seller_closed_amount IS NULL AND closed_amount IS NOT NULL"
            ))

        _backfill_diverged_templates(conn)


def _backfill_diverged_templates(conn) -> None:
    """Sync diverged mc:Choice/mc:Fallback text boxes and canonicalize alias tags on stored DOCX templates."""
    from app import document_templates, template_editor

    rows = conn.execute(text(
        "SELECT id, file_data, placeholders_json FROM document_templates "
        "WHERE file_data IS NOT NULL AND (file_kind IS NULL OR lower(file_kind) = 'docx')"
    )).fetchall()
    for template_id, raw_data, stored_placeholders in rows:
        try:
            current = bytes(raw_data)
            synced, alt_changed = template_editor.sync_alternate_content(current)
            canonical, alias_changed = template_editor.canonicalize_alias_placeholders(synced)
            placeholders = document_templates.extract_placeholders(canonical)
            placeholders_json = document_templates.placeholders_to_json(placeholders)
            if not alt_changed and not alias_changed and placeholders_json == stored_placeholders:
                continue
            conn.execute(
                text(
                    "UPDATE document_templates "
                    "SET file_data = :data, file_size = :size, placeholders_json = :placeholders "
                    "WHERE id = :id"
                ),
                {
                    "id": template_id,
                    "data": canonical,
                    "size": len(canonical),
                    "placeholders": placeholders_json,
                },
            )
        except document_templates.TemplateValidationError:
            continue
