/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_GOOGLE_MAPS_API_KEY?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}

declare namespace google {
  namespace maps {
    function importLibrary(name: string): Promise<any>;
    namespace places {
      class PlaceAutocompleteElement extends HTMLElement {
        value: string;
        placeholder: string;
        disabled: boolean;
        addEventListener(event: string, callback: (e: any) => void): void;
      }
    }
  }
}

declare global {
  interface Window {
    google?: typeof google;
  }
}
