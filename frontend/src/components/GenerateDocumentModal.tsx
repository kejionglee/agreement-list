import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { generateAgreementDocument, getTemplateEditor, listDocumentTemplates } from "../api";
import type { DocumentTemplate, TemplateAudit } from "../api";
import type { Agreement } from "../types";
import { ConfirmationDialog } from "./ConfirmationDialog";
import { useModalDialog } from "./modalA11y";

function IconClose() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
      <path d="M18 6 6 18M6 6l12 12" />
    </svg>
  );
}

function IconDocument() {
  return (
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
      <path d="M14 2v6h6M8 13h8M8 17h6" />
    </svg>
  );
}

function agreementParty(agreement: Agreement, party: "landlord" | "tenant") {
  if (party === "landlord") {
    return String(agreement.landlord_type ?? "").toLowerCase() === "company"
      ? agreement.l_company || agreement.landlord || "Landlord not recorded"
      : agreement.landlord || agreement.l_company || "Landlord not recorded";
  }
  return String(agreement.tenant_type ?? "").toLowerCase() === "company"
    ? agreement.tenant_company || agreement.tenant || "Tenant not recorded"
    : agreement.tenant || agreement.tenant_company || "Tenant not recorded";
}

function fieldLabel(key: string) {
  return key.replace(/_/g, " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
}

interface GenerateDocumentModalProps {
  agreement: Agreement;
  onClose: () => void;
  onGenerated: (templateName: string) => void;
  onManageTemplates: () => void;
}

export function GenerateDocumentModal({ agreement, onClose, onGenerated, onManageTemplates }: GenerateDocumentModalProps) {
  const [templates, setTemplates] = useState<DocumentTemplate[]>([]);
  const [templateId, setTemplateId] = useState<number | "">("");
  const [templateDrafts, setTemplateDrafts] = useState<Record<number, Record<string, string>>>({});
  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [fieldAudit, setFieldAudit] = useState<TemplateAudit | null>(null);
  const [checkingFields, setCheckingFields] = useState(false);
  const [fieldAuditError, setFieldAuditError] = useState("");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [generateError, setGenerateError] = useState<string | null>(null);
  const [pendingCloseAction, setPendingCloseAction] = useState<"close" | "manage" | null>(null);
  const overlayRef = useRef<HTMLDivElement | null>(null);
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const selectRef = useRef<HTMLSelectElement | null>(null);

  const selectedTemplate = useMemo(
    () => templates.find((template) => template.id === templateId) ?? null,
    [templateId, templates],
  );

  const customFields = templateId === "" ? {} : (templateDrafts[templateId] ?? {});
  const hasCustomDrafts = useMemo(
    () => Object.values(templateDrafts).some((draft) => Object.values(draft).some((value) => value.trim() !== "")),
    [templateDrafts],
  );

  const loadTemplates = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const rows = await listDocumentTemplates();
      const readyRows = rows.filter((template) => template.generatable);
      setTemplates(readyRows);
      setTemplateId((current) => readyRows.some((template) => template.id === current)
        ? current
        : (readyRows[0]?.id ?? ""));
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : "Could not load templates");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void loadTemplates(); }, [loadTemplates]);
  useEffect(() => {
    let cancelled = false;
    setFieldAudit(null); setFieldAuditError("");
    if (!templateId) { setCheckingFields(false); return; }
    setCheckingFields(true);
    getTemplateEditor(templateId, agreement.id).then(result => {
      if (!cancelled) setFieldAudit(result.audit);
    }).catch(error => { if (!cancelled) setFieldAuditError(error instanceof Error ? error.message : "Field check failed"); })
      .finally(() => { if (!cancelled) setCheckingFields(false); });
    return () => { cancelled = true; };
  }, [templateId, agreement.id]);

  useEffect(() => {
    if (!hasCustomDrafts) return;
    const warnBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", warnBeforeUnload);
    return () => window.removeEventListener("beforeunload", warnBeforeUnload);
  }, [hasCustomDrafts]);

  useEffect(() => {
    if (!selectedTemplate) return;
    const keys = selectedTemplate?.custom_placeholders ?? [];
    setTemplateDrafts((current) => ({
      ...current,
      [selectedTemplate.id]: Object.fromEntries(
        keys.map((key) => [key, current[selectedTemplate.id]?.[key] ?? ""]),
      ),
    }));
  }, [selectedTemplate]);

  const completeCloseAction = useCallback((action: "close" | "manage") => {
    setPendingCloseAction(null);
    if (action === "manage") onManageTemplates();
    else onClose();
  }, [onClose, onManageTemplates]);

  const requestClose = useCallback((action: "close" | "manage" = "close") => {
    if (generating) return;
    if (hasCustomDrafts) setPendingCloseAction(action);
    else completeCloseAction(action);
  }, [completeCloseAction, generating, hasCustomDrafts]);

  useModalDialog({
    open: true,
    overlayRef,
    dialogRef,
    onRequestClose: () => requestClose("close"),
    initialFocusRef: selectRef,
    closeOnEscape: !generating && pendingCloseAction == null,
  });

  const generate = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!selectedTemplate || generating || checkingFields) return;
    setGenerating(true);
    setGenerateError(null);
    try {
      await generateAgreementDocument(agreement.id, selectedTemplate.id, customFields);
      onGenerated(selectedTemplate.name);
      onClose();
    } catch (generateError) {
      setGenerateError(generateError instanceof Error ? generateError.message : "Document generation failed");
    } finally {
      setGenerating(false);
    }
  };

  return (
    <>
    <div ref={overlayRef} className="modal-backdrop document-modal-backdrop" onMouseDown={(event) => {
      if (event.target === event.currentTarget) requestClose("close");
    }}>
      <div
        ref={dialogRef}
        className="document-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="generate-document-title"
        aria-describedby="generate-document-description"
        tabIndex={-1}
      >
        <div className="modal-header document-modal-header">
          <div>
            <p className="modal-eyebrow">Word document</p>
            <h2 id="generate-document-title">Generate from agreement #{agreement.id}</h2>
            <p id="generate-document-description">Choose a format. Agreement data fills automatically; custom tags appear below.</p>
          </div>
          <button type="button" className="modal-close" onClick={() => requestClose("close")} disabled={generating} aria-label="Close document generator"><IconClose /></button>
        </div>

        <form onSubmit={generate} className="document-generator-form">
          <div className="document-generator-body">
            <section className="document-record-summary" aria-label="Selected agreement">
              <span className="document-record-icon"><IconDocument /></span>
              <div>
                <span>Selected agreement</span>
                <strong>{agreementParty(agreement, "landlord")} → {agreementParty(agreement, "tenant")}</strong>
                <small>{agreement.demised_premises || "Premises not recorded"}</small>
              </div>
            </section>

            {loading ? (
              <div className="document-template-loading"><span className="spinner" /> Loading Word formats…</div>
            ) : loadError ? (
              <div className="document-no-templates document-load-error" role="alert">
                <span className="document-record-icon"><IconDocument /></span>
                <h3>Word formats could not be loaded</h3>
                <p>{loadError}</p>
                <button type="button" className="btn btn-outline" onClick={() => void loadTemplates()}>Retry loading formats</button>
              </div>
            ) : templates.length === 0 ? (
              <div className="document-no-templates">
                <span className="document-record-icon"><IconDocument /></span>
                <h3>Add a Word format first</h3>
                <p>Upload an approved .docx and add at least one merge tag where agreement data should appear.</p>
                <button type="button" className="btn btn-primary" onClick={() => requestClose("manage")}>Open template library</button>
              </div>
            ) : (
              <>
                <label className="document-template-select">
                  <span>Word format</span>
                  <select ref={selectRef} name="document-template" value={templateId} onChange={(event) => setTemplateId(Number(event.target.value))}>
                    {templates.map((template) => (
                      <option key={template.id} value={template.id}>{template.name}</option>
                    ))}
                  </select>
                </label>

                {selectedTemplate && (
                  <div className="document-template-summary">
                    <div>
                      <strong>{selectedTemplate.name}</strong>
                      <span>{selectedTemplate.file_name}</span>
                    </div>
                    <div className="document-template-stats">
                      <span><strong>{selectedTemplate.placeholders.length - selectedTemplate.custom_placeholders.length}</strong> linked fields</span>
                      <span><strong>{selectedTemplate.custom_placeholders.length}</strong> custom</span>
                    </div>
                  </div>
                )}

                {checkingFields && <p role="status">Checking agreement fields…</p>}
                {fieldAuditError && <div className="merge-review-warning" role="alert">Could not check fields: {fieldAuditError}. Review the template before generating.</div>}
                {fieldAudit && ((fieldAudit.missing_values?.length ?? 0) > 0 || (fieldAudit.identity_warnings?.length ?? 0) > 0 || (fieldAudit.malformed_tags?.length ?? 0) > 0) && <div className="merge-review-warning" role="status">
                  <strong>Review fields before generating</strong>
                  {!!fieldAudit.missing_values?.length && <p>These fields are blank for this agreement: {fieldAudit.missing_values.map(fieldLabel).join(", ")}. Check the record and the personal/company template variant.</p>}
                  {!!fieldAudit.identity_warnings?.length && <p>This company template contains personal identity fields. Review the mappings in Mail merge.</p>}
                  {!!fieldAudit.malformed_tags?.length && <p>Malformed tags will not merge. Correct them in the template editor.</p>}
                </div>}

                {selectedTemplate && selectedTemplate.custom_placeholders.length > 0 && (
                  <fieldset className="custom-merge-fields">
                    <legend>Custom values for this document</legend>
                    <p>These values are not stored in the agreement. Drafts are kept when you switch formats until this window closes.</p>
                    <div className="custom-merge-grid">
                      {selectedTemplate.custom_placeholders.map((key) => (
                        <label key={key}>
                          <span>{fieldLabel(key)} <code>{`{{${key}}}`}</code></span>
                          <input
                            type="text"
                            name={`custom-${key}`}
                            autoComplete="off"
                            value={customFields[key] ?? ""}
                            onChange={(event) => setTemplateDrafts((current) => ({
                              ...current,
                              [selectedTemplate.id]: {
                                ...(current[selectedTemplate.id] ?? {}),
                                [key]: event.target.value,
                              },
                            }))}
                            maxLength={5000}
                            placeholder={`Enter ${fieldLabel(key).toLowerCase()}…`}
                          />
                        </label>
                      ))}
                    </div>
                  </fieldset>
                )}
              </>
            )}

            {generateError && <div className="alert-error document-generator-error" role="alert">{generateError}</div>}
          </div>

          <div className="modal-actions document-modal-actions">
            <div className="document-output-note">Downloads as an editable .docx with the uploaded layout preserved.</div>
            <div className="modal-actions-buttons">
              <button type="button" className="btn btn-ghost" onClick={() => requestClose("close")} disabled={generating}>Cancel</button>
              <button type="submit" className="btn btn-primary" disabled={!selectedTemplate || generating || loading || checkingFields}>
                {generating ? "Generating…" : "Generate Word document"}
              </button>
            </div>
          </div>
        </form>
      </div>
    </div>
    <ConfirmationDialog
      open={pendingCloseAction != null}
      kicker="Custom values entered"
      title={pendingCloseAction === "manage" ? "Open the template library?" : "Close document generator?"}
      description="The custom values entered for this document will be discarded."
      cancelLabel="Keep editing"
      confirmLabel={pendingCloseAction === "manage" ? "Discard and open library" : "Discard and close"}
      danger
      onCancel={() => setPendingCloseAction(null)}
      onConfirm={() => { if (pendingCloseAction) completeCloseAction(pendingCloseAction); }}
    />
    </>
  );
}
