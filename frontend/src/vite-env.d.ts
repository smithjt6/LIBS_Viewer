/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_SESSION_TOKEN?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
