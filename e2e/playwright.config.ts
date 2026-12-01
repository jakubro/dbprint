/** Journeys and image goldens over the static site `dbprint docs build` writes for the reference example. */

import { defineConfig } from '@playwright/test'
import { toHaveScreenshot } from '../harness/goldens.mts'

const PORT = 8652

export default defineConfig({
  testDir: '.',
  testMatch: '*.spec.ts',
  snapshotPathTemplate: '{testDir}/snapshots/{arg}{ext}',
  workers: '20%',
  fullyParallel: true,
  reporter: [['list']],
  forbidOnly: true,
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    viewport: { width: 1400, height: 900 },
    deviceScaleFactor: 1,
    colorScheme: 'light',
    locale: 'en-US',
    timezoneId: 'UTC',
  },
  expect: { toHaveScreenshot },
  webServer: {
    command: `python3 -m http.server ${PORT} --bind 127.0.0.1 --directory "\${DBPRINT_E2E_SITE:-/tmp/dbprint--e2e-site}"`,
    url: `http://127.0.0.1:${PORT}/`,
    reuseExistingServer: false,
  },
})
