import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath } from 'url'

export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url))
    }
  },
  test: {
    // jsdom 模拟浏览器环境（localStorage / sessionStorage / DOM）
    environment: 'jsdom',
    // 全局 vi / describe / it / expect，不用每个文件手动 import
    globals: true,
    // 测试文件匹配规则
    include: ['src/**/*.{test,spec}.{js,ts}'],
    // CSS 导入不报错
    css: false,
    // 覆盖率配置：CI 用 npm run test:coverage 执行并在低于阈值时失败
    // 阈值基线（2026-12 实测）：Stmts/Lines 31.5%、Branch 77.0%、Funcs 70.7%，留少量余量
    coverage: {
      provider: 'v8',
      include: ['src/utils/**', 'src/stores/**', 'src/composables/**'],
      reporter: ['text', 'lcov'],
      thresholds: {
        statements: 30,
        branches: 75,
        functions: 68,
        lines: 30
      }
    }
  }
})
