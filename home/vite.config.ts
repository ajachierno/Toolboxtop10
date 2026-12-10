import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The page is prerendered (see prerender.mjs); the scripts and CSS go to docs/home-assets/ with hashed
// names. React and the app code rarely change, so they sit in their own files that browsers keep between
// visits. The data changes with every price pass, so it gets a file of its own.
export default defineConfig(({ isSsrBuild }) => ({
  plugins: [react()],
  base: './',
  build: isSsrBuild
    ? {}
    : {
        assetsDir: 'home-assets',
        rolldownOptions: {
          output: {
            codeSplitting: {
              groups: [
                { name: 'vendor', test: /node_modules/ },
                { name: 'data', test: /[\\/]src[\\/]data[\\/]/ },
              ],
            },
          },
        },
      },
}))
