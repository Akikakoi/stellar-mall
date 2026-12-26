<template>
  <div class="login-page">
    <!-- 顶栏隐藏后的轻量导航：返回商城 / 主题切换 -->
    <div class="page-chrome">
      <router-link to="/" class="chrome-btn back-btn">
        <el-icon :size="15"><ArrowLeft /></el-icon>
        <span>返回商城</span>
      </router-link>
      <button
        type="button"
        class="chrome-btn theme-btn"
        :aria-label="isDark ? '切换到浅色模式' : '切换到深色模式'"
        :title="isDark ? '切换到浅色模式' : '切换到深色模式'"
        @click="onToggleTheme"
      >
        <el-icon :size="17"><Sunny v-if="isDark" /><Moon v-else /></el-icon>
      </button>
    </div>

    <main class="login-shell">
      <div class="login-card">
        <header class="card-header">
          <!-- “星耀”四芒星符号：小尺寸点到为止，不套色块徽章 -->
          <svg class="brand-star" viewBox="0 0 32 32" aria-hidden="true">
            <path
              d="M16 2.5c.9 7.9 5.6 12.6 13.5 13.5-7.9.9-12.6 5.6-13.5 13.5-.9-7.9-5.6-12.6-13.5-13.5 7.9-.9 12.6-5.6 13.5-13.5Z"
              fill="currentColor"
            />
          </svg>
          <p class="eyebrow">STELLAR MALL</p>
          <h1 class="title">星耀商城</h1>
          <p class="subtitle">{{ loginMode === 'password' ? '欢迎回来，登录后继续你的购物之旅' : '验证邮箱即可登录，未注册自动创建账号' }}</p>
        </header>

        <!-- 分段式登录方式切换：键盘左右方向键也可切换 -->
        <div
          ref="tabsRef"
          class="login-tabs"
          role="tablist"
          aria-label="登录方式"
          @keydown="onTabsKeydown"
        >
          <span
            class="tab-pill"
            :class="{ 'is-email': loginMode === 'email' }"
            aria-hidden="true"
          ></span>
          <button
            type="button"
            role="tab"
            class="tab"
            :class="{ active: loginMode === 'password' }"
            :aria-selected="loginMode === 'password'"
            :tabindex="loginMode === 'password' ? 0 : -1"
            @click="switchMode('password')"
          >密码登录</button>
          <button
            type="button"
            role="tab"
            class="tab"
            :class="{ active: loginMode === 'email' }"
            :aria-selected="loginMode === 'email'"
            :tabindex="loginMode === 'email' ? 0 : -1"
            @click="switchMode('email')"
          >验证码登录</button>
        </div>

        <el-form
          ref="formRef"
          :model="form"
          :rules="rules"
          label-width="0"
          class="login-form"
          @submit.prevent="handleLogin"
        >
          <Transition name="mode-fade" mode="out-in">
            <!-- 密码模式 -->
            <div v-if="loginMode === 'password'" key="password" class="mode-fields" role="tabpanel">
              <el-form-item prop="email">
                <div class="field">
                  <label class="field-label" for="login-email">邮箱</label>
                  <el-input
                    id="login-email"
                    v-model="form.email"
                    placeholder="name@example.com"
                    size="large"
                    autocomplete="email"
                  />
                </div>
              </el-form-item>
              <el-form-item prop="password">
                <div class="field">
                  <label class="field-label" for="login-password">密码</label>
                  <el-input
                    id="login-password"
                    v-model="form.password"
                    type="password"
                    placeholder="输入登录密码"
                    size="large"
                    autocomplete="current-password"
                    show-password
                  />
                </div>
              </el-form-item>
            </div>

            <!-- 验证码模式 -->
            <div v-else key="email" class="mode-fields" role="tabpanel">
              <el-form-item prop="email">
                <div class="field">
                  <label class="field-label" for="login-email-code">邮箱</label>
                  <el-input
                    id="login-email-code"
                    v-model="form.email"
                    placeholder="name@example.com"
                    size="large"
                    autocomplete="email"
                  />
                </div>
              </el-form-item>
              <el-form-item prop="code">
                <div class="field">
                  <label class="field-label" for="login-code">邮箱验证码</label>
                  <div class="code-row">
                    <el-input
                      id="login-code"
                      v-model="form.code"
                      placeholder="6 位验证码"
                      size="large"
                      autocomplete="one-time-code"
                      inputmode="numeric"
                    />
                    <el-button
                      class="code-btn"
                      :disabled="codeCountdown > 0 || sendingCode"
                      :loading="sendingCode"
                      size="large"
                      @click="sendCode"
                    >
                      {{ codeCountdown > 0 ? `${codeCountdown}s 后重发` : '获取验证码' }}
                    </el-button>
                  </div>
                </div>
              </el-form-item>
              <!-- 图形验证码（登录提交时校验） -->
              <el-form-item prop="captchaCode" class="last-item">
                <div class="field">
                  <label class="field-label" for="login-captcha">图形验证码</label>
                  <div class="captcha-row">
                    <el-input
                      id="login-captcha"
                      v-model="form.captchaCode"
                      placeholder="输入图中字符"
                      size="large"
                      autocomplete="off"
                    />
                    <button
                      type="button"
                      class="captcha-btn"
                      :class="{ 'is-loading': captchaLoading }"
                      :disabled="captchaLoading"
                      aria-label="刷新图形验证码"
                      title="看不清？点击刷新"
                      @click="refreshCaptcha"
                    >
                      <img v-if="captchaImage" :src="captchaImage" alt="图形验证码" class="captcha-img" />
                      <span v-else class="captcha-placeholder">{{ captchaLoading ? '加载中' : '点击加载' }}</span>
                    </button>
                  </div>
                </div>
              </el-form-item>
            </div>
          </Transition>

          <el-button
            type="primary"
            size="large"
            class="submit-btn"
            native-type="submit"
            :loading="loading"
            :disabled="sendingCode"
          >
            {{ loginMode === 'password' ? '登录' : '登录 / 注册' }}
          </el-button>
          <div class="links">
            <router-link to="/register" class="link-primary">注册新账号</router-link>
            <router-link to="/admin/login" class="link-muted">
              管理员登录
              <span class="link-arrow" aria-hidden="true">&rarr;</span>
            </router-link>
          </div>
        </el-form>
      </div>
    </main>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, nextTick, onUnmounted } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useUserStore } from '@/stores/user'
import { userRequest } from '@/api/request'
import { getCaptcha } from '@/api/mall'
import { ElMessage } from 'element-plus'
import { ArrowLeft, Sunny, Moon } from '@element-plus/icons-vue'
import { useTheme } from '@/composables/useTheme'

type LoginMode = 'password' | 'email'

const router = useRouter()
const route = useRoute()
const userStore = useUserStore()
const { isDark, toggleTheme } = useTheme()
const formRef = ref<any>(null)
const tabsRef = ref<HTMLElement | null>(null)
const loading = ref(false)
const loginMode = ref<LoginMode>('password')
const sendingCode = ref(false)
const codeCountdown = ref(0)
let timer: ReturnType<typeof setInterval> | null = null

// E3: 图形验证码状态
const captchaId = ref('')
const captchaImage = ref('')
const captchaLoading = ref(false)

const form = reactive<any>({
  email: '',
  password: '',
  code: '',
  captchaCode: ''
})

const emailRule: Record<string, any> = { type: 'email', message: '邮箱格式不正确', trigger: 'blur' }

const rules: Record<string, any> = {
  email: [{ required: true, message: '请输入邮箱', trigger: 'blur' }, emailRule],
  password: [{ required: true, message: '请输入密码', trigger: 'blur' }],
  code: [{ required: true, message: '请输入验证码', trigger: 'blur' }],
  captchaCode: [{ required: true, message: '请输入图形验证码', trigger: 'blur' }]
}

function onToggleTheme(e: MouseEvent) {
  const el = e.currentTarget as HTMLElement | null
  if (!el) {
    toggleTheme()
    return
  }
  const rect = el.getBoundingClientRect()
  toggleTheme({ x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 })
}

function onTabsKeydown(e: KeyboardEvent) {
  if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return
  e.preventDefault()
  const nextMode: LoginMode = loginMode.value === 'password' ? 'email' : 'password'
  switchMode(nextMode)
  nextTick(() => {
    const index = nextMode === 'password' ? 0 : 1
    tabsRef.value?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[index]?.focus()
  })
}

/**
 * 拉取图形验证码图片（E3）
 */
async function refreshCaptcha() {
  if (captchaLoading.value) return
  captchaLoading.value = true
  try {
    const res = await getCaptcha()
    captchaId.value = res.captchaId
    captchaImage.value = res.imageBase64
    form.captchaCode = ''
  } catch (e: any) {
    // 拦截器已统一提示，这里静默
  } finally {
    captchaLoading.value = false
  }
}

/**
 * 切换登录方式（密码登录 / 验证码登录）
 */
function switchMode(mode: LoginMode) {
  if (mode === loginMode.value) return
  loginMode.value = mode
  form.code = ''
  form.password = ''
  form.captchaCode = ''
  formRef.value?.clearValidate?.()
  // 切到验证码模式时自动加载一张图形验证码
  if (mode === 'email' && !captchaImage.value) {
    refreshCaptcha()
  }
}

/**
 * 发送邮箱验证码，含 60 秒倒计时
 * 直接发送，无需图形验证码；图形验证码在登录提交时校验
 */
async function sendCode() {
  if (!form.email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(form.email)) {
    ElMessage.warning('请输入正确的邮箱地址')
    return
  }
  sendingCode.value = true
  try {
    const res: any = await userRequest({
      url: '/user/email-code/send',
      method: 'post',
      data: {
        email: form.email,
        type: 'LOGIN'
      },
      __silent: true
    })
    if (res && res.devCode) {
      // 开发模式（未配置 SMTP）：接口直接返回验证码，自动填入并提示
      form.code = res.devCode
      ElMessage.success(`开发模式验证码：${res.devCode}（已自动填入）`)
    } else {
      ElMessage.success('验证码已发送，请查收邮箱')
    }
    if (timer) clearInterval(timer)
    codeCountdown.value = 60
    timer = setInterval(() => {
      codeCountdown.value--
      if (codeCountdown.value <= 0) {
        if (timer) clearInterval(timer)
        timer = null
      }
    }, 1000)
  } catch (e: any) {
    // 拦截器已统一提示
  } finally {
    sendingCode.value = false
  }
}

/**
 * 处理登录提交
 * 邮箱验证码模式：连同图形验证码一起提交，后端先校验图形验证码再校验邮箱验证码
 */
async function handleLogin() {
  if (loading.value || !formRef.value) return
  try {
    await formRef.value.validate()
  } catch (e: any) {
    return
  }
  loading.value = true
  try {
    if (loginMode.value === 'email') {
      await userStore.emailLogin({
        email: form.email,
        type: 'LOGIN',
        code: form.code,
        captchaId: captchaId.value,
        captchaCode: form.captchaCode
      })
    } else {
      await userStore.login({ email: form.email, password: form.password })
    }
    ElMessage.success('登录成功')
    const redirect = route.query.redirect || '/'
    router.push(redirect as string)
  } catch (e: any) {
    // 邮箱登录失败时刷新图形验证码（一次性使用），让用户重试
    if (loginMode.value === 'email') {
      refreshCaptcha()
    }
  } finally {
    loading.value = false
  }
}

onUnmounted(() => {
  if (timer) clearInterval(timer)
  timer = null
})
</script>

<style scoped>
.login-page {
  /* 局部材质变量：双主题下输入面与占位色对比度都收敛到可读区间 */
  --login-field-bg: rgba(255, 255, 255, 0.64);
  --login-field-bg-hover: rgba(255, 255, 255, 0.86);
  --login-field-border: rgba(0, 0, 0, 0.08);
  --login-placeholder: #6e6e78;
  --login-tab-track: rgba(0, 0, 0, 0.04);
  --login-tab-pill: rgba(255, 255, 255, 0.94);
  --login-pill-shadow: 0 2px 8px rgba(0, 0, 0, 0.06), 0 1px 2px rgba(0, 0, 0, 0.04);
  --login-accent-text: #0071e3;
  --login-accent-hover: #0077ed;
  --login-code-bg: rgba(0, 113, 227, 0.09);

  min-height: 100vh;
  display: flex;
  flex-direction: column;
  position: relative;
  padding: 88px 20px 56px;
}

html.theme-dark .login-page {
  --login-field-bg: rgba(255, 255, 255, 0.06);
  --login-field-bg-hover: rgba(255, 255, 255, 0.09);
  --login-field-border: rgba(255, 255, 255, 0.11);
  --login-placeholder: #a6a6ae;
  --login-tab-track: rgba(255, 255, 255, 0.06);
  --login-tab-pill: rgba(255, 255, 255, 0.13);
  --login-pill-shadow: 0 2px 8px rgba(0, 0, 0, 0.22);
  --login-accent-text: #5ea8ff;
  --login-accent-hover: #82bcff;
  --login-code-bg: rgba(0, 113, 227, 0.2);
}

/* 页角轻导航（返回商城 / 主题切换） */
.page-chrome {
  position: fixed;
  top: 24px;
  left: 28px;
  right: 28px;
  z-index: 20;
  display: flex;
  align-items: center;
  justify-content: space-between;
  pointer-events: none;
}
.chrome-btn {
  pointer-events: auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  height: 40px;
  min-width: 40px;
  padding: 0 14px;
  border-radius: 999px;
  border: 1px solid var(--glass-border);
  background: var(--glass-bg);
  backdrop-filter: var(--backdrop-blur);
  -webkit-backdrop-filter: var(--backdrop-blur);
  color: var(--text-secondary);
  font-family: inherit;
  font-size: 13px;
  font-weight: 500;
  line-height: 1;
  cursor: pointer;
  box-shadow: inset 0 1px 0 var(--glass-highlight);
  transition:
    color var(--transition-color),
    background-color var(--transition-color),
    border-color var(--transition-color),
    transform var(--dur-2) var(--ease-out);
}
.theme-btn {
  width: 40px;
  padding: 0;
}
.chrome-btn:hover {
  color: var(--text-primary);
  border-color: var(--border-base);
}
.chrome-btn:active {
  transform: scale(0.96);
}
.chrome-btn:focus-visible {
  outline: none;
  box-shadow: var(--focus-ring);
  color: var(--text-primary);
}

.login-shell {
  flex: 1;
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
}

.login-card {
  width: 100%;
  max-width: 440px;
  padding: 40px 44px 36px;
  /* 全站统一磨砂材质：透出大理石背景与顶部内高光，不用实底 --bg-card。
     注意：不对卡片本身做 opacity 动画，否则前几帧 backdrop-filter 取样不到背景。 */
  background: var(--glass-bg);
  backdrop-filter: var(--backdrop-blur) saturate(160%);
  -webkit-backdrop-filter: var(--backdrop-blur) saturate(160%);
  border: 1px solid var(--glass-border);
  border-radius: var(--radius-xl);
  box-shadow: var(--glass-shadow), inset 0 1px 0 var(--glass-highlight);
  animation: card-rise var(--dur-4) var(--ease-out) both;
}
@keyframes card-rise {
  from { transform: translateY(var(--move-3)); }
  to { transform: translateY(0); }
}

/* 品牌与排版层级 */
.card-header {
  text-align: center;
  margin-bottom: 28px;
}
.brand-star {
  width: 26px;
  height: 26px;
  color: var(--brand-primary);
  display: block;
  margin: 0 auto 12px;
}
.eyebrow {
  margin: 0 0 8px;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.2em;
  text-indent: 0.2em;
  color: var(--text-secondary);
}
.title {
  margin: 0 0 10px;
  font-size: 28px;
  font-weight: 600;
  line-height: 1.25;
  letter-spacing: 0.02em;
  color: var(--text-primary);
}
.subtitle {
  margin: 0;
  font-size: 14px;
  line-height: 1.6;
  color: var(--text-secondary);
}

/* 分段式登录方式切换 */
.login-tabs {
  position: relative;
  display: grid;
  grid-template-columns: 1fr 1fr;
  padding: 4px;
  height: 52px;
  margin-bottom: 28px;
  border-radius: 16px;
  background: var(--login-tab-track);
  isolation: isolate;
}
.tab-pill {
  position: absolute;
  top: 4px;
  left: 4px;
  width: calc(50% - 4px);
  height: calc(100% - 8px);
  border-radius: 12px;
  background: var(--login-tab-pill);
  box-shadow: var(--login-pill-shadow);
  transform: translateX(0);
  transition: transform var(--dur-3) var(--ease-out);
  z-index: 0;
}
.tab-pill.is-email {
  transform: translateX(100%);
}
.tab {
  position: relative;
  z-index: 1;
  appearance: none;
  border: 0;
  margin: 0;
  background: transparent;
  border-radius: 12px;
  font-family: inherit;
  font-size: 14px;
  font-weight: 500;
  color: var(--text-secondary);
  cursor: pointer;
  user-select: none;
  transition: color var(--transition-color);
}
.tab:hover {
  color: var(--text-primary);
}
.tab.active {
  color: var(--text-primary);
  font-weight: 600;
}
.tab:focus-visible {
  outline: none;
  box-shadow: 0 0 0 2px var(--brand-primary) inset;
}

/* 表单与输入面 */
.login-form :deep(.el-form-item) {
  margin-bottom: 24px;
  display: block;
}
.login-form :deep(.el-form-item.last-item) {
  margin-bottom: 8px;
}
.login-form :deep(.el-form-item.is-error .el-input__wrapper),
.login-form :deep(.el-form-item.is-error .el-input__wrapper:hover),
.login-form :deep(.el-form-item.is-error .el-input__wrapper.is-focus) {
  box-shadow: 0 0 0 1px var(--status-danger) inset !important;
}
.login-form :deep(.el-form-item__error) {
  font-size: 12px;
  line-height: 1.4;
  padding-top: 4px;
}
.field {
  width: 100%;
}
.field-label {
  display: block;
  margin-bottom: 8px;
  font-size: 13px;
  font-weight: 500;
  line-height: 1.4;
  color: var(--text-secondary);
  cursor: pointer;
}

.login-card :deep(.el-input__wrapper) {
  min-height: 48px;
  padding: 0 16px;
  border-radius: var(--radius-md);
  background: var(--login-field-bg);
  box-shadow: 0 0 0 1px var(--login-field-border) inset !important;
  transition: background-color var(--transition-color), box-shadow var(--transition-color);
}
.login-card :deep(.el-input__wrapper:hover) {
  background: var(--login-field-bg-hover);
  box-shadow: 0 0 0 1px var(--login-field-border) inset !important;
}
.login-card :deep(.el-input__wrapper.is-focus),
.login-card :deep(.el-input__wrapper:focus-within) {
  background: var(--login-field-bg-hover);
  box-shadow:
    0 0 0 1.5px var(--brand-primary) inset,
    0 0 0 4px rgba(0, 113, 227, 0.12) !important;
}
.login-card :deep(.el-input__inner) {
  font-size: 15px;
  color: var(--text-primary);
  --el-text-color-placeholder: var(--login-placeholder);
}
.login-card :deep(.el-input__inner::placeholder) {
  color: var(--login-placeholder);
  opacity: 1;
}
.login-card :deep(.el-input__password),
.login-card :deep(.el-input__suffix-inner) {
  color: var(--text-secondary);
}

/* 验证码双栏 */
.code-row,
.captcha-row {
  display: flex;
  gap: 10px;
  align-items: stretch;
  width: 100%;
}
.code-row :deep(.el-input),
.captcha-row :deep(.el-input) {
  flex: 1;
  min-width: 0;
}

.code-btn.el-button {
  flex-shrink: 0;
  height: 48px;
  min-width: 118px;
  margin: 0;
  padding: 0 16px;
  border-radius: var(--radius-md);
  border: 1px solid transparent;
  background: var(--login-code-bg);
  color: var(--login-accent-text);
  font-size: 14px;
  font-weight: 500;
}
.code-btn.el-button:not(.is-disabled):hover {
  background: rgba(0, 113, 227, 0.16);
  border-color: var(--brand-primary-border);
  color: var(--login-accent-hover);
}
.code-btn.el-button.is-disabled {
  background: var(--login-tab-track);
  color: var(--text-secondary);
  opacity: 1;
}

/* 图形验证码：做成真正的按钮，键盘可触发、触控高度对齐输入框 */
.captcha-btn {
  appearance: none;
  flex-shrink: 0;
  width: 120px;
  height: 48px;
  padding: 0;
  border: 1px solid var(--login-field-border);
  border-radius: var(--radius-md);
  background: #f4f6f9;
  overflow: hidden;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: border-color var(--transition-color), box-shadow var(--transition-color), opacity var(--dur-1) ease;
}
.captcha-btn:hover:not(.is-loading) {
  border-color: var(--brand-primary);
}
.captcha-btn:focus-visible {
  outline: none;
  box-shadow: 0 0 0 2px var(--brand-primary), 0 0 0 5px rgba(0, 113, 227, 0.15);
}
.captcha-btn.is-loading {
  cursor: wait;
  opacity: 0.7;
}
.captcha-img {
  width: 100%;
  height: 100%;
  display: block;
  /* 原图 120x40 与 48px 高按钮宽高比不同，contain 保证左右字符不被放大裁切 */
  object-fit: contain;
  border-radius: 10px;
  user-select: none;
}
.captcha-placeholder {
  color: #5f6470;
  font-size: 13px;
  user-select: none;
}

/* 登录方式切换过渡：只动子容器，不动玻璃卡片自身 */
.mode-fields {
  display: block;
}
.mode-fade-enter-active {
  transition: opacity var(--dur-2) var(--ease-out), transform var(--dur-2) var(--ease-out);
}
.mode-fade-leave-active {
  transition: opacity var(--dur-1) var(--ease-exit), transform var(--dur-1) var(--ease-exit);
}
.mode-fade-enter-from {
  opacity: 0;
  transform: translateY(var(--move-1));
}
.mode-fade-leave-to {
  opacity: 0;
  transform: translateY(calc(var(--move-1) * -1));
}

/* 主按钮与次级链接 */
.submit-btn.el-button {
  width: 100%;
  margin: 8px 0 20px;
  height: 48px;
  border-radius: var(--radius-md);
  border-color: transparent;
  background-color: var(--brand-primary);
  font-size: 15px;
  font-weight: 600;
  letter-spacing: 0.04em;
  box-shadow: 0 6px 16px -6px rgba(0, 113, 227, 0.45);
  transition:
    transform var(--dur-2) var(--ease-out),
    background-color var(--transition-color),
    box-shadow var(--transition-color);
}
.submit-btn.el-button:hover,
.submit-btn.el-button:focus-visible {
  background-color: var(--brand-primary-hover);
  box-shadow: 0 8px 22px -6px rgba(0, 113, 227, 0.52);
}
.submit-btn.el-button:active {
  background-color: var(--brand-primary-active);
}

.links {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 14px;
  line-height: 1.5;
}
.links a {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-height: 32px;
  border-radius: 6px;
  transition: color var(--transition-color);
}
.links a:focus-visible {
  outline: none;
  box-shadow: var(--focus-ring);
}
.link-primary {
  color: var(--login-accent-text);
  font-weight: 500;
}
.link-primary:hover {
  color: var(--login-accent-hover);
  text-decoration: underline;
  text-underline-offset: 4px;
}
.link-muted {
  color: var(--text-secondary);
}
.link-muted:hover {
  color: var(--text-primary);
}
.link-arrow {
  transition: transform var(--dur-2) var(--ease-out);
}
.link-muted:hover .link-arrow {
  transform: translateX(2px);
}

@media (max-width: 600px) {
  .login-page {
    padding: 80px 16px 32px;
  }
  .page-chrome {
    top: 16px;
    left: 16px;
    right: 16px;
  }
  .login-shell {
    align-items: flex-start;
  }
  .login-card {
    padding: 32px 24px 28px;
    border-radius: var(--radius-lg);
  }
  .title {
    font-size: 26px;
  }
  .login-tabs {
    margin-bottom: 24px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .login-card {
    animation: none;
  }
  .tab-pill,
  .mode-fade-enter-active,
  .mode-fade-leave-active,
  .link-arrow {
    transition-property: opacity !important;
    transition-duration: var(--dur-1) !important;
  }
  .mode-fade-enter-from,
  .mode-fade-leave-to {
    transform: none;
  }
}
</style>
