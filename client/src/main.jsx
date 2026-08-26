import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { registerSW } from 'virtual:pwa-register'
import '@fontsource-variable/inter/wght.css'
import '@fontsource/noto-sans-myanmar/400.css'
import App from './App.jsx'
import { syncOfflineQueue } from './api.js'
import './styles.css'

registerSW({ immediate: true })
window.addEventListener('online', () => syncOfflineQueue().catch(() => {}))
syncOfflineQueue().catch(() => {})

if ('launchQueue' in window) {
  window.launchQueue.setConsumer(async launchParams => {
    const handle = launchParams.files?.[0]
    if (handle) window.dispatchEvent(new CustomEvent('unisyn-file', { detail: await handle.getFile() }))
  })
}

createRoot(document.getElementById('root')).render(
  <StrictMode><App /></StrictMode>,
)
