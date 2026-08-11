import { useEffect, useRef, useState } from "react";

declare global {
  interface Window {
    gm_authFailure?: () => void;
  }
}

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
  onLoadError?: () => void;
  placeholder?: string;
  fallbackPlaceholder?: string;
  id?: string;
  className?: string;
  disabled?: boolean;
}

/* ── Singleton Maps loader (one script tag, ever) ─────────────────────────── */

let _loadPromise: Promise<void> | null = null;

function loadMapsOnce(apiKey: string): Promise<void> {
  if (_loadPromise) return _loadPromise;

  _loadPromise = new Promise<void>((resolve, reject) => {
    // Already fully loaded?
    if ((window as any).google?.maps?.places?.PlaceAutocompleteElement) {
      resolve();
      return;
    }

    // Script tag already exists (e.g. from another instance) — wait for it
    if (document.querySelector('script[src*="maps.googleapis.com/maps/api/js"]')) {
      const t = setInterval(() => {
        if ((window as any).google?.maps?.places?.PlaceAutocompleteElement) {
          clearInterval(t);
          resolve();
        }
      }, 100);
      setTimeout(() => { clearInterval(t); reject(new Error("Maps load timeout")); }, 15_000);
      return;
    }

    const prev = window.gm_authFailure;
    window.gm_authFailure = () => {
      window.gm_authFailure = prev;
      _loadPromise = null;
      reject(new Error("Google Maps auth failure"));
    };

    const script = document.createElement("script");
    script.src = `https://maps.googleapis.com/maps/api/js?key=${apiKey}&libraries=places&loading=async`;
    script.async = true;
    script.onload = () => {
      window.gm_authFailure = prev;
      if ((window as any).google?.maps?.places) {
        resolve();
      } else {
        _loadPromise = null;
        reject(new Error("Places library not available after load"));
      }
    };
    script.onerror = () => {
      window.gm_authFailure = prev;
      _loadPromise = null;
      reject(new Error("Failed to load Google Maps script"));
    };
    document.head.appendChild(script);
  });
  _loadPromise = _loadPromise.catch((error) => {
    _loadPromise = null;
    throw error;
  });

  return _loadPromise;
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

  const apiKey = import.meta.env?.VITE_GOOGLE_MAPS_API_KEY ?? "";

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
      onLoadError?.();
      return;
    }

    let cancelled = false;

    (async () => {
      try {
        await loadMapsOnce(apiKey);
        if (cancelled || !containerRef.current) return;
        const places = (window as any).google?.maps?.places;
        const PlaceAutocompleteElement = places?.PlaceAutocompleteElement;

        if (!PlaceAutocompleteElement) {
          setFallback(true);
          onLoadError?.();
          return;
        }

        const el = new PlaceAutocompleteElement();
        el.value = value;
        el.placeholder = placeholder;
        el.disabled = Boolean(disabled);
        if (id) el.id = id;
        el.setAttribute("aria-label", placeholder);
        el.style.width = "100%";
        containerRef.current.appendChild(el);
        acRef.current = el;

        el.addEventListener("input", () => {
          const nextValue = String(el.value ?? "");
          lastReported.current = nextValue;
          onChange(nextValue);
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
              onChange(addr);
              if (onStructuredChange) {
                onStructuredChange(parsePlace(place));
              }
            }
          } catch {
            // Silently fail — user can still type manually
          }
        });
        el.addEventListener("gmp-error", () => {
          if (!cancelled) {
            const typedValue = String(el.value ?? "");
            lastReported.current = typedValue;
            onChange(typedValue);
            if (typedValue.trim()) onManualChange?.(typedValue);
            setFallback(true);
            onLoadError?.();
          }
        });
      } catch {
        if (!cancelled) {
          setFallback(true);
          onLoadError?.();
        }
      }
    })();

    return () => {
      cancelled = true;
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

  return <div ref={containerRef} className={`gmp-ac-wrap${className ? ` ${className}` : ""}`} />;
}
