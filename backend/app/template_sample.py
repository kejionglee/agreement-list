"""Fictional, transient data for trying a Word template without database writes."""
from datetime import date
from decimal import Decimal
import re
from app import models

_COMPANY_OWNER_RE = re.compile(r'\bcompany\s*\(?\s*(?:owner|landlord)\s*\)?\b', re.IGNORECASE)
_COMPANY_TENANT_RE = re.compile(r'\bcompany\s*\(?\s*tenant\s*\)?\b', re.IGNORECASE)


def sample_agreement(template_name: str) -> models.Agreement:
    return models.Agreement(
        id=0, landlord_type='company' if _COMPANY_OWNER_RE.search(template_name) else 'personal',
        tenant_type='company' if _COMPANY_TENANT_RE.search(template_name) else 'personal',
        landlord='Alex Tan (Sample)', landlord_ic='SAMPLE-OWNER-IC',
        l_company='Example Property Sdn. Bhd. (Sample)', l_co_no='SAMPLE-OWNER-CO',
        landlord_rep_name='Alex Tan (Sample)', landlord_rep_ic='SAMPLE-OWNER-IC',
        tenant='Jamie Lim (Sample)', tenant_ic='SAMPLE-TENANT-IC',
        tenant_company='Example Trading Sdn. Bhd. (Sample)', tenant_co_no='SAMPLE-TENANT-CO',
        tenant_rep_name='Jamie Lim (Sample)', tenant_rep_ic='SAMPLE-TENANT-IC',
        address='12, Jalan Contoh, 10450 George Town, Penang',
        tenant_address='8, Jalan Contoh, 10450 George Town, Penang',
        demised_premises='Unit 8-08, Sample Residence, Jalan Contoh, 10450 George Town, Penang',
        start_date=date(2026, 9, 1), end_date=date(2027, 8, 31), rent_or_sale='Rent',
        tenant_rental=Decimal('1500'), tenant_deposit=Decimal('3000'),
        tenant_utilities_deposit=Decimal('750'), tenant_key_deposit=Decimal('150'),
        tenant_agent_fee=Decimal('0'), tenant_stamping_fee=Decimal('100'),
        tenant_booking_fee=Decimal('1500'),
        authorised_name='Sam Lee (Sample)', authorised_ic='SAMPLE-REP-IC',
        authorised_add='10, Jalan Contoh, 10450 George Town, Penang', relationship='Representative',
        email='owner@example.com', tenant_email='tenant@example.com',
        owner_phone='SAMPLE-PHONE', tenant_phone='SAMPLE-PHONE',
        bank='Sample Bank', account_no='SAMPLE-ACCOUNT',
        tenant_bank='Sample Bank', tenant_b_no='SAMPLE-ACCOUNT',
        pba='SAMPLE-PBA', meter='SAMPLE-METER', year=2026, month=9,
    )
