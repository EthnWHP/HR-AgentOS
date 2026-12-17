import { fileURLToPath } from 'node:url'
import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'

const local = (path: string) => fileURLToPath(new URL(path, import.meta.url))
export default defineConfig({
  root: local('.'),
  envDir: false,
  base: './',
  server: {
    host: '127.0.0.1',
    port: 4174,
    strictPort: true,
    hmr: false,
    fs: { allow: [local('..'), local('../../docs/examples')] },
  },
  resolve: { alias: [{ find: /^\.\.\/platform$/, replacement: local('./platform.ts') }] },
  plugins: [
    vue(),
    {
      name: 'offline-script',
      apply: 'build',
      transformIndexHtml(html) {
        // file:// cannot load CORS module scripts. Inline dynamic imports in a classic bundle.
        return html.replace('type="module"', 'defer').replaceAll(' crossorigin', '')
      },
    },
  ],
  build: {
    outDir: '../../showcase/demo',
    emptyOutDir: true,
    license: { fileName: 'THIRD-PARTY-NOTICES.txt' },
    modulePreload: false,
    rollupOptions: { output: { format: 'iife', inlineDynamicImports: true } },
  },
})
