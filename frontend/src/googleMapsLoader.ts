declare global {
  interface Window {
    gm_authFailure?: () => void;
    __agreementMapsReady?: () => void;
  }
}

let loadPromise: Promise<void> | null = null;
const authListeners = new Set<() => void>();
let authHookInstalled = false;

export function onMapsAuthFailure(listener: () => void) {
  authListeners.add(listener);
  return () => { authListeners.delete(listener); };
}

/** The script's load event is NOT the readiness signal with loading=async. */
export function loadMapsOnce(apiKey: string): Promise<void> {
  if (loadPromise) return loadPromise;
  if (!authHookInstalled) {
    const previous = window.gm_authFailure;
    window.gm_authFailure = () => {
      loadPromise = null;
      authListeners.forEach((listener) => listener());
      previous?.();
    };
    authHookInstalled = true;
  }

  loadPromise = new Promise<void>((resolve, reject) => {
    let settled = false;
    let importing = false;
    let script: HTMLScriptElement | null = null;
    let poll: ReturnType<typeof setInterval> | undefined;
    const finish = (error?: Error) => {
      if (settled) return;
      settled = true;
      clearTimeout(timeout);
      clearInterval(poll);
      unsubscribe();
      // A late callback after a timeout must remain safe to invoke.
      if (window.__agreementMapsReady === ready) window.__agreementMapsReady = () => {};
      if (script) {
        script.onerror = null;
        if (error) script.remove();
      }
      if (error) reject(error);
      else resolve();
    };
    const ready = () => {
      if (settled || importing) return;
      const maps = (window as any).google?.maps;
      if (!maps?.importLibrary) return;
      importing = true;
      Promise.resolve().then(() => maps.importLibrary("places")).then((places) => {
        if (!places?.PlaceAutocompleteElement) throw new Error("Places autocomplete is unavailable");
        finish();
      }).catch((error: Error) => finish(error));
    };
    const unsubscribe = onMapsAuthFailure(() => finish(new Error("Google Maps authentication failed")));
    const timeout = setTimeout(() => finish(new Error("Google Maps load timed out")), 15_000);

    if ((window as any).google?.maps?.importLibrary) {
      ready();
    } else if (document.querySelector('script[src*="maps.googleapis.com/maps/api/js"]')) {
      // Cooperate with an existing script without replacing its callback.
      poll = setInterval(ready, 100);
    } else {
      window.__agreementMapsReady = ready;
      const params = new URLSearchParams({
        key: apiKey, loading: "async", callback: "__agreementMapsReady", v: "weekly",
      });
      script = document.createElement("script");
      script.src = `https://maps.googleapis.com/maps/api/js?${params}`;
      script.async = true;
      script.onerror = () => finish(new Error("Google Maps could not be reached"));
      document.head.appendChild(script);
    }
  }).catch((error) => {
    loadPromise = null;
    throw error;
  });
  return loadPromise;
}
