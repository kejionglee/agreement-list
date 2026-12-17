import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { auditDocumentTemplates, deleteDocumentTemplate, downloadDocumentTemplate, getTemplateEditor, getTemplatePreview, importDocumentTemplates, listDocumentTemplates, listMergeFields, saveTemplateEditor } from "../api";
import type { DocumentTemplate, MergeFieldDefinition, TemplateAuditRow, TemplateEditorData } from "../api";
import { ConfirmationDialog } from "./ConfirmationDialog";
import { WordTemplateCanvas } from "./WordTemplateCanvas";

const TAG = /\{\{\s*([A-Za-z][A-Za-z0-9_]{0,63})\s*\}\}/g;
const errorMessage = (e: unknown) => e instanceof Error ? e.message : "Could not complete this action. Please try again.";
const DEFAULT_CATEGORIES = ["Tenancy", "TNB", "PBA", "Authorisation"];
const templateCategory = (template: DocumentTemplate) => template.category || "Authorisation";
const fieldName = (key: string) => key.replace(/_/g, " ").replace(/^./, char => char.toUpperCase());

export function TemplateWorkspace() {
  const [templates, setTemplates] = useState<DocumentTemplate[]>([]);
  const [fields, setFields] = useState<MergeFieldDefinition[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [opening, setOpening] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [search, setSearch] = useState("");
  const [group, setGroup] = useState("All");
  const [editor, setEditor] = useState<TemplateEditorData | null>(null);
  const [name, setName] = useState("");
  const [templateCat, setTemplateCat] = useState("");
  const [changes, setChanges] = useState<Record<string, string>>({});
  const [selected, setSelected] = useState<number[]>([]);
  const [activeText, setActiveText] = useState<number | null>(null);
  const [insertField, setInsertField] = useState("");
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [mode, setMode] = useState<"edit" | "preview">("edit");
  const [review, setReview] = useState(false);
  const [showOptions, setShowOptions] = useState(false);
  const [fit, setFit] = useState(true);
  const [agreementInput, setAgreementInput] = useState("");
  const [useSample, setUseSample] = useState(false);
  const [agreementId, setAgreementId] = useState<number | undefined>();
  const [previewBlob, setPreviewBlob] = useState<Blob | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState("");
  const [previewAttempt, setPreviewAttempt] = useState(0);
  const [showImport, setShowImport] = useState(false);
  const [uploadName, setUploadName] = useState("");
  const [uploadCategory, setUploadCategory] = useState("");
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [auditRows, setAuditRows] = useState<TemplateAuditRow[] | null>(null);
  const [scanning, setScanning] = useState(false);
  const [pending, setPending] = useState<"back" | "reload" | "delete" | null>(null);
  const requestId = useRef(0);
  const selection = useRef({ start: 0, end: 0 });
  const inputs = useRef(new Map<number, HTMLTextAreaElement>());
  const titleRef = useRef<HTMLHeadingElement>(null);
  const dirty = Boolean(editor && (name !== editor.template.name || templateCat.trim() !== templateCategory(editor.template) || Object.keys(changes).length));
  const locked = busy || opening;

  const load = useCallback(async () => {
    setLoading(true); setError("");
    try {
      const [rows, catalog] = await Promise.all([listDocumentTemplates(), listMergeFields()]);
      setTemplates(rows); setFields(catalog);
    } catch (e) { setError(errorMessage(e)); }
    finally { setLoading(false); }
  }, []);
  useEffect(() => { void load(); return () => { requestId.current++; }; }, [load]);
  useEffect(() => {
    if (!dirty && !uploadFile && !uploadName) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty, uploadFile, uploadName]);

  const open = async (template: DocumentTemplate) => {
    const current = ++requestId.current;
    setOpening(true); setError(""); setNotice("");
    try {
      const data = await getTemplateEditor(template.id);
      if (current !== requestId.current) return;
      setEditor(data); setName(data.template.name); setTemplateCat(templateCategory(data.template)); setChanges({}); setMapping({});
      setSelected([]); setActiveText(null); setMode("edit"); setReview(false);
      setPreviewBlob(null); setShowOptions(false); setAgreementId(undefined); setAgreementInput(""); setUseSample(false);
      window.setTimeout(() => { window.scrollTo({ top: 0 }); titleRef.current?.focus({ preventScroll: true }); }, 0);
    } catch (e) { if (current === requestId.current) setError(errorMessage(e)); }
    finally { if (current === requestId.current) setOpening(false); }
  };

  // Preview drafts on the server without writing to the shared template library.
  useEffect(() => {
    if (!editor) return;
    let cancelled = false;
    setPreviewLoading(true); setPreviewError("");
    const timer = window.setTimeout(() => {
      getTemplatePreview(editor.template.id, editor.revision, changes, mode === "preview" ? agreementId : undefined, mode === "preview" && useSample)
        .then(blob => { if (!cancelled) setPreviewBlob(blob); })
        .catch(e => { if (!cancelled) setPreviewError(errorMessage(e)); })
        .finally(() => { if (!cancelled) setPreviewLoading(false); });
    }, Object.keys(changes).length ? 650 : 0);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [editor, changes, mode, agreementId, useSample, previewAttempt]);

  const blocks = useMemo(() => editor?.blocks.map(block => ({ ...block, text: changes[block.id] ?? block.text })) ?? [], [editor, changes]);
  const keys = useMemo(() => [...new Set(blocks.flatMap(block => Array.from(block.text.matchAll(TAG), match => match[1])))].sort(), [blocks]);
  const known = useMemo(() => new Set(fields.map(field => field.key)), [fields]);
  const custom = keys.filter(key => !known.has(key));
  const malformed = blocks.filter(block => { const remaining = block.text.replace(TAG, ""); return remaining.includes("{{") || remaining.includes("}}"); });
  const identity = [
    { pattern: /\bcompany\s*\(?\s*tenant\s*\)?\b/i, pairs: [["tenant", "tenant_company"], ["tenant_ic", "tenant_co_no"]] },
    { pattern: /\bcompany\s*\(?\s*(?:owner|landlord)\s*\)?\b/i, pairs: [["landlord", "l_company"], ["landlord_ic", "l_co_no"]] },
  ].flatMap(rule => rule.pattern.test(name) ? rule.pairs.filter(([key]) => keys.includes(key)).map(([key, target]) => ({ key, target })) : []);
  const issues = custom.length + malformed.length + identity.length;
  const availableCategories = useMemo(() => {
    const extras = [...new Set(templates.map(templateCategory).filter(item => !DEFAULT_CATEGORIES.includes(item)))].sort((a, b) => a.localeCompare(b));
    return [...DEFAULT_CATEGORIES, ...extras];
  }, [templates]);
  const activeGroup = group === "All" || availableCategories.includes(group) ? group : "All";
  const visibleTemplates = templates.filter(template => (activeGroup === "All" || templateCategory(template) === activeGroup) && template.name.toLowerCase().includes(search.toLowerCase()));
  const updateText = (index: number, text: string) => {
    const block = editor?.blocks[index]; if (!block) return;
    setChanges(current => { const next = { ...current }; if (text === block.text) delete next[block.id]; else next[block.id] = text; return next; });
  };
  const selectText = (indexes: number[]) => {
    setSelected(indexes); setActiveText(indexes[0] ?? null); setReview(false);
    window.setTimeout(() => inputs.current.get(indexes[0])?.focus(), 0);
  };
  const insert = () => {
    if (activeText === null || !insertField) return;
    const block = blocks[activeText]; const { start, end } = selection.current;
    const tag = `{{${insertField}}}`;
    updateText(activeText, block.text.slice(0, start) + tag + block.text.slice(end));
    window.setTimeout(() => { const el = inputs.current.get(activeText); el?.focus(); el?.setSelectionRange(start + tag.length, start + tag.length); }, 0);
  };
  const replaceField = (key: string, target: string) => {
    if (!target) return;
    blocks.forEach((block, index) => {
      const text = block.text.replace(TAG, (whole, match) => match === key ? `{{${target}}}` : whole);
      if (text !== block.text) updateText(index, text);
    });
    setNotice(`Updated ${fieldName(key)}. Save changes when you are finished.`);
  };
  const locateField = (key: string) => {
    const index = blocks.findIndex(block => Array.from(block.text.matchAll(TAG), match => match[1]).includes(key));
    if (index >= 0) { setSelected([index]); setActiveText(index); setMode("edit"); }
  };
  const save = async () => {
    if (!editor || !dirty || locked) return;
    setBusy(true); setError("");
    try {
      const result = await saveTemplateEditor(editor.template.id, name.trim(), editor.revision, changes, templateCat.trim());
      setEditor(result); setName(result.template.name); setTemplateCat(templateCategory(result.template)); setChanges({}); setAuditRows(null);
      setTemplates(current => current.map(row => row.id === result.template.id ? result.template : row));
      setNotice("Saved. Future documents will use this template.");
    } catch (e) { setError(errorMessage(e)); }
    finally { setBusy(false); }
  };
  const download = async () => {
    if (!editor) return; setBusy(true); setError("");
    try { await downloadDocumentTemplate(editor.template.id); }
    catch (e) { setError(errorMessage(e)); } finally { setBusy(false); }
  };
  const leave = () => {
    if (dirty) setPending("back"); else { setEditor(null); setNotice(""); }
  };
  const importFiles = async (event: React.FormEvent) => {
    event.preventDefault(); if (!uploadFile || busy) return;
    setBusy(true); setError("");
    try {
      const result = await importDocumentTemplates(uploadName.trim() || uploadFile.name.replace(/\.(docx|doc|zip)$/i, ""), uploadFile, uploadCategory.trim());
      setTemplates(current => [...result.templates, ...current]); setUploadFile(null); setUploadName(""); setUploadCategory(""); setShowImport(false); setAuditRows(null);
      const unmapped = result.templates.filter(row => row.custom_placeholders.length > 0);
      setNotice(`Added ${result.templates.length} ${result.templates.length === 1 ? "template" : "templates"}.${result.repairs?.length ? ` Automatically repaired: ${result.repairs.map(row => `${row.file_name}: ${row.changes.join("; ")}`).join(" · ")}.` : ""}${unmapped.length ? ` Fields needing review: ${unmapped.map(row => `${row.name} (${row.custom_placeholders.map(fieldName).join(", ")})`).join("; ")}.` : ""}${result.skipped.length ? ` Skipped: ${result.skipped.map(row => `${row.file_name}: ${row.reason}`).join("; ")}` : ""}`);
    } catch (e) { setError(errorMessage(e)); } finally { setBusy(false); }
  };
  const scan = async () => {
    setScanning(true); setError("");
    try { setAuditRows((await auditDocumentTemplates()).templates); }
    catch (e) { setError(errorMessage(e)); } finally { setScanning(false); }
  };
  const confirm = async () => {
    const action = pending; setPending(null);
    if (action === "back") { setEditor(null); setChanges({}); return; }
    if (action === "reload" && editor) { void open(editor.template); return; }
    if (action === "delete" && editor) {
      setBusy(true); setError("");
      try { await deleteDocumentTemplate(editor.template.id); setTemplates(current => current.filter(row => row.id !== editor.template.id)); setEditor(null); setChanges({}); setAuditRows(null); setNotice("Template deleted."); }
      catch (e) { setError(errorMessage(e)); } finally { setBusy(false); }
    }
  };

  return <section className="template-workspace" aria-label="Mail merge templates">
    {error && <div className="alert-error" role="alert">{error}<button type="button" className="btn btn-ghost btn-sm" onClick={() => setError("")}>Dismiss</button></div>}
    {notice && <div className="template-feedback" role="status">{notice}<button type="button" aria-label="Dismiss notification" onClick={() => setNotice("")}>×</button></div>}
    {!editor ? <>
      <header className="template-library-heading"><div><p className="template-kicker">Mail merge</p><h2>Choose a template</h2><p>Open the document you want to update. Your Word layout stays visible while you edit.</p></div><button type="button" className="btn btn-outline" disabled={locked} onClick={() => setShowImport(!showImport)} aria-expanded={showImport}>Add template</button></header>
      {showImport && <form className="template-upload" onSubmit={importFiles}><label>Template name<input name="upload-name" autoComplete="off" placeholder="Optional" value={uploadName} onChange={e => setUploadName(e.target.value)} maxLength={120} disabled={busy} /></label><label>Category<input name="upload-category" list="template-category-options" autoComplete="off" placeholder="Auto or custom…" value={uploadCategory} onChange={e => setUploadCategory(e.target.value)} maxLength={60} disabled={busy} /></label><label>Word document or ZIP pack<input type="file" accept=".docx,.doc,.zip" required disabled={busy} onChange={e => setUploadFile(e.target.files?.[0] ?? null)} /></label><p>Word: up to 15 MB. ZIP: up to 35 MB. Recoverable Word formatting issues are repaired automatically; the import summary lists changes and files needing review.</p><button className="btn btn-primary" disabled={busy || !uploadFile}>{busy ? "Adding…" : "Add to library"}</button></form>}
      <div className="template-library-tools"><div className="template-categories" aria-label="Template category">{["All", ...availableCategories].map(item => <button type="button" key={item} aria-pressed={activeGroup === item} onClick={() => setGroup(item)}>{item}</button>)}</div><label><span className="sr-only">Search templates</span><input name="template-search" type="search" autoComplete="off" placeholder="Find a template…" value={search} onChange={e => setSearch(e.target.value)} /></label></div>
      {opening && <p role="status">Opening document…</p>}
      <div className="template-library-rows">{loading ? <p className="template-empty" role="status">Loading templates…</p> : !visibleTemplates.length ? <div className="template-empty"><h3>{templates.length ? "No matching templates" : "Add your first template"}</h3><p>{templates.length ? "Try another search or category." : "Upload a Word document to get started."}</p>{error && <button type="button" className="btn btn-outline" onClick={() => void load()}>Retry</button>}</div> : visibleTemplates.map(template => <button type="button" key={template.id} className="template-library-row" disabled={locked} onClick={() => void open(template)}><span className="template-file-symbol" aria-hidden="true">W</span><span className="template-row-name"><strong>{template.name}</strong><small>{templateCategory(template)} · Word document</small></span><span className="template-open-label">Open <span aria-hidden="true">→</span></span></button>)}</div>
      <details className="template-library-audit"><summary>Check fields across the library</summary><p>For template maintenance: find missing mappings or fields that may not match a company or person.</p><button type="button" className="btn btn-outline btn-sm" disabled={scanning || locked || loading} onClick={() => void scan()}>{scanning ? "Checking…" : "Check templates"}</button>{auditRows && <><p>{auditRows.filter(row => row.status !== "mapped").length} of {auditRows.length} templates have items to review.</p><div className="template-audit-results">{auditRows.filter(row => row.status !== "mapped").map(row => <button key={row.id} type="button" disabled={locked} onClick={() => { const template = templates.find(t => t.id === row.id); if (template) void open(template); }}>{row.name}<span>Open to review →</span></button>)}</div></>}</details>
    </> : <>
      <header className="template-document-heading"><button type="button" className="btn btn-ghost btn-sm" onClick={leave} disabled={locked}>← Templates</button><div className="template-document-title"><h2 ref={titleRef} tabIndex={-1}>{name}</h2><span role="status">{dirty ? "Unsaved changes" : "Saved template"}</span></div><button type="button" className="btn btn-primary" disabled={locked || !dirty || !name.trim()} onClick={() => void save()}>{busy ? "Working…" : "Save changes"}</button></header>
      <nav className="template-document-toolbar" aria-label="Document tools"><div className="template-mode"><button type="button" aria-pressed={mode === "edit"} onClick={() => setMode("edit")}>Edit document</button><button type="button" aria-pressed={mode === "preview"} onClick={() => setMode("preview")}>Preview</button></div><div className="template-secondary-tools"><button type="button" className="btn btn-ghost btn-sm" aria-pressed={review} onClick={() => setReview(!review)}>Review fields{issues > 0 && <span className="template-issue-dot" aria-label={`${issues} items to review`} />}</button><label className="template-zoom"><span className="sr-only">Document zoom</span><select aria-label="Document zoom" value={fit ? "fit" : "actual"} onChange={e => setFit(e.target.value === "fit")}><option value="fit">Fit page</option><option value="actual">100%</option></select></label><button type="button" className="btn btn-ghost btn-sm" aria-expanded={showOptions} onClick={() => setShowOptions(!showOptions)}>More</button></div></nav>
      {showOptions && <div className="template-options"><label>Template name<input autoComplete="off" name="template-name" value={name} onChange={e => setName(e.target.value)} maxLength={120} disabled={locked} /></label><label>Category<input autoComplete="off" name="template-category" list="template-category-options" placeholder="e.g. Tenancy, TNB, Room Tenancy" value={templateCat} onChange={e => setTemplateCat(e.target.value)} maxLength={60} disabled={locked} /></label><button type="button" className="btn btn-outline btn-sm" disabled={locked} onClick={() => void download()}>Download saved Word</button><button type="button" className="btn btn-ghost btn-sm" disabled={locked} onClick={() => { if (dirty) setPending("reload"); else void open(editor.template); }}>Reload saved version</button><button type="button" className="btn btn-ghost btn-sm template-delete" disabled={locked} onClick={() => setPending("delete")}>Delete template</button></div>}
      {mode === "preview" && <form className="template-preview-record" onSubmit={e => { e.preventDefault(); const id = agreementInput.trim() ? Number(agreementInput) : undefined; if (id !== undefined && (!Number.isSafeInteger(id) || id < 1)) { setError("Enter a valid agreement ID."); return; } setUseSample(false); setAgreementId(id); setPreviewAttempt(n => n + 1); }}><label htmlFor="template-agreement">Fill with agreement</label><input id="template-agreement" name="agreement-id" type="number" min="1" step="1" placeholder="Agreement ID" value={agreementInput} onChange={e => setAgreementInput(e.target.value)} /><button className="btn btn-outline btn-sm" disabled={previewLoading}>Preview agreement</button><button type="button" className="btn btn-outline btn-sm" disabled={previewLoading} onClick={() => { setAgreementId(undefined); setAgreementInput(""); setUseSample(true); setPreviewAttempt(n => n + 1); }}>Use sample data</button><span role="status">{useSample ? "Fictional sample only · nothing is saved. Unfilled details remain visible." : agreementId ? `Showing agreement #${agreementId}. Unfilled details remain visible.` : "Choose an agreement or try sample data."}</span></form>}
      <p className="template-document-instruction">{mode === "edit" ? "Click the wording on the page to edit it. Your original document layout is retained." : "Review the document before saving. Browser pagination may differ slightly from Word."}<span aria-live="polite">{previewLoading ? "Updating preview…" : ""}</span></p>
      {previewError && <div className="alert-error" role="alert">{previewError}<button type="button" className="btn btn-outline btn-sm" onClick={() => setPreviewAttempt(n => n + 1)}>Retry preview</button></div>}
      <div className={`template-document-layout${mode === "preview" && !review ? " preview-only" : ""}`}>
        <WordTemplateCanvas blob={previewBlob} editable={mode === "edit" && !locked && !previewLoading} selected={selected[0] ?? null} fit={fit} onSelect={selectText} />
        {(mode === "edit" || review) && <aside className="template-edit-panel" aria-label={review ? "Review template fields" : "Edit selected text"}>
          {review ? <><div className="template-panel-heading"><h3>Review fields</h3><button type="button" aria-label="Close field review" onClick={() => setReview(false)}>×</button></div><p className="template-panel-help">Check each detail in context. Some fields are intended for manual entry when generating a document.</p>
            {!issues && <p className="template-review-clear">All existing fields are recognised. Use Preview with an agreement to check its values.</p>}
            {malformed.map(block => <div className="template-field-problem" key={block.id}><strong>Incomplete detail tag</strong><p>Check the braces around the detail in this text.</p><button type="button" className="btn btn-outline btn-sm" onClick={() => selectText([blocks.findIndex(b => b.id === block.id)])}>Edit text</button></div>)}
            {identity.map(item => <div className="template-field-problem" key={item.key}><strong>{fieldName(item.key)} is a personal field</strong><p>This is a company template. Check whether the wording needs company or representative details.</p><button type="button" className="template-link" onClick={() => locateField(item.key)}>Show on page</button><button type="button" className="btn btn-outline btn-sm" disabled={locked} onClick={() => replaceField(item.key, item.target)}>Use {fieldName(item.target).toLowerCase()}</button></div>)}
            {custom.map(key => <div className="template-field-problem" key={key}><label htmlFor={`field-${key}`}>What should “{fieldName(key)}” use?</label><p>Keep it for manual entry, or connect it to an agreement detail.</p><button type="button" className="template-link" onClick={() => locateField(key)}>Show on page</button><select id={`field-${key}`} disabled={locked} value={mapping[key] ?? ""} onChange={e => setMapping(current => ({ ...current, [key]: e.target.value }))}><option value="">Keep as manual entry</option>{fields.map(field => <option key={field.key} value={field.key}>{field.label}</option>)}</select><button type="button" className="btn btn-outline btn-sm" disabled={!mapping[key] || locked} onClick={() => replaceField(key, mapping[key])}>Connect detail</button></div>)}
          </> : !selected.length ? <div className="template-click-help"><span aria-hidden="true">↖</span><h3>Start with the document</h3><p>Click any wording on the page to edit it here.</p><p>You can add agreement details such as tenant name or rental amount at the cursor.</p></div> : <><div className="template-panel-heading"><h3>Edit selected text</h3><button type="button" aria-label="Close text editor" onClick={() => setSelected([])}>×</button></div><p className="template-panel-help">Changes appear on the page. Save when you are done.</p>{selected.map((index, order) => blocks[index] && <label className="template-selected-text" key={blocks[index].id}> {selected.length === 1 ? "Wording" : `Wording ${order + 1}`}<textarea ref={el => { if (el) inputs.current.set(index, el); else inputs.current.delete(index); }} name={`wording-${index}`} value={blocks[index].text} disabled={locked} maxLength={20000} rows={Math.min(14, Math.max(4, Math.ceil(blocks[index].text.length / 34)))} onChange={e => updateText(index, e.target.value.replace(/[\r\n\t]/g, " "))} onFocus={e => { setActiveText(index); selection.current = { start: e.target.selectionStart, end: e.target.selectionEnd }; }} onSelect={e => { selection.current = { start: e.currentTarget.selectionStart, end: e.currentTarget.selectionEnd }; }} /></label>)}<div className="template-insert-detail"><label htmlFor="insert-detail">Add an agreement detail</label><select id="insert-detail" value={insertField} onChange={e => setInsertField(e.target.value)} disabled={locked}><option value="">Choose a detail…</option>{fields.map(field => <option key={field.key} value={field.key}>{field.label}</option>)}</select><button type="button" className="btn btn-outline" onClick={insert} disabled={!insertField || activeText === null || locked}>Insert at cursor</button><p>Existing font styles are kept. Edit page layout and new paragraphs in Word.</p></div></>}
        </aside>}
      </div>
    </>}
    <datalist id="template-category-options">{availableCategories.map(item => <option key={item} value={item} />)}</datalist>
    <ConfirmationDialog open={pending !== null} kicker={pending === "delete" ? "Shared template" : "Unsaved changes"} title={pending === "delete" ? "Delete this template?" : "Discard your unsaved changes?"} description={pending === "delete" ? "This removes the template from the shared library. Existing generated documents are unaffected." : "Your changes have not been saved. Cancel to continue editing, or discard them to continue."} confirmLabel={pending === "delete" ? "Delete template" : "Discard changes"} danger={pending === "delete"} busy={busy} onCancel={() => setPending(null)} onConfirm={() => void confirm()} />
  </section>;
}
