import { useEffect, useRef, useState } from "react";
import { renderAsync } from "docx-preview";

const SHELL = `<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data: blob:; font-src data: blob:; style-src 'unsafe-inline';"><style>
html,body{margin:0;background:#e9edf2;color:#14213d}body{padding:16px;box-sizing:border-box}.docx-wrapper{background:transparent!important;padding:0!important}.docx-wrapper>section.docx{box-shadow:0 2px 12px #14213d18!important;margin:0 auto 18px!important}p[data-editable]{cursor:text;outline:2px solid transparent;outline-offset:3px}p[data-editable]:hover,p[data-editable]:focus-visible{outline-color:#4056c7;background:#eef1ff66}p[data-selected]{outline-color:#4056c7;background:#eef1ff80}svg{pointer-events:none}svg p[data-editable]{pointer-events:auto}a{pointer-events:none}*{scroll-margin-top:16px}
</style></head><body><div id="paper"></div></body></html>`;

interface Props {
  blob: Blob | null;
  editable: boolean;
  selected: number | null;
  fit: boolean;
  onSelect: (indexes: number[]) => void;
}
export function WordTemplateCanvas({ blob, editable, selected, fit, onSelect }: Props) {
  const frame = useRef<HTMLIFrameElement>(null);
  const selectRef = useRef(onSelect); selectRef.current = onSelect;
  const editableRef = useRef(editable); editableRef.current = editable;
  const lastScrolled = useRef<number | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [rendering, setRendering] = useState(false);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const fitRef = useRef(fit); fitRef.current = fit;
  const scale = () => {
    const doc = frame.current?.contentDocument;
    const root = doc?.getElementById("paper");
    const page = root?.querySelector<HTMLElement>("section.docx");
    if (!root || !page || !frame.current) return;
    const width = parseFloat(doc!.defaultView!.getComputedStyle(page).width) || 794;
    root.style.zoom = String(fitRef.current ? Math.min(1, Math.max(.2, (frame.current.clientWidth - 32) / width)) : 1);
  };
  useEffect(() => {
    const observer = new ResizeObserver(scale);
    if (frame.current) observer.observe(frame.current);
    scale();
    return () => observer.disconnect();
  }, [loaded, fit]);
  useEffect(() => {
    const doc = frame.current?.contentDocument;
    doc?.querySelectorAll<HTMLElement>("p[data-blocks]").forEach(paragraph => {
      paragraph.toggleAttribute("data-editable", editable);
      paragraph.tabIndex = editable ? 0 : -1;
      if (editable) { paragraph.setAttribute("role", "button"); paragraph.setAttribute("aria-label", `Edit: ${paragraph.textContent?.slice(0, 100) || "empty paragraph"}`); }
      else { paragraph.removeAttribute("role"); paragraph.removeAttribute("aria-label"); }
      paragraph.toggleAttribute("data-selected", selected !== null && paragraph.dataset.blocks!.split(",").includes(String(selected)));
    });
    if (!rendering && selected !== null && selected !== lastScrolled.current) {
      doc?.querySelector<HTMLElement>("p[data-selected]")?.scrollIntoView({ block: "nearest" });
      lastScrolled.current = selected;
    }
    if (selected === null) lastScrolled.current = null;
  }, [editable, selected, rendering]);
  useEffect(() => {
    if (!loaded || !blob) return;
    let cancelled = false;
    const doc = frame.current?.contentDocument;
    const mount = doc?.getElementById("paper");
    if (!doc || !mount) return;
    setRendering(true); setError("");
    const staging = doc.createElement("div");
    const styles = doc.createElement("div");
    const previousScroll = doc.scrollingElement?.scrollTop ?? 0;
    void blob.arrayBuffer().then(bytes => renderAsync(bytes, staging, styles, {
      inWrapper: true, ignoreWidth: false, ignoreHeight: false, ignoreFonts: false,
      breakPages: true, ignoreLastRenderedPageBreak: false, useBase64URL: true,
      renderHeaders: true, renderFooters: true, renderFootnotes: true,
      renderEndnotes: true, renderAltChunks: false, renderComments: false,
    })).then(() => {
      if (cancelled) return;
      staging.querySelectorAll<HTMLElement>('span[id^="merge_edit_"]').forEach(anchor => {
        const paragraph = anchor.closest("p");
        if (!paragraph) return;
        const index = Number(anchor.id.replace("merge_edit_", ""));
        const indexes = paragraph.dataset.blocks ? paragraph.dataset.blocks.split(",") : [];
        if (!indexes.includes(String(index))) indexes.push(String(index));
        paragraph.dataset.blocks = indexes.join(",");
      });
      staging.querySelectorAll<HTMLElement>("p[data-blocks]").forEach(paragraph => {
        const select = () => { if (editableRef.current) selectRef.current(paragraph.dataset.blocks!.split(",").map(Number)); };
        paragraph.addEventListener("click", event => { event.preventDefault(); event.stopPropagation(); select(); });
        paragraph.addEventListener("keydown", event => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); event.stopPropagation(); select(); } });
      });
      mount.replaceChildren(styles, staging);
      scale();
      if (doc.scrollingElement) doc.scrollingElement.scrollTop = previousScroll;
    }).catch(e => { if (!cancelled) setError(e instanceof Error ? e.message : "Could not display this document."); })
      .finally(() => { if (!cancelled) setRendering(false); });
    return () => { cancelled = true; };
  }, [blob, loaded, retry]);
  return <div className="word-canvas">
    {rendering && <div className="word-canvas-status" role="status">Displaying document…</div>}
    {error && <div className="alert-error" role="alert">Document preview could not be displayed. <button type="button" className="btn btn-outline btn-sm" onClick={() => setRetry(retry + 1)}>Retry</button></div>}
    <iframe ref={frame} title="Formatted Word document" sandbox="allow-same-origin" srcDoc={SHELL} onLoad={() => setLoaded(true)} />
  </div>;
}
