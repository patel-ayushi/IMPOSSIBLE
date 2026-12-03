import { defineConfig } from '@playwright/test'

// Isolated stack: its own backend port and a throwaway Relate store, so E2E never touches the demo database.
const API_PORT = 8788
const WEB_PORT = 5174
const DB = `${process.env.TMPDIR ?? '/tmp'}/impossible-e2e-${Date.now()}.rl`

export default defineConfig({
  testDir: './e2e',
  timeout: 90_000,
  workers: 1,
  reporter: [['list']],
  use: { baseURL: `http://127.0.0.1:${WEB_PORT}`, viewport: { width: 1600, height: 1000 }, trace: 'retain-on-failure' },
  webServer: [
    {
      command: `uv run uvicorn impossible.api.app:app --port ${API_PORT}`,
      cwd: '../backend',
      env: { IMPOSSIBLE_DB: DB },
      url: `http://127.0.0.1:${API_PORT}/api/v1/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: `npx vite --port ${WEB_PORT} --strictPort --bypass-lock`,
      env: { IMPOSSIBLE_API: `http://127.0.0.1:${API_PORT}` },
      url: `http://127.0.0.1:${WEB_PORT}`,
      reuseExistingServer: false,
      timeout: 60_000,
    },
  ],
})
