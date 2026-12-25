import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// Vite dev server proxies `/api/*` straight to the local FastAPI backend (`scripts/dev_api.py`).
// `changeOrigin: true` rewrites the Host header to `127.0.0.1:8765`, satisfying StrictHostMiddleware
// without ever needing CORS!
export default defineConfig({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8765',
        changeOrigin: true,
      },
    },
  },
});
