"""SQLAlchemy models for agreement records."""
from sqlalchemy import Column, Integer, String, Date, Numeric, Text, ForeignKey, DateTime, LargeBinary
from sqlalchemy.sql import func
from app.database import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String(255), unique=True, nullable=False, index=True)
    hashed_password = Column(String(255), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class UserPrefs(Base):
    __tablename__ = "user_prefs"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False)
    column_order = Column(Text, nullable=True)   # JSON array
    visible_cols = Column(Text, nullable=True)   # JSON array
    col_widths = Column(Text, nullable=True)     # JSON object {col: width}
    room_options = Column(Text, nullable=True)   # JSON array of custom room numbers


class ColumnView(Base):
    __tablename__ = "column_views"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(100), nullable=False)
    column_order = Column(Text, nullable=True)   # JSON array
    visible_cols = Column(Text, nullable=True)   # JSON array
    col_widths = Column(Text, nullable=True)     # JSON object


class DocumentTemplate(Base):
    """A reusable Word layout or reference form shared by the workspace."""

    __tablename__ = "document_templates"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(120), nullable=False)
    category = Column(String(60), nullable=True)
    file_name = Column(String(255), nullable=False)
    file_kind = Column(String(20), nullable=False, default="docx", server_default="docx")
    content_type = Column(String(100), nullable=False)
    file_size = Column(Integer, nullable=False)
    placeholders_json = Column(Text, nullable=False)
    file_data = Column(LargeBinary, nullable=False)
    uploaded_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class Agreement(Base):
    __tablename__ = "agreements"

    id = Column(Integer, primary_key=True, index=True)
    # Landlord (personal: name + IC; company: l_company + l_co_no + rep name + rep IC)
    landlord_type = Column(String(20), nullable=True)  # 'personal' | 'company'
    landlord = Column(String(255), nullable=True)
    landlord_ic = Column(String(50), nullable=True)
    landlord_rep_name = Column(String(255), nullable=True)
    landlord_rep_ic = Column(String(50), nullable=True)
    address = Column(Text, nullable=True)
    l_company = Column(String(255), nullable=True)
    l_co_no = Column(String(100), nullable=True)
    # Tenant (personal: name + IC; company: tenant_company + tenant_co_no + rep name + rep IC)
    tenant_type = Column(String(20), nullable=True)  # 'personal' | 'company'
    tenant = Column(String(255), nullable=True)
    tenant_ic = Column(String(50), nullable=True)
    tenant_company = Column(String(255), nullable=True)
    tenant_co_no = Column(String(100), nullable=True)
    tenant_rep_name = Column(String(255), nullable=True)
    tenant_rep_ic = Column(String(50), nullable=True)
    tenant_address = Column(Text, nullable=True)
    tenant_emergency_phone = Column(String(50), nullable=True)
    tenant_emergency_name = Column(String(255), nullable=True)
    tenant_emergency_relationship = Column(String(100), nullable=True)
    tenant_race = Column(String(100), nullable=True)
    tenant_nationality = Column(String(100), nullable=True)
    tenant_duration_months = Column(Integer, nullable=True)
    tenant_duration_years = Column(Integer, nullable=True)
    tenant_rental = Column(Numeric(15, 2), nullable=True)
    tenant_deposit = Column(Numeric(15, 2), nullable=True)
    tenant_utilities_deposit = Column(Numeric(15, 2), nullable=True)
    tenant_key_deposit = Column(Numeric(15, 2), nullable=True)
    tenant_agent_fee = Column(Numeric(15, 2), nullable=True)
    tenant_stamping_fee = Column(Numeric(15, 2), nullable=True)
    tenant_job = Column(String(255), nullable=True)
    tenant_employer = Column(String(255), nullable=True)
    tenant_booking_fee = Column(Numeric(15, 2), nullable=True)
    tenant_outstanding = Column(Numeric(15, 2), nullable=True)
    demised_premises = Column(Text, nullable=True)  # full text (legacy / display)
    demised_type = Column(String(50), nullable=True)  # Shop, Office, Unit, Land, etc.
    demised_block_building = Column(String(255), nullable=True)
    demised_unit_level = Column(String(100), nullable=True)
    room_no = Column(String(100), nullable=True)
    carplate = Column(String(100), nullable=True)
    demised_street = Column(String(255), nullable=True)
    demised_city = Column(String(100), nullable=True)
    demised_state = Column(String(100), nullable=True)
    demised_postcode = Column(String(20), nullable=True)
    start_date = Column(Date, nullable=True)
    end_date = Column(Date, nullable=True)
    # Authorised
    authorised_name = Column(String(255), nullable=True)
    authorised_ic = Column(String(50), nullable=True)
    authorised_add = Column(Text, nullable=True)
    relationship = Column(String(100), nullable=True)
    # Close
    seller_closed_amount = Column(Numeric(15, 2), nullable=True)
    buyer_closed_amount = Column(Numeric(15, 2), nullable=True)
    rent_or_sale = Column(String(50), nullable=True)
    listed = Column(String(50), nullable=True)
    listed_com = Column(Numeric(15, 2), nullable=True)
    owner_com = Column(Numeric(15, 2), nullable=True)
    tenant_comm = Column(Numeric(15, 2), nullable=True)
    total_receivable = Column(Numeric(15, 2), nullable=True)
    inland_amt = Column(Numeric(15, 2), nullable=True)
    agent_amt = Column(Numeric(15, 2), nullable=True)
    inland_pct = Column(Numeric(10, 2), nullable=True)
    agent_pct = Column(Numeric(10, 2), nullable=True)
    inland_pct_buyer = Column(Numeric(10, 2), nullable=True)
    agent_pct_buyer = Column(Numeric(10, 2), nullable=True)
    listed_pct = Column(Numeric(10, 2), nullable=True)
    seller_pct = Column(Numeric(10, 2), nullable=True)
    buyer_pct = Column(Numeric(10, 2), nullable=True)
    seller_adjustment = Column(Numeric(15, 2), nullable=True)
    buyer_adjustment = Column(Numeric(15, 2), nullable=True)
    # Bank & contact
    bank = Column(String(255), nullable=True)
    account_no = Column(String(100), nullable=True)
    owner_phone = Column(String(50), nullable=True)
    pbb = Column(String(100), nullable=True)
    email = Column(String(255), nullable=True)
    tenant_phone = Column(String(50), nullable=True)
    tenant_email = Column(String(255), nullable=True)
    pba = Column(String(100), nullable=True)
    meter = Column(String(100), nullable=True)
    tenant_bank = Column(String(255), nullable=True)
    tenant_b_no = Column(String(100), nullable=True)
    # Alternate owner
    alternate_owner = Column(String(255), nullable=True)
    alternate_owner_ic = Column(String(50), nullable=True)
    a_owner_bank = Column(String(255), nullable=True)
    a_owner_bank_ac = Column(String(100), nullable=True)
    year = Column(Integer, nullable=True)
    month = Column(Integer, nullable=True)
