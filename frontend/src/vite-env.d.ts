/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_SESSION_TOKEN?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}

declare module 'plotly.js-gl2d-dist-min' {
  import type Plotly from 'plotly.js';
  const plotly: typeof Plotly;
  export default plotly;
}
