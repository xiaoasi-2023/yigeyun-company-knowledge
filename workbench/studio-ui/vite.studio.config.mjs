import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath, URL } from 'node:url'
export default defineConfig({
  root: fileURLToPath(new URL('./studio/', import.meta.url)), base: '/studio/', plugins: [vue()],
  build: {outDir: fileURLToPath(new URL('../../../studio-dist-next/', import.meta.url)), emptyOutDir: true, chunkSizeWarningLimit: 800},
})
