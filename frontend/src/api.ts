import type { Agreement, AgreementCreate, AgreementUpdate, DashboardStats, LandlordParty, TenantParty } from "./types";

const API = "/api";
export const AUTH_EXPIRED_EVENT = "agreement-dashboard:auth-expired";

export class SessionChangedError extends Error {
  constructor() {
    super("The signed-in account changed while this request was in progress.");
    this.name = "SessionChangedError";
  }
}

export function isSessionChangedError(error: unknown): error is SessionChangedError {
  return error instanceof SessionChangedError;
}

// ── Token storage ─────────────────────────────────────────────────────────────

export function getToken(): string | null {
  return localStorage.getItem("auth_token");
}

export function setToken(token: string) {
  localStorage.setItem("auth_token", token);
}

export function clearToken() {
  localStorage.removeItem("auth_token");
  localStorage.removeItem("auth_user");
}

function assertRequestSessionIsCurrent(token: string | null) {
  if (getToken() !== token) throw new SessionChangedError();
}

function expireTokenIfCurrent(token: string | null) {
  if (!token || getToken() !== token) return;
  clearToken();
  window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
}

// ── Base request (injects Bearer token) ──────────────────────────────────────

type ApiRequestInit = RequestInit & { auth?: boolean };

async function request<T>(path: string, options?: ApiRequestInit): Promise<T> {
  const token = getToken();
  const { auth = true, ...fetchOptions } = options ?? {};
  const isFormData = typeof FormData !== "undefined" && fetchOptions.body instanceof FormData;
  const res = await fetch(`${API}${path}`, {
    ...fetchOptions,
    headers: {
      Accept: "application/json",
      ...(fetchOptions.body && !isFormData ? { "Content-Type": "application/json" } : {}),
      ...(auth && token ? { Authorization: `Bearer ${token}` } : {}),
      ...fetchOptions.headers,
    },
  });
  assertRequestSessionIsCurrent(token);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    assertRequestSessionIsCurrent(token);
    if (auth && res.status === 401) expireTokenIfCurrent(token);
    const detail = err?.detail;
    const message = typeof detail === "string"
      ? detail
      : Array.isArray(detail)
        ? detail.map((item) => item?.msg ?? String(item)).join(", ")
        : res.statusText || `Request failed (${res.status})`;
    throw new Error(message);
  }
  if (res.status === 204) return undefined as unknown as T;
  const data = await res.json();
  assertRequestSessionIsCurrent(token);
  return data;
}

async function downloadRequest(path: string, options?: RequestInit): Promise<void> {
  const token = getToken();
  const res = await fetch(`${API}${path}`, {
    ...options,
    headers: {
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...options?.headers,
    },
  });
  assertRequestSessionIsCurrent(token);
  if (!res.ok) {
    if (res.status === 401) expireTokenIfCurrent(token);
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    assertRequestSessionIsCurrent(token);
    throw new Error(typeof err?.detail === "string" ? err.detail : res.statusText || "Download failed");
  }
  const blob = await res.blob();
  assertRequestSessionIsCurrent(token);
  const href = URL.createObjectURL(blob);
  const link = document.createElement("a");
  const disposition = res.headers.get("Content-Disposition") ?? "";
  const fileName = disposition.match(/filename="?([^";]+)"?/i)?.[1] ?? "document.docx";
  link.href = href;
  link.download = fileName;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(href);
}

// ── Auth ──────────────────────────────────────────────────────────────────────

export interface AuthUser {
  user_id: number;
  email: string;
}

export interface UserPrefs {
  column_order: string[] | null;
  visible_cols: string[] | null;
  col_widths: Record<string, number> | null;
  room_options: string[] | null;
}

export async function login(email: string, password: string): Promise<AuthUser> {
  const data = await request<{ access_token: string; user_id: number; email: string }>(
    "/auth/login",
    { method: "POST", body: JSON.stringify({ email, password }), auth: false }
  );
  setToken(data.access_token);
  const user: AuthUser = { user_id: data.user_id, email: data.email };
  localStorage.setItem("auth_user", JSON.stringify(user));
  return user;
}

export async function register(email: string, password: string): Promise<AuthUser> {
  const data = await request<{ access_token: string; user_id: number; email: string }>(
    "/auth/register",
    { method: "POST", body: JSON.stringify({ email, password }), auth: false }
  );
  setToken(data.access_token);
  const user: AuthUser = { user_id: data.user_id, email: data.email };
  localStorage.setItem("auth_user", JSON.stringify(user));
  return user;
}

export async function fetchMe(): Promise<AuthUser> {
  const data = await request<{ id: number; email: string }>("/auth/me");
  const user: AuthUser = { user_id: data.id, email: data.email };
  localStorage.setItem("auth_user", JSON.stringify(user));
  return user;
}

export function getCachedUser(): AuthUser | null {
  try {
    const raw = localStorage.getItem("auth_user");
    return raw ? (JSON.parse(raw) as AuthUser) : null;
  } catch {
    return null;
  }
}

export async function getPrefs(): Promise<UserPrefs> {
  return request<UserPrefs>("/me/prefs");
}

export async function savePrefs(prefs: Partial<UserPrefs>): Promise<void> {
  await request("/me/prefs", {
    method: "PUT",
    body: JSON.stringify(prefs),
  });
}

// ── Saved Column Views ───────────────────────────────────────────────────────

export interface ColumnView {
  id: number;
  name: string;
  column_order: string[] | null;
  visible_cols: string[] | null;
  col_widths: Record<string, number> | null;
}

export async function listViews(): Promise<ColumnView[]> {
  return request<ColumnView[]>("/me/views");
}

export async function createView(data: { name: string; column_order: string[]; visible_cols: string[]; col_widths: Record<string, number> }): Promise<ColumnView> {
  return request<ColumnView>("/me/views", { method: "POST", body: JSON.stringify(data) });
}

export async function deleteView(id: number): Promise<void> {
  await request(`/me/views/${id}`, { method: "DELETE" });
}

// ── Word document templates ─────────────────────────────────────────────────

export interface DocumentTemplate {
  id: number;
  name: string;
  category: string;
  file_name: string;
  file_kind: "docx" | "pdf";
  file_size: number;
  placeholders: string[];
  custom_placeholders: string[];
  generatable: boolean;
  created_at: string;
  updated_at: string;
}

export interface TemplateImportResult {
  templates: DocumentTemplate[];
  skipped: Array<{ file_name: string; reason: string }>;
  repairs?: Array<{ file_name: string; changes: string[] }>;
}

export interface MergeFieldDefinition {
  key: string;
  label: string;
  group: string;
  description: string;
}

export async function listDocumentTemplates(): Promise<DocumentTemplate[]> {
  return request<DocumentTemplate[]>("/document-templates");
}

export async function listMergeFields(): Promise<MergeFieldDefinition[]> {
  return request<MergeFieldDefinition[]>("/document-templates/fields");
}

export async function uploadDocumentTemplate(name: string, file: File): Promise<DocumentTemplate> {
  const body = new FormData();
  body.append("name", name);
  body.append("file", file);
  return request<DocumentTemplate>("/document-templates", { method: "POST", body });
}

export async function importDocumentTemplates(name: string, file: File, category = ""): Promise<TemplateImportResult> {
  const body = new FormData();
  body.append("name", name);
  if (category.trim()) body.append("category", category.trim());
  body.append("file", file);
  return request<TemplateImportResult>("/document-templates/import", { method: "POST", body });
}

export async function deleteDocumentTemplate(id: number): Promise<void> {
  await request(`/document-templates/${id}`, { method: "DELETE" });
}

export async function downloadDocumentTemplate(id: number): Promise<void> {
  await downloadRequest(`/document-templates/${id}/download`);
}

export async function generateAgreementDocument(
  agreementId: number,
  templateId: number,
  customFields: Record<string, string>,
): Promise<void> {
  await downloadRequest(`/agreements/${agreementId}/documents/${templateId}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ custom_fields: customFields }),
  });
}

// ── Agreements ────────────────────────────────────────────────────────────────

export interface ListFilters {
  search?: string;
  year?: number | null;
  month?: number | null;
  rentOrSale?: string | null;
  colFilters?: Record<string, string[]>;
}

function filterApiColumn(column: string) {
  if (column === "landlord") return "landlord_display";
  if (column === "tenant") return "tenant_display";
  return column;
}

function _appendColFilters(params: URLSearchParams, colFilters?: Record<string, string[]>) {
  if (!colFilters) return;
  for (const [col, vals] of Object.entries(colFilters)) {
    if (vals.length > 0) params.set(`cf_${filterApiColumn(col)}`, JSON.stringify(vals));
  }
}

export async function getColumnValues(column: string): Promise<string[]> {
  return request<string[]>(`/agreements/column-values/${encodeURIComponent(filterApiColumn(column))}`);
}

export async function listAgreements(
  skip = 0,
  limit = 50,
  search?: string,
  sortBy = "id",
  sortDir: "asc" | "desc" = "desc",
  filters?: ListFilters,
): Promise<Agreement[]> {
  const params = new URLSearchParams({
    skip: String(skip),
    limit: String(limit),
    sort_by: sortBy,
    sort_dir: sortDir,
  });
  if (search?.trim()) params.set("search", search.trim());
  if (filters?.year != null) params.set("year", String(filters.year));
  if (filters?.month != null) params.set("month", String(filters.month));
  if (filters?.rentOrSale != null && filters.rentOrSale !== "") params.set("rent_or_sale", filters.rentOrSale);
  _appendColFilters(params, filters?.colFilters);
  return request<Agreement[]>(`/agreements?${params}`);
}

export async function getAgreementsCount(search?: string, filters?: ListFilters): Promise<number> {
  const params = new URLSearchParams();
  if (search?.trim()) params.set("search", search.trim());
  if (filters?.year != null) params.set("year", String(filters.year));
  if (filters?.month != null) params.set("month", String(filters.month));
  if (filters?.rentOrSale != null && filters.rentOrSale !== "") params.set("rent_or_sale", filters.rentOrSale);
  _appendColFilters(params, filters?.colFilters);
  const qs = params.toString();
  const data = await request<{ count: number }>(`/agreements/count${qs ? `?${qs}` : ""}`);
  return data.count;
}

export async function getStats(filters?: ListFilters): Promise<DashboardStats> {
  const params = new URLSearchParams();
  if (filters?.search?.trim()) params.set("search", filters.search.trim());
  if (filters?.year != null) params.set("year", String(filters.year));
  if (filters?.month != null) params.set("month", String(filters.month));
  if (filters?.rentOrSale != null && filters.rentOrSale !== "") params.set("rent_or_sale", filters.rentOrSale);
  _appendColFilters(params, filters?.colFilters);
  const qs = params.toString();
  return request<DashboardStats>(`/agreements/stats${qs ? `?${qs}` : ""}`);
}

export interface MonthBreakdownRow {
  year: number;
  month: number;
  count: number;
  total_receivable: number;
  seller_closed: number;
  buyer_closed: number;
  inland_amt: number;
  agent_amt: number;
  owner_com: number;
  tenant_comm: number;
}

export async function getReportByMonth(year?: number): Promise<MonthBreakdownRow[]> {
  const params = year != null ? `?year=${year}` : "";
  return request<MonthBreakdownRow[]>(`/reports/by-month${params}`);
}


export async function getLandlordParties(): Promise<LandlordParty[]> {
  return request<LandlordParty[]>("/parties/landlords");
}

export async function getTenantParties(): Promise<TenantParty[]> {
  return request<TenantParty[]>("/parties/tenants");
}

export async function getAgreement(id: number): Promise<Agreement> {
  return request<Agreement>(`/agreements/${id}`);
}

export async function createAgreement(data: AgreementCreate): Promise<Agreement> {
  return request<Agreement>("/agreements", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export async function updateAgreement(id: number, data: AgreementUpdate): Promise<Agreement> {
  return request<Agreement>(`/agreements/${id}`, {
    method: "PATCH",
    body: JSON.stringify(data),
  });
}

export async function deleteAgreement(id: number): Promise<void> {
  await request(`/agreements/${id}`, { method: "DELETE" });
}

function getExportPath(search?: string, filters?: ListFilters): string {
  const params = new URLSearchParams();
  if (search?.trim()) params.set("search", search.trim());
  if (filters?.year != null) params.set("year", String(filters.year));
  if (filters?.month != null) params.set("month", String(filters.month));
  if (filters?.rentOrSale != null && filters.rentOrSale !== "") params.set("rent_or_sale", filters.rentOrSale);
  _appendColFilters(params, filters?.colFilters);
  const qs = params.toString();
  return `${API}/agreements/export${qs ? `?${qs}` : ""}`;
}

export async function exportAgreements(search?: string, filters?: ListFilters): Promise<void> {
  const token = getToken();
  const res = await fetch(getExportPath(search, filters), {
    headers: {
      Accept: "text/csv",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
  });

  assertRequestSessionIsCurrent(token);
  if (!res.ok) {
    if (res.status === 401) expireTokenIfCurrent(token);
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    assertRequestSessionIsCurrent(token);
    throw new Error(typeof err?.detail === "string" ? err.detail : res.statusText || "Export failed");
  }

  const blob = await res.blob();
  assertRequestSessionIsCurrent(token);
  const href = URL.createObjectURL(blob);
  const link = document.createElement("a");
  const disposition = res.headers.get("Content-Disposition") ?? "";
  const fileName = disposition.match(/filename="?([^";]+)"?/i)?.[1]
    ?? `agreements-${new Date().toISOString().slice(0, 10)}.csv`;
  link.href = href;
  link.download = fileName;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(href);
}

export interface TemplateAudit {
  identity_warnings?: Array<{ field: string; suggestion: string; reason: string }>;
  status: "mapped" | "needs_review" | "blocked";
  placeholders?: string[];
  custom_fields?: string[];
  malformed_tags?: Array<{ block_id: string; text: string }>;
  missing_values?: string[];
  occurrences?: Record<string, string[]>;
  no_fields?: boolean;
  agreement_id?: number | null;
  error?: string;
}
export interface TemplateAuditRow extends TemplateAudit { id: number; name: string; file_name: string }
export interface TemplateBlock { id: string; part: string; text: string }
export interface TemplateEditorData {
  template: DocumentTemplate;
  revision: string;
  blocks: TemplateBlock[];
  audit: TemplateAudit;
  values: Record<string, string> | null;
}
export function auditDocumentTemplates(agreementId?: number) {
  return request<{ templates: TemplateAuditRow[]; agreement_id: number | null }>(`/document-templates/audit${agreementId ? `?agreement_id=${agreementId}` : ""}`);
}
export function getTemplateEditor(id: number, agreementId?: number) {
  return request<TemplateEditorData>(`/document-templates/${id}/editor${agreementId ? `?agreement_id=${agreementId}` : ""}`);
}
export function saveTemplateEditor(id: number, name: string, revision: string, changes: Record<string, string>, category?: string) {
  return request<TemplateEditorData>(`/document-templates/${id}/editor`, {
    method: "PATCH", body: JSON.stringify({ name, revision, changes, ...(category !== undefined ? { category } : {}) }),
  });
}


export async function getTemplatePreview(id: number, revision: string, changes: Record<string, string>, agreementId?: number, useSample = false): Promise<Blob> {
  const token = getToken();
  const response = await fetch(`${API}/document-templates/${id}/preview`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    body: JSON.stringify({ revision, changes, agreement_id: agreementId ?? null, use_sample: useSample }),
  });
  assertRequestSessionIsCurrent(token);
  if (!response.ok) {
    if (response.status === 401) expireTokenIfCurrent(token);
    const error = await response.json().catch(() => ({}));
    throw new Error(typeof error.detail === "string" ? error.detail : "Could not load document preview. Try again.");
  }
  const blob = await response.blob();
  assertRequestSessionIsCurrent(token);
  return blob;
}
