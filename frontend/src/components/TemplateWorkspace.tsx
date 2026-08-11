import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  deleteDocumentTemplate,
  downloadDocumentTemplate,
  importDocumentTemplates,
  listDocumentTemplates,
  listMergeFields,
} from "../api";
import type { DocumentTemplate, MergeFieldDefinition } from "../api";
import { ConfirmationDialog } from "./ConfirmationDialog";

function IconWord({ size = 22 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
      <path d="M14 2v6h6M8 13l1.2 5 1.3-3.5L12 18l1.2-5" />
    </svg>
  );
}

function IconUpload() {
  return (
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 16V4M7 9l5-5 5 5M5 20h14" />
    </svg>
  );
}

function IconPdf({ size = 22 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
      <path d="M14 2v6h6M8 13h2a1.5 1.5 0 0 1 0 3H8v2M13 18v-5h1.5a2.5 2.5 0 0 1 0 5H13M18 13h3M18 15.5h2" />
    </svg>
  );
}

function formatBytes(bytes: number) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatUploadedAt(value: string) {
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return "Recently added";
  return `Added ${parsed.toLocaleDateString("en-MY", { day: "numeric", month: "short", year: "numeric" })}`;
}

function MergeTag({ value, custom = false }: { value: string; custom?: boolean }) {
  return <code className={custom ? "merge-tag merge-tag-custom" : "merge-tag"}>{`{{${value}}}`}</code>;
}

export function TemplateWorkspace() {
  const [templates, setTemplates] = useState<DocumentTemplate[]>([]);
  const [fields, setFields] = useState<MergeFieldDefinition[]>([]);
  const [templatesLoading, setTemplatesLoading] = useState(true);
  const [templatesError, setTemplatesError] = useState<string | null>(null);
  const [fieldsLoading, setFieldsLoading] = useState(true);
  const [fieldsError, setFieldsError] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [status, setStatus] = useState<string | null>(null);
  const [dragActive, setDragActive] = useState(false);
  const [deletingId, setDeletingId] = useState<number | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<DocumentTemplate | null>(null);
  const [downloadingId, setDownloadingId] = useState<number | null>(null);
  const [templateSearch, setTemplateSearch] = useState("");
  const [fieldSearch, setFieldSearch] = useState("");
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const templatesRequestRef = useRef(0);
  const templatesMutationRef = useRef(0);

  const loadTemplates = useCallback(async () => {
    const requestId = ++templatesRequestRef.current;
    const mutationAtStart = templatesMutationRef.current;
    setTemplatesLoading(true);
    setTemplatesError(null);
    try {
      const templateRows = await listDocumentTemplates();
      if (requestId === templatesRequestRef.current && mutationAtStart === templatesMutationRef.current) {
        setTemplates(templateRows);
      }
    } catch (error) {
      if (requestId === templatesRequestRef.current) {
        setTemplatesError(error instanceof Error ? error.message : "Could not load mail merge templates");
      }
    } finally {
      if (requestId === templatesRequestRef.current) setTemplatesLoading(false);
    }
  }, []);

  const loadFields = useCallback(async () => {
    setFieldsLoading(true);
    setFieldsError(null);
    try {
      setFields(await listMergeFields());
    } catch (error) {
      setFieldsError(error instanceof Error ? error.message : "Could not load merge fields");
    } finally {
      setFieldsLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadTemplates();
    void loadFields();
  }, [loadFields, loadTemplates]);

  useEffect(() => {
    if (!status) return;
    const timer = window.setTimeout(() => setStatus(null), 3600);
    return () => window.clearTimeout(timer);
  }, [status]);

  useEffect(() => {
    if (!file && !name.trim() && !uploading) return;
    const warnBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", warnBeforeUnload);
    return () => window.removeEventListener("beforeunload", warnBeforeUnload);
  }, [file, name, uploading]);

  const groupedFields = useMemo(() => {
    const query = fieldSearch.trim().toLowerCase();
    const filtered = query
      ? fields.filter((field) => `${field.key} ${field.label} ${field.group}`.toLowerCase().includes(query))
      : fields;
    const groups = new Map<string, MergeFieldDefinition[]>();
    filtered.forEach((field) => {
      groups.set(field.group, [...(groups.get(field.group) ?? []), field]);
    });
    return [...groups.entries()];
  }, [fieldSearch, fields]);

  const filteredTemplates = useMemo(() => {
    const query = templateSearch.trim().toLowerCase();
    if (!query) return templates;
    return templates.filter((template) => (
      `${template.name} ${template.file_name} ${template.file_kind} ${template.placeholders.join(" ")}`
        .toLowerCase()
        .includes(query)
    ));
  }, [templateSearch, templates]);

  const chooseFile = (nextFile: File | undefined) => {
    if (templatesLoading || templatesError) return;
    setUploadError(null);
    if (!nextFile) return;
    const extension = nextFile.name.toLowerCase().match(/\.(docx|zip)$/)?.[1];
    if (!extension) {
      setFile(null);
      setUploadError("Choose a .docx or a .zip template pack containing Word files.");
      return;
    }
    const maximum = extension === "zip" ? 35 : 15;
    if (nextFile.size > maximum * 1024 * 1024) {
      setFile(null);
      setUploadError(`${extension.toUpperCase()} files must be ${maximum} MB or smaller.`);
      return;
    }
    setFile(nextFile);
    if (!name.trim()) setName(nextFile.name.replace(/\.(docx|zip)$/i, ""));
  };

  const submitUpload = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!file || !name.trim() || uploading || templatesLoading || templatesError) return;
    setUploading(true);
    setUploadError(null);
    try {
      const result = await importDocumentTemplates(name.trim(), file);
      templatesMutationRef.current += 1;
      setTemplates((current) => [...result.templates.reverse(), ...current]);
      setName("");
      setFile(null);
      if (fileInputRef.current) fileInputRef.current.value = "";
      const ready = result.templates.filter((template) => template.generatable).length;
      const references = result.templates.length - ready;
      const skipped = result.skipped.length;
      setStatus(`Imported ${result.templates.length} file${result.templates.length === 1 ? "" : "s"}: ${ready} ready to generate, ${references} reference${references === 1 ? "" : "s"}${skipped ? `; ${skipped} skipped` : ""}.`);
    } catch (error) {
      setUploadError(error instanceof Error ? error.message : "Template upload failed");
    } finally {
      setUploading(false);
    }
  };

  const removeTemplate = async (template: DocumentTemplate) => {
    setDeletingId(template.id);
    setTemplatesError(null);
    try {
      await deleteDocumentTemplate(template.id);
      templatesMutationRef.current += 1;
      setTemplates((current) => current.filter((item) => item.id !== template.id));
      setConfirmDelete(null);
      setStatus(`“${template.name}” was deleted.`);
    } catch (error) {
      // The workspace error banner sits outside the alert dialog. Close the
      // dialog first so the failure is visible, focusable, and announced.
      setConfirmDelete(null);
      setTemplatesError(error instanceof Error ? error.message : "Could not delete template");
    } finally {
      setDeletingId(null);
    }
  };

  const downloadOriginal = async (template: DocumentTemplate) => {
    setDownloadingId(template.id);
    setTemplatesError(null);
    try {
      await downloadDocumentTemplate(template.id);
    } catch (error) {
      setTemplatesError(error instanceof Error ? error.message : "Could not download template");
    } finally {
      setDownloadingId(null);
    }
  };

  const copyTag = async (key: string) => {
    try {
      await navigator.clipboard.writeText(`{{${key}}}`);
      setStatus(`Copied {{${key}}}`);
    } catch {
      setStatus("Copy was blocked by the browser. Select the tag and copy it manually.");
    }
  };

  return (
    <div className="templates-view">
      {status && <div className="toast" role="status" aria-live="polite">{status}</div>}

      <section className="template-intro-grid" aria-label="Add a document template">
        <form className="template-upload-card" onSubmit={submitUpload}>
          <div className="template-section-heading">
            <div className="template-heading-icon"><IconUpload /></div>
            <div>
              <p className="template-kicker">New format</p>
              <h3>Upload a format or source pack</h3>
              <p>Add one safe Word file, or import a ZIP containing a set of Word formats.</p>
            </div>
          </div>

          <label className="template-name-field">
            <span>Template or pack name</span>
            <input
              type="text"
              name="template-name"
              autoComplete="off"
              value={name}
              onChange={(event) => setName(event.target.value)}
              maxLength={120}
              placeholder="Tenancy agreements…"
              required
              disabled={templatesLoading || uploading || Boolean(templatesError)}
            />
          </label>

          <label
            className={`docx-drop-zone${dragActive ? " drag-active" : ""}${file ? " has-file" : ""}`}
            htmlFor="docx-template-file"
            aria-disabled={templatesLoading || uploading || Boolean(templatesError)}
            onDragEnter={(event) => {
              event.preventDefault();
              if (!templatesLoading && !uploading && !templatesError) setDragActive(true);
            }}
            onDragOver={(event) => event.preventDefault()}
            onDragLeave={() => setDragActive(false)}
            onDrop={(event) => {
              event.preventDefault();
              setDragActive(false);
              if (templatesLoading || uploading || templatesError) return;
              chooseFile(event.dataTransfer.files[0]);
            }}
          >
            <input
              ref={fileInputRef}
              id="docx-template-file"
              className="sr-only"
              type="file"
              accept=".docx,.zip,application/vnd.openxmlformats-officedocument.wordprocessingml.document,application/zip"
              onChange={(event) => chooseFile(event.target.files?.[0])}
              disabled={templatesLoading || uploading || Boolean(templatesError)}
            />
            <span className="docx-drop-icon"><IconWord size={26} /></span>
            {file ? (
              <span className="docx-file-summary">
                <strong>{file.name}</strong>
                <small>{formatBytes(file.size)} · Click or drop another file to replace</small>
              </span>
            ) : (
              <span className="docx-file-summary">
                <strong>Drop a .docx or .zip here</strong>
                <small>Safe Word formats or a Word-only template pack</small>
              </span>
            )}
          </label>

          {uploadError && <div className="alert-error template-alert" role="alert">{uploadError}</div>}
          <button type="submit" className="btn btn-primary template-upload-button" disabled={!file || !name.trim() || uploading || templatesLoading || Boolean(templatesError)}>
            {templatesLoading ? "Loading template library…" : uploading ? "Checking and importing…" : "Import to template library"}
          </button>
        </form>

        <aside className="template-guide-card">
          <p className="template-kicker">How it works</p>
          <h3>Your document stays yours</h3>
          <ol className="template-steps">
            <li><span>1</span><div><strong>Bring your own formats</strong><p>Upload a Word file or a ZIP pack containing approved Word formats.</p></div></li>
            <li><span>2</span><div><strong>Use existing or new fields</strong><p>Native Word mail-merge fields are detected automatically. New formats can use tags such as <MergeTag value="landlord_name" />.</p></div></li>
            <li><span>3</span><div><strong>Generate safely</strong><p>Only tagged, validated Word files appear in Generate. PDF uploads are blocked because this service does not sanitize active PDF content.</p></div></li>
          </ol>
          <div className="template-guide-note">
            <strong>Privacy check</strong>
            <p>Remove example names, identity numbers and bank details before tagging a sample-filled Word file.</p>
          </div>
        </aside>
      </section>

      <section className="template-library-section" aria-labelledby="template-library-title">
        <div className="template-library-heading">
          <div>
            <p className="template-kicker">Reusable formats</p>
            <h3 id="template-library-title">Template library</h3>
            <p>{templates.length} format{templates.length === 1 ? "" : "s"} available to everyone in this workspace.</p>
          </div>
          <div className="template-library-tools">
            <label className="template-library-search">
              <span className="sr-only">Search mail merge templates</span>
              <input
                type="search"
                name="template-search"
                autoComplete="off"
                spellCheck={false}
                value={templateSearch}
                onChange={(event) => setTemplateSearch(event.target.value)}
                placeholder="Find a format…"
              />
            </label>
            <span className="template-count" aria-label={`${filteredTemplates.length} of ${templates.length} templates`}>{filteredTemplates.length}</span>
          </div>
        </div>

        {templatesLoading ? (
          <div className="template-loading"><span className="spinner" /> Loading templates…</div>
        ) : templatesError ? (
          <div className="alert-error template-load-error" role="alert">
            <span>{templatesError}</span>
            <button type="button" className="btn btn-outline btn-sm" onClick={() => void loadTemplates()} disabled={uploading || deletingId != null}>Retry templates</button>
          </div>
        ) : templates.length === 0 ? (
          <div className="template-empty">
            <span className="template-empty-icon"><IconWord size={30} /></span>
            <h4>No formats uploaded yet</h4>
            <p>Add an approved Word document or Word-only ZIP source pack above.</p>
          </div>
        ) : filteredTemplates.length === 0 ? (
          <div className="template-empty template-search-empty">
            <span className="template-empty-icon"><IconWord size={30} /></span>
            <h4>No formats match “{templateSearch}”</h4>
            <p>Try a document name, file type or merge field such as tenant, TNB or PBA.</p>
          </div>
        ) : (
          <div className="template-card-grid">
            {filteredTemplates.map((template) => {
              const custom = new Set(template.custom_placeholders);
              const preview = template.placeholders.slice(0, 6);
              return (
                <article className={`template-card${template.generatable ? " is-ready" : " is-reference"}`} key={template.id}>
                  <div className="template-card-top">
                    <span className={`template-doc-icon${template.file_kind === "pdf" ? " is-pdf" : ""}`}>
                      {template.file_kind === "pdf" ? <IconPdf /> : <IconWord />}
                    </span>
                    <div className="template-card-title">
                      <h4>{template.name}</h4>
                      <p title={template.file_name}>{template.file_name}</p>
                    </div>
                    <span className={`template-kind-badge ${template.generatable ? "ready" : "reference"}`}>
                      {template.generatable ? "Ready" : template.file_kind === "pdf" ? "PDF" : "Needs tags"}
                    </span>
                  </div>
                  <div className="template-meta">
                    <span>{formatBytes(template.file_size)}</span>
                    <span>{formatUploadedAt(template.created_at)}</span>
                  </div>
                  <div className={`template-tag-summary${template.generatable ? "" : " is-reference"}`}>
                    <div className="template-tag-summary-label">
                      <span>{template.file_kind === "pdf" ? "Reference form" : `${template.placeholders.length} merge tag${template.placeholders.length === 1 ? "" : "s"}`}</span>
                      {template.custom_placeholders.length > 0 && <span>{template.custom_placeholders.length} custom</span>}
                    </div>
                    {preview.length > 0 ? (
                      <div className="template-tag-list">
                        {preview.map((tag) => <MergeTag key={tag} value={tag} custom={custom.has(tag)} />)}
                        {template.placeholders.length > preview.length && <span className="merge-tag-more">+{template.placeholders.length - preview.length}</span>}
                      </div>
                    ) : template.file_kind === "pdf" ? (
                      <p className="template-no-tags"><strong>Legacy PDF blocked.</strong> Delete it and keep reference PDFs outside this shared library.</p>
                    ) : (
                      <p className="template-no-tags"><strong>Not used for generation yet.</strong> Remove sample personal data, add merge tags in Word, then upload the tagged copy.</p>
                    )}
                  </div>
                  <div className="template-card-actions">
                    <button type="button" className="btn btn-outline btn-sm" onClick={() => void downloadOriginal(template)} disabled={template.file_kind === "pdf" || downloadingId === template.id}>
                      {template.file_kind === "pdf" ? "Download blocked" : downloadingId === template.id ? "Downloading…" : "Download original"}
                    </button>
                    <button type="button" className="btn btn-ghost btn-sm template-delete-button" onClick={() => setConfirmDelete(template)}>Delete</button>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </section>

      <section className="merge-field-reference" aria-labelledby="merge-field-title">
        <div className="merge-field-reference-heading">
          <div>
            <p className="template-kicker">Word merge tags</p>
            <h3 id="merge-field-title">Fields you can use</h3>
            <p>Copy a tag and paste it anywhere in your Word document. Unlisted tags are allowed and become custom fields during generation.</p>
          </div>
          <label className="merge-field-search">
            <span className="sr-only">Search merge fields</span>
            <input type="search" name="merge-field-search" autoComplete="off" spellCheck={false} value={fieldSearch} onChange={(event) => setFieldSearch(event.target.value)} placeholder="Find a field…" />
          </label>
        </div>
        {fieldsLoading ? (
          <div className="template-loading"><span className="spinner" /> Loading merge fields…</div>
        ) : fieldsError ? (
          <div className="alert-error template-load-error" role="alert">
            <span>{fieldsError}</span>
            <button type="button" className="btn btn-outline btn-sm" onClick={() => void loadFields()}>Retry merge fields</button>
          </div>
        ) : groupedFields.length === 0 ? (
          <p className="merge-field-empty">No merge fields match “{fieldSearch}”.</p>
        ) : (
          <div className="merge-field-groups">
            {groupedFields.map(([group, groupFields], index) => (
              <details className="merge-field-group" key={group} open={Boolean(fieldSearch) || index === 0}>
                <summary><span>{group}</span><small>{groupFields.length} fields</small></summary>
                <div className="merge-field-list">
                  {groupFields.map((field) => (
                    <button type="button" className="merge-field-row" key={field.key} onClick={() => void copyTag(field.key)} title={`Copy {{${field.key}}}`}>
                      <MergeTag value={field.key} />
                      <span><strong>{field.label}</strong><small>{field.description}</small></span>
                      <span className="merge-copy-label">Copy</span>
                    </button>
                  ))}
                </div>
              </details>
            ))}
          </div>
        )}
      </section>
      <ConfirmationDialog
        open={confirmDelete != null}
        kicker="Permanent action"
        title={confirmDelete ? `Delete “${confirmDelete.name}”?` : "Delete this format?"}
        description="This removes the format from the shared template library. Existing generated documents are not affected."
        confirmLabel={deletingId != null ? "Deleting…" : "Delete format"}
        danger
        busy={deletingId != null}
        onCancel={() => setConfirmDelete(null)}
        onConfirm={() => { if (confirmDelete) void removeTemplate(confirmDelete); }}
      />
    </div>
  );
}
