import { defineConfig } from '@playwright/test'
export default defineConfig({
  testDir: './e2e',
  workers: 1,
  timeout: 45_000,
  use: {
    baseURL: 'http://127.0.0.1:3000',
    channel: process.env.PW_CHANNEL || 'chrome',
    viewport: { width: 1400, height: 900 },
  },
})
