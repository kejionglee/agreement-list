"""Focused regression tests for validation, finance, querying, and authentication."""

from __future__ import annotations

import os
import csv
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import io
import json
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from starlette.requests import Request
import jwt
from pydantic import ValidationError
from sqlalchemy import create_engine, event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker


BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

# Keep authentication deterministic and avoid a temporary-secret warning in tests.
os.environ.setdefault("APP_SECRET_KEY", "unit-test-secret-key-that-is-at-least-32-characters")

from app import auth, crud, document_templates, main as api_main, models, schemas  # noqa: E402
from app.database import Base  # noqa: E402


class SchemaValidationTests(unittest.TestCase):
    def test_agreement_requires_deal_type_and_pbb(self):
        with self.assertRaises(ValidationError):
            schemas.AgreementCreate()
        for values in (
            {"rent_or_sale": "", "pbb": "No"},
            {"rent_or_sale": "Rent", "pbb": "  "},
        ):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                schemas.AgreementCreate(**values)
        with self.assertRaises(ValidationError):
            schemas.AgreementUpdate(rent_or_sale=None)
        with self.assertRaises(ValidationError):
            schemas.AgreementUpdate(pbb="")

    def test_agreement_normalizes_enums_and_rejects_invalid_ranges(self):
        agreement = schemas.AgreementCreate(
            rent_or_sale="  rent ",
            pbb=" no ",
            listed=" YES ",
            landlord_type=" Company ",
            tenant_type="personal",
            year=2026,
            month=7,
        )
        self.assertEqual(agreement.rent_or_sale, "Rent")
        self.assertEqual(agreement.pbb, "No")
        self.assertEqual(agreement.listed, "Yes")
        self.assertEqual(agreement.landlord_type, "company")

        with self.assertRaises(ValidationError):
            schemas.AgreementCreate(
                rent_or_sale="lease",
                pbb="No",
                inland_pct=Decimal("100.01"),
                month=13,
            )

    def test_identity_branches_are_normalized_and_legacy_responses_are_masked(self):
        created = schemas.AgreementCreate(
            rent_or_sale="Rent",
            pbb="No",
            landlord_type="company",
            landlord="Hidden personal owner",
            landlord_ic="HIDDEN-OWNER-IC",
            l_company="Visible Owner Sdn Bhd",
            l_co_no="OWNER-CO",
            tenant_type="personal",
            tenant="Visible Tenant",
            tenant_ic="VISIBLE-TENANT-IC",
            tenant_company="Hidden Tenant Sdn Bhd",
            tenant_co_no="HIDDEN-TENANT-CO",
            tenant_rep_name="Hidden representative",
        )
        self.assertEqual(created.landlord_type, "company")
        self.assertIsNone(created.landlord)
        self.assertIsNone(created.landlord_ic)
        self.assertEqual(created.l_company, "Visible Owner Sdn Bhd")
        self.assertEqual(created.tenant_type, "personal")
        self.assertEqual(created.tenant, "Visible Tenant")
        self.assertIsNone(created.tenant_company)
        self.assertIsNone(created.tenant_co_no)
        self.assertIsNone(created.tenant_rep_name)

        response = schemas.AgreementResponse.model_validate({
            "id": 7,
            "landlord_type": " COMPANY ",
            "landlord": "Legacy hidden owner",
            "landlord_ic": "LEGACY-HIDDEN-IC",
            "l_company": "Legacy Visible Sdn Bhd",
            "tenant_type": None,
            "tenant": "Legacy visible tenant",
            "tenant_company": "Legacy hidden company",
        })
        self.assertEqual(response.landlord_type, "company")
        self.assertIsNone(response.landlord)
        self.assertIsNone(response.landlord_ic)
        self.assertEqual(response.l_company, "Legacy Visible Sdn Bhd")
        self.assertEqual(response.tenant_type, "personal")
        self.assertEqual(response.tenant, "Legacy visible tenant")
        self.assertIsNone(response.tenant_company)

    def test_agreement_rejects_reversed_dates(self):
        with self.assertRaises(ValidationError):
            schemas.AgreementCreate(
                rent_or_sale="Sale",
                pbb="No",
                start_date=date(2026, 7, 2),
                end_date=date(2026, 7, 1),
            )

    def test_allocation_pairs_must_be_complete_and_total_100(self):
        for values in (
            {"inland_pct": Decimal("80"), "agent_pct": Decimal("80")},
            {"inland_pct": Decimal("100")},
            {
                "inland_pct_buyer": Decimal("20"),
                "agent_pct_buyer": Decimal("70"),
            },
        ):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                schemas.AgreementCreate(rent_or_sale="Sale", pbb="No", **values)

        with self.assertRaises(ValidationError):
            schemas.AgreementUpdate(
                inland_pct=Decimal("80"), agent_pct=Decimal("80")
            )

        # One half of a PATCH pair is valid until it is merged with the stored
        # counterpart by the CRUD layer.
        partial = schemas.AgreementUpdate(inland_pct=Decimal("60"))
        self.assertEqual(partial.inland_pct, Decimal("60"))

    def test_nonzero_closed_amount_requires_rate_but_rent_multiplier_is_not_capped(self):
        with self.assertRaises(ValidationError):
            schemas.AgreementCreate(
                rent_or_sale="Sale",
                pbb="No",
                seller_closed_amount=Decimal("100000"),
            )
        with self.assertRaises(ValidationError):
            schemas.AgreementCreate(
                rent_or_sale="Sale",
                pbb="No",
                buyer_closed_amount=Decimal("100000"),
            )

        rental = schemas.AgreementCreate(
            rent_or_sale="Rent",
            pbb="No",
            seller_closed_amount=Decimal("1000"),
            seller_pct=Decimal("120"),
        )
        self.assertEqual(rental.seller_pct, Decimal("120"))

    def test_agreement_input_respects_database_storage_bounds(self):
        with self.assertRaises(ValidationError):
            schemas.AgreementCreate(
                rent_or_sale="Sale", pbb="No", landlord="x" * 256
            )
        with self.assertRaises(ValidationError):
            schemas.AgreementCreate(
                rent_or_sale="Sale",
                pbb="No",
                seller_closed_amount=Decimal("10000000000000"),
                seller_pct=Decimal("1"),
            )
        with self.assertRaises(ValidationError):
            schemas.AgreementCreate(
                rent_or_sale="Sale",
                pbb="No",
                seller_closed_amount=Decimal("1.001"),
                seller_pct=Decimal("1"),
            )
        with self.assertRaises(ValidationError):
            schemas.AgreementUpdate(bank="x" * 256)

    def test_tenant_duration_is_calculated_from_inclusive_dates(self):
        agreement = schemas.AgreementCreate(
            rent_or_sale="Rent",
            pbb="No",
            start_date=date(2024, 1, 1),
            end_date=date(2026, 6, 30),
            tenant_duration_months=99,
            tenant_duration_years=99,
        )
        self.assertEqual(agreement.tenant_duration_years, 2)
        self.assertEqual(agreement.tenant_duration_months, 30)

        one_year = schemas.AgreementCreate(
            rent_or_sale="Rent",
            pbb="No",
            start_date=date(2026, 1, 1),
            end_date=date(2026, 12, 31),
        )
        self.assertEqual(one_year.tenant_duration_years, 1)
        self.assertEqual(one_year.tenant_duration_months, 12)

        partial_month = schemas.AgreementCreate(
            rent_or_sale="Rent",
            pbb="No",
            start_date=date(2026, 1, 1),
            end_date=date(2026, 2, 15),
        )
        self.assertEqual(partial_month.tenant_duration_years, 1)
        self.assertEqual(partial_month.tenant_duration_months, 2)

        short_range = schemas.AgreementCreate(
            rent_or_sale="Rent",
            pbb="No",
            start_date=date(2026, 8, 11),
            end_date=date(2026, 8, 31),
        )
        self.assertEqual(short_range.tenant_duration_years, 1)
        self.assertEqual(short_range.tenant_duration_months, 1)

    def test_response_accepts_legacy_rate_month_values(self):
        agreement = schemas.AgreementResponse.model_validate({
            "id": 1,
            "pbb": "3175",
            "seller_pct": Decimal("900"),
            "buyer_pct": Decimal("120"),
            "start_date": date(2026, 1, 1),
            "end_date": date(2026, 12, 31),
        })
        self.assertEqual(agreement.seller_pct, Decimal("900"))
        self.assertEqual(agreement.buyer_pct, Decimal("120"))
        self.assertEqual(agreement.pbb, "3175")
        self.assertEqual(agreement.tenant_duration_years, 1)
        self.assertEqual(agreement.tenant_duration_months, 12)

        stored_duration = schemas.AgreementResponse.model_validate({
            "id": 2,
            "tenant_duration_years": 2,
            "tenant_duration_months": 30,
        })
        self.assertEqual(stored_duration.tenant_duration_years, 2)
        self.assertEqual(stored_duration.tenant_duration_months, 30)

    def test_password_utf8_byte_limit_is_enforced(self):
        with self.assertRaises(ValidationError):
            schemas.UserRegister(email="person@example.com", password="界" * 25)
        with self.assertRaises(ValueError):
            auth.hash_password("界" * 25)


class DatabaseRegressionTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(bind=self.engine)
        self.Session = sessionmaker(bind=self.engine)
        self.db = self.Session()

    def tearDown(self):
        self.db.close()
        Base.metadata.drop_all(bind=self.engine)
        self.engine.dispose()

    def test_sale_financials_are_recalculated_from_authoritative_inputs(self):
        created = crud.create_agreement(
            self.db,
            schemas.AgreementCreate(
                rent_or_sale="Sale",
                pbb="No",
                seller_closed_amount=Decimal("100000"),
                seller_pct=Decimal("3"),
                seller_adjustment=Decimal("100"),
                buyer_closed_amount=Decimal("50000"),
                buyer_pct=Decimal("2"),
                buyer_adjustment=Decimal("50"),
                listed="Yes",
                listed_pct=Decimal("10"),
                inland_pct=Decimal("20"),
                agent_pct=Decimal("80"),
                inland_pct_buyer=Decimal("25"),
                agent_pct_buyer=Decimal("75"),
                owner_com=Decimal("999999"),
                listed_com=Decimal("999999"),
                tenant_comm=Decimal("999999"),
                total_receivable=Decimal("999999"),
                inland_amt=Decimal("999999"),
                agent_amt=Decimal("999999"),
            ),
        )

        self.assertEqual(created.owner_com, Decimal("2790.00"))
        self.assertEqual(created.listed_com, Decimal("310.00"))
        self.assertEqual(created.tenant_comm, Decimal("1050.00"))
        self.assertEqual(created.total_receivable, Decimal("4150.00"))
        self.assertEqual(created.inland_amt, Decimal("820.50"))
        self.assertEqual(created.agent_amt, Decimal("3329.50"))

    def test_pbb_overrides_splits_and_listed_commission(self):
        created = crud.create_agreement(
            self.db,
            schemas.AgreementCreate(
                rent_or_sale="Rent",
                pbb="Yes",
                seller_closed_amount=Decimal("2000"),
                seller_pct=Decimal("2"),
                seller_adjustment=Decimal("100"),
                buyer_closed_amount=Decimal("1500"),
                buyer_pct=Decimal("1"),
                listed="Yes",
                listed_pct=Decimal("50"),
                inland_pct=Decimal("80"),
                agent_pct=Decimal("20"),
                inland_pct_buyer=Decimal("60"),
                agent_pct_buyer=Decimal("40"),
            ),
        )

        self.assertEqual(created.listed, "No")
        self.assertIsNone(created.listed_pct)
        self.assertEqual(created.inland_pct, Decimal("0.00"))
        self.assertEqual(created.agent_pct, Decimal("100.00"))
        self.assertEqual(created.inland_pct_buyer, Decimal("0.00"))
        self.assertEqual(created.agent_pct_buyer, Decimal("100.00"))
        self.assertEqual(created.owner_com, Decimal("4100.00"))
        self.assertIsNone(created.listed_com)
        self.assertEqual(created.tenant_comm, Decimal("1500.00"))
        self.assertIsNone(created.inland_amt)
        self.assertEqual(created.agent_amt, Decimal("5600.00"))
        self.assertEqual(created.total_receivable, Decimal("5600.00"))

    def test_legacy_affirmative_pbb_is_preserved_during_financial_patch(self):
        legacy = models.Agreement(
            rent_or_sale="Rent",
            pbb="Y",
            listed="Y",
            listed_pct=Decimal("10"),
            seller_closed_amount=Decimal("1000"),
            seller_pct=Decimal("1"),
            owner_com=Decimal("1000"),
            total_receivable=Decimal("1000"),
        )
        self.db.add(legacy)
        self.db.commit()

        updated = crud.update_agreement(
            self.db,
            legacy.id,
            schemas.AgreementUpdate(seller_closed_amount=Decimal("2000")),
        )
        self.assertEqual(updated.owner_com, Decimal("2000.00"))
        self.assertIsNone(updated.listed_com)
        self.assertEqual(updated.total_receivable, Decimal("2000.00"))
        self.assertEqual(updated.inland_pct, Decimal("0.00"))
        self.assertEqual(updated.agent_pct, Decimal("100.00"))

    def test_update_recalculates_derived_fields(self):
        created = crud.create_agreement(
            self.db,
            schemas.AgreementCreate(
                rent_or_sale="Sale",
                pbb="No",
                seller_closed_amount=Decimal("100000"),
                seller_pct=Decimal("2"),
                listed="No",
                inland_pct=Decimal("50"),
                agent_pct=Decimal("50"),
            ),
        )

        updated = crud.update_agreement(
            self.db,
            created.id,
            schemas.AgreementUpdate(
                seller_closed_amount=Decimal("200000"),
                total_receivable=Decimal("1"),
                agent_amt=Decimal("1"),
            ),
        )

        self.assertIsNotNone(updated)
        self.assertEqual(updated.owner_com, Decimal("3600.00"))
        self.assertEqual(updated.total_receivable, Decimal("3600.00"))
        self.assertEqual(updated.inland_amt, Decimal("1800.00"))
        self.assertEqual(updated.agent_amt, Decimal("1800.00"))

    def test_rent_multiplier_above_100_remains_editable(self):
        agreement = crud.create_agreement(
            self.db,
            schemas.AgreementCreate(
                rent_or_sale="Rent",
                pbb="No",
                seller_closed_amount=Decimal("1000"),
                seller_pct=Decimal("120"),
            ),
        )

        updated = crud.update_agreement(
            self.db,
            agreement.id,
            schemas.AgreementUpdate(seller_adjustment=Decimal("1")),
        )

        self.assertEqual(updated.seller_pct, Decimal("120.00"))
        self.assertEqual(updated.owner_com, Decimal("108000.90"))
        self.assertEqual(updated.total_receivable, Decimal("108000.90"))

    def test_rounding_never_overallocates_a_split_cent(self):
        created = crud.create_agreement(
            self.db,
            schemas.AgreementCreate(
                rent_or_sale="Sale",
                pbb="No",
                seller_closed_amount=Decimal("1"),
                seller_pct=Decimal("1"),
                inland_pct=Decimal("50"),
                agent_pct=Decimal("50"),
            ),
        )

        self.assertEqual(created.owner_com, Decimal("0.01"))
        self.assertEqual(
            (created.inland_amt or Decimal("0"))
            + (created.agent_amt or Decimal("0")),
            created.total_receivable,
        )

    def test_partial_split_patch_is_validated_against_stored_counterpart(self):
        agreement = crud.create_agreement(
            self.db,
            schemas.AgreementCreate(
                rent_or_sale="Sale",
                pbb="No",
                seller_closed_amount=Decimal("1000"),
                seller_pct=Decimal("1"),
                inland_pct=Decimal("50"),
                agent_pct=Decimal("50"),
            ),
        )

        with self.assertRaises(HTTPException) as raised:
            api_main.update_agreement(
                agreement.id,
                schemas.AgreementUpdate(inland_pct=Decimal("60")),
                db=self.db,
                _=models.User(id=1, email="test@example.com"),
            )
        self.assertEqual(raised.exception.status_code, 422)

        updated = crud.update_agreement(
            self.db,
            agreement.id,
            schemas.AgreementUpdate(
                inland_pct=Decimal("60"), agent_pct=Decimal("40")
            ),
        )
        self.assertEqual(updated.inland_pct, Decimal("60.00"))
        self.assertEqual(updated.agent_pct, Decimal("40.00"))

        protected = crud.update_agreement(
            self.db,
            agreement.id,
            schemas.AgreementUpdate(total_receivable=Decimal("999999")),
        )
        self.assertEqual(protected.total_receivable, updated.total_receivable)

    def test_unrelated_patch_preserves_legacy_financials_and_duration(self):
        legacy = models.Agreement(
            address="Old address",
            rent_or_sale=None,
            pbb=None,
            seller_pct=None,
            buyer_pct=None,
            owner_com=Decimal("123.45"),
            listed_com=Decimal("10.00"),
            tenant_comm=Decimal("50.00"),
            total_receivable=Decimal("183.45"),
            inland_amt=Decimal("40.00"),
            agent_amt=Decimal("143.45"),
            tenant_duration_years=2,
            tenant_duration_months=6,
        )
        self.db.add(legacy)
        self.db.commit()

        updated = crud.update_agreement(
            self.db, legacy.id, schemas.AgreementUpdate(address="New address")
        )

        self.assertEqual(updated.address, "New address")
        self.assertEqual(updated.total_receivable, Decimal("183.45"))
        self.assertEqual(updated.owner_com, Decimal("123.45"))
        self.assertEqual(updated.inland_amt, Decimal("40.00"))
        self.assertEqual(updated.agent_amt, Decimal("143.45"))
        self.assertEqual(updated.tenant_duration_years, 2)
        self.assertEqual(updated.tenant_duration_months, 6)

    def test_sparse_patch_masks_legacy_inactive_identity_and_normalizes_when_touched(self):
        legacy = models.Agreement(
            landlord_type=" COMPANY ",
            landlord="Hidden personal owner",
            landlord_ic="HIDDEN-OWNER-IC",
            l_company="Visible Owner Sdn Bhd",
            l_co_no="VISIBLE-OWNER-CO",
            tenant_type="company",
            tenant="Hidden personal tenant",
            tenant_ic="HIDDEN-TENANT-IC",
            tenant_company="Visible Tenant Sdn Bhd",
            tenant_co_no="VISIBLE-TENANT-CO",
            rent_or_sale="Rent",
            pbb="No",
        )
        self.db.add(legacy)
        self.db.commit()

        unrelated = crud.update_agreement(
            self.db,
            legacy.id,
            schemas.AgreementUpdate(address="Sparse change"),
        )
        # An unrelated sparse PATCH does not rewrite hidden legacy storage.
        self.assertEqual(unrelated.landlord, "Hidden personal owner")
        self.assertEqual(unrelated.tenant, "Hidden personal tenant")

        # Every backend display/query projection masks those inactive values.
        response = schemas.AgreementResponse.model_validate(unrelated)
        self.assertIsNone(response.landlord)
        self.assertIsNone(response.landlord_ic)
        self.assertIsNone(response.tenant)
        self.assertIsNone(response.tenant_ic)
        self.assertEqual(response.l_company, "Visible Owner Sdn Bhd")
        self.assertEqual(response.tenant_company, "Visible Tenant Sdn Bhd")
        self.assertEqual(crud.get_agreements(self.db, search="Hidden personal"), [])
        self.assertEqual(crud.get_distinct_column_values(self.db, "landlord"), [])
        self.assertEqual(
            crud.get_agreements(
                self.db,
                col_filters={"tenant_ic": ["HIDDEN-TENANT-IC"]},
            ),
            [],
        )
        landlord_choice = crud.get_distinct_landlords(self.db)[0]
        tenant_choice = crud.get_distinct_tenants(self.db)[0]
        self.assertIsNone(landlord_choice["landlord"])
        self.assertIsNone(landlord_choice["landlord_ic"])
        self.assertIsNone(tenant_choice["tenant"])
        self.assertIsNone(tenant_choice["tenant_ic"])

        # Touching either party branch opportunistically clears its inactive
        # legacy branch. Submitting an inactive field cannot recreate both.
        normalized_owner = crud.update_agreement(
            self.db,
            legacy.id,
            schemas.AgreementUpdate(l_company="Updated Owner Sdn Bhd"),
        )
        self.assertEqual(normalized_owner.landlord_type, "company")
        self.assertIsNone(normalized_owner.landlord)
        self.assertIsNone(normalized_owner.landlord_ic)
        self.assertEqual(normalized_owner.l_company, "Updated Owner Sdn Bhd")

        normalized_tenant = crud.update_agreement(
            self.db,
            legacy.id,
            schemas.AgreementUpdate(tenant="Attempted hidden tenant"),
        )
        self.assertEqual(normalized_tenant.tenant_type, "company")
        self.assertIsNone(normalized_tenant.tenant)
        self.assertIsNone(normalized_tenant.tenant_ic)
        self.assertEqual(normalized_tenant.tenant_company, "Visible Tenant Sdn Bhd")

    def test_legacy_financial_edit_cannot_wipe_totals_without_a_rate(self):
        legacy = models.Agreement(
            landlord="Legacy owner",
            rent_or_sale="Rent",
            pbb="No",
            seller_closed_amount=Decimal("1000"),
            seller_pct=None,
            inland_pct=Decimal("50"),
            agent_pct=Decimal("50"),
            owner_com=Decimal("900"),
            total_receivable=Decimal("900"),
        )
        self.db.add(legacy)
        self.db.commit()

        with self.assertRaises(ValidationError):
            crud.update_agreement(
                self.db,
                legacy.id,
                schemas.AgreementUpdate(
                    inland_pct=Decimal("40"),
                    agent_pct=Decimal("60"),
                ),
            )

        self.db.refresh(legacy)
        self.assertEqual(legacy.owner_com, Decimal("900.00"))
        self.assertEqual(legacy.total_receivable, Decimal("900.00"))

    def test_merged_patch_validation_is_returned_as_422(self):
        agreement = crud.create_agreement(
            self.db,
            schemas.AgreementCreate(
                rent_or_sale="Rent",
                pbb="No",
                start_date=date(2026, 2, 1),
                end_date=date(2026, 2, 28),
            ),
        )

        with self.assertRaises(HTTPException) as raised:
            api_main.update_agreement(
                agreement.id,
                schemas.AgreementUpdate(end_date=date(2026, 1, 31)),
                db=self.db,
                _=models.User(id=1, email="test@example.com"),
            )
        self.assertEqual(raised.exception.status_code, 422)
        self.assertIn("End date", str(raised.exception.detail))

    def test_calculated_numeric_overflow_is_returned_as_422(self):
        with self.assertRaises(HTTPException) as raised:
            api_main.create_agreement(
                schemas.AgreementCreate(
                    rent_or_sale="Sale",
                    pbb="No",
                    seller_closed_amount=Decimal("9999999999999.99"),
                    seller_pct=Decimal("99999999.99"),
                ),
                db=self.db,
                _=models.User(id=1, email="test@example.com"),
            )
        self.assertEqual(raised.exception.status_code, 422)
        self.assertIn("numeric range", str(raised.exception.detail))

    def test_concurrent_patches_retry_and_recalculate_from_final_inputs(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "concurrent.db"
            engine = create_engine(
                f"sqlite:///{database_path}",
                connect_args={"check_same_thread": False, "timeout": 2},
            )
            Base.metadata.create_all(bind=engine)
            Session = sessionmaker(bind=engine)
            setup_db = Session()
            try:
                agreement = crud.create_agreement(
                    setup_db,
                    schemas.AgreementCreate(
                        rent_or_sale="Sale",
                        pbb="No",
                        seller_closed_amount=Decimal("100000"),
                        seller_pct=Decimal("1"),
                        buyer_closed_amount=Decimal("0"),
                        buyer_pct=Decimal("1"),
                        inland_pct=Decimal("50"),
                        agent_pct=Decimal("50"),
                        inland_pct_buyer=Decimal("50"),
                        agent_pct_buyer=Decimal("50"),
                    ),
                )
                agreement_id = agreement.id
            finally:
                setup_db.close()

            original_get = crud.get_agreement
            barrier = threading.Barrier(2)
            counter_lock = threading.Lock()
            initial_reads = 0

            def synchronized_get(db, row_id):
                nonlocal initial_reads
                row = original_get(db, row_id)
                with counter_lock:
                    should_wait = initial_reads < 2
                    if should_wait:
                        initial_reads += 1
                if should_wait:
                    barrier.wait(timeout=2)
                return row

            def perform(update):
                db = Session()
                try:
                    result = crud.update_agreement(db, agreement_id, update)
                    return result.id
                finally:
                    db.close()

            try:
                with patch.object(crud, "get_agreement", side_effect=synchronized_get):
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        futures = [
                            pool.submit(
                                perform,
                                schemas.AgreementUpdate(
                                    seller_closed_amount=Decimal("200000")
                                ),
                            ),
                            pool.submit(
                                perform,
                                schemas.AgreementUpdate(
                                    buyer_closed_amount=Decimal("100000")
                                ),
                            ),
                        ]
                        self.assertEqual(
                            {future.result(timeout=5) for future in futures},
                            {agreement_id},
                        )

                verify_db = Session()
                try:
                    final = crud.get_agreement(verify_db, agreement_id)
                    self.assertEqual(final.seller_closed_amount, Decimal("200000.00"))
                    self.assertEqual(final.buyer_closed_amount, Decimal("100000.00"))
                    self.assertEqual(final.total_receivable, Decimal("2800.00"))
                    self.assertEqual(final.inland_amt, Decimal("1400.00"))
                    self.assertEqual(final.agent_amt, Decimal("1400.00"))
                finally:
                    verify_db.close()
            finally:
                engine.dispose()

    def test_exhausted_sqlite_writer_contention_returns_retryable_conflict(self):
        agreement = models.Agreement(
            id=1,
            landlord="Busy owner",
            rent_or_sale="Rent",
            pbb="No",
        )

        class BusySession:
            def __init__(self, bind):
                self.bind = bind
                self.rollback_count = 0

            def execute(self, _statement):
                raise OperationalError(
                    "UPDATE agreements",
                    {},
                    sqlite3.OperationalError("database is locked"),
                )

            def rollback(self):
                self.rollback_count += 1

            def get_bind(self):
                return self.bind

        busy_db = BusySession(self.engine)
        with (
            patch.object(crud, "get_agreement", return_value=agreement),
            patch.object(crud.time, "sleep"),
            self.assertRaises(crud.ConcurrentAgreementUpdateError),
        ):
            crud.update_agreement(
                busy_db,
                agreement.id,
                schemas.AgreementUpdate(address="New address"),
            )
        self.assertEqual(busy_db.rollback_count, crud._UPDATE_RETRIES)

    def test_tenant_details_and_payments_are_persisted_and_prefilled(self):
        created = crud.create_agreement(
            self.db,
            schemas.AgreementCreate(
                rent_or_sale="Rent",
                pbb="No",
                tenant="Tenant One",
                start_date=date(2024, 1, 1),
                end_date=date(2026, 6, 30),
                tenant_emergency_phone="0123456789",
                tenant_emergency_name="Emergency Contact",
                tenant_emergency_relationship="Sibling",
                tenant_race="Chinese",
                tenant_nationality="Malaysian",
                tenant_duration_months=6,
                tenant_duration_years=2,
                tenant_rental=Decimal("1800.00"),
                tenant_deposit=Decimal("3600.00"),
                tenant_utilities_deposit=Decimal("500.00"),
                tenant_key_deposit=Decimal("100.00"),
                tenant_agent_fee=Decimal("1800.00"),
                tenant_stamping_fee=Decimal("250.00"),
                tenant_job="Designer",
                tenant_employer="Studio One Sdn Bhd",
                tenant_booking_fee=Decimal("500.00"),
                tenant_outstanding=Decimal("1300.00"),
            ),
        )

        self.assertEqual(created.tenant_key_deposit, Decimal("100.00"))
        self.assertEqual(created.tenant_duration_years, 2)
        self.assertEqual(created.tenant_duration_months, 30)
        tenant = crud.get_distinct_tenants(self.db)[0]
        self.assertEqual(tenant["tenant_emergency_name"], "Emergency Contact")
        self.assertEqual(tenant["tenant_employer"], "Studio One Sdn Bhd")
        self.assertEqual(created.tenant_type, "personal")
        self.assertIsNone(created.tenant_company)
        self.db.expire_all()
        saved = crud.get_agreement(self.db, created.id)
        self.assertEqual(schemas.AgreementResponse.model_validate(saved).tenant_employer, "Studio One Sdn Bhd")
        updated = crud.update_agreement(
            self.db, created.id, schemas.AgreementUpdate(tenant_employer="Studio Two Sdn Bhd")
        )
        self.assertEqual(updated.tenant_employer, "Studio Two Sdn Bhd")
        self.assertEqual(crud.get_distinct_tenants(self.db)[0]["tenant_employer"], "Studio Two Sdn Bhd")
        cleared = crud.update_agreement(
            self.db, created.id, schemas.AgreementUpdate(tenant_employer=None)
        )
        self.assertIsNone(cleared.tenant_employer)
        self.assertEqual(tenant["tenant_outstanding"], Decimal("7550.00"))

    def test_type_aware_sort_search_and_trimmed_deal_filter(self):
        company = models.Agreement(
            landlord_type="company",
            landlord="Ignored company contact",
            l_company="Acme Holdings",
            rent_or_sale=" RENT ",
            pbb="No",
            year=2026,
        )
        person = models.Agreement(
            landlord_type="personal",
            landlord="Zulu Person",
            l_company="Aardvark should not affect sort",
            rent_or_sale="Sale",
            pbb="No",
            year=2025,
        )
        self.db.add_all([person, company])
        self.db.commit()

        ordered = crud.get_agreements(
            self.db, sort_by="landlord", sort_dir="asc"
        )
        self.assertEqual([row.id for row in ordered], [company.id, person.id])

        filtered = crud.get_agreements(self.db, rent_or_sale=" rent ")
        self.assertEqual([row.id for row in filtered], [company.id])
        stats = crud.get_stats(self.db)
        self.assertEqual(stats["rent"]["closed_qty"], 1)
        self.assertEqual(stats["sales"]["closed_qty"], 1)

        searched = crud.get_agreements(self.db, search="acme")
        self.assertEqual([row.id for row in searched], [company.id])

        by_year = crud.get_agreements(
            self.db, col_filters={"year": "2025||2026"}
        )
        self.assertEqual({row.id for row in by_year}, {company.id, person.id})
        by_display_name = crud.get_agreements(
            self.db, col_filters={"landlord_display": "Acme Holdings"}
        )
        self.assertEqual([row.id for row in by_display_name], [company.id])
        self.assertEqual(
            crud.get_distinct_column_values(self.db, "landlord_display"),
            ["Acme Holdings", "Zulu Person"],
        )
        self.assertEqual(
            api_main.get_column_values(
                "landlord_display",
                db=self.db,
                _=models.User(id=1, email="test@example.com"),
            ),
            ["Acme Holdings", "Zulu Person"],
        )
        filter_request = Request({
            "type": "http",
            "method": "GET",
            "path": "/api/agreements",
            "query_string": b"cf_landlord_display=Acme%20Holdings",
            "headers": [],
        })
        self.assertEqual(
            api_main._parse_col_filters(filter_request),
            {"landlord_display": "Acme Holdings"},
        )

        literal_name = "  Pipe || Owner  "
        literal = models.Agreement(
            landlord_type="personal",
            landlord=literal_name,
            rent_or_sale="Rent",
            pbb="No",
        )
        self.db.add(literal)
        self.db.commit()
        lossless_query = urlencode({
            "cf_landlord_display": json.dumps([literal_name]),
        }).encode()
        lossless_request = Request({
            "type": "http",
            "method": "GET",
            "path": "/api/agreements",
            "query_string": lossless_query,
            "headers": [],
        })
        parsed_lossless = api_main._parse_col_filters(lossless_request)
        self.assertEqual(parsed_lossless, {"landlord_display": [literal_name]})
        self.assertEqual(
            [row.id for row in crud.get_agreements(self.db, col_filters=parsed_lossless)],
            [literal.id],
        )

        invalid_query = urlencode({"cf_year": json.dumps([2026])}).encode()
        invalid_request = Request({
            "type": "http",
            "method": "GET",
            "path": "/api/agreements",
            "query_string": invalid_query,
            "headers": [],
        })
        with self.assertRaisesRegex(HTTPException, "Filter values must be strings"):
            api_main._parse_col_filters(invalid_request)
        self.assertEqual(crud.get_distinct_column_values(self.db, "not_a_column"), [])

    def test_template_listing_defers_blobs_and_capacity_is_bounded(self):
        template = models.DocumentTemplate(
            name="Safe format",
            file_name="safe.docx",
            file_kind="docx",
            content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            file_size=12,
            placeholders_json="[]",
            file_data=b"not loaded by a metadata listing",
        )
        self.db.add(template)
        self.db.commit()

        statements: list[str] = []

        def capture_statement(_conn, _cursor, statement, _parameters, _context, _many):
            statements.append(statement)

        event.listen(self.engine, "before_cursor_execute", capture_statement)
        try:
            payloads = api_main.list_document_templates(
                db=self.db,
                _=models.User(id=1, email="test@example.com"),
            )
        finally:
            event.remove(self.engine, "before_cursor_execute", capture_statement)

        self.assertEqual(payloads[0]["name"], "Safe format")
        template_selects = [
            statement.casefold()
            for statement in statements
            if "from document_templates" in statement.casefold()
        ]
        self.assertTrue(template_selects)
        self.assertTrue(all("file_data" not in statement for statement in template_selects))

        with patch.object(api_main, "MAX_STORED_TEMPLATE_COUNT", 1):
            with self.assertRaises(HTTPException) as count_limit:
                api_main._ensure_template_capacity(
                    self.db, incoming_count=1, incoming_bytes=1
                )
        self.assertEqual(count_limit.exception.status_code, 409)

        with patch.object(api_main, "MAX_STORED_TEMPLATE_BYTES", 12):
            with self.assertRaises(HTTPException) as storage_limit:
                api_main._ensure_template_capacity(
                    self.db, incoming_count=0, incoming_bytes=1
                )
        self.assertEqual(storage_limit.exception.status_code, 409)

    def test_reference_pdf_is_blocked_for_use_but_can_be_deleted(self):
        agreement = models.Agreement(rent_or_sale="Rent", pbb="No")
        reference = models.DocumentTemplate(
            name="Reference",
            file_name="reference.pdf",
            file_kind="pdf",
            content_type="application/pdf",
            file_size=14,
            placeholders_json="[]",
            file_data=b"%PDF-1.4\n%%EOF",
        )
        self.db.add_all([agreement, reference])
        self.db.commit()

        with self.assertRaises(HTTPException) as generate_error:
            api_main.generate_agreement_document(
                agreement.id,
                reference.id,
                schemas.GenerateDocumentPayload(),
                db=self.db,
                _=models.User(id=1, email="test@example.com"),
            )
        self.assertEqual(generate_error.exception.status_code, 422)

        with self.assertRaises(HTTPException) as download_error:
            api_main.download_document_template(
                reference.id,
                db=self.db,
                _=models.User(id=1, email="test@example.com"),
            )
        self.assertEqual(download_error.exception.status_code, 422)
        self.assertIn("PDF templates are disabled", download_error.exception.detail)

        self.assertEqual(
            api_main.delete_document_template(
                reference.id,
                db=self.db,
                _=models.User(id=1, email="test@example.com"),
            ),
            {"ok": True},
        )
        self.assertIsNone(self.db.get(models.DocumentTemplate, reference.id))

    def test_legacy_unsafe_template_is_blocked_on_download(self):
        template = models.DocumentTemplate(
            name="Legacy unsafe format",
            file_name="legacy.docx",
            file_kind="docx",
            content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            file_size=10,
            placeholders_json="[]",
            file_data=b"not a docx",
        )
        self.db.add(template)
        self.db.commit()

        with self.assertRaises(HTTPException) as error:
            api_main.download_document_template(
                template.id,
                db=self.db,
                _=models.User(id=1, email="test@example.com"),
            )
        self.assertEqual(error.exception.status_code, 422)

    def test_csv_export_streams_all_rows_and_escapes_formulas(self):
        self.db.add_all([
            models.Agreement(
                landlord="=WEBSERVICE(\"https://example.invalid\")",
                rent_or_sale="Rent",
                pbb="No",
            ),
            models.Agreement(landlord="Plain owner", rent_or_sale="Sale", pbb="No"),
            models.Agreement(
                landlord="Stored duration owner",
                rent_or_sale="Rent",
                pbb="No",
                tenant_duration_years=2,
                tenant_duration_months=30,
            ),
            models.Agreement(
                landlord_type="company",
                landlord="Hidden export owner",
                landlord_ic="HIDDEN-EXPORT-OWNER-IC",
                l_company="Visible Export Owner Sdn Bhd",
                tenant_type="company",
                tenant="Hidden export tenant",
                tenant_ic="HIDDEN-EXPORT-TENANT-IC",
                tenant_company="Visible Export Tenant Sdn Bhd",
                rent_or_sale="Rent",
                pbb="No",
            ),
        ])
        self.db.commit()

        with patch.object(api_main, "SessionLocal", self.Session):
            rendered = "".join(api_main._agreement_csv_stream(
                search=None,
                year=None,
                month=None,
                rent_or_sale=None,
                col_filters=None,
            ))

        self.assertTrue(rendered.startswith("\ufeffid,"))
        self.assertIn("'=WEBSERVICE", rendered)
        self.assertIn("Plain owner", rendered)
        self.assertEqual(api_main._csv_safe(Decimal("-15.25")), Decimal("-15.25"))
        rows = list(csv.DictReader(io.StringIO(rendered.lstrip("\ufeff"))))
        stored_duration = next(
            row for row in rows if row["landlord"] == "Stored duration owner"
        )
        self.assertEqual(stored_duration["tenant_duration_years"], "2")
        self.assertEqual(stored_duration["tenant_duration_months"], "30")
        company_row = next(
            row for row in rows if row["l_company"] == "Visible Export Owner Sdn Bhd"
        )
        self.assertEqual(company_row["landlord"], "")
        self.assertEqual(company_row["landlord_ic"], "")
        self.assertEqual(company_row["tenant"], "")
        self.assertEqual(company_row["tenant_ic"], "")
        self.assertEqual(company_row["tenant_company"], "Visible Export Tenant Sdn Bhd")

    def test_csv_export_keyset_does_not_duplicate_rows_during_insert(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "export.db"
            engine = create_engine(f"sqlite:///{database_path}")
            with engine.begin() as connection:
                # WAL permits the test writer to commit while the export keeps
                # its explicit, stable read snapshot.
                connection.exec_driver_sql("PRAGMA journal_mode=WAL")
            Base.metadata.create_all(bind=engine)
            Session = sessionmaker(bind=engine)
            seed = Session()
            seed.add_all([
                models.Agreement(landlord=f"Owner {index}", rent_or_sale="Sale", pbb="No")
                for index in range(501)
            ])
            seed.commit()
            seed.close()
            try:
                with patch.object(api_main, "SessionLocal", Session):
                    stream = api_main._agreement_csv_stream(
                        search=None,
                        year=None,
                        month=None,
                        rent_or_sale=None,
                        col_filters=None,
                    )
                    header = next(stream)
                    first_chunk = next(stream)
                    concurrent = Session()
                    concurrent.add(models.Agreement(
                        landlord="Inserted during export", rent_or_sale="Sale", pbb="No"
                    ))
                    oldest = concurrent.query(models.Agreement).order_by(
                        models.Agreement.id.asc()
                    ).first()
                    oldest.landlord = "Changed during export"
                    concurrent.commit()
                    concurrent.close()
                    rendered = header + first_chunk + "".join(stream)

                rows = list(csv.DictReader(io.StringIO(rendered.lstrip("\ufeff"))))
                ids = [row["id"] for row in rows]
                self.assertEqual(len(ids), 501)
                self.assertEqual(len(set(ids)), 501)
                self.assertNotIn("502", ids)
                self.assertIn("Owner 0", {row["landlord"] for row in rows})
                self.assertNotIn("Changed during export", {row["landlord"] for row in rows})
            finally:
                engine.dispose()


class DocumentTemplateRegressionTests(unittest.TestCase):
    @staticmethod
    def _build_docx(document_body: str, header_body: str | None = None) -> bytes:
        content_types = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>"""
        document_xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>{document_body}<w:sectPr/></w:body>
</w:document>"""
        target = io.BytesIO()
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("[Content_Types].xml", content_types)
            archive.writestr("word/document.xml", document_xml)
            if header_body is not None:
                archive.writestr(
                    "word/header1.xml",
                    "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
                    "<w:hdr xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\">"
                    f"{header_body}</w:hdr>",
                )
        return target.getvalue()

    def test_extracts_split_tags_from_document_and_header(self):
        data = self._build_docx(
            "<w:p><w:r><w:t>{{land</w:t></w:r><w:r><w:t>lord_name}}</w:t></w:r></w:p>",
            "<w:p><w:r><w:t>{{ witness_name }}</w:t></w:r></w:p>",
        )

        self.assertEqual(
            document_templates.extract_placeholders(data),
            ["landlord_name", "witness_name"],
        )
        self.assertEqual(document_templates.custom_placeholders(["landlord_name", "witness_name"]), ["witness_name"])

    def test_render_preserves_runs_and_escapes_replacements(self):
        data = self._build_docx(
            "<w:p><w:r><w:rPr><w:b/></w:rPr><w:t>{{land</w:t></w:r>"
            "<w:r><w:t>lord_name}}</w:t></w:r><w:r><w:t> / {{tenant_name}}</w:t></w:r></w:p>",
            "<w:p><w:r><w:t>Witness: {{witness_name}}</w:t></w:r></w:p>",
        )

        rendered = document_templates.render_docx(data, {
            "landlord_name": "Acme & Sons",
            "tenant_name": "Tan <Lee>",
            "witness_name": "A. Witness",
        })

        with zipfile.ZipFile(io.BytesIO(rendered)) as archive:
            document_xml = archive.read("word/document.xml").decode("utf-8")
            header_xml = archive.read("word/header1.xml").decode("utf-8")
        self.assertIn("<w:rPr><w:b/></w:rPr>", document_xml)
        self.assertIn("Acme &amp; Sons", document_xml)
        self.assertIn("Tan &lt;Lee&gt;", document_xml)
        self.assertIn("A. Witness", header_xml)
        self.assertNotIn("{{", document_xml + header_xml)

    def test_native_word_merge_fields_are_normalized_filled_and_flattened(self):
        data = self._build_docx(
            '<w:p><w:fldSimple w:instr=" MERGEFIELD &quot;Rental&quot; ">'
            '<w:r><w:rPr><w:b/></w:rPr><w:t>«Rental»</w:t></w:r></w:fldSimple>'
            '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            '<w:r><w:instrText xml:space="preserve"> MERGEFIELD "Adderess" </w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
            '<w:r><w:t>Old sample address</w:t></w:r>'
            '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
            '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            '<w:r><w:instrText xml:space="preserve"> MERGEFIELD "Tenant_Email" </w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>'
        )

        self.assertEqual(document_templates.extract_placeholders(data), ["address", "tenant_email", "tenant_rental_amount"])
        rendered = document_templates.render_docx(data, {
            "address": "12 Jalan Maju",
            "tenant_email": "tenant@example.com",
            "tenant_rental_amount": "1,500.00",
        })

        with zipfile.ZipFile(io.BytesIO(rendered)) as archive:
            document_xml = archive.read("word/document.xml").decode("utf-8")
        self.assertIn("1,500.00", document_xml)
        self.assertIn("12 Jalan Maju", document_xml)
        self.assertIn("tenant@example.com", document_xml)
        self.assertNotIn("Old sample address", document_xml)
        self.assertNotIn("MERGEFIELD", document_xml)
        self.assertNotIn("fldSimple", document_xml)

    def test_native_word_merge_fields_can_be_masked_as_reusable_tags(self):
        data = self._build_docx(
            '<w:p><w:fldSimple w:instr=" MERGEFIELD &quot;Tenant__Address&quot; ">'
            '<w:r><w:t>Private sample address</w:t></w:r></w:fldSimple></w:p>'
        )

        masked = document_templates.mask_native_merge_fields(data)

        self.assertEqual(document_templates.extract_placeholders(masked), ["tenant_address"])
        with zipfile.ZipFile(io.BytesIO(masked)) as archive:
            document_xml = archive.read("word/document.xml").decode("utf-8")
        self.assertIn("{{tenant_address}}", document_xml)
        self.assertNotIn("Private sample address", document_xml)
        self.assertNotIn("MERGEFIELD", document_xml)

    def test_rejects_non_docx_and_formats_agreement_values(self):
        with self.assertRaises(document_templates.TemplateValidationError):
            document_templates.validate_docx(b"not a Word file")

        agreement = models.Agreement(
            id=42,
            landlord_type="company",
            landlord="Contact Person",
            landlord_ic="HIDDEN-LANDLORD-IC",
            l_company="Acme Holdings",
            tenant_type="personal",
            tenant="Tan Lee",
            tenant_company="Hidden Tenant Company",
            tenant_co_no="HIDDEN-TENANT-CO",
            demised_unit_level="Unit 8-2",
            demised_block_building="Menara Maju",
            demised_city="Kuala Lumpur",
            start_date=date(2026, 8, 11),
            seller_closed_amount=Decimal("1250"),
            listed_pct=Decimal("10.00"),
        )
        values = document_templates.agreement_merge_values(agreement, {"witness_name": "  Noor   Ali  "})
        self.assertEqual(values["agreement_id"], "42")
        self.assertEqual(values["landlord_name"], "Acme Holdings")
        self.assertEqual(values["tenant_name"], "Tan Lee")
        self.assertEqual(values["landlord"], "")
        self.assertEqual(values["landlord_ic"], "")
        self.assertEqual(values["tenant_company"], "")
        self.assertEqual(values["tenant_co_no"], "")
        self.assertEqual(values["start_date"], "11 August 2026")
        self.assertEqual(values["start_date_short"], "11/08/2026")
        self.assertEqual(values["seller_closed_amount"], "RM 1,250.00")
        self.assertEqual(values["listed_pct"], "10%")
        self.assertEqual(values["witness_name"], "Noor Ali")

        legacy_duration = models.Agreement(
            id=43,
            tenant_duration_years=2,
            tenant_duration_months=30,
        )
        legacy_values = document_templates.agreement_merge_values(legacy_duration)
        self.assertEqual(legacy_values["tenant_duration_years"], "2")
        self.assertEqual(legacy_values["tenant_duration_months"], "30")

        missing_active_company = models.Agreement(
            id=44,
            tenant_type="company",
            tenant="Hidden fallback tenant",
            tenant_ic="HIDDEN-FALLBACK-IC",
        )
        missing_active_values = document_templates.agreement_merge_values(
            missing_active_company
        )
        self.assertEqual(missing_active_values["tenant_name"], "")
        self.assertEqual(missing_active_values["tenant"], "")
        self.assertEqual(missing_active_values["tenant_ic"], "")

    def test_template_pack_imports_docx_and_rejects_pdf(self):
        docx = self._build_docx("<w:p><w:r><w:t>{{tenant_name}}</w:t></w:r></w:p>")
        pdf = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF"
        target = io.BytesIO()
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("Pack/Tenancy.docx", docx)
            archive.writestr("Pack/Official Form.pdf", pdf)
            archive.writestr("Pack/Legacy.doc", b"legacy")
            archive.writestr("Pack/~$Tenancy.docx", b"lock")

        accepted, skipped = document_templates.extract_template_pack(target.getvalue())

        self.assertEqual(
            [(name, kind) for name, kind, _ in accepted],
            [("Tenancy.docx", "docx")],
        )
        self.assertEqual(len(skipped), 3)
        pdf_skip = next(item for item in skipped if item["file_name"] == "Official Form.pdf")
        self.assertIn("PDF templates are disabled", pdf_skip["reason"])
        self.assertEqual(document_templates.extract_placeholders(accepted[0][2]), ["tenant_name"])

    def test_pdf_validation_is_fail_closed(self):
        for data in (b"%PDF-1.4\n%%EOF", b"not a PDF"):
            with self.subTest(data=data), self.assertRaises(
                document_templates.TemplateValidationError
            ) as error:
                document_templates.validate_pdf(data)
            self.assertIn("PDF templates are disabled", str(error.exception))


class MigrationRegressionTests(unittest.TestCase):
    def test_standalone_migration_bootstraps_clean_database_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "migration-test.db"
            env = os.environ.copy()
            env["DATABASE_URL"] = f"sqlite:///{database_path}"
            env["APP_SECRET_KEY"] = "migration-test-secret-that-is-at-least-32-characters"

            for _ in range(2):
                result = subprocess.run(
                    [sys.executable, str(BACKEND_ROOT / "run_migrate.py")],
                    cwd=BACKEND_ROOT,
                    env=env,
                    check=False,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)

            with sqlite3.connect(database_path) as connection:
                tables = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }
                agreement_columns = {
                    row[1]
                    for row in connection.execute("PRAGMA table_info(agreements)")
                }

            self.assertTrue({"agreements", "users", "user_prefs", "document_templates"}.issubset(tables))
            self.assertIn("seller_closed_amount", agreement_columns)
            self.assertIn("buyer_adjustment", agreement_columns)
            self.assertIn("tenant_emergency_phone", agreement_columns)
            self.assertIn("tenant_employer", agreement_columns)
            self.assertIn("tenant_key_deposit", agreement_columns)
            self.assertIn("tenant_outstanding", agreement_columns)
            with sqlite3.connect(database_path) as connection:
                template_columns = {
                    row[1]
                    for row in connection.execute("PRAGMA table_info(document_templates)")
                }
            self.assertIn("file_kind", template_columns)


class AuthenticationRegressionTests(unittest.TestCase):
    def test_registration_is_never_implicitly_open_on_an_empty_database(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(bind=engine)
        db = sessionmaker(bind=engine)()
        payload = schemas.UserRegister(
            email="bootstrap@example.com", password="long-enough-password"
        )
        try:
            with patch.dict(os.environ, {"ALLOW_REGISTRATION": "false"}):
                with self.assertRaises(HTTPException) as disabled:
                    api_main.register(payload, db=db)
            self.assertEqual(disabled.exception.status_code, 403)
            self.assertEqual(db.query(models.User).count(), 0)

            with patch.dict(os.environ, {"ALLOW_REGISTRATION": "true"}):
                response = api_main.register(payload, db=db)
            self.assertEqual(response.email, "bootstrap@example.com")

            # Disabled registration is checked before email lookup, so it does
            # not disclose whether a supplied address exists.
            with patch.dict(os.environ, {"ALLOW_REGISTRATION": "false"}):
                statuses = []
                for email in ("bootstrap@example.com", "unknown@example.com"):
                    with self.assertRaises(HTTPException) as denied:
                        api_main.register(
                            schemas.UserRegister(
                                email=email, password="long-enough-password"
                            ),
                            db=db,
                        )
                    statuses.append(denied.exception.status_code)
            self.assertEqual(statuses, [403, 403])
        finally:
            db.close()
            engine.dispose()

    def test_access_token_round_trip_and_invalid_subjects(self):
        token = auth.create_access_token(7, "person@example.com")
        payload = auth.decode_token(token)
        self.assertIsNotNone(payload)
        self.assertEqual(payload["user_id"], 7)
        self.assertEqual(payload["email"], "person@example.com")

        expiry = datetime.now(timezone.utc) + timedelta(minutes=5)
        malformed_subject = jwt.encode(
            {"sub": "not-an-integer", "exp": expiry},
            auth.SECRET_KEY,
            algorithm=auth.ALGORITHM,
        )
        negative_subject = jwt.encode(
            {"sub": "-1", "exp": expiry},
            auth.SECRET_KEY,
            algorithm=auth.ALGORITHM,
        )
        self.assertIsNone(auth.decode_token(malformed_subject))
        self.assertIsNone(auth.decode_token(negative_subject))
        self.assertIsNone(auth.decode_token("not-a-jwt"))

    def test_password_verification_fails_closed(self):
        hashed = auth.hash_password("correct horse")
        self.assertTrue(auth.verify_password("correct horse", hashed))
        self.assertFalse(auth.verify_password("wrong horse", hashed))
        self.assertFalse(auth.verify_password("correct horse", "not-a-bcrypt-hash"))
        self.assertFalse(auth.verify_password("界" * 25, hashed))

        with patch.object(auth, "verify_password", return_value=False) as verifier:
            self.assertFalse(auth.verify_password_constant_cost("guess", None))
        verifier.assert_called_once()
        self.assertEqual(verifier.call_args.args[0], "guess")
        self.assertTrue(verifier.call_args.args[1].startswith("$2b$"))

    def test_login_rate_limit_is_bounded_and_returns_retry_after(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(bind=engine)
        db = sessionmaker(bind=engine)()
        request = Request({
            "type": "http",
            "method": "POST",
            "path": "/api/auth/login",
            "query_string": b"",
            "headers": [],
            "client": ("203.0.113.10", 12345),
        })
        payload = schemas.UserLogin(
            email="unknown@example.com", password="incorrect-password"
        )
        try:
            with api_main._login_rate_lock:
                api_main._login_rate_buckets.clear()
            with (
                patch.object(api_main, "_LOGIN_RATE_EMAIL_LIMIT", 2),
                patch.object(api_main, "_LOGIN_RATE_IP_LIMIT", 100),
                patch.object(api_main, "verify_password_constant_cost", return_value=False) as verifier,
            ):
                for _ in range(2):
                    with self.assertRaises(HTTPException) as denied:
                        api_main.login(request, payload, db=db)
                    self.assertEqual(denied.exception.status_code, 401)
                with self.assertRaises(HTTPException) as limited:
                    api_main.login(request, payload, db=db)

            self.assertEqual(verifier.call_count, 2)
            self.assertTrue(all(call.args[1] is None for call in verifier.call_args_list))
            self.assertEqual(limited.exception.status_code, 429)
            self.assertIn("Retry-After", limited.exception.headers)

            with api_main._login_rate_lock:
                api_main._login_rate_buckets.clear()
            with patch.object(api_main, "_LOGIN_RATE_MAX_BUCKETS", 2):
                for index in range(4):
                    distinct_request = Request({
                        "type": "http",
                        "client": (f"203.0.113.{index + 20}", 12345),
                        "method": "POST",
                        "path": "/api/auth/login",
                        "query_string": b"",
                        "headers": [],
                    })
                    api_main._consume_login_attempt(
                        distinct_request, f"person-{index}@example.com"
                    )
            self.assertLessEqual(len(api_main._login_rate_buckets), 2)
        finally:
            with api_main._login_rate_lock:
                api_main._login_rate_buckets.clear()
            db.close()
            engine.dispose()

    def test_malformed_token_returns_401_from_dependency(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(bind=engine)
        db = sessionmaker(bind=engine)()
        credentials = HTTPAuthorizationCredentials(
            scheme="Bearer", credentials="not-a-jwt"
        )
        try:
            with self.assertRaises(HTTPException) as raised:
                auth.get_current_user(credentials=credentials, db=db)
            self.assertEqual(raised.exception.status_code, 401)
        finally:
            db.close()
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
