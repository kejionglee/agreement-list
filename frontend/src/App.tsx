import { useState, useEffect, useCallback, useMemo, useRef, Fragment } from "react";
import {
  listAgreements,
  getAgreementsCount,
  getColumnValues,
  getStats,
  getReportByMonth,
  createAgreement,
  updateAgreement,
  getAgreement,
  deleteAgreement,
  getLandlordParties,
  getTenantParties,
  fetchMe,
  getToken,
  clearToken,
  getPrefs,
  savePrefs,
  listViews,
  createView,
  deleteView,
  exportAgreements,
  AUTH_EXPIRED_EVENT,
  isSessionChangedError,
} from "./api";
import type { MonthBreakdownRow, AuthUser, ColumnView } from "./api";
import { LoginPage } from "./components/LoginPage";
import type { Agreement, AgreementCreate, AgreementUpdate, DashboardStats, LandlordParty, TenantParty } from "./types";
import {
  COLUMN_LABELS, CURRENCY_COLS, PCT_COLS, DATE_COLS,
  SORTABLE_COLS, FORM_GROUPS,
} from "./types";
import { AddressAutocomplete } from "./components/AddressAutocomplete";
import { SearchableSelect } from "./components/SearchableSelect";
import { ColumnFilter } from "./components/ColumnFilter";
import { TemplateWorkspace } from "./components/TemplateWorkspace";
import { GenerateDocumentModal } from "./components/GenerateDocumentModal";
import { ConfirmationDialog } from "./components/ConfirmationDialog";
import { useModalDialog } from "./components/modalA11y";

const PAGE_SIZE = 25;
const REPORT_DETAIL_PAGE_SIZE = 50;
const ALL_COLUMNS = [
  "_status", "id", "landlord_type", "landlord", "landlord_ic", "landlord_rep_name", "landlord_rep_ic",
  "address", "l_company", "l_co_no", "tenant_type", "tenant", "tenant_ic",
  "tenant_company", "tenant_co_no", "tenant_rep_name", "tenant_rep_ic",
  "tenant_address", "tenant_phone", "tenant_email", "tenant_emergency_phone",
  "tenant_emergency_name", "tenant_emergency_relationship", "tenant_race",
  "tenant_nationality", "tenant_duration_months", "tenant_duration_years",
  "tenant_rental", "tenant_deposit", "tenant_utilities_deposit", "tenant_key_deposit",
  "tenant_agent_fee", "tenant_stamping_fee", "tenant_job", "tenant_booking_fee",
  "tenant_outstanding", "pba", "meter", "tenant_bank", "tenant_b_no",
  "demised_premises", "demised_type", "demised_block_building", "demised_unit_level",
  "demised_street", "demised_city", "demised_state", "demised_postcode",
  "start_date", "end_date", "authorised_name", "authorised_ic", "authorised_add",
  "relationship", "seller_closed_amount", "seller_pct", "seller_adjustment", "buyer_closed_amount", "buyer_pct", "buyer_adjustment",
  "rent_or_sale", "listed", "listed_pct", "listed_com",
  "owner_com", "tenant_comm", "total_receivable", "inland_amt", "agent_amt",
  "inland_pct", "agent_pct", "inland_pct_buyer", "agent_pct_buyer", "bank", "account_no", "owner_phone", "pbb",
  "email", "alternate_owner", "alternate_owner_ic", "a_owner_bank",
  "a_owner_bank_ac", "year", "month",
] as const;

const DEFAULT_VISIBLE = new Set([
  "_status", "id", "demised_premises", "rent_or_sale", "landlord", "tenant",
  "start_date", "end_date", "total_receivable", "year", "month",
]);

const TEXTAREA_COLS = new Set(["address", "tenant_address", "demised_premises", "authorised_add"]);

const LANDLORD_PARTY_FIELDS = [
  "landlord", "landlord_ic", "landlord_rep_name", "landlord_rep_ic", "address",
  "l_company", "l_co_no", "owner_phone", "email", "bank", "account_no",
] as const;

const TENANT_PARTY_FIELDS = [
  "tenant", "tenant_ic", "tenant_company", "tenant_co_no", "tenant_rep_name", "tenant_rep_ic",
  "tenant_address", "tenant_phone", "tenant_email", "tenant_emergency_phone",
  "tenant_emergency_name", "tenant_emergency_relationship", "tenant_race", "tenant_nationality",
  "tenant_duration_months", "tenant_duration_years", "tenant_rental", "tenant_deposit",
  "tenant_utilities_deposit", "tenant_key_deposit", "tenant_agent_fee", "tenant_stamping_fee",
  "tenant_job", "tenant_booking_fee", "tenant_outstanding", "pba", "meter", "tenant_bank", "tenant_b_no",
] as const;

const CLONED_TENANT_FINANCIAL_FIELDS = [
  "tenant_rental", "tenant_deposit", "tenant_utilities_deposit", "tenant_key_deposit",
  "tenant_agent_fee", "tenant_stamping_fee", "tenant_booking_fee", "tenant_outstanding",
] as const;

const RENT_MULTIPLIER_COLS = new Set(["seller_pct", "buyer_pct"]);
const SERVER_DERIVED_FIELDS = new Set([
  "tenant_duration_months", "tenant_duration_years", "listed_com", "owner_com",
  "tenant_comm", "total_receivable", "inland_amt", "agent_amt",
]);
const MIN_COLUMN_WIDTH = 30;
const MAX_COLUMN_WIDTH = 800;

type PbbPreviousValues = Pick<Record<string, string | number | null>,
  "inland_pct" | "agent_pct" | "inland_pct_buyer" | "agent_pct_buyer" | "listed" | "listed_pct"
>;

type DraftFilters = {
  year: number | "";
  month: number | "";
  rentOrSale: string;
  columnFilters: Record<string, string[]>;
};

function normalizeColumnFilters(filters: Record<string, string[]>) {
  const entries: Array<[string, string[]]> = Object.entries(filters)
      .filter(([, values]) => values.length > 0)
      .map(([key, values]) => [key, [...values].sort()]);

  return Object.fromEntries(
    entries
      .sort(([a], [b]) => a.localeCompare(b)),
  );
}

function filtersMatch(a: DraftFilters, b: DraftFilters) {
  return (
    a.year === b.year &&
    a.month === b.month &&
    a.rentOrSale === b.rentOrSale &&
    JSON.stringify(normalizeColumnFilters(a.columnFilters)) === JSON.stringify(normalizeColumnFilters(b.columnFilters))
  );
}

// ── SVG Icons ──

function IconSearch() {
  return (
    <svg className="search-icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>
  );
}

function IconExport() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M21 15v4a2 2 0 01-2 2H5a2 2 0 01-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
  );
}

function IconColumns() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" width="7" height="7"/><rect x="14" y="14" width="7" height="7"/><rect x="3" y="14" width="7" height="7"/></svg>
  );
}

function IconPlus() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>
  );
}

function IconClose() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
  );
}

function IconChevronRight() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><polyline points="9 18 15 12 9 6"/></svg>
  );
}

function IconChevronDown() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><polyline points="6 9 12 15 18 9"/></svg>
  );
}

function IconEmpty() {
  return (
    <svg className="empty-icon" width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1" strokeLinecap="round" strokeLinejoin="round"><path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/><polyline points="10 9 9 9 8 9"/></svg>
  );
}

function IconBrand() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>
  );
}

// ── Helpers ──

function emptyRecord(): AgreementCreate {
  const now = new Date();
  const rec: Record<string, unknown> = {};
  for (const k of ALL_COLUMNS) {
    if (k === "id" || k === "_status") continue;
    rec[k] = null;
  }
  rec.landlord_type = "personal";
  rec.tenant_type = "personal";
  rec.listed_pct = "10";
  rec.inland_pct_buyer = "30";
  rec.agent_pct_buyer = "70";
  rec.year = now.getFullYear();
  rec.month = now.getMonth() + 1;
  return rec as AgreementCreate;
}

type TenantDuration = { years: number | null; months: number | null };

function isCompanyParty(value: unknown) {
  return String(value ?? "").toLowerCase() === "company";
}

function calculateTenantDuration(startValue: unknown, endValue: unknown): TenantDuration {
  const parseIsoDate = (value: unknown) => {
    const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(value ?? ""));
    if (!match) return null;
    return { year: Number(match[1]), month: Number(match[2]) - 1, day: Number(match[3]) };
  };
  const start = parseIsoDate(startValue);
  const end = parseIsoDate(endValue);
  if (!start || !end) return { years: null, months: null };

  const startTime = Date.UTC(start.year, start.month, start.day);
  const endTime = Date.UTC(end.year, end.month, end.day);
  if (endTime < startTime) return { years: null, months: null };

  const addMonthsClamped = (months: number) => {
    const monthIndex = start.year * 12 + start.month + months;
    const year = Math.floor(monthIndex / 12);
    const month = monthIndex % 12;
    const lastDay = new Date(Date.UTC(year, month + 1, 0)).getUTCDate();
    return Date.UTC(year, month, Math.min(start.day, lastDay));
  };
  const periodEnd = (months: number) => addMonthsClamped(months) - 24 * 60 * 60 * 1000;

  let totalMonths = Math.max(0, (end.year - start.year) * 12 + end.month - start.month + 1);
  while (totalMonths > 0 && periodEnd(totalMonths) > endTime) totalMonths -= 1;
  while (periodEnd(totalMonths + 1) <= endTime) totalMonths += 1;

  if (periodEnd(totalMonths) < endTime) totalMonths += 1;

  return { years: totalMonths ? Math.max(1, Math.floor(totalMonths / 12)) : 0, months: totalMonths };
}


function agreementToForm(a: Agreement | null): Record<string, string | number | null> {
  if (!a) {
    const empty = emptyRecord();
    const out: Record<string, string | number | null> = {};
    for (const k of ALL_COLUMNS) {
      if (k === "id" || k === "_status") continue;
      const v = (empty as Record<string, unknown>)[k];
      out[k] = v == null ? null : (v as string | number);
    }
    return out;
  }
  const out: Record<string, string | number | null> = {};
  for (const k of ALL_COLUMNS) {
    if (k === "id" || k === "_status") continue;
    out[k] = a[k as keyof Agreement] ?? null;
  }
  out.landlord_type = isCompanyParty(a.landlord_type) ? "company" : "personal";
  out.tenant_type = isCompanyParty(a.tenant_type) ? "company" : "personal";
  return out;
}

function formToCreate(form: Record<string, string | number | null>): AgreementCreate {
  const create = emptyRecord();
  for (const k of Object.keys(create) as (keyof AgreementCreate)[]) {
    const v = form[k];
    if (v === "" || v === undefined) (create as Record<string, unknown>)[k] = null;
    else if (["year", "month", "tenant_duration_months", "tenant_duration_years"].includes(k)) {
      (create as Record<string, unknown>)[k] = v === null ? null : Number(v);
    }
    else (create as Record<string, unknown>)[k] = v;
  }
  const duration = calculateTenantDuration(form.start_date, form.end_date);
  create.tenant_duration_years = duration.years;
  create.tenant_duration_months = duration.months;

  // Only persist the identity branch selected in the editor. Hidden personal
  // or company values must not survive in exports or document merge fields.
  if (isCompanyParty(create.landlord_type)) {
    create.landlord = null;
    create.landlord_ic = null;
  } else {
    create.l_company = null;
    create.l_co_no = null;
    create.landlord_rep_name = null;
    create.landlord_rep_ic = null;
  }
  if (isCompanyParty(create.tenant_type)) {
    create.tenant = null;
    create.tenant_ic = null;
  } else {
    create.tenant_company = null;
    create.tenant_co_no = null;
    create.tenant_rep_name = null;
    create.tenant_rep_ic = null;
  }
  return create;
}

function changedAgreementFields(current: AgreementCreate, baseline: AgreementCreate): AgreementUpdate {
  const patch: AgreementUpdate = {};
  for (const key of Object.keys(current) as (keyof AgreementCreate)[]) {
    if (SERVER_DERIVED_FIELDS.has(key)) continue;
    if (current[key] !== baseline[key]) {
      (patch as Record<string, unknown>)[key] = current[key];
    }
  }
  return patch;
}

function fmtCurrency(v: unknown): string {
  if (v == null) return "-";
  const n = Number(v);
  if (isNaN(n)) return String(v);
  return n.toLocaleString("en-MY", { style: "currency", currency: "MYR", minimumFractionDigits: 2 });
}

function fmtPct(v: unknown): string {
  if (v == null) return "-";
  return `${Number(v)}%`;
}

function fmtDate(v: unknown): string {
  if (v == null) return "-";
  const raw = String(v);
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(raw);
  const d = match
    ? new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]))
    : new Date(raw);
  if (isNaN(d.getTime())) return String(v);
  return d.toLocaleDateString("en-MY", { day: "2-digit", month: "short", year: "numeric" });
}

function formatCell(col: string, value: unknown, rentOrSale?: string | null): string | null {
  if (value == null) return null;
  if (CURRENCY_COLS.has(col)) return fmtCurrency(value);
  if (RENT_MULTIPLIER_COLS.has(col) && rentOrSale?.trim().toLowerCase() === "rent") {
    return `${Number(value)}×`;
  }
  if (PCT_COLS.has(col)) return fmtPct(value);
  if (DATE_COLS.has(col)) return fmtDate(value);
  return String(value);
}

function expiryStatus(endDate: string | null): "active" | "expiring" | "expired" | null {
  if (!endDate) return null;
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(endDate);
  if (!match) return null;
  const endDay = Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
  const today = new Date();
  const todayDay = Date.UTC(today.getFullYear(), today.getMonth(), today.getDate());
  if (endDay < todayDay) return "expired";
  const diff = (endDay - todayDay) / (1000 * 60 * 60 * 24);
  if (diff <= 90) return "expiring";
  return "active";
}

// ── Components ──

function StatsSummaryTable({ stats }: { stats: DashboardStats }) {
  const totalCommission = (stats.sales.total_commission || 0) + (stats.rent.total_commission || 0);
  const agentCommission = (stats.sales.agent_commission || 0) + (stats.rent.agent_commission || 0);
  const inlandCommission = (stats.sales.inland_commission || 0) + (stats.rent.inland_commission || 0);
  const closedAmount = (stats.sales.closed_amount || 0) + (stats.rent.closed_amount || 0);
  const pbbRate = stats.total > 0 ? Math.round((stats.pbb_count / stats.total) * 100) : 0;

  return (
    <div className="stats-grid" aria-label="Portfolio summary">
      <article className="metric-card metric-card-primary">
        <div className="metric-topline">
          <span className="metric-label">Matching agreements</span>
          <span className="metric-index">01</span>
        </div>
        <strong className="metric-value">{stats.total.toLocaleString("en-MY")}</strong>
        <div className="metric-detail">
          <span>{stats.sales.closed_qty} sales</span>
          <span>{stats.rent.closed_qty} rentals</span>
        </div>
      </article>
      <article className="metric-card metric-card-teal">
        <div className="metric-topline">
          <span className="metric-label">Total receivable</span>
          <span className="metric-index">02</span>
        </div>
        <strong className="metric-value metric-value-money">{fmtCurrency(totalCommission)}</strong>
        <div className="metric-detail">
          <span>Closed value {fmtCurrency(closedAmount)}</span>
        </div>
      </article>
      <article className="metric-card metric-card-amber">
        <div className="metric-topline">
          <span className="metric-label">Commission split</span>
          <span className="metric-index">03</span>
        </div>
        <strong className="metric-value metric-value-money">{fmtCurrency(agentCommission)}</strong>
        <div className="metric-detail">
          <span>Agent</span>
          <span>Inland {fmtCurrency(inlandCommission)}</span>
        </div>
      </article>
      <article className="metric-card metric-card-slate">
        <div className="metric-topline">
          <span className="metric-label">PBB agreements</span>
          <span className="metric-index">04</span>
        </div>
        <strong className="metric-value">{stats.pbb_count.toLocaleString("en-MY")}</strong>
        <div className="metric-detail">
          <span>{pbbRate}% of matching records</span>
        </div>
      </article>
    </div>
  );
}

function Badge({ status }: { status: "active" | "expiring" | "expired" }) {
  const labels = { active: "Active", expiring: "Expiring", expired: "Expired" };
  return (
    <span className={`badge badge-${status}`}>
      <span className="badge-dot" />
      {labels[status]}
    </span>
  );
}

function CellValue({ col, value, rentOrSale }: { col: string; value: unknown; rentOrSale?: string | null }) {
  const formatted = formatCell(col, value, rentOrSale);
  if (formatted === null) return <span className="cell-null">-</span>;
  return <>{formatted}</>;
}

function agreementPartyName(row: Agreement, role: "landlord" | "tenant") {
  if (role === "tenant") {
    return (isCompanyParty(row.tenant_type) ? row.tenant_company : row.tenant) || "Not recorded";
  }
  return (isCompanyParty(row.landlord_type) ? row.l_company : row.landlord) || "Not recorded";
}

type RegisterEmptyStateProps = {
  unavailable: boolean;
  filtered: boolean;
  onRetry: () => void;
  onClear: () => void;
  onCreate: () => void;
};

function RegisterEmptyState({ unavailable, filtered, onRetry, onClear, onCreate }: RegisterEmptyStateProps) {
  if (unavailable) {
    return (
      <div className="register-empty-state">
        <p className="empty-text">Agreement results are unavailable</p>
        <p className="empty-sub">Retry after checking your connection.</p>
        <div className="empty-actions">
          <button type="button" className="btn btn-outline" onClick={onRetry}>Retry results</button>
        </div>
      </div>
    );
  }

  return (
    <div className="register-empty-state">
      <IconEmpty />
      <p className="empty-text">No agreements found</p>
      <p className="empty-sub">
        {filtered ? "Try a different search term or clear filters" : "Create your first agreement to start the register"}
      </p>
      <div className="empty-actions">
        {filtered ? (
          <button type="button" className="btn btn-outline" onClick={onClear}>Clear search and filters</button>
        ) : (
          <button type="button" className="btn btn-primary" onClick={onCreate}>
            <IconPlus /> Create first agreement
          </button>
        )}
      </div>
    </div>
  );
}

type MobileAgreementCardProps = {
  row: Agreement;
  editing: boolean;
  onEdit: (row: Agreement) => void;
  onGenerate: (row: Agreement) => void;
  onClone: (row: Agreement) => void;
  onDelete: (row: Agreement) => void;
};

function MobileAgreementCard({ row, editing, onEdit, onGenerate, onClone, onDelete }: MobileAgreementCardProps) {
  const status = expiryStatus(row.end_date);
  const [moreOpen, setMoreOpen] = useState(false);
  const moreMenuRef = useRef<HTMLDivElement | null>(null);
  const moreButtonRef = useRef<HTMLButtonElement | null>(null);
  const agreementType = row.rent_or_sale?.trim() || "Agreement";
  const closePeriod = row.year && row.month
    ? new Date(row.year, row.month - 1, 1).toLocaleDateString("en-MY", { month: "short", year: "numeric" })
    : row.year ? String(row.year) : "Not recorded";
  const term = row.start_date || row.end_date
    ? `${row.start_date ? fmtDate(row.start_date) : "No start date"} – ${row.end_date ? fmtDate(row.end_date) : "Ongoing"}`
    : "Not recorded";
  const titleId = `mobile-agreement-title-${row.id}`;

  useEffect(() => {
    if (!moreOpen) return;
    const closeOnOutsidePress = (event: PointerEvent) => {
      if (!moreMenuRef.current?.contains(event.target as Node)) setMoreOpen(false);
    };
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setMoreOpen(false);
      moreButtonRef.current?.focus();
    };
    document.addEventListener("pointerdown", closeOnOutsidePress);
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      document.removeEventListener("pointerdown", closeOnOutsidePress);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [moreOpen]);

  const runMoreAction = (action: (agreement: Agreement) => void) => {
    setMoreOpen(false);
    window.requestAnimationFrame(() => {
      moreButtonRef.current?.focus();
      action(row);
    });
  };

  return (
    <article
      className={`mobile-agreement-card${status ? ` mobile-agreement-card--${status}` : ""}`}
      aria-labelledby={titleId}
    >
      <div className="mobile-agreement-card-topline">
        <span className="mobile-agreement-reference">#{row.id} · {closePeriod}</span>
        <div className="mobile-agreement-badges">
          <span className={`agreement-kind${agreementType.toLowerCase() === "sale" ? " agreement-kind--sale" : ""}`}>
            {agreementType}
          </span>
          {status && <Badge status={status} />}
        </div>
      </div>

      <h4 id={titleId}>{row.demised_premises || "Premises not recorded"}</h4>
      <p className="mobile-agreement-tenant">
        <span>Tenant</span>
        <strong>{agreementPartyName(row, "tenant")}</strong>
      </p>

      <dl className="mobile-agreement-facts">
        <div>
          <dt>Landlord</dt>
          <dd>{agreementPartyName(row, "landlord")}</dd>
        </div>
        <div>
          <dt>Total receivable</dt>
          <dd className="mobile-agreement-money">{fmtCurrency(row.total_receivable)}</dd>
        </div>
        <div className="mobile-agreement-term">
          <dt>Agreement term</dt>
          <dd>{term}</dd>
        </div>
      </dl>

      <div className="mobile-agreement-actions">
        <button
          type="button"
          className="btn btn-primary"
          aria-label={editing ? `Loading agreement ${row.id} for editing` : `Edit agreement ${row.id}`}
          aria-busy={editing}
          onClick={() => onEdit(row)}
          disabled={editing}
        >
          {editing ? "Loading…" : "Edit"}
        </button>
        <button
          type="button"
          className="btn btn-outline generate-action-btn"
          aria-label={`Generate document for agreement ${row.id}`}
          onClick={() => onGenerate(row)}
        >
          Generate
        </button>
        <div ref={moreMenuRef} className={`mobile-more-menu${moreOpen ? " mobile-more-menu--open" : ""}`}>
          <button
            ref={moreButtonRef}
            type="button"
            className="mobile-more-menu-toggle"
            aria-label={`More actions for agreement ${row.id}`}
            aria-expanded={moreOpen}
            aria-controls={`mobile-actions-${row.id}`}
            onClick={() => setMoreOpen((open) => !open)}
          >
            More <span aria-hidden="true">⋯</span>
          </button>
          {moreOpen && (
            <div id={`mobile-actions-${row.id}`} className="mobile-more-menu-panel" role="group" aria-label={`More actions for agreement ${row.id}`}>
              <button type="button" onClick={() => runMoreAction(onClone)}>Clone agreement</button>
              <button type="button" className="mobile-more-delete" onClick={() => runMoreAction(onDelete)}>Delete agreement</button>
            </div>
          )}
        </div>
      </div>
    </article>
  );
}

// ── Main App ──

export default function App() {
  // ── Auth state ─────────────────────────────────────────────────────────────
  const [authUser, setAuthUser] = useState<AuthUser | null>(null);
  const [authChecking, setAuthChecking] = useState(true);
  const [sessionMessage, setSessionMessage] = useState<string | null>(null);

  const verifyStoredSession = useCallback(async (failureMessage: string) => {
    const token = getToken();
    if (!token) {
      setAuthChecking(false);
      return;
    }
    setAuthChecking(true);
    setSessionMessage(null);
    try {
      const user = await fetchMe();
      if (getToken() === token) setAuthUser(user);
    } catch (error) {
      // request() owns 401 handling and clears only the token that actually
      // failed. Transient network/5xx failures must not destroy a valid token.
      if (getToken() === token && !isSessionChangedError(error)) {
        setAuthUser(null);
        setSessionMessage(failureMessage);
      }
    } finally {
      if (getToken() === token || !getToken()) setAuthChecking(false);
    }
  }, []);

  useEffect(() => {
    void verifyStoredSession("Your saved session could not be verified. Check your connection and retry.");
  }, [verifyStoredSession]);

  useEffect(() => {
    const handleAuthExpired = () => {
      resetUserScopedState();
      setSessionMessage("Your session expired. Sign in again to continue.");
      setAuthChecking(false);
    };
    window.addEventListener(AUTH_EXPIRED_EVENT, handleAuthExpired);
    return () => window.removeEventListener(AUTH_EXPIRED_EVENT, handleAuthExpired);
  }, []);

  useEffect(() => {
    const handleTokenStorageChange = (event: StorageEvent) => {
      if (event.key !== "auth_token" || event.oldValue === event.newValue) return;

      resetUserScopedState();
      if (!event.newValue) {
        setSessionMessage("You were signed out in another tab.");
        setAuthChecking(false);
        return;
      }

      const token = event.newValue;
      if (getToken() === token) {
        void verifyStoredSession("The account opened in another tab could not be verified. Check your connection and retry.");
      }
    };

    window.addEventListener("storage", handleTokenStorageChange);
    return () => window.removeEventListener("storage", handleTokenStorageChange);
  }, [verifyStoredSession]);

  useEffect(() => {
    if (authUser) setError(null);
  }, [authUser]);

  // ── Dashboard state ────────────────────────────────────────────────────────
  const [rows, setRows] = useState<Agreement[]>([]);
  const [total, setTotal] = useState(0);
  const [stats, setStats] = useState<DashboardStats | null>(null);
  const [page, setPage] = useState(0);
  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [sortBy, setSortBy] = useState("id");
  const [sortDir, setSortDir] = useState<"asc" | "desc">("desc");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [deletingId, setDeletingId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [reportError, setReportError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [modal, setModal] = useState<"add" | "edit" | null>(null);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editingLoadingId, setEditingLoadingId] = useState<number | null>(null);
  const [form, setForm] = useState<Record<string, string | number | null>>({});
  const [visibleCols, setVisibleCols] = useState<Set<string>>(new Set(DEFAULT_VISIBLE));
  const [columnOrder, setColumnOrder] = useState<string[]>([...ALL_COLUMNS]);
  const [draggingCol, setDraggingCol] = useState<string | null>(null);
  const [showColPicker, setShowColPicker] = useState(false);
  const [layoutHydrating, setLayoutHydrating] = useState(true);
  const [columnQuery, setColumnQuery] = useState("");
  const [savedViews, setSavedViews] = useState<ColumnView[]>([]);
  const [activeViewId, setActiveViewId] = useState<number | null>(null);
  const [confirmDeleteView, setConfirmDeleteView] = useState<ColumnView | null>(null);
  const [deletingViewId, setDeletingViewId] = useState<number | null>(null);
  const [showSaveViewInput, setShowSaveViewInput] = useState(false);
  const [newViewName, setNewViewName] = useState("");
  const [landlordParties, setLandlordParties] = useState<LandlordParty[]>([]);
  const [tenantParties, setTenantParties] = useState<TenantParty[]>([]);
  const [partyOptionsLoading, setPartyOptionsLoading] = useState(false);
  const [landlordPartyError, setLandlordPartyError] = useState<string | null>(null);
  const [tenantPartyError, setTenantPartyError] = useState<string | null>(null);
  const [selectedLandlordIdx, setSelectedLandlordIdx] = useState<string>("");
  const [selectedTenantIdx, setSelectedTenantIdx] = useState<string>("");
  const [premisesSearchQuery, setPremisesSearchQuery] = useState("");
  const [mapsLoadError, setMapsLoadError] = useState(false);
  const [formDirty, setFormDirty] = useState(false);
  const [pbbPreviousValues, setPbbPreviousValues] = useState<PbbPreviousValues | null>(null);
  const [confirmDiscard, setConfirmDiscard] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState<Agreement | null>(null);
  const [filterYear, setFilterYear] = useState<number | "">("");
  const [filterMonth, setFilterMonth] = useState<number | "">("");
  const [filterRentOrSale, setFilterRentOrSale] = useState<string>("");
  const [view, setView] = useState<"list" | "report" | "templates">("list");
  const [generateAgreement, setGenerateAgreement] = useState<Agreement | null>(null);
  const [reportRows, setReportRows] = useState<MonthBreakdownRow[]>([]);
  const [reportLoading, setReportLoading] = useState(false);
  const [reportYear, setReportYear] = useState<number | "">("");
  const [availableYears, setAvailableYears] = useState<number[]>([new Date().getFullYear()]);
  const [expandedReportKey, setExpandedReportKey] = useState<string | null>(null);
  const [monthDeals, setMonthDeals] = useState<Agreement[]>([]);
  const [monthDealsPage, setMonthDealsPage] = useState(0);
  const [monthDealsLoading, setMonthDealsLoading] = useState(false);
  const [monthDealsError, setMonthDealsError] = useState<string | null>(null);
  const [expandedYears, setExpandedYears] = useState<Set<number>>(new Set());
  const [columnFilters, setColumnFilters] = useState<Record<string, string[]>>({});
  const [appliedFilters, setAppliedFilters] = useState<DraftFilters>({
    year: "",
    month: "",
    rentOrSale: "",
    columnFilters: {},
  });
  const [colWidths, setColWidths] = useState<Record<string, number>>({});
  const tableWrapRef = useRef<HTMLDivElement | null>(null);
  const topScrollRef = useRef<HTMLDivElement | null>(null);
  const [topScrollWidth, setTopScrollWidth] = useState<number | null>(null);
  const agreementOverlayRef = useRef<HTMLDivElement | null>(null);
  const agreementDialogRef = useRef<HTMLFormElement | null>(null);
  const formBodyRef = useRef<HTMLDivElement | null>(null);
  const savingRef = useRef(false);
  const formDirtyRef = useRef(false);
  const editBaselineRef = useRef<AgreementCreate | null>(null);
  const lastFocusedRef = useRef<HTMLElement | null>(null);
  const loadRequestRef = useRef(0);
  const statsRequestRef = useRef(0);
  const reportRequestRef = useRef(0);
  const monthRequestRef = useRef(0);
  const yearsRequestRef = useRef(0);
  const partyRequestRef = useRef(0);
  const editRequestRef = useRef(0);

  const draftFilters = useMemo<DraftFilters>(() => ({
    year: filterYear,
    month: filterMonth,
    rentOrSale: filterRentOrSale,
    columnFilters,
  }), [filterYear, filterMonth, filterRentOrSale, columnFilters]);

  const tenantDuration = useMemo(
    () => calculateTenantDuration(form.start_date, form.end_date),
    [form.start_date, form.end_date],
  );

  const filtersPending = useMemo(
    () => !filtersMatch(draftFilters, appliedFilters),
    [draftFilters, appliedFilters],
  );

  const activeColFilters = useMemo(() => {
    const active: Record<string, string[]> = {};
    for (const [k, v] of Object.entries(appliedFilters.columnFilters)) {
      if (v.length > 0) active[k] = v;
    }
    return Object.keys(active).length ? active : undefined;
  }, [appliedFilters.columnFilters]);

  const quickFilters = useMemo(() => ({
    year: appliedFilters.year === "" ? undefined : appliedFilters.year,
    month: appliedFilters.month === "" ? undefined : appliedFilters.month,
    rentOrSale: appliedFilters.rentOrSale === "" ? undefined : appliedFilters.rentOrSale,
    colFilters: activeColFilters,
  }), [appliedFilters.year, appliedFilters.month, appliedFilters.rentOrSale, activeColFilters]);

  const activeFilterCount = useMemo(
    () => [
      appliedFilters.year !== "",
      appliedFilters.month !== "",
      appliedFilters.rentOrSale !== "",
    ].filter(Boolean).length + Object.keys(activeColFilters ?? {}).length,
    [appliedFilters, activeColFilters],
  );

  const displayCols = useMemo(
    () => columnOrder.filter((c) => visibleCols.has(c)),
    [columnOrder, visibleCols],
  );

  const filteredColumnOrder = useMemo(() => {
    const query = columnQuery.trim().toLowerCase();
    if (!query) return columnOrder;
    return columnOrder.filter((column) =>
      (COLUMN_LABELS[column] ?? column).toLowerCase().includes(query),
    );
  }, [columnOrder, columnQuery]);

  const reportSummary = useMemo(() => ({
    deals: reportRows.reduce((sum, row) => sum + row.count, 0),
    totalReceivable: reportRows.reduce((sum, row) => sum + row.total_receivable, 0),
    inland: reportRows.reduce((sum, row) => sum + row.inland_amt, 0),
    agent: reportRows.reduce((sum, row) => sum + row.agent_amt, 0),
  }), [reportRows]);

  const resizeState = useRef<{ col: string; startX: number; startWidth: number; pointerId: number } | null>(null);
  const colWidthsRef = useRef<Record<string, number>>({});

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedSearch(search.trim());
      setPage(0);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [search]);

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(null), 3600);
    return () => window.clearTimeout(timer);
  }, [notice]);

  useEffect(() => {
    function onPointerMove(e: PointerEvent) {
      if (!resizeState.current) return;
      const { col, startX, startWidth, pointerId } = resizeState.current;
      if (e.pointerId !== pointerId) return;
      const delta = e.clientX - startX;
      const nextWidth = Math.min(MAX_COLUMN_WIDTH, Math.max(MIN_COLUMN_WIDTH, startWidth + delta));
      setColWidths((prev) => {
        if (prev[col] === nextWidth) return prev;
        const next = { ...prev, [col]: nextWidth };
        colWidthsRef.current = next;
        return next;
      });
    }

    function onPointerEnd(e: PointerEvent) {
      if (!resizeState.current) return;
      if (e.pointerId !== resizeState.current.pointerId) return;
      resizeState.current = null;
      document.body.classList.remove("col-resizing");
      scheduleWidthsSaveRef.current(colWidthsRef.current);
    }

    window.addEventListener("pointermove", onPointerMove);
    window.addEventListener("pointerup", onPointerEnd);
    window.addEventListener("pointercancel", onPointerEnd);
    return () => {
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerup", onPointerEnd);
      window.removeEventListener("pointercancel", onPointerEnd);
      document.body.classList.remove("col-resizing");
    };
  }, []);

  // Keep top scroll bar width in sync with table width
  useEffect(() => {
    const wrap = tableWrapRef.current;
    if (!wrap) return;
    const table = wrap.querySelector("table");
    if (!table) return;

    let frameId: number | null = null;
    const measure = () => {
      if (frameId != null) return;
      frameId = window.requestAnimationFrame(() => {
        frameId = null;
        const nextWidth = wrap.offsetParent ? table.scrollWidth : null;
        setTopScrollWidth((current) => current === nextWidth ? current : nextWidth);
      });
    };

    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(wrap);
    observer.observe(table);
    window.addEventListener("resize", measure);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", measure);
      if (frameId != null) window.cancelAnimationFrame(frameId);
    };
  }, [rows, displayCols, colWidths, view]);

  // Sync scroll positions between top bar and main table
  useEffect(() => {
    const topEl = topScrollRef.current;
    const wrap = tableWrapRef.current;
    if (!topEl || !wrap) return;

    let syncing = false;

    const onTopScroll = () => {
      if (syncing) return;
      syncing = true;
      wrap.scrollLeft = topEl.scrollLeft;
      syncing = false;
    };
    const onWrapScroll = () => {
      if (syncing) return;
      syncing = true;
      topEl.scrollLeft = wrap.scrollLeft;
      syncing = false;
    };

    topEl.addEventListener("scroll", onTopScroll);
    wrap.addEventListener("scroll", onWrapScroll);
    return () => {
      topEl.removeEventListener("scroll", onTopScroll);
      wrap.removeEventListener("scroll", onWrapScroll);
    };
  }, [rows, view, displayCols]);

  // Load prefs from server when user logs in
  const prefsLoaded = useRef(false);
  useEffect(() => {
    if (!authUser || prefsLoaded.current) return;
    prefsLoaded.current = true;
    let cancelled = false;
    setColumnOrder([...ALL_COLUMNS]);
    setVisibleCols(new Set(DEFAULT_VISIBLE));
    setColWidths({});
    colWidthsRef.current = {};
    setSavedViews([]);
    setActiveViewId(null);
    setLayoutHydrating(true);
    let pending = 2;
    const finishHydration = () => {
      pending -= 1;
      if (!cancelled && pending === 0) setLayoutHydrating(false);
    };

    getPrefs().then((prefs) => {
      if (cancelled) return;
      if (prefs.column_order) {
        const all = ALL_COLUMNS as readonly string[];
        const cleaned = prefs.column_order.filter((c) => all.includes(c));
        const missing = (all as string[]).filter((c) => !cleaned.includes(c));
        setColumnOrder([...cleaned, ...missing]);
      }
      if (prefs.visible_cols) {
        const cleaned = prefs.visible_cols.filter((c) => (ALL_COLUMNS as readonly string[]).includes(c));
        if (cleaned.length) setVisibleCols(new Set(cleaned));
      }
      if (prefs.col_widths) {
        setColWidths(prefs.col_widths);
        colWidthsRef.current = prefs.col_widths;
      }
    }).catch(() => {
      if (!cancelled) setNotice("Your default table layout is being used.");
    }).finally(finishHydration);
    listViews().then((views) => {
      if (!cancelled) setSavedViews(views);
    }).catch(() => {
      if (!cancelled) setNotice("Saved column layouts could not be loaded.");
    }).finally(finishHydration);
    return () => { cancelled = true; };
  }, [authUser]);

  const applyView = useCallback((v: ColumnView) => {
    const all = ALL_COLUMNS as readonly string[];
    if (v.column_order) {
      const cleaned = v.column_order.filter((c) => all.includes(c));
      const missing = (all as string[]).filter((c) => !cleaned.includes(c));
      setColumnOrder([...cleaned, ...missing]);
    }
    if (v.visible_cols) {
      const cleaned = v.visible_cols.filter((c) => all.includes(c));
      if (cleaned.length) setVisibleCols(new Set(cleaned));
    }
    if (v.col_widths) {
      setColWidths(v.col_widths);
      colWidthsRef.current = v.col_widths;
    }
    setActiveViewId(v.id);
    setShowColPicker(false);
    setNotice(`Loaded “${v.name}”.`);
  }, []);

  const handleSaveView = useCallback(async (name: string) => {
    if (!name.trim()) return;
    const sessionToken = getToken();
    try {
      const v = await createView({
        name: name.trim(),
        column_order: [...columnOrder],
        visible_cols: Array.from(visibleCols),
        col_widths: { ...colWidths },
      });
      if (getToken() !== sessionToken) return;
      setSavedViews((prev) => [...prev, v]);
      setActiveViewId(v.id);
      setShowSaveViewInput(false);
      setNewViewName("");
      setNotice(`Saved “${v.name}”.`);
    } catch (e) {
      if (getToken() !== sessionToken || isSessionChangedError(e)) return;
      setError(e instanceof Error ? e.message : "Could not save this layout");
    }
  }, [columnOrder, visibleCols, colWidths]);

  const handleDeleteView = useCallback(async (id: number) => {
    if (deletingViewId != null) return;
    const sessionToken = getToken();
    setDeletingViewId(id);
    try {
      await deleteView(id);
      if (getToken() !== sessionToken) return;
      setSavedViews((prev) => prev.filter((v) => v.id !== id));
      if (activeViewId === id) setActiveViewId(null);
      setConfirmDeleteView(null);
      setNotice("Saved layout deleted.");
    } catch (e) {
      if (getToken() !== sessionToken || isSessionChangedError(e)) return;
      // Close the alert dialog before surfacing the page-level error so the
      // message is no longer hidden behind an inert modal background.
      setConfirmDeleteView(null);
      setError(e instanceof Error ? e.message : "Could not delete this layout");
    } finally {
      if (getToken() === sessionToken) setDeletingViewId(null);
    }
  }, [activeViewId, deletingViewId]);

  // Debounced save prefs to server
  const prefsSaveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const scheduleSavePrefs = useCallback((order: string[], visible: Set<string>) => {
    if (!authUser) return;
    if (prefsSaveTimer.current) clearTimeout(prefsSaveTimer.current);
    prefsSaveTimer.current = setTimeout(() => {
      savePrefs({ column_order: order, visible_cols: Array.from(visible) }).catch(() => {});
    }, 800);
  }, [authUser]);

  const widthsSaveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const scheduleWidthsSave = useCallback((widths: Record<string, number>) => {
    if (!authUser) return;
    if (widthsSaveTimer.current) clearTimeout(widthsSaveTimer.current);
    widthsSaveTimer.current = setTimeout(() => {
      savePrefs({ col_widths: widths }).catch(() => {});
    }, 800);
  }, [authUser]);
  const scheduleWidthsSaveRef = useRef(scheduleWidthsSave);
  useEffect(() => { scheduleWidthsSaveRef.current = scheduleWidthsSave; }, [scheduleWidthsSave]);
  useEffect(() => {
    return () => {
      if (prefsSaveTimer.current) clearTimeout(prefsSaveTimer.current);
      if (widthsSaveTimer.current) clearTimeout(widthsSaveTimer.current);
    };
  }, [authUser?.user_id]);

  const load = useCallback(async () => {
    const requestId = ++loadRequestRef.current;
    setLoading(true);
    setError(null);
    setListError(null);
    // Do not show results from the previous query underneath newly-applied
    // search, filter, sort, or page controls while this request is pending.
    setRows([]);
    setTotal(0);
    try {
      const [list, count] = await Promise.all([
        listAgreements(page * PAGE_SIZE, PAGE_SIZE, debouncedSearch || undefined, sortBy, sortDir, quickFilters),
        getAgreementsCount(debouncedSearch || undefined, quickFilters),
      ]);
      if (requestId === loadRequestRef.current) {
        const lastValidPage = Math.max(0, Math.ceil(count / PAGE_SIZE) - 1);
        if (page > lastValidPage) {
          loadRequestRef.current += 1;
          setPage(lastValidPage);
          return;
        }
        setRows(list);
        setTotal(count);
      }
    } catch (e) {
      if (requestId === loadRequestRef.current) {
        setListError(e instanceof Error ? e.message : "Failed to load agreements");
      }
    } finally {
      if (requestId === loadRequestRef.current) setLoading(false);
    }
  }, [page, debouncedSearch, sortBy, sortDir, quickFilters]);

  const loadStats = useCallback(async () => {
    const requestId = ++statsRequestRef.current;
    setStats(null);
    try {
      const nextStats = await getStats({ ...quickFilters, search: debouncedSearch || undefined });
      if (requestId === statsRequestRef.current) setStats(nextStats);
    } catch {
      if (requestId === statsRequestRef.current) setStats(null);
    }
  }, [quickFilters, debouncedSearch]);

  const applyFilters = useCallback(() => {
    setAppliedFilters({
      year: filterYear,
      month: filterMonth,
      rentOrSale: filterRentOrSale,
      columnFilters: normalizeColumnFilters(columnFilters),
    });
    setPage(0);
  }, [filterYear, filterMonth, filterRentOrSale, columnFilters]);

  const clearFilters = useCallback(() => {
    const emptyFilters: DraftFilters = {
      year: "",
      month: "",
      rentOrSale: "",
      columnFilters: {},
    };
    setFilterYear("");
    setFilterMonth("");
    setFilterRentOrSale("");
    setColumnFilters({});
    setAppliedFilters(emptyFilters);
    setPage(0);
  }, []);

  useEffect(() => {
    if (!authUser) return;
    load();
  }, [authUser, load]);

  useEffect(() => {
    if (!authUser) return;
    loadStats();
  }, [authUser, loadStats]);

  const loadAvailableYears = useCallback(async () => {
    const requestId = ++yearsRequestRef.current;
    try {
      const values = await getColumnValues("year");
      if (requestId !== yearsRequestRef.current) return;
      const years = new Set<number>([new Date().getFullYear()]);
      values.forEach((value) => {
        const year = Number(value);
        if (Number.isInteger(year) && year >= 1900 && year <= 2200) years.add(year);
      });
      setAvailableYears(Array.from(years).sort((a, b) => b - a));
    } catch {
      // The agreement/report loads expose connection failures. Keep the current
      // year available here rather than replacing those primary error states.
    }
  }, []);

  useEffect(() => {
    if (!authUser) return;
    void loadAvailableYears();
  }, [authUser, loadAvailableYears]);

  const loadReport = useCallback(async () => {
    const requestId = ++reportRequestRef.current;
    monthRequestRef.current += 1;
    setExpandedReportKey(null);
    setMonthDeals([]);
    setMonthDealsPage(0);
    setMonthDealsLoading(false);
    setMonthDealsError(null);
    setReportLoading(true);
    setReportError(null);
    // A year change must never leave the previous year's figures visible
    // under the newly-selected label, including when the new request fails.
    setReportRows([]);
    try {
      const data = await getReportByMonth(reportYear === "" ? undefined : reportYear);
      if (requestId === reportRequestRef.current) setReportRows(data);
    } catch (e) {
      if (requestId === reportRequestRef.current) {
        setReportError(e instanceof Error ? e.message : "Failed to load report");
      }
    } finally {
      if (requestId === reportRequestRef.current) setReportLoading(false);
    }
  }, [reportYear]);

  useEffect(() => {
    monthRequestRef.current += 1;
    setExpandedReportKey(null);
    setMonthDeals([]);
    setMonthDealsPage(0);
    setMonthDealsLoading(false);
    setMonthDealsError(null);
  }, [reportYear]);

  useEffect(() => {
    if (view === "report") loadReport();
  }, [view, loadReport]);

  const loadReportMonthPage = useCallback(async (year: number, month: number, pageNumber: number) => {
    const requestId = ++monthRequestRef.current;
    setMonthDealsLoading(true);
    setMonthDealsError(null);
    setMonthDeals([]);
    try {
      const detailCount = await getAgreementsCount(undefined, { year, month });
      const lastValidPage = Math.max(0, Math.ceil(detailCount / REPORT_DETAIL_PAGE_SIZE) - 1);
      const effectivePage = Math.min(pageNumber, lastValidPage);
      if (requestId !== monthRequestRef.current) return;
      if (effectivePage !== pageNumber) setMonthDealsPage(effectivePage);
      const list = await listAgreements(
        effectivePage * REPORT_DETAIL_PAGE_SIZE,
        REPORT_DETAIL_PAGE_SIZE,
        undefined,
        "id",
        "desc",
        { year, month },
      );
      if (requestId === monthRequestRef.current) setMonthDeals(list);
    } catch (e) {
      if (requestId === monthRequestRef.current) {
        setMonthDealsError(e instanceof Error ? e.message : "Failed to load deals");
      }
    } finally {
      if (requestId === monthRequestRef.current) setMonthDealsLoading(false);
    }
  }, []);

  const toggleReportMonth = useCallback((year: number, month: number) => {
    const key = `${year}-${month}`;
    if (expandedReportKey === key) {
      monthRequestRef.current += 1;
      setExpandedReportKey(null);
      setMonthDeals([]);
      setMonthDealsPage(0);
      setMonthDealsError(null);
      return;
    }
    setExpandedReportKey(key);
    setMonthDealsPage(0);
    setMonthDealsError(null);
    void loadReportMonthPage(year, month, 0);
  }, [expandedReportKey, loadReportMonthPage]);

  const toggleSort = (col: string) => {
    if (!SORTABLE_COLS.has(col)) return;
    if (sortBy === col) setSortDir((d) => (d === "asc" ? "desc" : "asc"));
    else { setSortBy(col); setSortDir("desc"); }
    setPage(0);
  };

  const toggleCol = (col: string) => {
    setVisibleCols((prev) => {
      const next = new Set(prev);
      if (next.has(col)) {
        if (next.size === 1) return prev;
        next.delete(col);
      } else {
        next.add(col);
      }
      scheduleSavePrefs(columnOrder, next);
      setActiveViewId(null);
      return next;
    });
  };

  const loadPartyOptions = useCallback(async () => {
    const requestId = ++partyRequestRef.current;
    setPartyOptionsLoading(true);
    setLandlordPartyError(null);
    setTenantPartyError(null);
    setLandlordParties([]);
    setTenantParties([]);
    const [landlords, tenants] = await Promise.allSettled([
      getLandlordParties(),
      getTenantParties(),
    ]);
    if (requestId !== partyRequestRef.current) return;
    if (landlords.status === "fulfilled") setLandlordParties(landlords.value);
    else setLandlordPartyError("Existing landlord choices could not be loaded.");
    if (tenants.status === "fulfilled") setTenantParties(tenants.value);
    else setTenantPartyError("Existing tenant choices could not be loaded.");
    setPartyOptionsLoading(false);
  }, []);

  const openAdd = () => {
    editRequestRef.current += 1;
    editBaselineRef.current = null;
    setEditingLoadingId(null);
    lastFocusedRef.current = document.activeElement as HTMLElement | null;
    setPbbPreviousValues(null);
    setForm(agreementToForm(null));
    setEditingId(null);
    setModal("add");
    setFormError(null);
    setFormDirty(false);
    formDirtyRef.current = false;
    setSelectedLandlordIdx("");
    setSelectedTenantIdx("");
    setPremisesSearchQuery("");
    void loadPartyOptions();
  };
  const openEdit = async (a: Agreement) => {
    lastFocusedRef.current = document.activeElement as HTMLElement | null;
    const requestId = ++editRequestRef.current;
    const sessionToken = getToken();
    setEditingLoadingId(a.id);
    setError(null);
    try {
      const freshAgreement = await getAgreement(a.id);
      if (requestId !== editRequestRef.current || getToken() !== sessionToken) return;
      const freshForm = agreementToForm(freshAgreement);
      editBaselineRef.current = formToCreate(freshForm);
      setPbbPreviousValues(null);
      setForm(freshForm);
      setEditingId(freshAgreement.id);
      setModal("edit");
      setFormError(null);
      setFormDirty(false);
      formDirtyRef.current = false;
      setSelectedLandlordIdx("");
      setSelectedTenantIdx("");
      setPremisesSearchQuery("");
      void loadPartyOptions();
    } catch (error) {
      if (requestId !== editRequestRef.current || getToken() !== sessionToken || isSessionChangedError(error)) return;
      setError(error instanceof Error ? error.message : "Could not load the latest agreement");
    } finally {
      if (requestId === editRequestRef.current && getToken() === sessionToken) setEditingLoadingId(null);
    }
  };
  const openClone = (a: Agreement) => {
    editRequestRef.current += 1;
    editBaselineRef.current = null;
    setEditingLoadingId(null);
    lastFocusedRef.current = document.activeElement as HTMLElement | null;
    setPbbPreviousValues(null);
    const cloned = { ...a, id: 0 };
    const next = agreementToForm(cloned);
    // Clone should keep party/property details, but clear financial figures.
    [
      "seller_closed_amount",
      "seller_pct",
      "seller_adjustment",
      "buyer_closed_amount",
      "buyer_pct",
      "buyer_adjustment",
      "listed_com",
      "owner_com",
      "tenant_comm",
      "inland_amt",
      "agent_amt",
      "total_receivable",
      ...CLONED_TENANT_FINANCIAL_FIELDS,
    ].forEach((k) => {
      next[k] = null;
    });
    next.listed_pct = "10";
    setForm(next);
    setEditingId(null);
    setModal("add");
    setFormError(null);
    setFormDirty(false);
    formDirtyRef.current = false;
    setSelectedLandlordIdx("");
    setSelectedTenantIdx("");
    setPremisesSearchQuery("");
    void loadPartyOptions();
  };
  const closeModal = () => {
    partyRequestRef.current += 1;
    editBaselineRef.current = null;
    setModal(null);
    setEditingId(null);
    setFormError(null);
    setSelectedLandlordIdx("");
    setSelectedTenantIdx("");
    setPremisesSearchQuery("");
    setMapsLoadError(false);
    setFormDirty(false);
    formDirtyRef.current = false;
    setConfirmDiscard(false);
    setPbbPreviousValues(null);
    setPartyOptionsLoading(false);
    setLandlordPartyError(null);
    setTenantPartyError(null);
  };

  const requestCloseModal = () => {
    if (savingRef.current) return;
    if (formDirtyRef.current) {
      setConfirmDiscard(true);
      return;
    }
    closeModal();
  };

  useModalDialog({
    open: Boolean(modal),
    overlayRef: agreementOverlayRef,
    dialogRef: agreementDialogRef,
    onRequestClose: requestCloseModal,
    restoreFocusRef: lastFocusedRef,
    closeOnEscape: !saving,
  });

  useEffect(() => {
    if (!modal || !formDirty) return;
    const warnBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", warnBeforeUnload);
    return () => window.removeEventListener("beforeunload", warnBeforeUnload);
  }, [formDirty, modal]);

  // When save validation fails, scroll form to top so the error banner is visible
  useEffect(() => {
    if (!formError || !modal) return;
    formBodyRef.current?.scrollTo({ top: 0, behavior: "smooth" });
  }, [formError, modal]);

  const applyLandlordParty = (p: LandlordParty) => {
    setFormDirty(true);
    formDirtyRef.current = true;
    setForm((prev) => ({
      ...prev,
      landlord_type: isCompanyParty(p.landlord_type) ? "company" : "personal",
      landlord: p.landlord ?? null,
      landlord_ic: p.landlord_ic ?? null,
      landlord_rep_name: p.landlord_rep_name ?? null,
      landlord_rep_ic: p.landlord_rep_ic ?? null,
      address: p.address ?? null,
      l_company: p.l_company ?? null,
      l_co_no: p.l_co_no ?? null,
      owner_phone: p.owner_phone ?? null,
      email: p.email ?? null,
      bank: p.bank ?? null,
      account_no: p.account_no ?? null,
    }));
  };
  const clearLandlordParty = () => {
    setFormDirty(true);
    formDirtyRef.current = true;
    setForm((prev) => {
      const next: Record<string, string | number | null> = { ...prev, landlord_type: "personal" };
      LANDLORD_PARTY_FIELDS.forEach((field) => { next[field] = null; });
      return next;
    });
  };
  const applyTenantParty = (p: TenantParty) => {
    setFormDirty(true);
    formDirtyRef.current = true;
    setForm((prev) => {
      const duration = calculateTenantDuration(prev.start_date, prev.end_date);
      return {
        ...prev,
        tenant_type: isCompanyParty(p.tenant_type) ? "company" : "personal",
        tenant: p.tenant ?? null,
        tenant_ic: p.tenant_ic ?? null,
        tenant_company: p.tenant_company ?? null,
        tenant_co_no: p.tenant_co_no ?? null,
        tenant_rep_name: p.tenant_rep_name ?? null,
        tenant_rep_ic: p.tenant_rep_ic ?? null,
        tenant_address: p.tenant_address ?? null,
        tenant_phone: p.tenant_phone ?? null,
        tenant_email: p.tenant_email ?? null,
        tenant_emergency_phone: p.tenant_emergency_phone ?? null,
        tenant_emergency_name: p.tenant_emergency_name ?? null,
        tenant_emergency_relationship: p.tenant_emergency_relationship ?? null,
        tenant_race: p.tenant_race ?? null,
        tenant_nationality: p.tenant_nationality ?? null,
        tenant_job: p.tenant_job ?? null,
        tenant_bank: p.tenant_bank ?? null,
        tenant_b_no: p.tenant_b_no ?? null,
        // Terms and balances belong to the new agreement, not the reusable
        // party identity. Clear them so switching parties cannot mix records.
        tenant_duration_years: duration.years,
        tenant_duration_months: duration.months,
        tenant_rental: null,
        tenant_deposit: null,
        tenant_utilities_deposit: null,
        tenant_key_deposit: null,
        tenant_agent_fee: null,
        tenant_stamping_fee: null,
        tenant_booking_fee: null,
        tenant_outstanding: null,
        pba: null,
        meter: null,
      };
    });
  };
  const clearTenantParty = () => {
    setFormDirty(true);
    formDirtyRef.current = true;
    setForm((prev) => {
      const next: Record<string, string | number | null> = { ...prev, tenant_type: "personal" };
      TENANT_PARTY_FIELDS.forEach((field) => { next[field] = null; });
      const duration = calculateTenantDuration(next.start_date, next.end_date);
      next.tenant_duration_years = duration.years;
      next.tenant_duration_months = duration.months;
      return next;
    });
  };

  const save = async () => {
    if (savingRef.current) return;
    setFormError(null);
    if (!form.rent_or_sale) { setFormError("\"Rent / Sale\" is required."); return; }
    if (!form.pbb) { setFormError("\"PBB\" is required."); return; }
    if (form.start_date && form.end_date && String(form.end_date) < String(form.start_date)) {
      setFormError("End Date must be on or after Start Date.");
      return;
    }
    const closeMonth = Number(form.month);
    if (form.month != null && (!Number.isInteger(closeMonth) || closeMonth < 1 || closeMonth > 12)) {
      setFormError("Close Month must be between 1 and 12.");
      return;
    }
    const closeYear = Number(form.year);
    if (form.year != null && (!Number.isInteger(closeYear) || closeYear < 1900 || closeYear > 2200)) {
      setFormError("Close Year must be between 1900 and 2200.");
      return;
    }
    const sessionToken = getToken();
    savingRef.current = true;
    setSaving(true);
    try {
      // Recompute all derived fields so saved values always match the form display
      const isRent = String(form.rent_or_sale ?? "").toLowerCase() === "rent";
      const sellerClosed = Number(form.seller_closed_amount) || 0;
      const sellerPctVal = Number(form.seller_pct) || 0;
      const buyerClosed = Number(form.buyer_closed_amount) || 0;
      const buyerPctVal = Number(form.buyer_pct) || 0;
      const inlandPct = Number(form.inland_pct) || 0;
      const agentPct = Number(form.agent_pct) || 0;
      const inlandPctBuyer = Number(form.inland_pct_buyer) || 0;
      const agentPctBuyer = Number(form.agent_pct_buyer) || 0;
      const listedPct = (form.listed === "Yes" && form.listed_pct != null && form.listed_pct !== "")
        ? (Number(form.listed_pct) || 0) : 0;

      const sellerAdj = Number(form.seller_adjustment) || 0;
      const buyerAdj = Number(form.buyer_adjustment) || 0;
      const rawOwnerCom = isRent
        ? +(sellerClosed * sellerPctVal + sellerAdj).toFixed(2)
        : +(sellerClosed * sellerPctVal / 100 + sellerAdj).toFixed(2);
      const ownerCom = form.pbb === "Yes" ? rawOwnerCom : +(rawOwnerCom * 0.9).toFixed(2);
      const listedCom = +(rawOwnerCom * listedPct / 100).toFixed(2);
      const tenantComm = isRent
        ? +(buyerClosed * buyerPctVal + buyerAdj).toFixed(2)
        : +(buyerClosed * buyerPctVal / 100 + buyerAdj).toFixed(2);

      const sellerInland = +(ownerCom * inlandPct / 100).toFixed(2);
      const sellerAgent = +(ownerCom * agentPct / 100 + listedCom).toFixed(2);
      const buyerInland = +(tenantComm * inlandPctBuyer / 100).toFixed(2);
      const buyerAgent = +(tenantComm * agentPctBuyer / 100).toFixed(2);

      const computed: Record<string, string | null> = {
        owner_com: ownerCom ? String(ownerCom) : null,
        listed_com: listedCom ? String(listedCom) : null,
        tenant_comm: tenantComm ? String(tenantComm) : null,
        inland_amt: (sellerInland + buyerInland) ? String(+(sellerInland + buyerInland).toFixed(2)) : null,
        agent_amt: (sellerAgent + buyerAgent) ? String(+(sellerAgent + buyerAgent).toFixed(2)) : null,
        total_receivable: (ownerCom + listedCom + tenantComm) ? String(+(ownerCom + listedCom + tenantComm).toFixed(2)) : null,
      };
      const payload = formToCreate({ ...form, ...computed });
      const wasAdding = modal === "add";
      if (modal === "add") await createAgreement(payload);
      else if (editingId != null) {
        const baseline = editBaselineRef.current;
        if (!baseline) throw new Error("The edit baseline is unavailable. Close this editor and reopen the agreement.");
        await updateAgreement(editingId, changedAgreementFields(payload, baseline));
      }
      if (getToken() !== sessionToken) return;
      closeModal();
      await Promise.all([
        load(),
        loadStats(),
        loadAvailableYears(),
        view === "report" ? loadReport() : Promise.resolve(),
      ]);
      if (getToken() !== sessionToken) return;
      if (view === "report" && expandedReportKey) {
        const [year, month] = expandedReportKey.split("-").map(Number);
        await loadReportMonthPage(year, month, monthDealsPage);
      }
      if (getToken() !== sessionToken) return;
      setNotice(wasAdding ? "Agreement created successfully." : "Agreement changes saved.");
    } catch (e) {
      if (getToken() !== sessionToken || isSessionChangedError(e)) return;
      setFormError(e instanceof Error ? e.message : "Save failed");
    } finally {
      if (getToken() === sessionToken) {
        savingRef.current = false;
        setSaving(false);
      }
    }
  };

  const remove = async (id: number) => {
    if (deletingId != null) return;
    const sessionToken = getToken();
    setDeletingId(id);
    try {
      await deleteAgreement(id);
      if (getToken() !== sessionToken) return;
      setConfirmDelete(null);
      const remainingTotal = Math.max(0, total - 1);
      const lastRemainingPage = Math.max(0, Math.ceil(remainingTotal / PAGE_SIZE) - 1);
      const nextPage = Math.min(page, lastRemainingPage);

      // Invalidate requests that began before deletion. If the final row on a
      // page was removed, the page effect fetches the preceding page using its
      // new state instead of this render's stale load callback.
      loadRequestRef.current += 1;
      if (nextPage !== page) {
        setLoading(true);
        setPage(nextPage);
      }
      let detailRefresh: Promise<void> = Promise.resolve();
      if (view === "report" && expandedReportKey) {
        const [year, month] = expandedReportKey.split("-").map(Number);
        const deletedVisibleDetail = monthDeals.some((deal) => deal.id === id);
        const detailPage = deletedVisibleDetail && monthDeals.length === 1 && monthDealsPage > 0
          ? monthDealsPage - 1
          : monthDealsPage;
        if (detailPage !== monthDealsPage) setMonthDealsPage(detailPage);
        detailRefresh = loadReportMonthPage(year, month, detailPage);
      }
      await Promise.all([
        nextPage === page ? load() : Promise.resolve(),
        loadStats(),
        loadAvailableYears(),
        view === "report" ? loadReport() : Promise.resolve(),
        detailRefresh,
      ]);
      if (getToken() !== sessionToken) return;
      setNotice("Agreement deleted.");
    } catch (e) {
      if (getToken() !== sessionToken || isSessionChangedError(e)) return;
      setConfirmDelete(null);
      setError(e instanceof Error ? e.message : "Delete failed");
    } finally {
      if (getToken() === sessionToken) setDeletingId(null);
    }
  };

  const updateFormField = (key: string, value: string | number | null) => {
    setFormDirty(true);
    formDirtyRef.current = true;
    if (key === "pbb" && value === "Yes" && form.pbb !== "Yes") {
      setPbbPreviousValues({
        inland_pct: form.inland_pct ?? null,
        agent_pct: form.agent_pct ?? null,
        inland_pct_buyer: form.inland_pct_buyer ?? null,
        agent_pct_buyer: form.agent_pct_buyer ?? null,
        listed: form.listed ?? null,
        listed_pct: form.listed_pct ?? null,
      });
    }
    const pbbValuesToRestore = key === "pbb" && value !== "Yes"
      ? pbbPreviousValues
      : null;
    if (key === "pbb" && value !== "Yes") setPbbPreviousValues(null);
    setForm((prev) => {
      const next = { ...prev, [key]: value };

      // If "Listed?" changes to anything other than "Yes", clear listed_pct
      if (key === "listed" && value !== "Yes") {
        next.listed_pct = null;
      }

      // PBB uses a fixed split. Preserve the user's previous allocation so a
      // temporary toggle does not destroy their work.
      if (key === "pbb" && value === "Yes") {
        next.inland_pct = "0";
        next.agent_pct = "100";
        next.inland_pct_buyer = "0";
        next.agent_pct_buyer = "100";
        next.listed = "No";
        next.listed_pct = null;
      } else if (key === "pbb" && value !== "Yes") {
        next.inland_pct = pbbValuesToRestore?.inland_pct ?? null;
        next.agent_pct = pbbValuesToRestore?.agent_pct ?? null;
        next.inland_pct_buyer = pbbValuesToRestore?.inland_pct_buyer ?? "30";
        next.agent_pct_buyer = pbbValuesToRestore?.agent_pct_buyer ?? "70";
        next.listed = pbbValuesToRestore?.listed ?? "No";
        next.listed_pct = pbbValuesToRestore?.listed_pct ?? null;
      }

      // Inland % + Agent % always = 100%: auto-fill the other side
      if (key === "inland_pct") {
        const v = Math.min(Math.max(Number(value) || 0, 0), 100);
        next.inland_pct = String(v);
        next.agent_pct = String(+(100 - v).toFixed(2));
      } else if (key === "agent_pct") {
        const v = Math.min(Math.max(Number(value) || 0, 0), 100);
        next.agent_pct = String(v);
        next.inland_pct = String(+(100 - v).toFixed(2));
      } else if (key === "inland_pct_buyer") {
        const v = Math.min(Math.max(Number(value) || 0, 0), 100);
        next.inland_pct_buyer = String(v);
        next.agent_pct_buyer = String(+(100 - v).toFixed(2));
      } else if (key === "agent_pct_buyer") {
        const v = Math.min(Math.max(Number(value) || 0, 0), 100);
        next.agent_pct_buyer = String(v);
        next.inland_pct_buyer = String(+(100 - v).toFixed(2));
      }

      const sellerTriggers = new Set([
        "seller_closed_amount", "seller_pct", "seller_adjustment", "listed_pct", "listed", "rent_or_sale", "pbb",
      ]);
      const buyerTriggers = new Set([
        "buyer_closed_amount", "buyer_pct", "buyer_adjustment", "rent_or_sale", "pbb",
      ]);
      const splitTriggers = new Set([
        "inland_pct", "agent_pct", "inland_pct_buyer", "agent_pct_buyer",
      ]);
      const isTriggered = sellerTriggers.has(key) || buyerTriggers.has(key) || splitTriggers.has(key);
      if (isTriggered) {
        const isRent = String(next.rent_or_sale ?? "").toLowerCase() === "rent";
        const listedPct = (next.listed === "Yes" && next.listed_pct != null && next.listed_pct !== "") ? (Number(next.listed_pct) || 0) : 0;
        const inlandPct = Number(next.inland_pct) || 0;
        const agentPct = Number(next.agent_pct) || 0;
        const inlandPctBuyer = Number(next.inland_pct_buyer) || 0;
        const agentPctBuyer = Number(next.agent_pct_buyer) || 0;

        let ownerCom: number;
        let listedCom: number;
        let tenantComm: number;

        if (sellerTriggers.has(key)) {
          // Recalculate seller-side derived fields
          const sellerClosed = Number(next.seller_closed_amount) || 0;
          const sellerPctVal = Number(next.seller_pct) || 0;
          // Rent: month multiplier (1x, 2x). Sale: percentage (/ 100)
          const sellerAdj = Number(next.seller_adjustment) || 0;
          const rawOwnerCom = isRent
            ? +(sellerClosed * sellerPctVal + sellerAdj).toFixed(2)
            : +(sellerClosed * sellerPctVal / 100 + sellerAdj).toFixed(2);
          // Listed commission comes out of the seller's gross
          listedCom = +(rawOwnerCom * listedPct / 100).toFixed(2);
          // Seller/Landlord Receivable: no 10% deduction when PBB is Yes
          ownerCom = next.pbb === "Yes" ? rawOwnerCom : +(rawOwnerCom * 0.9).toFixed(2);
          next.listed_com = listedCom ? String(listedCom) : null;
          next.owner_com = ownerCom ? String(ownerCom) : null;
        } else {
          // Use existing seller-side values
          ownerCom = Number(next.owner_com) || 0;
          listedCom = Number(next.listed_com) || 0;
        }

        if (buyerTriggers.has(key)) {
          // Recalculate buyer-side derived fields
          const buyerClosed = Number(next.buyer_closed_amount) || 0;
          const buyerPctVal = Number(next.buyer_pct) || 0;
          const buyerAdj = Number(next.buyer_adjustment) || 0;
          // Tenant/Buyer Receivable = Buyer Closed Amount * Buyer % + Buyer Adjustment
          const rawTenantComm = isRent
            ? +(buyerClosed * buyerPctVal + buyerAdj).toFixed(2)
            : +(buyerClosed * buyerPctVal / 100 + buyerAdj).toFixed(2);
          tenantComm = rawTenantComm;
          next.tenant_comm = tenantComm ? String(tenantComm) : null;
        } else {
          // Use existing buyer-side values
          tenantComm = Number(next.tenant_comm) || 0;
        }

        // Combined fields always recalculated from both sides
        const sellerInland = +(ownerCom * inlandPct / 100).toFixed(2);
        const sellerAgent = +(ownerCom * agentPct / 100).toFixed(2);
        const buyerInland = +(tenantComm * inlandPctBuyer / 100).toFixed(2);
        const buyerAgent = +(tenantComm * agentPctBuyer / 100).toFixed(2);

        const inlandAmt = +(sellerInland + buyerInland).toFixed(2);
        const agentAmt = +(sellerAgent + listedCom + buyerAgent).toFixed(2);
        
        // Total Receivable = Seller/Landlord Receivable + Listed Commission + Tenant/Buyer Receivable
        const totalRec = +(ownerCom + listedCom + tenantComm).toFixed(2);

        next.inland_amt = inlandAmt ? String(inlandAmt) : null;
        next.agent_amt = agentAmt ? String(agentAmt) : null;
        next.total_receivable = totalRec ? String(totalRec) : null;
      }

      return next;
    });
  };

  const totalPages = Math.ceil(total / PAGE_SIZE) || 1;

  const moveColumn = (from: string, to: string) => {
    if (from === to) return;
    setColumnOrder((prev) => {
      const next = [...prev];
      const fromIdx = next.indexOf(from);
      const toIdx = next.indexOf(to);
      if (fromIdx === -1 || toIdx === -1) return prev;
      next.splice(toIdx, 0, ...next.splice(fromIdx, 1));
      scheduleSavePrefs(next, visibleCols);
      setActiveViewId(null);
      return next;
    });
  };

  const moveColumnByOffset = (column: string, offset: -1 | 1) => {
    const index = columnOrder.indexOf(column);
    const target = columnOrder[index + offset];
    if (index === -1 || !target) return;
    moveColumn(column, target);
  };

  const resizeColumnFromKeyboard = (column: string, delta: number, fallbackWidth: number) => {
    const currentWidth = colWidthsRef.current[column] ?? fallbackWidth;
    const nextWidth = Math.min(MAX_COLUMN_WIDTH, Math.max(MIN_COLUMN_WIDTH, currentWidth + delta));
    const next = { ...colWidthsRef.current, [column]: nextWidth };
    colWidthsRef.current = next;
    setColWidths(next);
    scheduleWidthsSave(next);
    setActiveViewId(null);
  };

  const showAllColumns = () => {
    const next = new Set<string>(ALL_COLUMNS);
    setVisibleCols(next);
    setActiveViewId(null);
    scheduleSavePrefs(columnOrder, next);
  };

  const showDefaultColumns = () => {
    const next = new Set<string>(DEFAULT_VISIBLE);
    setVisibleCols(next);
    setActiveViewId(null);
    scheduleSavePrefs(columnOrder, next);
  };

  const handleExport = async () => {
    if (exporting) return;
    const sessionToken = getToken();
    setExporting(true);
    setError(null);
    try {
      // Export the text currently visible in the control, not the previous
      // debounced table query, so a quick click cannot broaden the download.
      await exportAgreements(search.trim() || undefined, quickFilters);
      if (getToken() !== sessionToken) return;
      setNotice("Export prepared with your applied filters.");
    } catch (e) {
      if (getToken() !== sessionToken || isSessionChangedError(e)) return;
      setError(e instanceof Error ? e.message : "Export failed");
    } finally {
      if (getToken() === sessionToken) setExporting(false);
    }
  };

  function resetUserScopedState() {
    if (prefsSaveTimer.current) clearTimeout(prefsSaveTimer.current);
    if (widthsSaveTimer.current) clearTimeout(widthsSaveTimer.current);
    prefsSaveTimer.current = null;
    widthsSaveTimer.current = null;
    loadRequestRef.current += 1;
    statsRequestRef.current += 1;
    reportRequestRef.current += 1;
    monthRequestRef.current += 1;
    yearsRequestRef.current += 1;
    partyRequestRef.current += 1;
    editRequestRef.current += 1;
    editBaselineRef.current = null;
    resizeState.current = null;
    document.body.classList.remove("col-resizing");
    prefsLoaded.current = false;
    savingRef.current = false;
    formDirtyRef.current = false;
    setPbbPreviousValues(null);
    setAuthUser(null);
    setRows([]);
    setTotal(0);
    setStats(null);
    setPage(0);
    setSearch("");
    setDebouncedSearch("");
    setSortBy("id");
    setSortDir("desc");
    setLoading(false);
    setSaving(false);
    setExporting(false);
    setDeletingId(null);
    setError(null);
    setListError(null);
    setReportError(null);
    setNotice(null);
    setFormError(null);
    setModal(null);
    setEditingId(null);
    setEditingLoadingId(null);
    setForm({});
    setFormDirty(false);
    setConfirmDiscard(false);
    setConfirmDelete(null);
    setShowColPicker(false);
    setLayoutHydrating(true);
    setColumnQuery("");
    setSavedViews([]);
    setActiveViewId(null);
    setConfirmDeleteView(null);
    setDeletingViewId(null);
    setShowSaveViewInput(false);
    setNewViewName("");
    setColumnOrder([...ALL_COLUMNS]);
    setVisibleCols(new Set(DEFAULT_VISIBLE));
    setColWidths({});
    colWidthsRef.current = {};
    setDraggingCol(null);
    setLandlordParties([]);
    setTenantParties([]);
    setPartyOptionsLoading(false);
    setLandlordPartyError(null);
    setTenantPartyError(null);
    setSelectedLandlordIdx("");
    setSelectedTenantIdx("");
    setPremisesSearchQuery("");
    setMapsLoadError(false);
    setFilterYear("");
    setFilterMonth("");
    setFilterRentOrSale("");
    setColumnFilters({});
    setAppliedFilters({ year: "", month: "", rentOrSale: "", columnFilters: {} });
    setView("list");
    setGenerateAgreement(null);
    setReportRows([]);
    setReportLoading(false);
    setReportYear("");
    setAvailableYears([new Date().getFullYear()]);
    setExpandedReportKey(null);
    setMonthDeals([]);
    setMonthDealsPage(0);
    setMonthDealsLoading(false);
    setMonthDealsError(null);
    setExpandedYears(new Set());
    setTopScrollWidth(null);
  }

  const signOut = () => {
    clearToken();
    resetUserScopedState();
    setSessionMessage(null);
  };

  const closeDocumentGenerator = useCallback(() => setGenerateAgreement(null), []);
  const manageDocumentTemplates = useCallback(() => {
    setGenerateAgreement(null);
    setView("templates");
  }, []);
  const documentGenerated = useCallback((templateName: string) => {
    setNotice(`Word document generated from “${templateName}”.`);
  }, []);

  const scrollFormSection = (sectionId: string) => {
    document.getElementById(sectionId)?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  if (authChecking) {
    return (
      <div className="login-bg" style={{ justifyContent: "center", alignItems: "center" }}>
        <div style={{ color: "var(--text-muted)", fontSize: "0.875rem" }}>Loading...</div>
      </div>
    );
  }

  if (!authUser) {
    return (
      <LoginPage
        notice={sessionMessage}
        onRetrySession={getToken()
          ? () => void verifyStoredSession("Your saved session could not be verified. Check your connection and retry.")
          : undefined}
        onLogin={(u) => {
          prefsLoaded.current = false;
          setSessionMessage(null);
          setAuthUser(u);
        }}
      />
    );
  }

  return (
    <div className="app-container">
      <a className="skip-link" href="#main-content">Skip to main content</a>
      {/* Header */}
      <header className="page-header">
        <div className="page-brand">
          <div className="brand-icon"><IconBrand /></div>
          <div>
            <h1 className="page-title">Agreement Workspace</h1>
            <p className="page-subtitle">Tenancy &amp; sales operations</p>
          </div>
        </div>
        <nav className="view-tabs" aria-label="Primary">
          <button
            type="button"
            className={view === "list" ? "view-tab active" : "view-tab"}
            onClick={() => setView("list")}
            aria-current={view === "list" ? "page" : undefined}
          >
            Agreements
          </button>
          <button
            type="button"
            className={view === "report" ? "view-tab active" : "view-tab"}
            onClick={() => setView("report")}
            aria-current={view === "report" ? "page" : undefined}
          >
            Reports
          </button>
          <button
            type="button"
            className={view === "templates" ? "view-tab active" : "view-tab"}
            onClick={() => setView("templates")}
            aria-current={view === "templates" ? "page" : undefined}
          >
            Mail merge
          </button>
        </nav>
        <div className="header-actions">
          <div className="user-menu">
            <span className="user-avatar" aria-hidden="true">{authUser.email.slice(0, 1).toUpperCase()}</span>
            <span className="user-email" title={authUser.email}>{authUser.email}</span>
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={signOut}
              title="Sign out"
            >
              Sign out
            </button>
          </div>
        </div>
      </header>

      <main id="main-content" tabIndex={-1}>
      <section className="workspace-heading">
        <div>
          <p className="workspace-eyebrow">{view === "list" ? "Portfolio" : view === "report" ? "Performance" : "Document studio"}</p>
          <h2>{view === "list" ? "Agreements" : view === "report" ? "Monthly reports" : "Mail merge"}</h2>
          <p>
            {view === "list"
              ? "Find, review and maintain every tenancy and sale agreement."
              : view === "report"
                ? "Track deal volume and commission performance by reporting period."
                : "Generate from validated Word formats and manage reusable merge fields."}
          </p>
        </div>
        {view === "list" && (
          <button type="button" className="btn btn-primary btn-prominent" onClick={openAdd}>
            <IconPlus /> New agreement
          </button>
        )}
      </section>

      {notice && <div className="toast" role="status" aria-live="polite">{notice}</div>}

      {/* List view */}
      {view === "list" && (
      <>
      <section className="command-bar" aria-label="Agreement actions">
        <div className="search-bar">
          <IconSearch />
          <input
            type="search"
            placeholder="Search parties, properties, contacts…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            aria-label="Search agreements"
          />
          {search && (
            <button type="button" className="search-clear" onClick={() => setSearch("")} aria-label="Clear search">
              <IconClose />
            </button>
          )}
        </div>
        <div className="command-actions">
          <button type="button" className="btn btn-outline" onClick={handleExport} disabled={exporting}>
            <IconExport /> {exporting ? "Preparing…" : "Export"}
          </button>
          <button
            type="button"
            className={`btn btn-outline columns-action${showColPicker ? " active" : ""}`}
            onClick={() => setShowColPicker(!showColPicker)}
            aria-expanded={showColPicker}
            disabled={layoutHydrating}
            aria-busy={layoutHydrating}
          >
            <IconColumns /> {layoutHydrating ? "Loading layout…" : "Columns"} <span className="btn-count">{visibleCols.size}</span>
          </button>
        </div>
      </section>

      {/* Quick filters */}
      <section className="filter-card" aria-label="Agreement filters">
        <div className="filter-card-heading">
          <div>
            <span className="filter-title">Filter agreements</span>
            <span className="filter-summary">
              {activeFilterCount > 0 ? `${activeFilterCount} applied` : "Showing the full portfolio"}
            </span>
          </div>
          {filtersPending && <span className="quick-filters-pending">Changes not applied</span>}
        </div>
        <div className="quick-filters">
          <label className="filter-field">
            <span className="quick-filters-label">Close year</span>
            <select
              className="quick-filter-select"
              value={filterYear}
              onChange={(e) => setFilterYear(e.target.value === "" ? "" : Number(e.target.value))}
              aria-label="Filter by year"
            >
              <option value="">All years</option>
              {availableYears.map((y) => (
                <option key={y} value={y}>{y}</option>
              ))}
            </select>
          </label>
          <label className="filter-field">
            <span className="quick-filters-label">Close month</span>
            <select
              className="quick-filter-select"
              value={filterMonth}
              onChange={(e) => setFilterMonth(e.target.value === "" ? "" : Number(e.target.value))}
              aria-label="Filter by month"
            >
              <option value="">All months</option>
              {[
                [1, "Jan"], [2, "Feb"], [3, "Mar"], [4, "Apr"], [5, "May"], [6, "Jun"],
                [7, "Jul"], [8, "Aug"], [9, "Sep"], [10, "Oct"], [11, "Nov"], [12, "Dec"],
              ].map(([n, label]) => (
                <option key={n} value={n}>{label}</option>
              ))}
            </select>
          </label>
          <label className="filter-field">
            <span className="quick-filters-label">Agreement type</span>
            <select
              className="quick-filter-select"
              value={filterRentOrSale}
              onChange={(e) => setFilterRentOrSale(e.target.value)}
              aria-label="Filter by type"
            >
              <option value="">All types</option>
              <option value="Rent">Rent</option>
              <option value="Sale">Sale</option>
            </select>
          </label>
          <div className="filter-actions">
            {(filterYear !== "" || filterMonth !== "" || filterRentOrSale !== "" || Object.values(columnFilters).some(v => v.length > 0)) && (
              <button type="button" className="btn btn-ghost" onClick={clearFilters}>
                Reset
              </button>
            )}
            <button type="button" className="btn btn-primary" onClick={applyFilters} disabled={!filtersPending}>
              Apply filters
            </button>
          </div>
        </div>
      </section>

      {/* Stats */}
      {stats && (
        <StatsSummaryTable stats={stats} />
      )}

      {/* Column picker */}
      {showColPicker && (
        <div className="col-picker">
          <div className="col-picker-header">
            <div>
              <span>Table columns</span>
              <small>{visibleCols.size} of {ALL_COLUMNS.length} visible</small>
            </div>
            <div className="col-picker-header-actions">
              <button type="button" className="btn btn-ghost btn-xs" onClick={showAllColumns}>Show all</button>
              <button type="button" className="btn btn-ghost btn-xs" onClick={showDefaultColumns}>Restore default</button>
              <button type="button" className="btn btn-primary btn-xs" onClick={() => setShowColPicker(false)}>Done</button>
            </div>
          </div>

          <div className="col-picker-search">
            <IconSearch />
            <input
              type="search"
              value={columnQuery}
              onChange={(event) => setColumnQuery(event.target.value)}
              placeholder="Find a column…"
              aria-label="Find a column"
            />
          </div>

          {/* Saved views */}
          <div className="saved-views-section">
            <div className="saved-views-header">
              <span className="saved-views-title">Saved Views</span>
              <button type="button" className="btn btn-ghost btn-xs" onClick={() => setShowSaveViewInput(true)}>+ Save Current</button>
            </div>
            {showSaveViewInput && (
              <div className="saved-views-save-row">
                <input
                  type="text"
                  className="saved-views-name-input"
                  placeholder="View name..."
                  value={newViewName}
                  onChange={(e) => setNewViewName(e.target.value)}
                  onKeyDown={(e) => { if (e.key === "Enter") handleSaveView(newViewName); if (e.key === "Escape") { setShowSaveViewInput(false); setNewViewName(""); } }}
                  autoFocus
                />
                <button type="button" className="btn btn-primary btn-xs" onClick={() => handleSaveView(newViewName)} disabled={!newViewName.trim()}>Save</button>
                <button type="button" className="btn btn-ghost btn-xs" onClick={() => { setShowSaveViewInput(false); setNewViewName(""); }}>Cancel</button>
              </div>
            )}
            {savedViews.length > 0 && (
              <div className="saved-views-list">
                {savedViews.map((sv) => (
                  <div key={sv.id} className={`saved-view-item${activeViewId === sv.id ? " saved-view-item--active" : ""}`}>
                    <button type="button" className="saved-view-name" onClick={() => applyView(sv)} title={`Load "${sv.name}"`}>{sv.name}</button>
                    <button
                      type="button"
                      className="saved-view-delete"
                      onClick={() => setConfirmDeleteView(sv)}
                      title={`Delete “${sv.name}”`}
                      aria-label={`Delete saved view “${sv.name}”`}
                    >×</button>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="col-picker-grid">
            {filteredColumnOrder.map((col) => {
              const orderIndex = columnOrder.indexOf(col);
              const label = COLUMN_LABELS[col] ?? col;
              return (
              <div
                key={col}
                className={`col-picker-item${draggingCol === col ? " dragging" : ""}`}
                draggable
                onDragStart={() => setDraggingCol(col)}
                onDragEnd={() => setDraggingCol(null)}
                onDragOver={(e) => {
                  e.preventDefault();
                  if (!draggingCol || draggingCol === col) return;
                }}
                onDrop={(e) => {
                  e.preventDefault();
                  if (!draggingCol || draggingCol === col) return;
                  moveColumn(draggingCol, col);
                  setDraggingCol(null);
                }}
              >
                <label className="col-picker-toggle">
                  <input type="checkbox" checked={visibleCols.has(col)} onChange={() => toggleCol(col)} />
                  <span title={label}>{label}</span>
                </label>
                <span className="col-picker-order-controls" aria-label={`Reorder ${label}`}>
                  <button
                    type="button"
                    onClick={() => moveColumnByOffset(col, -1)}
                    disabled={orderIndex <= 0}
                    aria-label={`Move ${label} earlier`}
                    title="Move earlier"
                  >
                    <span aria-hidden="true">↑</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => moveColumnByOffset(col, 1)}
                    disabled={orderIndex === -1 || orderIndex >= columnOrder.length - 1}
                    aria-label={`Move ${label} later`}
                    title="Move later"
                  >
                    <span aria-hidden="true">↓</span>
                  </button>
                </span>
              </div>
              );
            })}
          </div>
        </div>
      )}

      {error && <div className="alert-error" role="alert" aria-live="assertive">{error}</div>}
      {listError && <div className="alert-error" role="alert" aria-live="assertive">{listError}</div>}

      <div className="data-section-heading">
        <div>
          <h3>Agreement register</h3>
          <p aria-live="polite">
            {loading ? "Refreshing results…" : `${total.toLocaleString("en-MY")} matching agreement${total === 1 ? "" : "s"}`}
          </p>
        </div>
        {activeViewId != null && (
          <span className="layout-chip">
            {savedViews.find((savedView) => savedView.id === activeViewId)?.name ?? "Saved layout"}
          </span>
        )}
      </div>

      <div className="mobile-register-controls" aria-label="Agreement sorting">
        <label>
          <span>Sort by</span>
          <select
            name="agreement-sort"
            value={sortBy}
            onChange={(event) => { setSortBy(event.target.value); setPage(0); }}
          >
            {[...SORTABLE_COLS].map((column) => (
              <option key={column} value={column}>{COLUMN_LABELS[column] ?? column}</option>
            ))}
          </select>
        </label>
        <label>
          <span>Order</span>
          <select
            name="agreement-sort-order"
            value={sortDir}
            onChange={(event) => { setSortDir(event.target.value as "asc" | "desc"); setPage(0); }}
          >
            <option value="desc">Descending</option>
            <option value="asc">Ascending</option>
          </select>
        </label>
      </div>

      {/* Top horizontal scroll bar for wide table */}
      {rows.length > 0 && (
        <div className="table-scroll-top" ref={topScrollRef}>
          <div
            className="table-scroll-top-inner"
            style={topScrollWidth ? { width: topScrollWidth } : undefined}
          />
        </div>
      )}

      {/* Table */}
      <div
        className="table-wrap"
        ref={tableWrapRef}
        role="region"
        aria-label="Agreement register. Scroll horizontally for all columns."
        tabIndex={0}
      >
        {loading ? (
          <div className="loading-wrap">
            <div className="spinner" />
            Loading agreements...
          </div>
        ) : (
          <table>
            <caption className="sr-only">Tenancy and sale agreements</caption>
            <thead>
              <tr>
                {displayCols.map((col) => col === "_status" ? (
                  <th key={col} scope="col" style={{ width: 96 }}>Status</th>
                ) : (
                  <th
                    key={col}
                    className={SORTABLE_COLS.has(col) ? "sortable" : undefined}
                    scope="col"
                    aria-sort={SORTABLE_COLS.has(col)
                      ? sortBy === col ? (sortDir === "asc" ? "ascending" : "descending") : "none"
                      : undefined}
                    style={colWidths[col] ? { width: colWidths[col], minWidth: colWidths[col], maxWidth: colWidths[col] } : { width: 150, minWidth: 120, maxWidth: 180 }}
                  >
                    <div className="th-inner">
                      <div className="th-main">
                        {SORTABLE_COLS.has(col) ? (
                          <button type="button" className="sort-button" onClick={() => toggleSort(col)}>
                            <span>{COLUMN_LABELS[col] ?? col}</span>
                            {sortBy === col && (
                              <span className="sort-arrow" aria-hidden="true">{sortDir === "asc" ? "▲" : "▼"}</span>
                            )}
                          </button>
                        ) : (
                          <span className="th-label">{COLUMN_LABELS[col] ?? col}</span>
                        )}
                        <ColumnFilter
                          column={col}
                          selectedValues={columnFilters[col] ?? []}
                          onChange={(vals: string[]) => setColumnFilters((prev) => ({ ...prev, [col]: vals }))}
                          onApply={applyFilters}
                          applyDisabled={!filtersPending}
                        />
                      </div>
                      <button
                        type="button"
                        className="th-resizer"
                        role="separator"
                        aria-orientation="vertical"
                        aria-label={`Resize ${COLUMN_LABELS[col] ?? col} column`}
                        aria-valuemin={MIN_COLUMN_WIDTH}
                        aria-valuemax={MAX_COLUMN_WIDTH}
                        aria-valuenow={Math.round(colWidths[col] ?? 150)}
                        disabled={layoutHydrating}
                        onPointerDown={(e) => {
                          if (layoutHydrating) return;
                          if (e.button !== 0) return;
                          e.preventDefault();
                          e.stopPropagation();
                          const th = (e.currentTarget.parentElement?.parentElement as HTMLTableCellElement | null);
                          const startWidth = th?.offsetWidth ?? 0;
                          e.currentTarget.setPointerCapture(e.pointerId);
                          resizeState.current = {
                            col,
                            startX: e.clientX,
                            startWidth,
                            pointerId: e.pointerId,
                          };
                          setActiveViewId(null);
                          document.body.classList.add("col-resizing");
                        }}
                        onKeyDown={(e) => {
                          if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
                          e.preventDefault();
                          e.stopPropagation();
                          const th = (e.currentTarget.parentElement?.parentElement as HTMLTableCellElement | null);
                          const fallbackWidth = th?.offsetWidth ?? 150;
                          const step = e.shiftKey ? 24 : 8;
                          resizeColumnFromKeyboard(col, e.key === "ArrowLeft" ? -step : step, fallbackWidth);
                        }}
                      />
                    </div>
                  </th>
                ))}
                <th scope="col" className="sticky-right actions-header" style={{ width: 274 }}>Actions</th>
              </tr>
            </thead>
            <tbody>
              {rows.length === 0 ? (
                <tr>
                  <td colSpan={displayCols.length + 1} className="table-message" style={{ textAlign: "center" }}>
                    <RegisterEmptyState
                      unavailable={Boolean(listError)}
                      filtered={Boolean(search || activeFilterCount > 0)}
                      onRetry={() => void load()}
                      onClear={() => { setSearch(""); clearFilters(); }}
                      onCreate={openAdd}
                    />
                  </td>
                </tr>
              ) : rows.map((row) => {
                const status = expiryStatus(row.end_date);
                return (
                  <tr
                    key={row.id}
                    className={status ? `row-${status}` : undefined}
                  >
                    {displayCols.map((col) => {
                      if (col === "_status") {
                        return <td key={col}>{status ? <Badge status={status} /> : <span className="cell-null">-</span>}</td>;
                      }
                      // Resolve display value: for tenant/landlord, pick company or personal name based on type
                      let cellValue: unknown = row[col as keyof Agreement];
                      if (col === "tenant") {
                        cellValue = isCompanyParty(row.tenant_type) ? row.tenant_company : row.tenant;
                      } else if (col === "landlord") {
                        cellValue = isCompanyParty(row.landlord_type) ? row.l_company : row.landlord;
                      }
                      return (
                        <td
                          key={col}
                          title={String(cellValue ?? "")}
                          style={colWidths[col] ? { width: colWidths[col], minWidth: colWidths[col], maxWidth: colWidths[col] } : undefined}
                        >
                          <CellValue col={col} value={cellValue} rentOrSale={row.rent_or_sale} />
                        </td>
                      );
                    })}
                    <td className="sticky-right actions-cell">
                      <div className="actions-group">
                        <button type="button" className="btn btn-ghost btn-xs action-btn generate-action-btn" onClick={() => setGenerateAgreement(row)}>Generate</button>
                        <button type="button" className="btn btn-ghost btn-xs action-btn" onClick={() => void openEdit(row)} disabled={editingLoadingId === row.id}>
                          {editingLoadingId === row.id ? "Loading…" : "Edit"}
                        </button>
                        <button type="button" className="btn btn-outline btn-xs action-btn" onClick={() => openClone(row)}>Clone</button>
                        <button type="button" className="btn btn-danger btn-xs action-btn" onClick={() => setConfirmDelete(row)}>Delete</button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>

      <section className="mobile-register-list" aria-label="Agreement register" aria-busy={loading}>
        {loading ? (
          <div className="mobile-register-loading" role="status" aria-live="polite">
            <div className="spinner" aria-hidden="true" />
            <span>Loading agreements…</span>
          </div>
        ) : rows.length === 0 ? (
          <RegisterEmptyState
            unavailable={Boolean(listError)}
            filtered={Boolean(search || activeFilterCount > 0)}
            onRetry={() => void load()}
            onClear={() => { setSearch(""); clearFilters(); }}
            onCreate={openAdd}
          />
        ) : (
          <ol>
            {rows.map((row) => (
              <li key={row.id}>
                <MobileAgreementCard
                  row={row}
                  editing={editingLoadingId === row.id}
                  onEdit={(agreement) => void openEdit(agreement)}
                  onGenerate={setGenerateAgreement}
                  onClone={openClone}
                  onDelete={setConfirmDelete}
                />
              </li>
            ))}
          </ol>
        )}
      </section>

      {/* Pagination */}
      {total > 0 && (
        <div className="pagination-bar">
          <span>Showing {Math.min(page * PAGE_SIZE + 1, total)}&ndash;{Math.min((page + 1) * PAGE_SIZE, total)} of {total}</span>
          <div className="pagination">
            <button type="button" className="btn btn-outline btn-sm" disabled={page === 0} onClick={() => setPage((p) => p - 1)}>
              Prev
            </button>
            <button type="button" className="btn btn-outline btn-sm" disabled={page >= totalPages - 1} onClick={() => setPage((p) => p + 1)}>
              Next
            </button>
          </div>
        </div>
      )}

      </>
      )}

      {/* Report view: commission breakdown by month */}
      {view === "report" && (
        <div className="report-view">
          <section className="report-command-card" aria-label="Report controls">
            <div>
              <span className="filter-title">Reporting period</span>
              <span className="filter-summary">Monthly commission and deal performance</span>
            </div>
            <div className="report-toolbar">
              <label className="filter-field">
                <span className="quick-filters-label">Year</span>
                <select
                  className="quick-filter-select"
                  value={reportYear}
                  onChange={(e) => setReportYear(e.target.value === "" ? "" : Number(e.target.value))}
                  aria-label="Filter report by year"
                >
                  <option value="">All years</option>
                  {availableYears.map((y) => (
                    <option key={y} value={y}>{y}</option>
                  ))}
                </select>
              </label>
              <button type="button" className="btn btn-outline" onClick={loadReport} disabled={reportLoading}>
                {reportLoading ? "Refreshing…" : "Refresh report"}
              </button>
            </div>
          </section>

          {reportRows.length > 0 && (
            <div className="report-kpis" aria-label="Report summary">
              <article><span>Deals</span><strong>{reportSummary.deals.toLocaleString("en-MY")}</strong></article>
              <article><span>Total receivable</span><strong>{fmtCurrency(reportSummary.totalReceivable)}</strong></article>
              <article><span>Agent commission</span><strong>{fmtCurrency(reportSummary.agent)}</strong></article>
              <article><span>Inland commission</span><strong>{fmtCurrency(reportSummary.inland)}</strong></article>
            </div>
          )}

          {reportError && (
            <div className="alert-error report-error" role="alert">
              <span>{reportError}</span>
              <button type="button" className="btn btn-outline btn-sm" onClick={loadReport}>Retry</button>
            </div>
          )}
          {reportLoading && reportRows.length === 0 ? (
            <div className="loading-wrap">
              <div className="spinner" />
              Loading report…
            </div>
          ) : reportError ? null : reportRows.length === 0 ? (
            <div className="table-message">
              <p className="empty-text">No data by month</p>
              <p className="empty-sub">Agreements need Year and Month set to appear in the report.</p>
            </div>
          ) : (
            <div
              className="report-table-wrap"
              role="region"
              aria-label="Monthly agreement and commission report. Scroll horizontally for all columns."
              tabIndex={0}
            >
              <table className="report-table">
                <caption className="sr-only">Monthly agreement and commission report</caption>
                <thead>
                  <tr>
                    <th scope="col">Period</th>
                    <th scope="col" className="num">Deals</th>
                    <th scope="col" className="num">Total Receivable</th>
                    <th scope="col" className="num">Seller Closed</th>
                    <th scope="col" className="num">Buyer Closed</th>
                    <th scope="col" className="num">Inland</th>
                    <th scope="col" className="num">Agent</th>
                    <th scope="col" className="num">Seller Receivable</th>
                    <th scope="col" className="num">Buyer Receivable</th>
                  </tr>
                </thead>
                <tbody>
                  {(() => {
                    const byYear: Record<number, typeof reportRows> = {};
                    for (const r of reportRows) {
                      (byYear[r.year] ??= []).push(r);
                    }
                    const years = Object.keys(byYear).map(Number).sort((a, b) => b - a);
                    return years.map((yr) => {
                      const months = byYear[yr];
                      const yearKey = `year-${yr}`;
                      const isYearExpanded = expandedYears.has(yr);
                      const yrTotals = {
                        count: months.reduce((s, r) => s + r.count, 0),
                        total_receivable: months.reduce((s, r) => s + r.total_receivable, 0),
                        seller_closed: months.reduce((s, r) => s + r.seller_closed, 0),
                        buyer_closed: months.reduce((s, r) => s + r.buyer_closed, 0),
                        inland_amt: months.reduce((s, r) => s + r.inland_amt, 0),
                        agent_amt: months.reduce((s, r) => s + r.agent_amt, 0),
                        owner_com: months.reduce((s, r) => s + r.owner_com, 0),
                        tenant_comm: months.reduce((s, r) => s + r.tenant_comm, 0),
                      };
                      return (
                        <Fragment key={yearKey}>
                          <tr
                            className="report-year-row"
                          >
                            <td className="report-month-cell">
                              <button
                                type="button"
                                className="report-disclosure"
                                onClick={() => setExpandedYears((prev) => {
                                  const next = new Set(prev);
                                  if (next.has(yr)) next.delete(yr); else next.add(yr);
                                  return next;
                                })}
                                aria-expanded={isYearExpanded}
                              >
                                <span className="report-expand-icon" aria-hidden="true">{isYearExpanded ? <IconChevronDown /> : <IconChevronRight />}</span>
                                <strong>{yr}</strong>
                              </button>
                            </td>
                            <td className="num"><strong>{yrTotals.count}</strong></td>
                            <td className="num"><strong>{fmtCurrency(yrTotals.total_receivable)}</strong></td>
                            <td className="num"><strong>{fmtCurrency(yrTotals.seller_closed)}</strong></td>
                            <td className="num"><strong>{fmtCurrency(yrTotals.buyer_closed)}</strong></td>
                            <td className="num"><strong>{fmtCurrency(yrTotals.inland_amt)}</strong></td>
                            <td className="num"><strong>{fmtCurrency(yrTotals.agent_amt)}</strong></td>
                            <td className="num"><strong>{fmtCurrency(yrTotals.owner_com)}</strong></td>
                            <td className="num"><strong>{fmtCurrency(yrTotals.tenant_comm)}</strong></td>
                          </tr>
                          {isYearExpanded && months.map((r) => {
                            const key = `${r.year}-${r.month}`;
                            const isExpanded = expandedReportKey === key;
                            const deals = isExpanded ? monthDeals : [];
                            const isLoading = isExpanded && monthDealsLoading;
                            const detailPageCount = Math.max(1, Math.ceil(r.count / REPORT_DETAIL_PAGE_SIZE));
                            const detailStart = monthDealsPage * REPORT_DETAIL_PAGE_SIZE + 1;
                            const detailEnd = Math.min(r.count, detailStart + deals.length - 1);
                            return (
                              <Fragment key={key}>
                                <tr
                                  className={`report-month-row ${isExpanded ? "expanded" : ""}`}
                                >
                                  <td className="report-month-cell" style={{ paddingLeft: "2rem" }}>
                                    <button
                                      type="button"
                                      className="report-disclosure"
                                      onClick={() => toggleReportMonth(r.year, r.month)}
                                      aria-expanded={isExpanded}
                                    >
                                      <span className="report-expand-icon" aria-hidden="true">{isExpanded ? <IconChevronDown /> : <IconChevronRight />}</span>
                                      {["", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][r.month]}
                                    </button>
                                  </td>
                                  <td className="num">{r.count}</td>
                                  <td className="num">{fmtCurrency(r.total_receivable)}</td>
                                  <td className="num">{fmtCurrency(r.seller_closed)}</td>
                                  <td className="num">{fmtCurrency(r.buyer_closed)}</td>
                                  <td className="num">{fmtCurrency(r.inland_amt)}</td>
                                  <td className="num">{fmtCurrency(r.agent_amt)}</td>
                                  <td className="num">{fmtCurrency(r.owner_com)}</td>
                                  <td className="num">{fmtCurrency(r.tenant_comm)}</td>
                                </tr>
                                {isExpanded && (
                                  <tr key={`${key}-detail`} className="report-detail-row">
                                    <td colSpan={9} className="report-detail-cell">
                                      {isLoading ? (
                                        <div className="report-detail-loading"><span className="spinner" /> Loading deals...</div>
                                      ) : monthDealsError ? (
                                        <div className="report-detail-error" role="alert">
                                          <span>{monthDealsError}</span>
                                          <div className="pagination report-detail-pagination">
                                            {monthDealsPage > 0 && (
                                              <button
                                                type="button"
                                                className="btn btn-outline btn-sm"
                                                onClick={() => {
                                                  const previousPage = monthDealsPage - 1;
                                                  setMonthDealsPage(previousPage);
                                                  void loadReportMonthPage(r.year, r.month, previousPage);
                                                }}
                                              >
                                                Previous page
                                              </button>
                                            )}
                                            <button
                                              type="button"
                                              className="btn btn-outline btn-sm"
                                              onClick={() => void loadReportMonthPage(r.year, r.month, monthDealsPage)}
                                            >
                                              Retry this page
                                            </button>
                                          </div>
                                        </div>
                                      ) : deals.length === 0 ? (
                                        <div className="report-detail-empty">No deals in this month</div>
                                      ) : (
                                        <div className="report-detail-inner">
                                          <p className="report-detail-title">Deals in this month ({r.count.toLocaleString("en-MY")})</p>
                                          <p className="report-detail-note">
                                            Showing {detailStart.toLocaleString("en-MY")}–{detailEnd.toLocaleString("en-MY")} of {r.count.toLocaleString("en-MY")} deals.
                                          </p>
                                          <table className="report-deals-table">
                                            <caption className="sr-only">Deals for this reporting month</caption>
                                            <thead>
                                              <tr>
                                                <th scope="col">ID</th>
                                                <th scope="col">Landlord</th>
                                                <th scope="col">Tenant</th>
                                                <th scope="col" className="num">Total Rec.</th>
                                                <th scope="col" className="num">Seller</th>
                                                <th scope="col" className="num">Buyer</th>
                                                <th scope="col">Actions</th>
                                              </tr>
                                            </thead>
                                            <tbody>
                                              {deals.map((d) => (
                                              <tr key={d.id}>
                                                <td>{d.id}</td>
                                                <td>{(isCompanyParty(d.landlord_type) ? d.l_company : d.landlord) || "-"}</td>
                                                <td>{(isCompanyParty(d.tenant_type) ? d.tenant_company : d.tenant) || "-"}</td>
                                                <td className="num">{fmtCurrency(d.total_receivable)}</td>
                                                <td className="num">{fmtCurrency(d.seller_closed_amount)}</td>
                                                <td className="num">{fmtCurrency(d.buyer_closed_amount)}</td>
                                                <td>
                                                  <div className="report-row-actions">
                                                    <button type="button" className="btn btn-ghost btn-sm generate-action-btn" onClick={(e) => { e.stopPropagation(); setGenerateAgreement(d); }}>Generate</button>
                                                    <button type="button" className="btn btn-ghost btn-sm" onClick={(e) => { e.stopPropagation(); void openEdit(d); }} disabled={editingLoadingId === d.id}>
                                                      {editingLoadingId === d.id ? "Loading…" : "Edit"}
                                                    </button>
                                                  </div>
                                                </td>
                                              </tr>
                                              ))}
                                            </tbody>
                                          </table>
                                          {detailPageCount > 1 && (
                                            <div className="pagination report-detail-pagination" aria-label="Deals in this month pages">
                                              <button
                                                type="button"
                                                className="btn btn-outline btn-sm"
                                                disabled={monthDealsPage === 0 || monthDealsLoading}
                                                onClick={() => {
                                                  const previousPage = Math.max(0, monthDealsPage - 1);
                                                  setMonthDealsPage(previousPage);
                                                  void loadReportMonthPage(r.year, r.month, previousPage);
                                                }}
                                              >
                                                Prev
                                              </button>
                                              <span>Page {monthDealsPage + 1} of {detailPageCount}</span>
                                              <button
                                                type="button"
                                                className="btn btn-outline btn-sm"
                                                disabled={monthDealsPage >= detailPageCount - 1 || monthDealsLoading}
                                                onClick={() => {
                                                  const nextPage = Math.min(detailPageCount - 1, monthDealsPage + 1);
                                                  setMonthDealsPage(nextPage);
                                                  void loadReportMonthPage(r.year, r.month, nextPage);
                                                }}
                                              >
                                                Next
                                              </button>
                                            </div>
                                          )}
                                        </div>
                                      )}
                                    </td>
                                  </tr>
                                )}
                              </Fragment>
                            );
                          })}
                        </Fragment>
                      );
                    });
                  })()}
                </tbody>
                <tfoot>
                  <tr className="report-total">
                    <td>Grand Total</td>
                    <td className="num">{reportRows.reduce((s, r) => s + r.count, 0)}</td>
                    <td className="num">{fmtCurrency(reportRows.reduce((s, r) => s + r.total_receivable, 0))}</td>
                    <td className="num">{fmtCurrency(reportRows.reduce((s, r) => s + r.seller_closed, 0))}</td>
                    <td className="num">{fmtCurrency(reportRows.reduce((s, r) => s + r.buyer_closed, 0))}</td>
                    <td className="num">{fmtCurrency(reportRows.reduce((s, r) => s + r.inland_amt, 0))}</td>
                    <td className="num">{fmtCurrency(reportRows.reduce((s, r) => s + r.agent_amt, 0))}</td>
                    <td className="num">{fmtCurrency(reportRows.reduce((s, r) => s + r.owner_com, 0))}</td>
                    <td className="num">{fmtCurrency(reportRows.reduce((s, r) => s + r.tenant_comm, 0))}</td>
                  </tr>
                </tfoot>
              </table>
            </div>
          )}
        </div>
      )}

      <div hidden={view !== "templates"}>
        <TemplateWorkspace />
      </div>
      </main>

      {/* Modal */}
      {modal && (
        <div ref={agreementOverlayRef} className="modal-backdrop">
          <form
            ref={agreementDialogRef}
            className="modal"
            onSubmit={(event) => { event.preventDefault(); save(); }}
            onClick={(e) => e.stopPropagation()}
            role="dialog"
            aria-modal="true"
            aria-labelledby="agreement-editor-title"
            aria-describedby="agreement-editor-description"
            tabIndex={-1}
          >
            <div className="modal-header">
              <div>
                <p className="modal-eyebrow">{modal === "add" ? "Create" : "Update"}</p>
                <h2 id="agreement-editor-title">
                  {modal === "add" ? "New agreement" : `Edit agreement #${editingId}`}
                </h2>
                <p id="agreement-editor-description">
                  {formDirty ? "You have unsaved changes." : "Complete the sections below. Required fields are marked."}
                </p>
              </div>
              <button type="button" className="modal-close" onClick={requestCloseModal} disabled={saving} aria-label="Close agreement editor"><IconClose /></button>
            </div>
            <div className="form-body" ref={formBodyRef}>
              <nav className="form-section-nav" aria-label="Agreement sections">
                {[
                  ["form-property", "Property"],
                  ["form-basics", "Basics"],
                  ["form-landlord", "Landlord / Seller"],
                  ["form-tenant", "Tenant / Buyer"],
                  ["form-authorised", "Authorised person"],
                  ["form-financials", "Financials"],
                ].map(([id, label], index) => (
                  <button type="button" key={id} onClick={() => scrollFormSection(id)}>
                    <span>{index + 1}</span>{label}
                  </button>
                ))}
              </nav>
              {formError && (
                <div
                  className="alert alert-error"
                  style={{ marginBottom: "1rem" }}
                  role="alert"
                  aria-live="assertive"
                >
                  {formError}
                </div>
              )}
              {mapsLoadError && (
                <div className="alert alert-warning" style={{ marginBottom: "1rem" }} role="status">
                  Google Maps suggestions are unavailable. The address typed below will be saved as the demised premises.
                </div>
              )}
              {/* 1. Demised Premises */}
              <fieldset id="form-property" className="form-section">
                <legend>Demised Premises</legend>
                <div className="form-grid">
                  <label style={{ gridColumn: "1 / -1" }}>
                    <span className="field-label">{mapsLoadError ? "Property address (manual entry)" : "Search premises address (Google Maps)"}</span>
                    <AddressAutocomplete
                      value={mapsLoadError ? String(form.demised_premises ?? "") : premisesSearchQuery}
                      onChange={setPremisesSearchQuery}
                      onManualChange={(value) => updateFormField("demised_premises", value || null)}
                      onLoadError={() => setMapsLoadError(true)}
                      onStructuredChange={(fields) => {
                        updateFormField("demised_block_building", null);
                        updateFormField("demised_street", fields.street ?? null);
                        updateFormField("demised_unit_level", fields.unitLevel ?? null);
                        updateFormField("demised_city", fields.city ?? null);
                        updateFormField("demised_state", fields.state ?? null);
                        updateFormField("demised_postcode", fields.postcode ?? null);
                        if (fields.full) updateFormField("demised_premises", fields.full);
                        setPremisesSearchQuery("");
                      }}
                      placeholder="Search with Google Maps to auto-fill street, city, state, postcode"
                      fallbackPlaceholder="Enter the full property address"
                    />
                  </label>
                  {(["demised_type", "demised_block_building", "demised_unit_level", "demised_street", "demised_city", "demised_state", "demised_postcode", "demised_premises"] as const).map((key) => (
                    <label key={key}>
                      <span className="field-label">{COLUMN_LABELS[key] ?? key}</span>
                      {TEXTAREA_COLS.has(key) ? (
                        <textarea value={form[key] ?? ""} onChange={(e) => updateFormField(key, e.target.value || null)} />
                      ) : key === "demised_type" ? (
                        <select value={form[key] ?? ""} onChange={(e) => updateFormField(key, e.target.value || null)}>
                          <option value="">Select...</option>
                          <option value="Shop">Shop</option>
                          <option value="Office">Office</option>
                          <option value="Unit">Unit</option>
                          <option value="Land">Land</option>
                          <option value="Warehouse">Warehouse</option>
                          <option value="Other">Other</option>
                        </select>
                      ) : (
                        <input type="text" value={form[key] ?? ""} onChange={(e) => updateFormField(key, e.target.value || null)} />
                      )}
                    </label>
                  ))}
                </div>
              </fieldset>

              {/* 2. Agreement Dates & Type (rendered from FORM_GROUPS, will appear first in the rest) */}
              {FORM_GROUPS.filter((g) => g.label === "Agreement Dates & Type").map((group) => (
                <fieldset id="form-basics" key={group.label} className="form-section">
                  <legend>{group.label}</legend>
                  <div className="form-grid">
                    {group.cols.map((key) => {
                      const isAutoCalc = ["total_receivable", "inland_amt", "agent_amt"].includes(key);
                      return (
                        <label key={key} className={isAutoCalc ? "auto-calc" : undefined}>
                          <span className="field-label">
                            {COLUMN_LABELS[key] ?? key}
                            {(key === "rent_or_sale" || key === "pbb") && <span className="required-mark" aria-hidden="true">*</span>}
                            {isAutoCalc && <span className="auto-tag">auto</span>}
                          </span>
                          {DATE_COLS.has(key) ? (
                            <input type="date" value={form[key] ?? ""} onChange={(e) => updateFormField(key, e.target.value || null)} />
                          ) : key === "year" || key === "month" ? (
                            <input type="number" value={form[key] ?? ""} onChange={(e) => updateFormField(key, e.target.value === "" ? null : Number(e.target.value))} />
                          ) : key === "rent_or_sale" ? (
                            <select required value={form[key] ?? ""} onChange={(e) => updateFormField(key, e.target.value || null)}>
                              <option value="">Select...</option>
                              <option value="Rent">Rent</option>
                              <option value="Sale">Sale</option>
                            </select>
                          ) : key === "listed" ? (
                            <select value={form[key] ?? ""} onChange={(e) => updateFormField(key, e.target.value || null)} disabled={form.pbb === "Yes"}>
                              <option value="">Select...</option>
                              <option value="Yes">Yes</option>
                              <option value="No">No</option>
                            </select>
                          ) : key === "pbb" ? (
                            <select required value={form[key] ?? ""} onChange={(e) => updateFormField(key, e.target.value || null)}>
                              <option value="">Select...</option>
                              <option value="Yes">Yes</option>
                              <option value="No">No</option>
                            </select>
                          ) : (
                            <input type="text" value={form[key] ?? ""} onChange={(e) => updateFormField(key, e.target.value || null)} />
                          )}
                        </label>
                      );
                    })}
                  </div>
                </fieldset>
              ))}

              {/* 3. Landlord / Owner */}
              <fieldset id="form-landlord" className="form-section">
                <legend>Landlord / Owner</legend>
                <div className="form-grid" style={{ marginBottom: "0.75rem" }}>
                  <label>
                    <span className="field-label">Type</span>
                    <select
                      value={String(form.landlord_type ?? "personal")}
                      onChange={(e) => updateFormField("landlord_type", e.target.value || null)}
                    >
                      <option value="personal">Personal</option>
                      <option value="company">Company</option>
                    </select>
                  </label>
                  <label style={{ gridColumn: "1 / -1" }}>
                    <span className="field-label">Select existing landlord</span>
                    <SearchableSelect<LandlordParty>
                      placeholder="Type to search landlord..."
                      emptyLabel="— New / type below —"
                      value={selectedLandlordIdx}
                      disabled={partyOptionsLoading || Boolean(landlordPartyError)}
                      onSelect={(idx, data) => {
                        const replacingExisting = selectedLandlordIdx !== "";
                        setSelectedLandlordIdx(idx);
                        if (idx !== "" && data) applyLandlordParty(data);
                        else if (replacingExisting) clearLandlordParty();
                      }}
                      options={landlordParties.map((p, i) => ({
                        value: String(i),
                        label: `${(isCompanyParty(p.landlord_type) ? p.l_company : p.landlord) || "Unnamed"} (${isCompanyParty(p.landlord_type) ? "Company" : "Personal"})`,
                        data: p,
                      }))}
                    />
                  </label>
                  {partyOptionsLoading && <p className="party-options-status" role="status">Loading existing party choices…</p>}
                  {landlordPartyError && (
                    <div className="party-options-status party-options-error" role="alert">
                      <span>{landlordPartyError}</span>
                      <button type="button" className="btn btn-outline btn-sm" onClick={() => void loadPartyOptions()}>Retry</button>
                    </div>
                  )}
                </div>
                {(form.landlord_type || "personal") === "personal" ? (
                  <div className="form-grid">
                    <label><span className="field-label">Name</span><input type="text" value={form.landlord ?? ""} onChange={(e) => updateFormField("landlord", e.target.value || null)} /></label>
                    <label><span className="field-label">IC</span><input type="text" value={form.landlord_ic ?? ""} onChange={(e) => updateFormField("landlord_ic", e.target.value || null)} /></label>
                  </div>
                ) : (
                  <div className="form-grid">
                    <label><span className="field-label">L. Company</span><input type="text" value={form.l_company ?? ""} onChange={(e) => updateFormField("l_company", e.target.value || null)} /></label>
                    <label><span className="field-label">L. Co No</span><input type="text" value={form.l_co_no ?? ""} onChange={(e) => updateFormField("l_co_no", e.target.value || null)} /></label>
                    <label><span className="field-label">Rep. Name</span><input type="text" value={form.landlord_rep_name ?? ""} onChange={(e) => updateFormField("landlord_rep_name", e.target.value || null)} /></label>
                    <label><span className="field-label">Rep. IC</span><input type="text" value={form.landlord_rep_ic ?? ""} onChange={(e) => updateFormField("landlord_rep_ic", e.target.value || null)} /></label>
                  </div>
                )}
                <div className="form-grid" style={{ marginTop: "0.75rem" }}>
                  <label style={{ gridColumn: "1 / -1" }}>
                    <span className="field-label">Address</span>
                    <textarea
                      rows={3}
                      value={String(form.address ?? "")}
                      onChange={(e) => updateFormField("address", e.target.value || null)}
                      placeholder="Enter landlord address"
                    />
                  </label>
                  <label><span className="field-label">Phone</span><input type="tel" value={form.owner_phone ?? ""} onChange={(e) => updateFormField("owner_phone", e.target.value || null)} /></label>
                  <label><span className="field-label">Email</span><input type="email" value={form.email ?? ""} onChange={(e) => updateFormField("email", e.target.value || null)} /></label>
                  <label><span className="field-label">Owner Bank</span><input type="text" value={form.bank ?? ""} onChange={(e) => updateFormField("bank", e.target.value || null)} /></label>
                  <label><span className="field-label">Owner Account</span><input type="text" value={form.account_no ?? ""} onChange={(e) => updateFormField("account_no", e.target.value || null)} /></label>
                </div>
                <div className="fin-subsection" style={{ marginTop: "0.75rem" }}>
                  <p className="fin-subsection-title">Alternate Owner</p>
                  <div className="form-grid">
                    <label><span className="field-label">Alt. Owner</span><input type="text" value={form.alternate_owner ?? ""} onChange={(e) => updateFormField("alternate_owner", e.target.value || null)} /></label>
                    <label><span className="field-label">Alt. Owner IC</span><input type="text" value={form.alternate_owner_ic ?? ""} onChange={(e) => updateFormField("alternate_owner_ic", e.target.value || null)} /></label>
                    <label><span className="field-label">Alt. Owner Bank</span><input type="text" value={form.a_owner_bank ?? ""} onChange={(e) => updateFormField("a_owner_bank", e.target.value || null)} /></label>
                    <label><span className="field-label">Alt. Owner Account</span><input type="text" value={form.a_owner_bank_ac ?? ""} onChange={(e) => updateFormField("a_owner_bank_ac", e.target.value || null)} /></label>
                  </div>
                </div>
              </fieldset>

              {/* 4. Tenant / Buyer */}
              <fieldset id="form-tenant" className="form-section">
                <legend>Tenant / Buyer</legend>
                <div className="form-grid" style={{ marginBottom: "0.75rem" }}>
                  <label>
                    <span className="field-label">Type</span>
                    <select value={String(form.tenant_type ?? "personal")} onChange={(e) => updateFormField("tenant_type", e.target.value || null)}>
                      <option value="personal">Personal</option>
                      <option value="company">Company</option>
                    </select>
                  </label>
                  <label style={{ gridColumn: "1 / -1" }}>
                    <span className="field-label">Select existing tenant / buyer</span>
                    <SearchableSelect<TenantParty>
                      placeholder="Type to search tenant / buyer..."
                      emptyLabel="— New / type below —"
                      value={selectedTenantIdx}
                      disabled={partyOptionsLoading || Boolean(tenantPartyError)}
                      onSelect={(idx, data) => {
                        const replacingExisting = selectedTenantIdx !== "";
                        setSelectedTenantIdx(idx);
                        if (idx !== "" && data) applyTenantParty(data);
                        else if (replacingExisting) clearTenantParty();
                      }}
                      options={tenantParties.map((p, i) => ({
                        value: String(i),
                        label: `${(isCompanyParty(p.tenant_type) ? p.tenant_company : p.tenant) || "Unnamed"} (${isCompanyParty(p.tenant_type) ? "Company" : "Personal"})`,
                        data: p,
                      }))}
                    />
                  </label>
                  {partyOptionsLoading && <p className="party-options-status" role="status">Loading existing party choices…</p>}
                  {tenantPartyError && (
                    <div className="party-options-status party-options-error" role="alert">
                      <span>{tenantPartyError}</span>
                      <button type="button" className="btn btn-outline btn-sm" onClick={() => void loadPartyOptions()}>Retry</button>
                    </div>
                  )}
                </div>
                {(form.tenant_type || "personal") === "personal" ? (
                  <div className="form-grid">
                    <label><span className="field-label">Name</span><input type="text" value={form.tenant ?? ""} onChange={(e) => updateFormField("tenant", e.target.value || null)} /></label>
                    <label><span className="field-label">IC</span><input type="text" value={form.tenant_ic ?? ""} onChange={(e) => updateFormField("tenant_ic", e.target.value || null)} /></label>
                  </div>
                ) : (
                  <div className="form-grid">
                    <label><span className="field-label">T. Company</span><input type="text" value={form.tenant_company ?? ""} onChange={(e) => updateFormField("tenant_company", e.target.value || null)} /></label>
                    <label><span className="field-label">T. Co No</span><input type="text" value={form.tenant_co_no ?? ""} onChange={(e) => updateFormField("tenant_co_no", e.target.value || null)} /></label>
                    <label><span className="field-label">Rep. Name</span><input type="text" value={form.tenant_rep_name ?? ""} onChange={(e) => updateFormField("tenant_rep_name", e.target.value || null)} /></label>
                    <label><span className="field-label">Rep. IC</span><input type="text" value={form.tenant_rep_ic ?? ""} onChange={(e) => updateFormField("tenant_rep_ic", e.target.value || null)} /></label>
                  </div>
                )}
                <div className="fin-subsection" style={{ marginTop: "1rem" }}>
                  <p className="fin-subsection-title">Personal &amp; Contact Details</p>
                  <div className="form-grid">
                    <label style={{ gridColumn: "1 / -1" }}>
                      <span className="field-label">Address</span>
                      <textarea
                        rows={3}
                        value={String(form.tenant_address ?? "")}
                        onChange={(e) => updateFormField("tenant_address", e.target.value || null)}
                        placeholder="Enter tenant / buyer address"
                      />
                    </label>
                    <label><span className="field-label">Phone</span><input type="tel" value={form.tenant_phone ?? ""} onChange={(e) => updateFormField("tenant_phone", e.target.value || null)} /></label>
                    <label><span className="field-label">Email</span><input type="email" value={form.tenant_email ?? ""} onChange={(e) => updateFormField("tenant_email", e.target.value || null)} /></label>
                    {(["tenant_race", "tenant_nationality", "tenant_job"] as const).map((key) => (
                      <label key={key}>
                        <span className="field-label">{COLUMN_LABELS[key]}</span>
                        <input type="text" value={form[key] ?? ""} onChange={(e) => updateFormField(key, e.target.value || null)} />
                      </label>
                    ))}
                  </div>
                </div>
                <div className="fin-subsection">
                  <p className="fin-subsection-title">Emergency Contact</p>
                  <div className="form-grid">
                    <label><span className="field-label">Emergency Name</span><input type="text" value={form.tenant_emergency_name ?? ""} onChange={(e) => updateFormField("tenant_emergency_name", e.target.value || null)} /></label>
                    <label><span className="field-label">Emergency HP</span><input type="tel" value={form.tenant_emergency_phone ?? ""} onChange={(e) => updateFormField("tenant_emergency_phone", e.target.value || null)} /></label>
                    <label><span className="field-label">Emergency Relationship</span><input type="text" value={form.tenant_emergency_relationship ?? ""} onChange={(e) => updateFormField("tenant_emergency_relationship", e.target.value || null)} /></label>
                  </div>
                </div>
                <div className="fin-subsection">
                  <p className="fin-subsection-title">Tenancy Terms &amp; Payments</p>
                  <div className="form-grid">
                    {(["tenant_duration_months", "tenant_duration_years"] as const).map((key) => (
                      <label key={key} className="auto-calc">
                        <span className="field-label">{COLUMN_LABELS[key]}<span className="auto-tag">auto</span></span>
                        <input
                          type="number"
                          min="0"
                          step="1"
                          value={(key === "tenant_duration_months" ? tenantDuration.months : tenantDuration.years) ?? ""}
                          readOnly
                          aria-readonly="true"
                        />
                      </label>
                    ))}
                    {(["tenant_rental", "tenant_deposit", "tenant_utilities_deposit", "tenant_key_deposit", "tenant_agent_fee", "tenant_stamping_fee", "tenant_booking_fee", "tenant_outstanding"] as const).map((key) => (
                      <label key={key}>
                        <span className="field-label">{COLUMN_LABELS[key]}</span>
                        <input type="number" step="0.01" inputMode="decimal" value={form[key] ?? ""} onChange={(e) => updateFormField(key, e.target.value || null)} />
                      </label>
                    ))}
                  </div>
                </div>
                <div className="fin-subsection">
                  <p className="fin-subsection-title">Utilities &amp; Banking</p>
                  <div className="form-grid">
                    <label><span className="field-label">PBA</span><input type="text" value={form.pba ?? ""} onChange={(e) => updateFormField("pba", e.target.value || null)} /></label>
                    <label><span className="field-label">Meter</span><input type="text" value={form.meter ?? ""} onChange={(e) => updateFormField("meter", e.target.value || null)} /></label>
                    <label><span className="field-label">Tenant Bank</span><input type="text" value={form.tenant_bank ?? ""} onChange={(e) => updateFormField("tenant_bank", e.target.value || null)} /></label>
                    <label><span className="field-label">Tenant Bank No</span><input type="text" value={form.tenant_b_no ?? ""} onChange={(e) => updateFormField("tenant_b_no", e.target.value || null)} /></label>
                  </div>
                </div>
              </fieldset>

              {/* 5. Authorised Person */}
              {FORM_GROUPS.filter((g) => g.label === "Authorised Person").map((group) => (
                <fieldset id="form-authorised" key={group.label} className="form-section">
                  <legend>{group.label}</legend>
                  <div className="form-grid">
                    {group.cols.map((key) => (
                      <label key={key}>
                        <span className="field-label">{COLUMN_LABELS[key] ?? key}</span>
                        {TEXTAREA_COLS.has(key) ? (
                          <textarea value={form[key] ?? ""} onChange={(e) => updateFormField(key, e.target.value || null)} />
                        ) : (
                          <input type="text" value={form[key] ?? ""} onChange={(e) => updateFormField(key, e.target.value || null)} />
                        )}
                      </label>
                    ))}
                  </div>
                </fieldset>
              ))}

              {/* 6. Financials — split into clear sub-sections */}
              <fieldset id="form-financials" className="form-section">
                <legend>Financials</legend>

                {/* Close period */}
                <div className="fin-subsection">
                  <p className="fin-subsection-title">Close Period</p>
                  <div className="form-grid">
                    <label>
                      <span className="field-label">Close Year</span>
                      <input type="number" min="1900" max="2200" value={form.year ?? ""} onChange={(e) => updateFormField("year", e.target.value === "" ? null : Number(e.target.value))} />
                    </label>
                    <label>
                      <span className="field-label">Close Month</span>
                      <input type="number" min="1" max="12" value={form.month ?? ""} onChange={(e) => updateFormField("month", e.target.value === "" ? null : Number(e.target.value))} />
                    </label>
                  </div>
                </div>

                {/* Commission rates */}
                <div className="fin-subsection">
                  <p className="fin-subsection-title">Commission Rates</p>
                  <div className="form-grid">
                    <label className={form.listed !== "Yes" ? "auto-calc" : undefined}>
                      <span className="field-label">Listed %{form.listed !== "Yes" && <span className="auto-tag">N/A</span>}</span>
                      <input type="number" step="0.01" value={form.listed === "Yes" ? (form.listed_pct ?? "") : ""} disabled={form.listed !== "Yes"} onChange={(e) => updateFormField("listed_pct", e.target.value || null)} />
                    </label>
                    <label className={form.pbb === "Yes" ? "auto-calc" : undefined}>
                      <span className="field-label">Inland % (Seller){form.pbb === "Yes" && <span className="auto-tag">PBB</span>}</span>
                      <input type="number" step="0.01" value={form.inland_pct ?? ""} disabled={form.pbb === "Yes"} onChange={(e) => updateFormField("inland_pct", e.target.value || null)} />
                    </label>
                    <label className={form.pbb === "Yes" ? "auto-calc" : undefined}>
                      <span className="field-label">Agent % (Seller){form.pbb === "Yes" && <span className="auto-tag">PBB</span>}</span>
                      <input type="number" step="0.01" value={form.agent_pct ?? ""} disabled={form.pbb === "Yes"} onChange={(e) => updateFormField("agent_pct", e.target.value || null)} />
                    </label>
                    <label className={form.pbb === "Yes" ? "auto-calc" : undefined}>
                      <span className="field-label">Inland % (Buyer){form.pbb === "Yes" && <span className="auto-tag">PBB</span>}</span>
                      <input type="number" step="0.01" value={form.inland_pct_buyer ?? ""} disabled={form.pbb === "Yes"} onChange={(e) => updateFormField("inland_pct_buyer", e.target.value || null)} />
                    </label>
                    <label className={form.pbb === "Yes" ? "auto-calc" : undefined}>
                      <span className="field-label">Agent % (Buyer){form.pbb === "Yes" && <span className="auto-tag">PBB</span>}</span>
                      <input type="number" step="0.01" value={form.agent_pct_buyer ?? ""} disabled={form.pbb === "Yes"} onChange={(e) => updateFormField("agent_pct_buyer", e.target.value || null)} />
                    </label>
                  </div>
                </div>

                {/* Seller / Landlord side */}
                <div className="fin-subsection">
                  <p className="fin-subsection-title">Seller / Landlord</p>
                  <div className="form-grid">
                    <label>
                      <span className="field-label">Seller Closed Amount</span>
                      <input type="number" step="0.01" value={form.seller_closed_amount ?? ""} onChange={(e) => updateFormField("seller_closed_amount", e.target.value || null)} />
                    </label>
                    <label>
                      <span className="field-label">{form.rent_or_sale === "Rent" ? "Seller Month" : "Seller %"}</span>
                      <input type="number" step="0.01" value={form.seller_pct ?? ""} onChange={(e) => updateFormField("seller_pct", e.target.value || null)} placeholder={form.rent_or_sale === "Rent" ? "e.g. 1, 2" : "e.g. 3.5"} />
                    </label>
                    <label>
                      <span className="field-label">Seller Adjustment</span>
                      <input type="number" step="0.01" value={form.seller_adjustment ?? ""} onChange={(e) => updateFormField("seller_adjustment", e.target.value || null)} placeholder="e.g. -500 to deduct" />
                    </label>
                    <label className="auto-calc">
                      <span className="field-label">Seller/Landlord Receivable <span className="auto-tag">auto</span></span>
                      <input type="number" step="0.01" value={
                        (() => {
                          const isRent = String(form.rent_or_sale ?? "").toLowerCase() === "rent";
                          const sellerClosed = Number(form.seller_closed_amount) || 0;
                          const sellerPctVal = Number(form.seller_pct) || 0;
                          const sellerAdj = Number(form.seller_adjustment) || 0;
                          const rawOwnerCom = isRent
                            ? +(sellerClosed * sellerPctVal + sellerAdj).toFixed(2)
                            : +(sellerClosed * sellerPctVal / 100 + sellerAdj).toFixed(2);
                          const ownerCom = form.pbb === "Yes" ? rawOwnerCom : +(rawOwnerCom * 0.9).toFixed(2);
                          return ownerCom || "";
                        })()
                      } readOnly tabIndex={-1} />
                    </label>
                    <label className="auto-calc">
                      <span className="field-label">Listed Commission <span className="auto-tag">auto</span></span>
                      <input type="number" step="0.01" value={
                        (() => {
                          const isRent = String(form.rent_or_sale ?? "").toLowerCase() === "rent";
                          const sellerClosed = Number(form.seller_closed_amount) || 0;
                          const sellerPctVal = Number(form.seller_pct) || 0;
                          const sellerAdj = Number(form.seller_adjustment) || 0;
                          const listedPct = (form.listed === "Yes" && form.listed_pct != null && form.listed_pct !== "") ? (Number(form.listed_pct) || 0) : 0;
                          const rawOwnerCom = isRent
                            ? +(sellerClosed * sellerPctVal + sellerAdj).toFixed(2)
                            : +(sellerClosed * sellerPctVal / 100 + sellerAdj).toFixed(2);
                          return +(rawOwnerCom * listedPct / 100).toFixed(2) || "";
                        })()
                      } readOnly tabIndex={-1} />
                    </label>
                    <label className="auto-calc">
                      <span className="field-label">Inland Commission (Seller) <span className="auto-tag">auto</span></span>
                      <input type="number" step="0.01" value={
                        (() => {
                          const isRent = String(form.rent_or_sale ?? "").toLowerCase() === "rent";
                          const sellerClosed = Number(form.seller_closed_amount) || 0;
                          const sellerPctVal = Number(form.seller_pct) || 0;
                          const sellerAdj = Number(form.seller_adjustment) || 0;
                          const inlandPct = Number(form.inland_pct) || 0;
                          const rawOwnerCom = isRent
                            ? +(sellerClosed * sellerPctVal + sellerAdj).toFixed(2)
                            : +(sellerClosed * sellerPctVal / 100 + sellerAdj).toFixed(2);
                          const ownerCom = form.pbb === "Yes" ? rawOwnerCom : +(rawOwnerCom * 0.9).toFixed(2);
                          return +(ownerCom * inlandPct / 100).toFixed(2) || "";
                        })()
                      } readOnly tabIndex={-1} />
                    </label>
                    <label className="auto-calc">
                      <span className="field-label">Agent Commission (Seller) <span className="auto-tag">auto</span></span>
                      <input type="number" step="0.01" value={
                        (() => {
                          const isRent = String(form.rent_or_sale ?? "").toLowerCase() === "rent";
                          const sellerClosed = Number(form.seller_closed_amount) || 0;
                          const sellerPctVal = Number(form.seller_pct) || 0;
                          const sellerAdj = Number(form.seller_adjustment) || 0;
                          const agentPct = Number(form.agent_pct) || 0;
                          const listedPct = (form.listed === "Yes" && form.listed_pct != null && form.listed_pct !== "") ? (Number(form.listed_pct) || 0) : 0;
                          const rawOwnerCom = isRent
                            ? +(sellerClosed * sellerPctVal + sellerAdj).toFixed(2)
                            : +(sellerClosed * sellerPctVal / 100 + sellerAdj).toFixed(2);
                          const listedCom = +(rawOwnerCom * listedPct / 100).toFixed(2);
                          const ownerCom = form.pbb === "Yes" ? rawOwnerCom : +(rawOwnerCom * 0.9).toFixed(2);
                          return +(ownerCom * agentPct / 100 + listedCom).toFixed(2) || "";
                        })()
                      } readOnly tabIndex={-1} />
                    </label>
                  </div>
                </div>

                {/* Tenant / Buyer side */}
                <div className="fin-subsection">
                  <p className="fin-subsection-title">Tenant / Buyer</p>
                  <div className="form-grid">
                    <label>
                      <span className="field-label">Buyer Closed Amount</span>
                      <input type="number" step="0.01" value={form.buyer_closed_amount ?? ""} onChange={(e) => updateFormField("buyer_closed_amount", e.target.value || null)} />
                    </label>
                    <label>
                      <span className="field-label">{form.rent_or_sale === "Rent" ? "Buyer Month" : "Buyer %"}</span>
                      <input type="number" step="0.01" value={form.buyer_pct ?? ""} onChange={(e) => updateFormField("buyer_pct", e.target.value || null)} placeholder={form.rent_or_sale === "Rent" ? "e.g. 1, 2" : "e.g. 3.5"} />
                    </label>
                    <label>
                      <span className="field-label">Buyer Adjustment</span>
                      <input type="number" step="0.01" value={form.buyer_adjustment ?? ""} onChange={(e) => updateFormField("buyer_adjustment", e.target.value || null)} placeholder="e.g. -500 to deduct" />
                    </label>
                    <label className="auto-calc">
                      <span className="field-label">Tenant/Buyer Receivable <span className="auto-tag">auto</span></span>
                      <input type="number" step="0.01" value={
                        (() => {
                          const isRent = String(form.rent_or_sale ?? "").toLowerCase() === "rent";
                          const buyerClosed = Number(form.buyer_closed_amount) || 0;
                          const buyerPctVal = Number(form.buyer_pct) || 0;
                          const buyerAdj = Number(form.buyer_adjustment) || 0;
                          return isRent
                            ? +(buyerClosed * buyerPctVal + buyerAdj).toFixed(2) || ""
                            : +(buyerClosed * buyerPctVal / 100 + buyerAdj).toFixed(2) || "";
                        })()
                      } readOnly tabIndex={-1} />
                    </label>
                    <label className="auto-calc">
                      <span className="field-label">Inland Commission (Buyer) <span className="auto-tag">auto</span></span>
                      <input type="number" step="0.01" value={
                        (() => {
                          const isRent = String(form.rent_or_sale ?? "").toLowerCase() === "rent";
                          const buyerClosed = Number(form.buyer_closed_amount) || 0;
                          const buyerPctVal = Number(form.buyer_pct) || 0;
                          const buyerAdj = Number(form.buyer_adjustment) || 0;
                          const inlandPctBuyer = Number(form.inland_pct_buyer) || 0;
                          const tenantComm = isRent
                            ? +(buyerClosed * buyerPctVal + buyerAdj).toFixed(2)
                            : +(buyerClosed * buyerPctVal / 100 + buyerAdj).toFixed(2);
                          return +(tenantComm * inlandPctBuyer / 100).toFixed(2) || "";
                        })()
                      } readOnly tabIndex={-1} />
                    </label>
                    <label className="auto-calc">
                      <span className="field-label">Agent Commission (Buyer) <span className="auto-tag">auto</span></span>
                      <input type="number" step="0.01" value={
                        (() => {
                          const isRent = String(form.rent_or_sale ?? "").toLowerCase() === "rent";
                          const buyerClosed = Number(form.buyer_closed_amount) || 0;
                          const buyerPctVal = Number(form.buyer_pct) || 0;
                          const buyerAdj = Number(form.buyer_adjustment) || 0;
                          const agentPctBuyer = Number(form.agent_pct_buyer) || 0;
                          const tenantComm = isRent
                            ? +(buyerClosed * buyerPctVal + buyerAdj).toFixed(2)
                            : +(buyerClosed * buyerPctVal / 100 + buyerAdj).toFixed(2);
                          return +(tenantComm * agentPctBuyer / 100).toFixed(2) || "";
                        })()
                      } readOnly tabIndex={-1} />
                    </label>
                  </div>
                </div>

                {/* Totals */}
                <div className="fin-subsection fin-totals">
                  <p className="fin-subsection-title">Totals</p>
                  <div className="form-grid">
                  {(() => {
                    const s = Number(form.seller_closed_amount) || 0;
                    const b = Number(form.buyer_closed_amount) || 0;
                    const hasS = s !== 0;
                    const hasB = b !== 0;
                    const closedAmt = hasS && hasB ? (s + b) / 2 : hasS ? s : hasB ? b : 0;
                    return (
                      <label className="auto-calc">
                        <span className="field-label">
                          Closed Amount <span className="auto-tag">auto</span>
                        </span>
                        <input
                          type="number"
                          step="0.01"
                          value={closedAmt || ""}
                          readOnly
                          tabIndex={-1}
                        />
                      </label>
                    );
                  })()}
                  {(() => {
                    const isRent = String(form.rent_or_sale ?? "").toLowerCase() === "rent";
                    const sellerClosed = Number(form.seller_closed_amount) || 0;
                    const sellerPctVal = Number(form.seller_pct) || 0;
                    const buyerClosed = Number(form.buyer_closed_amount) || 0;
                    const buyerPctVal = Number(form.buyer_pct) || 0;
                    const inlandPct = Number(form.inland_pct) || 0;
                    const agentPct = Number(form.agent_pct) || 0;
                    const inlandPctBuyer = Number(form.inland_pct_buyer) || 0;
                    const agentPctBuyer = Number(form.agent_pct_buyer) || 0;
                    const listedPct = (form.listed === "Yes" && form.listed_pct != null && form.listed_pct !== "") ? (Number(form.listed_pct) || 0) : 0;

                    const sellerAdj2 = Number(form.seller_adjustment) || 0;
                    const rawOwnerCom = isRent
                      ? +(sellerClosed * sellerPctVal + sellerAdj2).toFixed(2)
                      : +(sellerClosed * sellerPctVal / 100 + sellerAdj2).toFixed(2);
                    const ownerCom = form.pbb === "Yes" ? rawOwnerCom : +(rawOwnerCom * 0.9).toFixed(2);
                    const listedCom = +(rawOwnerCom * listedPct / 100).toFixed(2);

                    const buyerAdj2 = Number(form.buyer_adjustment) || 0;
                    const tenantComm = isRent
                      ? +(buyerClosed * buyerPctVal + buyerAdj2).toFixed(2)
                      : +(buyerClosed * buyerPctVal / 100 + buyerAdj2).toFixed(2);

                    const sellerInland = +(ownerCom * inlandPct / 100).toFixed(2);
                    const sellerAgent = +(ownerCom * agentPct / 100 + listedCom).toFixed(2);
                    const buyerInland = +(tenantComm * inlandPctBuyer / 100).toFixed(2);
                    const buyerAgent = +(tenantComm * agentPctBuyer / 100).toFixed(2);

                    const totalInland = +(sellerInland + buyerInland).toFixed(2);
                    const totalAgent = +(sellerAgent + buyerAgent).toFixed(2);
                    const totalRec = +(ownerCom + listedCom + tenantComm).toFixed(2);

                    return (
                      <>
                        <label className="auto-calc">
                          <span className="field-label">Inland Commission <span className="auto-tag">auto</span></span>
                          <input type="number" step="0.01" value={totalInland || ""} readOnly tabIndex={-1} />
                        </label>
                        <label className="auto-calc">
                          <span className="field-label">Agent Commission <span className="auto-tag">auto</span></span>
                          <input type="number" step="0.01" value={totalAgent || ""} readOnly tabIndex={-1} />
                        </label>
                        <label className="auto-calc">
                          <span className="field-label">Total Receivable <span className="auto-tag">auto</span></span>
                          <input type="number" step="0.01" value={totalRec || ""} readOnly tabIndex={-1} />
                        </label>
                      </>
                    );
                  })()}
                  </div>
                </div>
              </fieldset>

            </div>
            <div className="modal-actions">
              {formError && (
                <div className="modal-footer-error alert alert-error" role="status" aria-live="polite">
                  {formError}
                </div>
              )}
              <div className="modal-actions-buttons">
                <button type="button" className="btn btn-ghost" onClick={requestCloseModal} disabled={saving}>Cancel</button>
                <button type="submit" className="btn btn-primary" disabled={saving}>
                  {saving
                    ? modal === "add" ? "Creating…" : "Saving…"
                    : modal === "add" ? "Create agreement" : "Save changes"}
                </button>
              </div>
            </div>
          </form>
        </div>
      )}

      {generateAgreement && (
        <GenerateDocumentModal
          agreement={generateAgreement}
          onClose={closeDocumentGenerator}
          onGenerated={documentGenerated}
          onManageTemplates={manageDocumentTemplates}
        />
      )}

      <ConfirmationDialog
        open={confirmDeleteView != null}
        kicker="Saved layout"
        title={confirmDeleteView ? `Delete “${confirmDeleteView.name}”?` : "Delete saved layout?"}
        description="This removes the saved column arrangement. Agreement data is not affected."
        confirmLabel={deletingViewId != null ? "Deleting…" : "Delete layout"}
        danger
        busy={deletingViewId != null}
        onCancel={() => setConfirmDeleteView(null)}
        onConfirm={() => { if (confirmDeleteView) void handleDeleteView(confirmDeleteView.id); }}
      />

      <ConfirmationDialog
        open={confirmDiscard}
        kicker="Unsaved changes"
        title="Leave this agreement?"
        description="Your changes have not been saved and will be lost."
        cancelLabel="Keep editing"
        confirmLabel="Discard changes"
        danger
        onCancel={() => setConfirmDiscard(false)}
        onConfirm={closeModal}
      />

      <ConfirmationDialog
        open={Boolean(confirmDelete)}
        kicker="Permanent action"
        title={confirmDelete ? `Delete agreement #${confirmDelete.id}?` : "Delete agreement?"}
        description={confirmDelete?.demised_premises
          ? `This removes the agreement for ${confirmDelete.demised_premises}. This cannot be undone.`
          : "This agreement will be removed from the workspace. This cannot be undone."}
        confirmLabel={deletingId != null ? "Deleting…" : "Delete agreement"}
        danger
        busy={deletingId != null}
        onCancel={() => setConfirmDelete(null)}
        onConfirm={() => { if (confirmDelete) void remove(confirmDelete.id); }}
      />
    </div>
  );
}
