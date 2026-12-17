import js from '@eslint/js'
import tseslint from 'typescript-eslint'
import pluginVue from 'eslint-plugin-vue'
import globals from 'globals'

export default tseslint.config(
  {
    ignores: ['dist/**', 'coverage/**', 'playwright-report/**', 'test-results/**', 'public/**']
  },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  // 只启用 essential 规则集：不做排版类检查（避免与现有代码风格大规模冲突），只抓正确性问题
  ...pluginVue.configs['flat/essential'],
  {
    files: ['**/*.vue'],
    languageOptions: {
      parserOptions: { parser: tseslint.parser }
    }
  },
  {
    languageOptions: {
      globals: { ...globals.browser }
    }
  },
  {
    // vitest 开了 globals: true，测试文件需要显式声明这些全局符号
    files: ['src/__tests__/**/*.{ts,js}'],
    languageOptions: {
      globals: {
        describe: 'readonly',
        it: 'readonly',
        test: 'readonly',
        expect: 'readonly',
        vi: 'readonly',
        beforeEach: 'readonly',
        afterEach: 'readonly',
        beforeAll: 'readonly',
        afterAll: 'readonly'
      }
    }
  },
  {
    files: ['*.config.{js,ts}', 'e2e/**/*.js'],
    languageOptions: {
      globals: { ...globals.node }
    }
  },
  {
    rules: {
      // 页面/布局组件允许单词命名（Login.vue、Register.vue 等）
      'vue/multi-word-component-names': 'off',
      // 项目中确实存在 any 的使用（第三方库边界），先降级为警告
      '@typescript-eslint/no-explicit-any': 'warn',
      '@typescript-eslint/no-unused-vars': ['warn', { argsIgnorePattern: '^_', varsIgnorePattern: '^_' }],
      'no-empty': ['warn', { allowEmptyCatch: true }]
    }
  }
)
