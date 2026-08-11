import { useState, useRef, useEffect, useCallback } from "react";
import { getColumnValues } from "../api";

interface ColumnFilterProps {
  column: string;
  selectedValues: string[];
  onChange: (values: string[]) => void;
  onApply: () => void;
  applyDisabled: boolean;
}

interface PanelPos { top: number; left: number; }

const MAX_RENDERED_VALUES = 200;

export function ColumnFilter({ column, selectedValues, onChange, onApply, applyDisabled }: ColumnFilterProps) {
  const [open, setOpen] = useState(false);
  const [allValues, setAllValues] = useState<string[]>([]);
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [panelPos, setPanelPos] = useState<PanelPos>({ top: 0, left: 0 });
  const panelRef = useRef<HTMLDivElement>(null);
  const btnRef = useRef<HTMLButtonElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const loadRequestRef = useRef(0);

  const isActive = selectedValues.length > 0;

  const calcPos = useCallback(() => {
    if (!btnRef.current) return;
    const rect = btnRef.current.getBoundingClientRect();
    const panelH = 320;
    const panelW = 240;
    const top = rect.bottom + 4 > window.innerHeight - panelH
      ? Math.max(8, rect.top - panelH - 4)
      : rect.bottom + 4;
    const left = Math.max(8, Math.min(rect.left, window.innerWidth - panelW - 8));
    setPanelPos({ top, left });
  }, []);

  const loadValues = useCallback(async () => {
    const requestId = ++loadRequestRef.current;
    setLoading(true);
    setLoadError(null);
    try {
      const values = await getColumnValues(column);
      if (requestId === loadRequestRef.current) setAllValues(values);
    } catch {
      if (requestId === loadRequestRef.current) {
        setLoadError("Could not load filter values. Check your connection and retry.");
      }
    } finally {
      if (requestId === loadRequestRef.current) setLoading(false);
    }
  }, [column]);

  useEffect(() => {
    if (!open) return;
    calcPos();
    void loadValues();
  }, [open, calcPos, loadValues]);

  useEffect(() => {
    if (open) setTimeout(() => searchRef.current?.focus(), 50);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const handle = (e: MouseEvent) => {
      if (
        !panelRef.current?.contains(e.target as Node) &&
        !btnRef.current?.contains(e.target as Node)
      ) {
        setOpen(false);
        setSearch("");
      }
    };
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setOpen(false);
        setSearch("");
        btnRef.current?.focus();
      }
    };
    document.addEventListener("mousedown", handle);
    document.addEventListener("keydown", handleKeyDown);
    window.addEventListener("resize", calcPos);
    window.addEventListener("scroll", calcPos, true);
    return () => {
      document.removeEventListener("mousedown", handle);
      document.removeEventListener("keydown", handleKeyDown);
      window.removeEventListener("resize", calcPos);
      window.removeEventListener("scroll", calcPos, true);
    };
  }, [open, calcPos]);

  const normalizedSearch = search.trim().toLowerCase();
  const selectedSet = new Set(selectedValues);
  const filtered = Array.from(new Set([...selectedValues, ...allValues])).filter((value) =>
    !normalizedSearch || value.toLowerCase().includes(normalizedSearch),
  );
  const selectedMatches = filtered.filter((value) => selectedSet.has(value));
  const unselectedMatches = filtered.filter((value) => !selectedSet.has(value));
  const renderedSelected = selectedMatches.slice(0, MAX_RENDERED_VALUES);
  const renderedValues = [
    ...renderedSelected,
    ...unselectedMatches.slice(0, MAX_RENDERED_VALUES - renderedSelected.length),
  ];
  const hiddenMatchCount = Math.max(0, filtered.length - renderedValues.length);

  const toggle = (val: string) => {
    if (selectedValues.includes(val)) {
      onChange(selectedValues.filter((v) => v !== val));
    } else {
      onChange([...selectedValues, val]);
    }
  };

  const selectAll = () => onChange(Array.from(new Set([...selectedValues, ...renderedValues])));
  const clearAll = () => onChange([]);
  const apply = () => {
    onApply();
    setOpen(false);
    setSearch("");
  };

  return (
    <div className="col-filter-wrapper">
      <button
        ref={btnRef}
        type="button"
        className={`col-filter-btn${isActive ? " col-filter-btn--active" : ""}`}
        onClick={(e) => { e.stopPropagation(); setOpen((o) => !o); }}
        title={isActive ? `${selectedValues.length} filter(s) active` : "Filter column"}
        aria-label={isActive ? `Filter column, ${selectedValues.length} selected` : "Filter column"}
        aria-expanded={open}
      >
        <svg width="10" height="10" viewBox="0 0 24 24" fill={isActive ? "currentColor" : "none"} stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
          <polygon points="22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3" />
        </svg>
        {isActive && <span className="col-filter-badge">{selectedValues.length}</span>}
      </button>

      {open && (
        <div
          ref={panelRef}
          className="col-filter-panel"
          style={{ top: panelPos.top, left: panelPos.left }}
          onClick={(e) => e.stopPropagation()}
          role="group"
          aria-label={`Filter values for ${column}`}
        >
          <div className="col-filter-search-row">
            <input
              ref={searchRef}
              type="text"
              className="col-filter-search"
              name={`filter-${column}`}
              autoComplete="off"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search values…"
              aria-label="Search filter values"
            />
          </div>
          <div className="col-filter-actions-row">
            <button type="button" className="col-filter-action" onClick={selectAll} disabled={loading || Boolean(loadError) || renderedValues.length === 0}>Select shown</button>
            <button type="button" className="col-filter-action" onClick={clearAll}>Clear</button>
          </div>
          <div className="col-filter-list">
            {loading ? (
              <div className="col-filter-msg" role="status">Loading values…</div>
            ) : loadError ? (
              <div className="col-filter-error" role="alert">
                <span>{loadError}</span>
                <button type="button" className="col-filter-retry" onClick={() => void loadValues()}>Retry</button>
              </div>
            ) : filtered.length === 0 ? (
              <div className="col-filter-msg">{normalizedSearch ? "No matching values" : "No values available"}</div>
            ) : (
              <>
                {renderedValues.map((val) => (
                  <label key={val} className="col-filter-item">
                    <input
                      type="checkbox"
                      checked={selectedValues.includes(val)}
                      onChange={() => toggle(val)}
                    />
                    <span className="col-filter-item-label" title={val}>{val}</span>
                  </label>
                ))}
                {hiddenMatchCount > 0 && (
                  <div className="col-filter-limit-note" role="status">
                    Showing {renderedValues.length.toLocaleString()} of {filtered.length.toLocaleString()} matches. Search to narrow the list.
                  </div>
                )}
              </>
            )}
          </div>
          <div className="col-filter-footer">
            <span>{selectedValues.length} selected</span>
            <button
              type="button"
              className="btn btn-primary btn-sm col-filter-apply"
              onClick={apply}
              disabled={applyDisabled}
            >
              Apply filters
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
