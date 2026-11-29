import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// In dev, /api goes to the FastAPI server so the identity cookie stays same-origin.
// In production FastAPI serves the built files itself, so /api is relative there too.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5180,
    proxy: { '/api': process.env.API_TARGET ?? 'http://localhost:8000' },
  },
});
