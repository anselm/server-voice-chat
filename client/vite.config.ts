import { defineConfig } from 'vite';

export default defineConfig({
  server: {
    port: 8000,
  },
  envPrefix: 'VITE_',
});
