"""Pydantic schemas for API."""
from datetime import date
from decimal import Decimal
from typing import Optional, List
from pydantic import BaseModel, ConfigDict, EmailStr, Field, ValidationInfo, field_validator, model_validator

from app.duration import resolve_tenant_duration
from app.payments import calculate_outstanding
from app.party_identity import apply_identity_normalization


_STRING_MAX_LENGTHS = {
    "landlord_type": 20, "landlord": 255, "landlord_ic": 50,
    "landlord_rep_name": 255, "landlord_rep_ic": 50, "l_company": 255,
    "l_co_no": 100, "tenant_type": 20, "tenant": 255, "tenant_ic": 50,
    "tenant_company": 255, "tenant_co_no": 100, "tenant_rep_name": 255,
    "tenant_rep_ic": 50, "tenant_emergency_phone": 50,
    "tenant_emergency_name": 255, "tenant_emergency_relationship": 100,
    "tenant_race": 100, "tenant_nationality": 100, "tenant_job": 255, "tenant_employer": 255,
    "demised_type": 50, "demised_block_building": 255,
    "demised_unit_level": 100, "room_no": 100, "carplate": 100, "demised_street": 255, "demised_city": 100,
    "demised_state": 100, "demised_postcode": 20, "authorised_name": 255,
    "authorised_ic": 50, "relationship": 100, "rent_or_sale": 50,
    "listed": 50, "bank": 255, "account_no": 100, "owner_phone": 50,
    "pbb": 100, "email": 255, "tenant_phone": 50, "tenant_email": 255,
    "pba": 100, "meter": 100, "tenant_bank": 255, "tenant_b_no": 100,
    "alternate_owner": 255, "alternate_owner_ic": 50, "a_owner_bank": 255,
    "a_owner_bank_ac": 100,
}
_NUMERIC_15_2_FIELDS = {
    "tenant_rental", "tenant_deposit", "tenant_utilities_deposit",
    "tenant_key_deposit", "tenant_agent_fee", "tenant_stamping_fee",
    "tenant_booking_fee", "tenant_outstanding", "seller_closed_amount",
    "buyer_closed_amount", "listed_com", "owner_com", "tenant_comm",
    "total_receivable", "inland_amt", "agent_amt", "seller_adjustment",
    "buyer_adjustment",
}
_NUMERIC_10_2_FIELDS = {
    "inland_pct", "agent_pct", "inland_pct_buyer", "agent_pct_buyer",
    "listed_pct", "seller_pct", "buyer_pct",
}


# ── Auth ──────────────────────────────────────────────

class UserRegister(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=72)

    @field_validator("password")
    @classmethod
    def validate_password_bytes(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 72:
            raise ValueError("Password must be 72 UTF-8 bytes or fewer")
        return value


class UserLogin(BaseModel):
    email: EmailStr
    password: str

    @field_validator("password")
    @classmethod
    def validate_login_password_bytes(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 72:
            raise ValueError("Invalid email or password")
        return value


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user_id: int
    email: str


class UserResponse(BaseModel):
    id: int
    email: str
    model_config = ConfigDict(from_attributes=True)


class UserPrefsPayload(BaseModel):
    column_order: Optional[List[str]] = None
    visible_cols: Optional[List[str]] = None
    col_widths: Optional[dict] = None
    room_options: Optional[List[str]] = None


class ColumnViewCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    column_order: Optional[List[str]] = None
    visible_cols: Optional[List[str]] = None
    col_widths: Optional[dict] = None

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("View name cannot be blank")
        return value


class ColumnViewResponse(BaseModel):
    id: int
    name: str
    column_order: Optional[List[str]] = None
    visible_cols: Optional[List[str]] = None
    col_widths: Optional[dict] = None
    model_config = ConfigDict(from_attributes=True)


class GenerateDocumentPayload(BaseModel):
    custom_fields: dict[str, str] = Field(default_factory=dict)

    @field_validator("custom_fields")
    @classmethod
    def validate_custom_fields(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > 100:
            raise ValueError("Too many custom merge fields")
        total_length = 0
        cleaned: dict[str, str] = {}
        for key, text_value in value.items():
            if not key or len(key) > 64 or not key[0].isalpha() or not key.replace("_", "").isalnum():
                raise ValueError(f"Invalid custom merge field: {key}")
            rendered = str(text_value)
            if len(rendered) > 5_000:
                raise ValueError(f"Custom merge value is too long: {key}")
            total_length += len(rendered)
            cleaned[key] = rendered
        if total_length > 50_000:
            raise ValueError("Custom merge values are too large")
        return cleaned


class AgreementBase(BaseModel):
    landlord_type: Optional[str] = None
    landlord: Optional[str] = None
    landlord_ic: Optional[str] = None
    landlord_rep_name: Optional[str] = None
    landlord_rep_ic: Optional[str] = None
    address: Optional[str] = None
    l_company: Optional[str] = None
    l_co_no: Optional[str] = None
    tenant_type: Optional[str] = None
    tenant: Optional[str] = None
    tenant_ic: Optional[str] = None
    tenant_company: Optional[str] = None
    tenant_co_no: Optional[str] = None
    tenant_rep_name: Optional[str] = None
    tenant_rep_ic: Optional[str] = None
    tenant_address: Optional[str] = None
    tenant_emergency_phone: Optional[str] = None
    tenant_emergency_name: Optional[str] = None
    tenant_emergency_relationship: Optional[str] = None
    tenant_race: Optional[str] = None
    tenant_nationality: Optional[str] = None
    tenant_duration_months: Optional[int] = Field(default=None, ge=0)
    tenant_duration_years: Optional[int] = Field(default=None, ge=0)
    tenant_rental: Optional[Decimal] = None
    tenant_deposit: Optional[Decimal] = None
    tenant_utilities_deposit: Optional[Decimal] = None
    tenant_key_deposit: Optional[Decimal] = None
    tenant_agent_fee: Optional[Decimal] = None
    tenant_stamping_fee: Optional[Decimal] = None
    tenant_job: Optional[str] = None
    tenant_employer: Optional[str] = None
    tenant_booking_fee: Optional[Decimal] = None
    tenant_outstanding: Optional[Decimal] = None
    demised_premises: Optional[str] = None
    demised_type: Optional[str] = None
    demised_block_building: Optional[str] = None
    demised_unit_level: Optional[str] = None
    room_no: Optional[str] = None
    carplate: Optional[str] = None
    demised_street: Optional[str] = None
    demised_city: Optional[str] = None
    demised_state: Optional[str] = None
    demised_postcode: Optional[str] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    authorised_name: Optional[str] = None
    authorised_ic: Optional[str] = None
    authorised_add: Optional[str] = None
    relationship: Optional[str] = None
    seller_closed_amount: Optional[Decimal] = None
    buyer_closed_amount: Optional[Decimal] = None
    rent_or_sale: Optional[str] = None
    listed: Optional[str] = None
    listed_com: Optional[Decimal] = None
    owner_com: Optional[Decimal] = None
    tenant_comm: Optional[Decimal] = None
    total_receivable: Optional[Decimal] = None
    inland_amt: Optional[Decimal] = None
    agent_amt: Optional[Decimal] = None
    inland_pct: Optional[Decimal] = Field(default=None, ge=0, le=100)
    agent_pct: Optional[Decimal] = Field(default=None, ge=0, le=100)
    inland_pct_buyer: Optional[Decimal] = Field(default=None, ge=0, le=100)
    agent_pct_buyer: Optional[Decimal] = Field(default=None, ge=0, le=100)
    listed_pct: Optional[Decimal] = Field(default=None, ge=0, le=100)
    # These are a percentage for sales but a month multiplier for rentals, so
    # they cannot share the 0-100 cap used by the true allocation fields above.
    seller_pct: Optional[Decimal] = Field(default=None, ge=0)
    buyer_pct: Optional[Decimal] = Field(default=None, ge=0)
    seller_adjustment: Optional[Decimal] = None
    buyer_adjustment: Optional[Decimal] = None
    bank: Optional[str] = None
    account_no: Optional[str] = None
    owner_phone: Optional[str] = None
    pbb: Optional[str] = None
    email: Optional[str] = None
    tenant_phone: Optional[str] = None
    tenant_email: Optional[str] = None
    pba: Optional[str] = None
    meter: Optional[str] = None
    tenant_bank: Optional[str] = None
    tenant_b_no: Optional[str] = None
    alternate_owner: Optional[str] = None
    alternate_owner_ic: Optional[str] = None
    a_owner_bank: Optional[str] = None
    a_owner_bank_ac: Optional[str] = None
    year: Optional[int] = Field(default=None, ge=1900, le=2200)
    month: Optional[int] = Field(default=None, ge=1, le=12)

    @field_validator("landlord_type", "tenant_type")
    @classmethod
    def normalize_party_type(cls, value: Optional[str]) -> Optional[str]:
        if cls.__name__ == "AgreementResponse":
            return value
        if value is None or not value.strip():
            return None
        normalized = value.strip().lower()
        if normalized not in {"personal", "company"}:
            raise ValueError("Party type must be personal or company")
        return normalized

    @field_validator("rent_or_sale")
    @classmethod
    def normalize_deal_type(cls, value: Optional[str]) -> Optional[str]:
        if cls.__name__ == "AgreementResponse":
            return value
        if value is None or not value.strip():
            return None
        normalized = value.strip().lower()
        if normalized not in {"rent", "sale"}:
            raise ValueError("Rent / Sale must be Rent or Sale")
        return normalized.title()

    @field_validator("listed", "pbb")
    @classmethod
    def normalize_yes_no(cls, value: Optional[str]) -> Optional[str]:
        if cls.__name__ == "AgreementResponse":
            return value
        if value is None or not value.strip():
            return None
        normalized = value.strip().lower()
        if normalized not in {"yes", "no"}:
            raise ValueError("Value must be Yes or No")
        return normalized.title()

class AgreementCreate(AgreementBase):
    rent_or_sale: str
    pbb: str

    @model_validator(mode="after")
    def validate_consistency(self, info: ValidationInfo):
        if self.rent_or_sale is None:
            raise ValueError("Rent / Sale is required")
        if self.pbb is None:
            raise ValueError("PBB is required")
        apply_identity_normalization(self)
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("End date must be on or after start date")
        if self.start_date is not None or self.end_date is not None:
            years, months = resolve_tenant_duration(
                self.start_date,
                self.end_date,
                self.tenant_duration_years,
                self.tenant_duration_months,
            )
            self.tenant_duration_years = years
            self.tenant_duration_months = months
        _validate_allocation_pairs(self, require_complete=True)
        if not (info.context or {}).get("historical_import"):
            _validate_financial_rates(self)
        _validate_storage_bounds(self)
        return self


class AgreementUpdate(AgreementBase):
    @model_validator(mode="after")
    def validate_supplied_consistency(self):
        for field_name, label in (("rent_or_sale", "Rent / Sale"), ("pbb", "PBB")):
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{label} cannot be cleared")
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("End date must be on or after start date")
        # PATCH may legitimately contain just one half of a pair; the CRUD layer
        # validates the pair again after merging it with the stored row.
        _validate_allocation_pairs(self, require_complete=False)
        _validate_storage_bounds(self)
        return self


class AgreementMergedValidation(BaseModel):
    """Cross-field values needed to validate a PATCH after it is merged."""

    start_date: Optional[date] = None
    end_date: Optional[date] = None
    pbb: Optional[str] = None
    inland_pct: Optional[Decimal] = Field(default=None, ge=0, le=100)
    agent_pct: Optional[Decimal] = Field(default=None, ge=0, le=100)
    inland_pct_buyer: Optional[Decimal] = Field(default=None, ge=0, le=100)
    agent_pct_buyer: Optional[Decimal] = Field(default=None, ge=0, le=100)
    seller_closed_amount: Optional[Decimal] = None
    seller_pct: Optional[Decimal] = Field(default=None, ge=0)
    buyer_closed_amount: Optional[Decimal] = None
    buyer_pct: Optional[Decimal] = Field(default=None, ge=0)

    @model_validator(mode="after")
    def validate_consistency(self):
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("End date must be on or after start date")
        _validate_allocation_pairs(self, require_complete=True)
        _validate_financial_rates(self)
        return self


class AgreementStorageValidation(BaseModel):
    """Validate a set of final values immediately before database persistence."""

    values: dict

    @model_validator(mode="after")
    def validate_values(self):
        _validate_storage_bounds(self.values)
        return self


class AgreementResponse(AgreementBase):
    id: int
    # Read historical records losslessly even when they predate current input
    # constraints. Create/update schemas remain strict.
    tenant_duration_months: Optional[int] = None
    tenant_duration_years: Optional[int] = None
    inland_pct: Optional[Decimal] = None
    agent_pct: Optional[Decimal] = None
    inland_pct_buyer: Optional[Decimal] = None
    agent_pct_buyer: Optional[Decimal] = None
    listed_pct: Optional[Decimal] = None
    seller_pct: Optional[Decimal] = None
    buyer_pct: Optional[Decimal] = None
    year: Optional[int] = None
    month: Optional[int] = None
    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="after")
    def include_calculated_duration(self):
        self.tenant_outstanding = calculate_outstanding(self)
        # Historical rows can contain values in both identity branches. API
        # responses expose only the branch selected by the canonical party type.
        apply_identity_normalization(self)
        years, months = resolve_tenant_duration(
            self.start_date,
            self.end_date,
            self.tenant_duration_years,
            self.tenant_duration_months,
        )
        self.tenant_duration_years = years
        self.tenant_duration_months = months
        return self


def _validate_allocation_pairs(model, *, require_complete: bool) -> None:
    """Require each active inland/agent allocation pair to add up to 100%."""
    if str(getattr(model, "pbb", None) or "").strip().lower() in {
        "yes", "y", "true", "1",
    }:
        # PBB agreements are deterministically normalized to 0/100 by CRUD.
        return

    pairs = (
        ("inland_pct", "agent_pct", "seller"),
        ("inland_pct_buyer", "agent_pct_buyer", "buyer"),
    )
    for inland_name, agent_name, label in pairs:
        inland = getattr(model, inland_name, None)
        agent = getattr(model, agent_name, None)
        supplied = inland is not None or agent is not None
        if not supplied:
            continue
        if inland is None or agent is None:
            if require_complete:
                raise ValueError(
                    f"Both inland and agent {label} percentages are required"
                )
            continue
        if inland + agent != Decimal("100"):
            raise ValueError(
                f"Inland and agent {label} percentages must total 100"
            )


def _validate_financial_rates(model) -> None:
    """Require the rate needed to calculate each nonzero closed amount."""
    for amount, rate, label in (
        (getattr(model, "seller_closed_amount", None), getattr(model, "seller_pct", None), "Seller"),
        (getattr(model, "buyer_closed_amount", None), getattr(model, "buyer_pct", None), "Buyer"),
    ):
        if amount not in (None, Decimal("0")) and rate is None:
            raise ValueError(
                f"{label} percentage/month is required before recalculating financials"
            )


def _validate_storage_bounds(model) -> None:
    """Reject values that PostgreSQL cannot store in the Agreement columns."""
    def get_value(field_name: str):
        if isinstance(model, dict):
            return model.get(field_name)
        return getattr(model, field_name, None)

    for field_name, max_length in _STRING_MAX_LENGTHS.items():
        value = get_value(field_name)
        if value is not None and len(value) > max_length:
            raise ValueError(f"{field_name} must be {max_length} characters or fewer")

    for field_names, max_value in (
        (_NUMERIC_15_2_FIELDS, Decimal("9999999999999.99")),
        (_NUMERIC_10_2_FIELDS, Decimal("99999999.99")),
    ):
        for field_name in field_names:
            value = get_value(field_name)
            if value is None:
                continue
            if not value.is_finite() or abs(value) > max_value:
                raise ValueError(f"{field_name} exceeds the database numeric range")
            normalized = value.normalize()
            decimal_places = max(-normalized.as_tuple().exponent, 0)
            if decimal_places > 2:
                raise ValueError(f"{field_name} must have at most 2 decimal places")

    for field_name in ("tenant_duration_months", "tenant_duration_years"):
        value = get_value(field_name)
        if value is not None and value > 2_147_483_647:
            raise ValueError(f"{field_name} exceeds the database integer range")


class TemplateTextUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    category: Optional[str] = Field(default=None, max_length=60)
    revision: str = Field(pattern=r'^[a-f0-9]{64}$')
    changes: dict[str, str] = Field(default_factory=dict, max_length=4000)

    @field_validator('name')
    @classmethod
    def trim_template_name(cls, value):
        if not value.strip():
            raise ValueError('Template name is required')
        return value.strip()

    @field_validator('category')
    @classmethod
    def trim_template_category(cls, value):
        if value is None:
            return None
        cleaned = " ".join(value.split()).strip()
        return cleaned or None


class TemplatePreviewRequest(BaseModel):
    revision: str = Field(pattern=r'^[a-f0-9]{64}$')
    changes: dict[str, str] = Field(default_factory=dict, max_length=4000)
    agreement_id: Optional[int] = Field(default=None, ge=1)
    use_sample: bool = False
