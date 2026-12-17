import unittest
from decimal import Decimal
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app import crud, schemas
from app.database import Base
from app.payments import calculate_outstanding


class OutstandingTests(unittest.TestCase):
    def test_screenshot_and_missing_values(self):
        self.assertEqual(calculate_outstanding(dict(tenant_rental='450', tenant_deposit='450', tenant_key_deposit='150', tenant_stamping_fee='100', tenant_booking_fee='1000')), Decimal('150.00'))
        self.assertIsNone(calculate_outstanding({}))
        self.assertEqual(calculate_outstanding({'tenant_rental': '0'}), Decimal('0.00'))
        self.assertEqual(calculate_outstanding({'tenant_booking_fee': '100'}), Decimal('-100.00'))

    def test_create_patch_and_response_are_calculated(self):
        engine = create_engine('sqlite:///:memory:')
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            row = crud.create_agreement(db, schemas.AgreementCreate(
                rent_or_sale='Rent', pbb='No', tenant_rental=Decimal('450'),
                tenant_deposit=Decimal('450'), tenant_key_deposit=Decimal('150'),
                tenant_stamping_fee=Decimal('100'), tenant_booking_fee=Decimal('1000'),
                tenant_outstanding=Decimal('999'),
            ))
            self.assertEqual(row.tenant_outstanding, Decimal('150.00'))
            row = crud.update_agreement(db, row.id, schemas.AgreementUpdate(tenant_booking_fee=Decimal('1150')))
            self.assertEqual(row.tenant_outstanding, Decimal('0.00'))
            row = crud.update_agreement(db, row.id, schemas.AgreementUpdate(tenant_outstanding=Decimal('999')))
            self.assertEqual(row.tenant_outstanding, Decimal('0.00'))
            row.tenant_outstanding = Decimal('999')
            self.assertEqual(schemas.AgreementResponse.model_validate(row).tenant_outstanding, Decimal('0.00'))
        engine.dispose()
