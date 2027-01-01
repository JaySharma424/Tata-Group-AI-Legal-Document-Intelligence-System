import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  const isDev = mode === 'development'

  return {
    plugins: [react()],
    server: {
      port: 5173,
      proxy: isDev
        ? {
            '/api': {
              target: 'http://localhost:8000',
              changeOrigin: true,
              ws: true,
            },
          }
        : undefined,
    },
  }
})
