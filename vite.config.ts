declare const process: { env: Record<string, string | undefined> };

import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

const allowedHosts = (process.env.QUICKCUTS_ALLOWED_HOSTS ?? 'localhost,127.0.0.1')
  .split(',')
  .map((host: string) => host.trim())
  .filter(Boolean);

export default defineConfig({
  plugins: [react()],
  server: {
    host: process.env.QUICKCUTS_FRONTEND_HOST ?? '127.0.0.1',
    allowedHosts,
    proxy: {
      '/api': 'http://127.0.0.1:8000',
      '/licenses': 'http://127.0.0.1:8000',
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: './src/test/setup.ts',
  },
});
