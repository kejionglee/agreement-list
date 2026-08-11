import { useState, useRef, useEffect, useId, useMemo } from "react";

export interface SearchableOption<T = unknown> {
  value: string;
  label: string;
  data?: T;
}

interface SearchableSelectProps<T = unknown> {
  options: SearchableOption<T>[];
  placeholder?: string;
  emptyLabel?: string;
  value: string;
  onSelect: (value: string, data?: T) => void;
  id?: string;
  className?: string;
  disabled?: boolean;
}

export function SearchableSelect<T>({
  options,
  placeholder = "Type to search...",
  emptyLabel = "— New / type below —",
  value,
  onSelect,
  id,
  className,
  disabled,
}: SearchableSelectProps<T>) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [highlight, setHighlight] = useState(-1);
  const containerRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const dropdownRef = useRef<HTMLUListElement>(null);
  const justClosedRef = useRef(false);
  const generatedId = useId();
  const inputId = id ?? `searchable-select-${generatedId}`;
  const listboxId = `${inputId}-listbox`;

  const selectedOption = useMemo(() => options.find((o) => o.value === value), [options, value]);

  const filtered = useMemo(() => {
    if (!query.trim()) return options;
    const q = query.trim().toLowerCase();
    return options.filter((o) => o.label.toLowerCase().includes(q));
  }, [options, query]);

  useEffect(() => {
    if (!open) return;
    const selectedIndex = !query.trim()
      ? filtered.findIndex((option) => option.value === value)
      : -1;
    if (selectedIndex >= 0) setHighlight(selectedIndex);
    else if (query.trim() && filtered.length > 0) setHighlight(0);
    else setHighlight(-1);
  }, [filtered, open, query, value]);

  useEffect(() => {
    if (!disabled) return;
    setOpen(false);
    setQuery("");
    setHighlight(-1);
  }, [disabled]);

  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false);
        setQuery("");
      }
    };
    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, []);

  // Scroll highlighted option into view
  useEffect(() => {
    if (!open || !dropdownRef.current) return;
    const idx = highlight + 1; // +1 because first child is the "empty" option
    const child = dropdownRef.current.children[idx] as HTMLElement | undefined;
    child?.scrollIntoView({ block: "nearest" });
  }, [highlight, open]);

  const selectOption = (val: string, data?: T) => {
    if (disabled) return;
    justClosedRef.current = true;
    setOpen(false);
    setQuery("");
    onSelect(val, data);
    inputRef.current?.blur();
    setTimeout(() => { justClosedRef.current = false; }, 150);
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (disabled) return;
    if (e.key === "Tab") {
      setOpen(false);
      setQuery("");
      return;
    }
    if (!open) {
      if (e.key === "Enter" || e.key === "ArrowDown") {
        e.preventDefault();
        setOpen(true);
      }
      return;
    }
    if (e.key === "Escape") {
      setOpen(false);
      setQuery("");
      return;
    }
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setHighlight((h) => (h < filtered.length - 1 ? h + 1 : -1));
      return;
    }
    if (e.key === "ArrowUp") {
      e.preventDefault();
      setHighlight((h) => (h <= -1 ? filtered.length - 1 : h - 1));
      return;
    }
    if (e.key === "Enter") {
      e.preventDefault();
      if (highlight === -1) {
        selectOption("");
      } else if (filtered[highlight]) {
        const opt = filtered[highlight];
        selectOption(opt.value, opt.data);
      }
    }
  };

  return (
    <div ref={containerRef} className={`searchable-select ${className ?? ""}`.trim()}>
      <input
        ref={inputRef}
        type="text"
        id={inputId}
        className="searchable-select-input"
        value={open ? query : (selectedOption?.label ?? emptyLabel)}
        onChange={(e) => {
          setQuery(e.target.value);
          if (!open) setOpen(true);
        }}
        onFocus={() => {
          if (justClosedRef.current) return;
          setOpen(true);
          setQuery("");
        }}
        onKeyDown={handleKeyDown}
        placeholder={open ? placeholder : (selectedOption?.label ?? emptyLabel)}
        disabled={disabled}
        autoComplete="off"
        role="combobox"
        aria-autocomplete="list"
        aria-expanded={open}
        aria-controls={listboxId}
        aria-activedescendant={open
          ? highlight === -1
            ? `${listboxId}-empty`
            : `${listboxId}-option-${filtered[highlight]?.value}`
          : undefined}
      />
      <button
        type="button"
        className="searchable-select-chevron"
        disabled={disabled}
        onClick={() => {
          if (disabled) return;
          if (open) {
            setOpen(false);
            setQuery("");
          } else {
            setOpen(true);
            setQuery("");
            inputRef.current?.focus();
          }
        }}
        tabIndex={0}
        aria-label="Toggle list"
        aria-expanded={open}
        aria-controls={listboxId}
      >
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
          <polyline points="6 9 12 15 18 9" />
        </svg>
      </button>
      {open && !disabled && (
        <ul id={listboxId} ref={dropdownRef} className="searchable-select-dropdown" role="listbox">
          <li
            id={`${listboxId}-empty`}
            role="option"
            aria-selected={value === ""}
            className={`searchable-select-option searchable-select-option-empty ${highlight === -1 ? "highlight" : ""}`}
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => selectOption("")}
          >
            {emptyLabel}
          </li>
          {filtered.length === 0 ? (
            <li className="searchable-select-option searchable-select-no-results">No matches</li>
          ) : (
            filtered.map((opt, i) => (
              <li
                key={opt.value}
                id={`${listboxId}-option-${opt.value}`}
                role="option"
                aria-selected={opt.value === value}
                className={`searchable-select-option ${i === highlight ? "highlight" : ""}`}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => selectOption(opt.value, opt.data)}
              >
                {opt.label}
              </li>
            ))
          )}
        </ul>
      )}
    </div>
  );
}
