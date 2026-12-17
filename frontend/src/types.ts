export interface Agreement {
  id: number;
  landlord_type: string | null;
  landlord: string | null;
  landlord_ic: string | null;
  landlord_rep_name: string | null;
  landlord_rep_ic: string | null;
  address: string | null;
  l_company: string | null;
  l_co_no: string | null;
  tenant_type: string | null;
  tenant: string | null;
  tenant_ic: string | null;
  tenant_company: string | null;
  tenant_co_no: string | null;
  tenant_rep_name: string | null;
  tenant_rep_ic: string | null;
  tenant_address: string | null;
  tenant_emergency_phone: string | null;
  tenant_emergency_name: string | null;
  tenant_emergency_relationship: string | null;
  tenant_race: string | null;
  tenant_nationality: string | null;
  tenant_duration_months: number | null;
  tenant_duration_years: number | null;
  tenant_rental: string | null;
  tenant_deposit: string | null;
  tenant_utilities_deposit: string | null;
  tenant_key_deposit: string | null;
  tenant_agent_fee: string | null;
  tenant_stamping_fee: string | null;
  tenant_job: string | null;
  tenant_employer: string | null;
  tenant_booking_fee: string | null;
  tenant_outstanding: string | null;
  demised_premises: string | null;
  demised_type: string | null;
  demised_block_building: string | null;
  demised_unit_level: string | null;
  room_no: string | null;
  carplate: string | null;
  demised_street: string | null;
  demised_city: string | null;
  demised_state: string | null;
  demised_postcode: string | null;
  start_date: string | null;
  end_date: string | null;
  authorised_name: string | null;
  authorised_ic: string | null;
  authorised_add: string | null;
  relationship: string | null;
  seller_closed_amount: string | null;
  buyer_closed_amount: string | null;
  rent_or_sale: string | null;
  listed: string | null;
  listed_com: string | null;
  owner_com: string | null;
  tenant_comm: string | null;
  total_receivable: string | null;
  inland_amt: string | null;
  agent_amt: string | null;
  inland_pct: string | null;
  agent_pct: string | null;
  inland_pct_buyer: string | null;
  agent_pct_buyer: string | null;
  listed_pct: string | null;
  seller_pct: string | null;
  buyer_pct: string | null;
  seller_adjustment: string | null;
  buyer_adjustment: string | null;
  bank: string | null;
  account_no: string | null;
  owner_phone: string | null;
  pbb: string | null;
  email: string | null;
  tenant_phone: string | null;
  tenant_email: string | null;
  pba: string | null;
  meter: string | null;
  tenant_bank: string | null;
  tenant_b_no: string | null;
  alternate_owner: string | null;
  alternate_owner_ic: string | null;
  a_owner_bank: string | null;
  a_owner_bank_ac: string | null;
  year: number | null;
  month: number | null;
}

export type AgreementCreate = Omit<Agreement, "id">;
export type AgreementUpdate = Partial<AgreementCreate>;

export interface DashboardStats {
  total: number;
  pbb_count: number;
  sales: {
    pbb_count: number;
    closed_qty: number;
    closed_amount: number;
    total_commission: number;
    agent_commission: number;
    inland_commission: number;
  };
  rent: {
    pbb_count: number;
    closed_qty: number;
    closed_amount: number;
    total_commission: number;
    agent_commission: number;
    inland_commission: number;
  };
}

/** One landlord from /api/parties/landlords for dropdown + prefill */
export interface LandlordParty {
  landlord_type: string;
  landlord: string | null;
  landlord_ic: string | null;
  landlord_rep_name: string | null;
  landlord_rep_ic: string | null;
  address: string | null;
  l_company: string | null;
  l_co_no: string | null;
  owner_phone: string | null;
  email: string | null;
  bank: string | null;
  account_no: string | null;
}

/** One tenant from /api/parties/tenants for dropdown + prefill */
export interface TenantParty {
  tenant_type: string;
  tenant: string | null;
  tenant_ic: string | null;
  tenant_company: string | null;
  tenant_co_no: string | null;
  tenant_rep_name: string | null;
  tenant_rep_ic: string | null;
  tenant_address: string | null;
  tenant_emergency_phone: string | null;
  tenant_emergency_name: string | null;
  tenant_emergency_relationship: string | null;
  tenant_race: string | null;
  tenant_nationality: string | null;
  tenant_duration_months: number | null;
  tenant_duration_years: number | null;
  tenant_rental: string | null;
  tenant_deposit: string | null;
  tenant_utilities_deposit: string | null;
  tenant_key_deposit: string | null;
  tenant_agent_fee: string | null;
  tenant_stamping_fee: string | null;
  tenant_job: string | null;
  tenant_employer: string | null;
  tenant_booking_fee: string | null;
  tenant_outstanding: string | null;
  tenant_phone: string | null;
  tenant_email: string | null;
  pba: string | null;
  meter: string | null;
  tenant_bank: string | null;
  tenant_b_no: string | null;
}

export const COLUMN_LABELS: Record<string, string> = {
  _status: "Status",
  id: "ID",
  landlord_type: "Landlord Type",
  landlord: "Landlord Name",
  landlord_ic: "Landlord IC",
  landlord_rep_name: "L. Rep. Name",
  landlord_rep_ic: "L. Rep. IC",
  address: "Landlord Address",
  l_company: "L. Company",
  l_co_no: "L. Co No",
  tenant_type: "Tenant Type",
  tenant: "Tenant Name",
  tenant_ic: "Tenant IC",
  tenant_company: "Tenant Company",
  tenant_co_no: "T. Co No",
  tenant_rep_name: "T. Rep. Name",
  tenant_rep_ic: "T. Rep. IC",
  tenant_address: "Tenant Address",
  tenant_emergency_phone: "Emergency HP",
  tenant_emergency_name: "Emergency Name",
  tenant_emergency_relationship: "Emergency Relationship",
  tenant_race: "Race",
  tenant_nationality: "Nationality",
  tenant_duration_months: "Duration (M)",
  tenant_duration_years: "Duration (Y)",
  tenant_rental: "Rental",
  tenant_deposit: "Deposit",
  tenant_utilities_deposit: "Utilities Deposit",
  tenant_key_deposit: "Key Deposit",
  tenant_agent_fee: "Agent Fee",
  tenant_stamping_fee: "Stamping Fee",
  tenant_job: "Job",
  tenant_employer: "Tenant Company (Employer)",
  tenant_booking_fee: "Booking Fee",
  tenant_outstanding: "Outstanding",
  demised_premises: "Demised Premises",
  demised_type: "Premises Type",
  demised_block_building: "Block / Building",
  demised_unit_level: "Unit / Level / Lot",
  room_no: "Room Number",
  carplate: "Carplate",
  demised_street: "Street",
  demised_city: "City",
  demised_state: "State",
  demised_postcode: "Postcode",
  start_date: "Start Date",
  end_date: "End Date",
  authorised_name: "Authorised Name",
  authorised_ic: "Authorised IC",
  authorised_add: "Authorised Address",
  relationship: "Relationship",
  seller_closed_amount: "Seller Closed Commission",
  buyer_closed_amount: "Buyer Closed Commission",
  rent_or_sale: "Rent / Sale",
  listed: "Listed?",
  listed_com: "Listed Commission",
  owner_com: "Seller/Landlord Receivable",
  tenant_comm: "Tenant/Buyer Receivable",
  total_receivable: "Total Receivable",
  inland_amt: "Inland Commission",
  agent_amt: "Agent Commission",
  inland_pct: "Inland % (Seller)",
  agent_pct: "Agent % (Seller)",
  inland_pct_buyer: "Inland % (Buyer)",
  agent_pct_buyer: "Agent % (Buyer)",
  listed_pct: "Listed %",
  seller_pct: "Seller %/Month",
  buyer_pct: "Buyer %/Month",
  seller_adjustment: "Seller Adjustment",
  buyer_adjustment: "Buyer Adjustment",
  bank: "Owner Bank",
  account_no: "Owner Account",
  owner_phone: "Owner Phone",
  pbb: "PBB",
  email: "Owner Email",
  tenant_phone: "Tenant Phone",
  tenant_email: "Tenant Email",
  pba: "PBA",
  meter: "Meter",
  tenant_bank: "Tenant Bank",
  tenant_b_no: "Tenant Bank No",
  alternate_owner: "Alt. Owner",
  alternate_owner_ic: "Alt. Owner IC",
  a_owner_bank: "Alt. Owner Bank",
  a_owner_bank_ac: "Alt. Owner Account",
  year: "Close Year",
  month: "Close Month",
};

export const CURRENCY_COLS = new Set([
  "seller_closed_amount", "buyer_closed_amount",
  "listed_com", "owner_com", "tenant_comm",
  "total_receivable", "inland_amt", "agent_amt",
  "seller_adjustment", "buyer_adjustment",
  "tenant_rental", "tenant_deposit", "tenant_utilities_deposit",
  "tenant_key_deposit", "tenant_agent_fee", "tenant_stamping_fee",
  "tenant_booking_fee", "tenant_outstanding",
]);

export const PCT_COLS = new Set(["inland_pct", "agent_pct", "inland_pct_buyer", "agent_pct_buyer", "listed_pct", "seller_pct", "buyer_pct"]);

export const DATE_COLS = new Set(["start_date", "end_date"]);

export const SORTABLE_COLS = new Set([
  "id", "landlord", "tenant", "start_date", "end_date",
  "seller_closed_amount", "buyer_closed_amount",
  "total_receivable", "rent_or_sale", "year", "month",
  "demised_premises", "demised_city", "demised_state", "demised_postcode",
]);

export interface ColumnGroup {
  label: string;
  cols: string[];
}

export const FORM_GROUPS: ColumnGroup[] = [
  {
    label: "Demised Premises",
    cols: ["demised_type", "demised_block_building", "demised_unit_level", "room_no", "carplate",
           "demised_street", "demised_city", "demised_state", "demised_postcode",
           "demised_premises"],
  },
  {
    label: "Agreement Dates & Type",
    cols: ["rent_or_sale", "start_date", "end_date", "listed", "pbb"],
  },
  {
    label: "Landlord / Owner",
    cols: ["landlord", "landlord_ic", "address", "l_company", "l_co_no",
           "owner_phone", "email", "bank", "account_no"],
  },
  {
    label: "Tenant / Buyer",
    cols: ["tenant", "tenant_ic", "tenant_address", "tenant_phone",
           "tenant_email", "tenant_emergency_phone", "tenant_emergency_name",
           "tenant_emergency_relationship", "tenant_race", "tenant_nationality",
           "tenant_duration_months", "tenant_duration_years", "tenant_rental",
           "tenant_deposit", "tenant_utilities_deposit", "tenant_key_deposit",
           "tenant_agent_fee", "tenant_stamping_fee", "tenant_job", "tenant_employer",
           "tenant_booking_fee", "tenant_outstanding", "pba", "meter",
           "tenant_bank", "tenant_b_no"],
  },
  {
    label: "Authorised Person",
    cols: ["authorised_name", "authorised_ic", "relationship", "authorised_add"],
  },
  {
    label: "Financials",
    cols: ["seller_closed_amount", "seller_pct", "buyer_closed_amount", "buyer_pct",
           "listed_pct", "inland_pct", "agent_pct", "inland_pct_buyer", "agent_pct_buyer",
           "listed_com", "owner_com", "tenant_comm",
           "inland_amt", "agent_amt", "total_receivable",
           "year", "month"],
  },
  {
    label: "Alternate Owner",
    cols: ["alternate_owner", "alternate_owner_ic", "a_owner_bank", "a_owner_bank_ac"],
  },
];
