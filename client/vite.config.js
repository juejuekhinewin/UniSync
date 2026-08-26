import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import { VitePWA } from 'vite-plugin-pwa'
import { resolve } from 'node:path'

export default defineConfig({
  plugins: [
    react(),
    VitePWA({
      registerType: 'autoUpdate',
      manifest: {
        name: 'UniSync',
        short_name: 'UniSync',
        description: 'Turn lectures and meetings into knowledge you can use.',
        theme_color: '#533afd',
        background_color: '#f6f9fc',
        display: 'standalone',
        start_url: '/',
        icons: [
          { src: '/icon.svg', sizes: 'any', type: 'image/svg+xml', purpose: 'any maskable' },
        ],
        file_handlers: [{
          action: '/?file=1',
          accept: { 'audio/mpeg': ['.mp3'], 'audio/mp4': ['.m4a'] },
        }],
      },
      workbox: {
        navigateFallback: '/index.html',
        globPatterns: ['**/*.{js,css,html,svg,woff2}'],
        importScripts: ['/push-sw.js'],
      },
    }),
  ],
  server: {
    port: 5173,
    proxy: { '/api': 'http://127.0.0.1:5000' },
  },
  build: {
    outDir: resolve(import.meta.dirname, '../app/static'),
    emptyOutDir: true,
  },
})
