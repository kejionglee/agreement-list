"""Regression tests for the CSV importer and identity-safe cleanup utility."""

from __future__ import annotations

import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path


BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app import cleanup_data, import_agreements, models  # noqa: E402


class ImportAgreementTests(unittest.TestCase):
    def test_required_legacy_defaults_are_explicit(self):
        result = import_agreements.read_import_rows([{"Landlord": "Owner One"}])
        self.assertEqual(result.agreements, [])
        self.assertEqual(len(result.errors), 1)
        self.assertIn("Row 2", result.errors[0])

        with_defaults = import_agreements.read_import_rows(
            [{"Landlord": "Owner One"}],
            default_rent_or_sale="Rent",
            default_pbb="No",
        )
        self.assertEqual(len(with_defaults.agreements), 1)
        self.assertEqual(with_defaults.agreements[0].rent_or_sale, "Rent")
        self.assertEqual(with_defaults.agreements[0].pbb, "No")

    def test_conversion_errors_include_the_source_row(self):
        result = import_agreements.read_import_rows(
            [
                {"Landlord": "Good", "Rental": "1200"},
                {"Landlord": "Bad", "Start Date": "not-a-date"},
            ],
            default_rent_or_sale="Rent",
            default_pbb="No",
        )
        self.assertEqual(len(result.agreements), 1)
        self.assertEqual(len(result.errors), 1)
        self.assertTrue(result.errors[0].startswith("Row 3:"), result.errors[0])
        self.assertEqual(str(result.agreements[0].seller_closed_amount), "1200")


class CleanupIdentityTests(unittest.TestCase):
    def test_same_name_with_different_ic_is_not_merged(self):
        rows = [
            models.Agreement(id=1, landlord_type="personal", landlord="Alex Lee", landlord_ic="IC-1", bank="Bank A"),
            models.Agreement(id=2, landlord_type="personal", landlord="Alex Lee", landlord_ic="IC-2"),
        ]
        self.assertEqual(cleanup_data.plan_changes(rows), [])

    def test_same_stable_identifier_can_fill_missing_fields(self):
        rows = [
            models.Agreement(id=1, tenant_type="personal", tenant="A. Lee", tenant_ic="IC-9", tenant_phone="0123"),
            models.Agreement(id=2, tenant_type="personal", tenant="Alex Lee", tenant_ic=" ic-9 "),
        ]
        changes = cleanup_data.plan_changes(rows)
        phone_changes = [change for change in changes if change.field == "tenant_phone"]
        self.assertEqual(len(phone_changes), 1)
        self.assertEqual(phone_changes[0].agreement_id, 2)
        self.assertEqual(phone_changes[0].replacement, "0123")

    def test_conflicting_values_are_reported_and_never_propagated(self):
        rows = [
            models.Agreement(id=1, tenant_type="personal", tenant_ic="IC-9", tenant_phone="0123"),
            models.Agreement(id=2, tenant_type="personal", tenant_ic="ic-9", tenant_phone="0999"),
            models.Agreement(id=3, tenant_type="personal", tenant_ic=" IC-9 ", tenant_phone=None),
        ]
        changes, conflicts = cleanup_data._plan_cleanup(rows)
        self.assertFalse(any(change.field == "tenant_phone" for change in changes))
        phone_conflicts = [conflict for conflict in conflicts if conflict.field == "tenant_phone"]
        self.assertEqual(len(phone_conflicts), 1)
        self.assertEqual(phone_conflicts[0].distinct_values, 2)

        output = io.StringIO()
        with redirect_stdout(output):
            cleanup_data._print_conflicts(phone_conflicts, show_values=False)
        rendered = output.getvalue()
        self.assertIn("Skipped ambiguous party fields: 1", rendered)
        self.assertNotIn("IC-9", rendered)

    def test_default_preview_redacts_stable_identity(self):
        change = cleanup_data.ProposedChange(
            agreement_id=7,
            party="tenant",
            identity="personal:secret-ic-123456",
            field="tenant_phone",
            previous=None,
            replacement="0123456789",
        )
        output = io.StringIO()
        with redirect_stdout(output):
            cleanup_data._print_plan([change], show_values=False)
        rendered = output.getvalue()
        self.assertNotIn("secret-ic-123456", rendered)
        self.assertNotIn("0123456789", rendered)
        self.assertIn("personal:se…56", rendered)


if __name__ == "__main__":
    unittest.main()
