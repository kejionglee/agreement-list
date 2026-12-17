import { useEffect, useRef, useState } from "react";

import { loadMapsOnce, onMapsAuthFailure } from "../googleMapsLoader";

export interface StructuredAddress {
  street?: string;
  unitLevel?: string;
  city?: string;
  state?: string;
  postcode?: string;
  full: string;
}

interface AddressAutocompleteProps {
  value: string;
  onChange: (value: string) => void;
  onManualChange?: (value: string) => void;
  onStructuredChange?: (fields: StructuredAddress) => void;
  onLoadError?: (reason: string) => void;
  placeholder?: string;
  fallbackPlaceholder?: string;
  id?: string;
  className?: string;
  disabled?: boolean;
}

/* ── Parse addressComponents from the new Place object ────────────────────── */

function parsePlace(place: any): StructuredAddress {
  const full: string = place.formattedAddress || "";
  const components: any[] = place.addressComponents || [];

  const get = (type: string) => {
    const c = components.find((c: any) => c.types?.includes(type));
    return c?.longText || c?.long_name || "";
  };

  const streetNumber = get("street_number");
  const route = get("route");
  const street = [streetNumber, route].filter(Boolean).join(" ").trim() || undefined;
  const unitLevel = get("subpremise") || get("premise") || undefined;
  const city = get("locality") || get("administrative_area_level_2") || undefined;
  const state = get("administrative_area_level_1") || undefined;
  const postcode = get("postal_code") || undefined;

  return { street, unitLevel, city, state, postcode, full };
}

/* ── Component ────────────────────────────────────────────────────────────── */

export function AddressAutocomplete({
  value,
  onChange,
  onManualChange,
  onStructuredChange,
  onLoadError,
  placeholder = "Search address with Google Maps or type here",
  fallbackPlaceholder = "Enter the full address manually",
  id,
  className,
  disabled,
}: AddressAutocompleteProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const acRef = useRef<any>(null);
  const lastReported = useRef(value);
  const [fallback, setFallback] = useState(false);
  const [loading, setLoading] = useState(true);

  const apiKey = (import.meta.env?.VITE_GOOGLE_MAPS_API_KEY ?? "").trim();
  const latest = useRef({ value, onChange, onManualChange, onStructuredChange, onLoadError, placeholder, disabled, id });
  latest.current = { value, onChange, onManualChange, onStructuredChange, onLoadError, placeholder, disabled, id };

  // Sync value from parent (external changes like "select existing landlord")
  useEffect(() => {
    if (acRef.current && value !== lastReported.current) {
      acRef.current.value = value;
      lastReported.current = value;
    }
  }, [value]);

  useEffect(() => {
    if (!acRef.current) return;
    acRef.current.disabled = Boolean(disabled);
    acRef.current.placeholder = placeholder;
    if (id) acRef.current.id = id;
  }, [disabled, id, placeholder]);

  useEffect(() => {
    if (!apiKey || !containerRef.current) {
      setFallback(true);
      latest.current.onLoadError?.("Google Maps search is not configured. Enter the full address below.");
      return;
    }

    let cancelled = false;
    const fail = (reason: string) => {
      if (cancelled) return;
      const typedValue = String(acRef.current?.value ?? latest.current.value);
      if (typedValue.trim()) latest.current.onManualChange?.(typedValue);
      setFallback(true);
      latest.current.onLoadError?.(reason);
    };
    const unsubscribe = onMapsAuthFailure(() => fail("Google Maps could not authorize address search. Enter the full address below."));

    (async () => {
      try {
        await loadMapsOnce(apiKey);
        if (cancelled || !containerRef.current) return;
        const places = (window as any).google?.maps?.places;
        const PlaceAutocompleteElement = places?.PlaceAutocompleteElement;

        if (!PlaceAutocompleteElement) {
          fail("Google Maps search could not load. Enter the full address below.");
          return;
        }

        const el = new PlaceAutocompleteElement();
        el.value = latest.current.value;
        el.placeholder = latest.current.placeholder;
        el.disabled = Boolean(latest.current.disabled);
        if (latest.current.id) el.id = latest.current.id;
        el.setAttribute("aria-label", "Search property address");
        el.style.width = "100%";
        containerRef.current.appendChild(el);
        acRef.current = el;
        setLoading(false);

        el.addEventListener("input", () => {
          const nextValue = String(el.value ?? "");
          lastReported.current = nextValue;
          latest.current.onChange(nextValue);
        });

        // Place selected from autocomplete dropdown
        el.addEventListener("gmp-select", async (event: any) => {
          try {
            const prediction = event.placePrediction;
            if (!prediction) return;
            const place = prediction.toPlace();
            await place.fetchFields({ fields: ["formattedAddress", "addressComponents"] });
            if (cancelled) return;

            const addr: string = place.formattedAddress || "";
            if (addr) {
              el.value = addr;
              lastReported.current = addr;
              latest.current.onChange(addr);
              latest.current.onStructuredChange?.(parsePlace(place));
            }
          } catch {
            fail("Google Maps could not retrieve this address. Enter the full address below.");
          }
        });
        el.addEventListener("gmp-error", () => {
          fail("Google Maps could not complete address search. Enter the full address below.");
        });
      } catch {
        fail("Google Maps search could not load. Enter the full address below.");
      }
    })();

    return () => {
      cancelled = true;
      unsubscribe();
      if (acRef.current && containerRef.current?.contains(acRef.current)) {
        containerRef.current.removeChild(acRef.current);
      }
      acRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [apiKey]);

  // Fallback: plain input (no Google Maps)
  if (fallback || !apiKey) {
    return (
      <input
        type="text"
        id={id}
        className={className}
        value={value}
        onChange={(e) => {
          onChange(e.target.value);
          onManualChange?.(e.target.value);
        }}
        placeholder={fallbackPlaceholder}
        disabled={disabled}
        autoComplete="off"
      />
    );
  }

  return (
    <div ref={containerRef} className={`gmp-ac-wrap${className ? ` ${className}` : ""}`} aria-busy={loading}>
      {loading && <span className="property-help" role="status">Loading Google Maps search…</span>}
    </div>
  );
}
