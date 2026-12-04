import { defineConfig } from 'vitest/config';
import { fileURLToPath, URL } from 'node:url';
import vue from '@vitejs/plugin-vue';

export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
      '@codemirror/lang-ini': fileURLToPath(
        new URL('./src/utils/codemirror-lang-ini.ts', import.meta.url),
      ),
    },
  },
  test: {
    environment: 'jsdom',
    include: ['tests/vitest/**/*.test.ts'],
    clearMocks: true,
    restoreMocks: true,
  },
});
