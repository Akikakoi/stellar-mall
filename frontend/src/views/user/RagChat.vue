<template>
  <div class="layout">
    <!-- 移动端抽屉遮罩 -->
    <transition name="mask-fade">
      <div v-if="sidebarOpen" class="sidebar-mask" @click="sidebarOpen = false"></div>
    </transition>

    <aside class="sidebar" :class="{ open: sidebarOpen }">
      <div class="sb-head">
        <div class="brand" @click="goHome">
          <div class="brand-icon">
            <el-icon><ChatDotRound /></el-icon>
          </div>
          <div class="brand-text">
            <span class="brand-title">智电 AI 助手</span>
            <span class="brand-subtitle">你的智能购物顾问</span>
          </div>
        </div>
        <el-button class="new-chat" @click="startNew" :icon="Plus">
          <span>新建对话</span>
        </el-button>
      </div>

      <div class="sb-body" v-loading="loadingList">
        <div
          v-for="c in chatStore.conversations"
          :key="c.id"
          class="conv-item"
          :class="{ active: c.id === chatStore.activeId }"
          @click="switchConv(c.id)"
        >
          <div class="conv-icon">
            <el-icon><ChatDotRound /></el-icon>
          </div>
          <span class="ci-title" :title="c.title">{{ c.title }}</span>
          <div class="ci-ops" @click.stop>
            <el-popconfirm popper-class="glass-popconfirm" title="确定重命名该会话？" @confirm="onRename(c)">
              <template #reference>
                <button class="op-btn rename-btn">
                  <el-icon :size="13"><Edit /></el-icon>
                </button>
              </template>
            </el-popconfirm>
            <el-popconfirm popper-class="glass-popconfirm" title="删除后将无法恢复，确定？" @confirm="onDelete(c.id)">
              <template #reference>
                <button class="op-btn delete-btn">
                  <el-icon :size="13"><Delete /></el-icon>
                </button>
              </template>
            </el-popconfirm>
          </div>
        </div>
        <div v-if="!chatStore.conversations.length && !loadingList" class="empty">
          <el-icon :size="32"><ChatLineRound /></el-icon>
          <p>暂无会话，开始新对话吧～</p>
        </div>
      </div>

      <div class="sb-foot">
        <router-link to="/" class="nav-item nav-back-btn">
          <el-icon><ArrowLeft /></el-icon>
          <span>返回商城</span>
        </router-link>
        <router-link v-if="userStore.isAdmin" to="/admin/kb" class="nav-item nav-admin-btn">
          <el-icon><Collection /></el-icon>
          <span style="flex:1">知识库管理</span>
          <el-tag size="small" type="danger" effect="dark">管理员</el-tag>
        </router-link>
        <router-link v-if="userStore.isAdmin" to="/admin/dashboard" class="nav-item">
          <el-icon><DataAnalysis /></el-icon>
          <span>数据概览</span>
        </router-link>
        <router-link to="/me" class="nav-item">
          <el-icon><User /></el-icon>
          <span>个人中心</span>
        </router-link>
        <div class="nav-item logout" @click="onLogout">
          <el-icon><SwitchButton /></el-icon>
          <span>退出登录</span>
        </div>
      </div>
    </aside>

    <main class="chat-main">
      <header class="topbar">
        <div class="topbar-left">
          <button
            type="button"
            class="sb-toggle"
            aria-label="打开会话列表"
            @click="sidebarOpen = true"
          >
            <el-icon :size="20"><Expand /></el-icon>
          </button>
          <div class="conv-title">
            <el-icon v-if="currentConvTitle"><ChatDotRound /></el-icon>
            <span v-if="currentConvTitle">{{ currentConvTitle }}</span>
            <span v-else class="muted">新的对话</span>
          </div>
        </div>
        <div class="user-zone">
          <el-tag :type="userStore.isAdmin ? 'danger' : 'success'" effect="dark" size="small" class="role-tag">
            {{ userStore.roleLabel }}
          </el-tag>
          <el-dropdown popper-class="user-menu-popper" trigger="click" @command="onUserCmd">
            <span class="user-info">
              <el-avatar :size="32" class="user-avatar">
                {{ userStore.userInfo?.nickname?.[0] || userStore.userInfo?.username?.[0] || 'A' }}
              </el-avatar>
              <span class="user-name">{{ userStore.userInfo?.nickname || userStore.userInfo?.username || '用户' }}</span>
              <el-icon><ArrowDown /></el-icon>
            </span>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item v-if="userStore.isAdmin" command="kb"><el-icon><Collection /></el-icon>知识库管理</el-dropdown-item>
                <el-dropdown-item v-if="userStore.isAdmin" command="dash"><el-icon><DataAnalysis /></el-icon>数据概览</el-dropdown-item>
                <el-dropdown-item command="profile"><el-icon><User /></el-icon>个人中心</el-dropdown-item>
                <el-dropdown-item divided command="logout"><el-icon><SwitchButton /></el-icon>退出登录</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </header>

      <div class="msgs" ref="msgsRef" v-loading="loadingMsgs">
        <!-- 欢迎页 -->
        <div v-if="!chatStore.messages.length" class="welcome">
          <div class="welcome-content">
            <div class="wl-icon-wrap">
              <div class="wl-icon-inner">
                <el-icon><ChatDotRound /></el-icon>
              </div>
              <div class="wl-glow"></div>
            </div>
            <h2 class="hero-title">
              <span class="gradient-text">你好，我是智电优选 AI 助手</span>
            </h2>
            <p class="hero-desc">我能帮你解答平台商品的规格、价格、售后政策等问题</p>
            <div class="prompts">
              <template v-if="loadingPrompts">
                <div
                  class="prompt prompt-skeleton"
                  v-for="i in 8"
                  :key="'skeleton-' + i"
                  :style="{ animationDelay: `${i * 0.06}s` }"
                >
                  <div class="prompt-icon"></div>
                  <div class="skeleton-line"></div>
                </div>
              </template>
              <template v-else>
                <div class="prompt" v-for="(p, idx) in prompts" :key="idx + '-' + p" @click="send(p)" :style="{ animationDelay: `${idx * 0.06}s` }">
                  <div class="prompt-icon">
                    <el-icon><Promotion /></el-icon>
                  </div>
                  <span class="prompt-text">{{ p }}</span>
                  <el-icon class="prompt-arrow"><ArrowRight /></el-icon>
                </div>
              </template>
            </div>
          </div>
        </div>

        <!-- 消息列表 -->
        <template v-else>
          <ChatMessage
            v-for="m in chatStore.messages"
            :key="m.id"
            :msg="m"
            :current-query="currentQueryOf(m)"
            :show-suggestions="showSuggestionsOf(m)"
            @suggest="send"
          />
        </template>

        <!-- 思考状态 -->
        <div v-if="chatStore.loading && !lastAssistantStreaming" class="thinking">
          <div class="thinking-inner">
            <div class="thinking-dots">
              <span></span>
              <span></span>
              <span></span>
            </div>
            <span class="thinking-text">正在检索知识库并生成回答...</span>
          </div>
        </div>
      </div>

      <div class="input-area">
        <div class="input-bar" :class="{ focused: inputFocused }">
          <el-input
            v-model="input"
            type="textarea"
            :rows="2"
            resize="none"
            placeholder="向 AI 提问商品的任何问题，按 Enter 发送，Shift+Enter 换行..."
            @keydown.enter.exact.prevent="onSend"
            @focus="inputFocused = true"
            @blur="inputFocused = false"
            :disabled="chatStore.loading"
          />
          <div class="input-actions">
            <el-button
              type="primary"
              class="send-btn"
              :icon="chatStore.loading ? Loading : ArrowUp"
              :loading="chatStore.loading"
              @click="onSend"
              :disabled="!input.trim()"
            />
          </div>
        </div>
        <p class="tip">
          <el-icon><Warning /></el-icon>
          <span>回答以知识库内容为准，如遇不准确请联系人工客服。</span>
        </p>
      </div>
    </main>
  </div>
</template>

<script setup lang="ts">
import {
  Plus, Edit, Delete, ChatDotRound, DataAnalysis, User, SwitchButton,
  ArrowDown, ArrowLeft, Collection, Promotion, ArrowUp, Loading, Warning,
  ArrowRight, ChatLineRound, Expand,
} from '@element-plus/icons-vue'
import ChatMessage from '@/components/ChatMessage.vue'
import { useRagChat } from './composables/useRagChat'

const {
  userStore,
  chatStore,
  input,
  msgsRef,
  loadingList,
  loadingMsgs,
  inputFocused,
  sidebarOpen,
  lastAssistantStreaming,
  currentConvTitle,
  prompts,
  loadingPrompts,
  currentQueryOf,
  showSuggestionsOf,
  startNew,
  switchConv,
  onRename,
  onDelete,
  onUserCmd,
  onLogout,
  goHome,
  onSend,
  send,
} = useRagChat()
</script>


<style scoped lang="scss">
/* ===== 布局 ===== */
.layout {
  width: 100%;
  height: var(--rag-layout-height, calc(100vh - 64px));
  display: grid;
  grid-template-columns: 280px 1fr;
  grid-template-rows: 1fr;
  background: linear-gradient(180deg, var(--bg-tertiary) 0%, var(--bg-surface) 100%);
  overflow: hidden;
}

/* ===== 侧边栏 ===== */
.sidebar {
  grid-row: 1 / -1;
  background: var(--glass-bg);
  backdrop-filter: var(--backdrop-blur);
  -webkit-backdrop-filter: var(--backdrop-blur);
  border-right: 1px solid var(--glass-border);
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
}

.sb-head {
  padding: 18px 16px 14px;
  border-bottom: 1px solid var(--glass-border);
}

.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  cursor: pointer;
  margin-bottom: 14px;
}

/* 品牌图标 hover：只做轻微放大，不做旋转/回弹，与全站克制调性一致 */
@media (hover: hover) {
  .brand:hover .brand-icon {
    transform: scale(1.03);
  }
}

.brand-icon {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 40px;
  height: 40px;
  border-radius: var(--radius-md);
  background: linear-gradient(135deg, var(--brand-primary), var(--brand-primary-active));
  color: #fff;
  font-size: 20px;
  transition: transform var(--transition-base);
  box-shadow: 0 4px 12px rgba(0, 113, 227, 0.3);
}

.brand-text {
  display: flex;
  flex-direction: column;
}

.brand-title {
  font-size: 15px;
  font-weight: 700;
  color: var(--text-primary);
  letter-spacing: -0.01em;
}

.brand-subtitle {
  font-size: 11px;
  color: var(--text-muted);
  margin-top: 2px;
}

.new-chat {
  width: 100%;
  height: 40px;
  background: var(--bg-card);
  border: 1px solid var(--border-base);
  color: var(--text-primary);
  border-radius: var(--radius-md);
  font-weight: 500;
  transition: background var(--transition-color), border-color var(--transition-color), color var(--transition-color), box-shadow var(--transition-color);

  &:hover {
    background: var(--bg-hover);
    border-color: var(--brand-primary);
    color: var(--brand-primary);
    box-shadow: 0 2px 8px rgba(0, 113, 227, 0.1);
  }
}

.sb-body {
  flex: 1;
  padding: 10px 10px;
  overflow: auto;
}

/* 会话列表项 */
.conv-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border-radius: var(--radius-md);
  margin-bottom: 3px;
  cursor: pointer;
  color: var(--text-secondary);
  position: relative;
  transition: background var(--transition-color), color var(--transition-color), border-color var(--transition-color);

  &:hover {
    background: var(--glass-hover);
    color: var(--text-primary);

    .ci-ops {
      opacity: 1;
      visibility: visible;
    }
  }

  &.active {
    background: var(--brand-primary-soft);
    color: var(--text-primary);
    border: 1px solid var(--brand-primary-border);

    .conv-icon {
      background: var(--brand-primary);
      color: #fff;
    }
  }
}

.conv-icon {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  border-radius: var(--radius-sm);
  background: var(--bg-input);
  color: var(--text-muted);
  font-size: 13px;
  flex-shrink: 0;
  transition: background var(--transition-color), color var(--transition-color);
}

.ci-title {
  flex: 1;
  font-size: 13px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 500;
}

.ci-ops {
  display: flex;
  gap: 3px;
  flex-shrink: 0;
  opacity: 0;
  visibility: hidden;
  transition: opacity var(--transition-color), visibility var(--transition-color);
}

.op-btn {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-subtle);
  background: var(--bg-card);
  color: var(--text-muted);
  cursor: pointer;
  transition: background var(--transition-color), color var(--transition-color), border-color var(--transition-color);
  font-size: 13px;

  &:hover {
    border-color: var(--brand-primary);
    color: var(--brand-primary);
    background: var(--brand-primary-soft);
  }

  &.delete-btn:hover {
    border-color: var(--status-danger);
    color: var(--status-danger);
    background: rgba(255, 59, 48, 0.08);
  }
}

.empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  color: var(--text-muted);
  padding: 48px 20px;
  font-size: 13px;
  gap: 8px;
}

/* 侧边栏底部导航 */
.sb-foot {
  padding: 10px 12px;
  border-top: 1px solid var(--glass-border);
}

.nav-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 10px;
  border-radius: var(--radius-md);
  color: var(--text-secondary);
  font-size: 13px;
  cursor: pointer;
  text-decoration: none;
  font-weight: 500;
  transition: background var(--transition-color), color var(--transition-color), border-color var(--transition-color), box-shadow var(--transition-color);

  &:hover {
    background: var(--bg-hover);
    color: var(--text-primary);
  }

  &.logout:hover {
    background: rgba(255, 59, 48, 0.08);
    color: var(--status-danger);
  }

  &.nav-back-btn {
    background: var(--bg-card);
    border: 1px solid var(--border-base);
    color: var(--text-primary);
    margin-bottom: 6px;

    &:hover {
      background: var(--bg-hover);
      border-color: var(--brand-primary);
      color: var(--brand-primary);
    }
  }

  &.nav-admin-btn {
    background: var(--brand-primary-soft);
    border: 1px solid var(--brand-primary-border);
    color: var(--text-primary);
    margin-bottom: 6px;

    &:hover {
      background: var(--brand-primary);
      color: var(--text-on-primary);
      box-shadow: 0 4px 12px rgba(0, 113, 227, 0.25);
    }
  }
}

/* ===== 聊天主区域 ===== */
.chat-main {
  grid-row: 1 / -1;
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}

/* 顶部栏 */
.topbar {
  height: 58px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 24px;
  border-bottom: 1px solid var(--glass-border);
  background: var(--glass-bg);
  backdrop-filter: var(--backdrop-blur);
  -webkit-backdrop-filter: var(--backdrop-blur);
  flex-shrink: 0;
}

.topbar-left {
  display: flex;
  align-items: center;
}

.conv-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 14px;
  color: var(--text-primary);
  font-weight: 600;

  .el-icon {
    font-size: 16px;
    color: var(--brand-primary);
  }

  .muted {
    color: var(--text-muted);
    font-weight: 500;
  }
}

.user-zone {
  display: flex;
  align-items: center;
  gap: 12px;
}

.role-tag {
  font-weight: 500;
}

.user-info {
  display: flex;
  align-items: center;
  gap: 8px;
  cursor: pointer;
  color: var(--text-secondary);
  padding: 4px 10px;
  border-radius: var(--radius-lg);
  transition: background var(--transition-color), color var(--transition-color);

  &:hover {
    background: var(--bg-hover);
    color: var(--text-primary);
  }
}

.user-avatar {
  background: linear-gradient(135deg, var(--brand-primary), var(--brand-primary-active)) !important;
  color: #fff;
  font-weight: 600;
}

.user-name {
  font-size: 13px;
  font-weight: 500;
  max-width: 100px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* ===== 消息区域 ===== */
.msgs {
  flex: 1;
  overflow: auto;
  padding: 16px 24px;
  display: flex;
  flex-direction: column;
  max-width: 100%;
}

/* ===== 欢迎页 ===== */
.welcome {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  padding: 24px;
  animation: fadeInUp 0.5s ease-out;
}

.welcome-content {
  display: flex;
  flex-direction: column;
  align-items: center;
  max-width: 760px;
  width: 100%;
}

.wl-icon-wrap {
  position: relative;
  margin-bottom: 20px;
}

.wl-icon-inner {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 72px;
  height: 72px;
  border-radius: var(--radius-xl);
  background: linear-gradient(135deg, var(--brand-primary), #0056b3);
  color: #fff;
  font-size: 32px;
  position: relative;
  z-index: 2;
  box-shadow: 0 8px 32px rgba(0, 113, 227, 0.3);
  animation: iconFloat 3s ease-in-out infinite;
}

@keyframes iconFloat {
  0%, 100% { transform: translateY(0); }
  50% { transform: translateY(-6px); }
}

.wl-glow {
  position: absolute;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%);
  width: 100px;
  height: 100px;
  border-radius: 50%;
  background: radial-gradient(circle, rgba(0, 113, 227, 0.15) 0%, transparent 70%);
  z-index: 1;
  animation: glowPulse 3s ease-in-out infinite;
}

@keyframes glowPulse {
  0%, 100% { opacity: 0.5; transform: translate(-50%, -50%) scale(1); }
  50% { opacity: 1; transform: translate(-50%, -50%) scale(1.2); }
}

.hero-title {
  font-size: clamp(26px, 4vw, 36px);
  font-weight: 700;
  line-height: 1.2;
  letter-spacing: -0.02em;
  margin-bottom: 10px;
}

.gradient-text {
  background: linear-gradient(135deg, var(--brand-primary), #00c6ff);
  -webkit-background-clip: text;
  -webkit-text-fill-color: transparent;
  background-clip: text;
}

.hero-desc {
  color: var(--text-secondary);
  font-size: 15px;
  margin: 0 0 28px;
}

/* 提示卡片 */
.prompts {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 10px;
  width: 100%;
}

.prompt {
  padding: 14px 16px;
  border: 1px solid var(--glass-border);
  border-radius: var(--radius-md);
  background: var(--glass-bg);
  backdrop-filter: var(--backdrop-blur);
  -webkit-backdrop-filter: var(--backdrop-blur);
  color: var(--text-primary);
  cursor: pointer;
  display: flex;
  gap: 12px;
  align-items: center;
  font-size: 13px;
  line-height: 1.5;
  transition: background var(--transition-color), border-color var(--transition-color), transform var(--transition-base), box-shadow var(--transition-color);
  text-align: left;
  animation: promptSlideIn 0.4s ease-out both;
  box-shadow: var(--glass-shadow), inset 0 1px 0 var(--glass-highlight);
}

@media (hover: hover) {
  .prompt:hover {
    background: var(--glass-hover);
    border-color: var(--brand-primary);
    transform: translateY(-2px);
    box-shadow: 0 8px 24px rgba(0, 113, 227, 0.12);
  }
  .prompt:hover .prompt-arrow {
    transform: translateX(4px);
    color: var(--brand-primary);
  }
}

@keyframes promptSlideIn {
  from { opacity: 0; transform: translateY(12px); }
  to { opacity: 1; transform: translateY(0); }
}

/* 动态示例加载骨架 */
.prompt-skeleton {
  cursor: default;
  pointer-events: none;
}

.skeleton-line {
  flex: 1;
  height: 12px;
  border-radius: 6px;
  background: linear-gradient(
    90deg,
    rgba(128, 128, 128, 0.12) 25%,
    rgba(128, 128, 128, 0.22) 37%,
    rgba(128, 128, 128, 0.12) 63%
  );
  background-size: 400% 100%;
  animation: skeletonShimmer 1.3s ease infinite;
}

@keyframes skeletonShimmer {
  0% { background-position: 100% 50%; }
  100% { background-position: 0 50%; }
}

.prompt-icon {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  border-radius: var(--radius-sm);
  background: var(--brand-primary-soft);
  color: var(--brand-primary);
  font-size: 15px;
  flex-shrink: 0;
}

.prompt-text {
  flex: 1;
  font-weight: 500;
}

.prompt-arrow {
  font-size: 14px;
  color: var(--text-muted);
  transition: transform var(--transition-base), color var(--transition-color);
  flex-shrink: 0;
}

@keyframes fadeInUp {
  from { opacity: 0; transform: translateY(16px); }
  to { opacity: 1; transform: translateY(0); }
}

/* ===== 思考状态 ===== */
.thinking {
  display: flex;
  align-items: flex-start;
  padding: 12px 0;
  animation: msgFadeIn 0.3s ease-out;
}

.thinking-inner {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 16px;
  background: var(--glass-bg);
  backdrop-filter: var(--backdrop-blur);
  -webkit-backdrop-filter: var(--backdrop-blur);
  border: 1px solid var(--glass-border);
  border-radius: var(--radius-lg);
  border-bottom-left-radius: var(--radius-sm);
  box-shadow: var(--shadow-sm);
}

.thinking-dots {
  display: flex;
  gap: 4px;

  span {
    display: inline-block;
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--brand-primary);
    animation: thinkingDot 1.4s infinite ease-in-out both;

    &:nth-child(1) { animation-delay: 0s; }
    &:nth-child(2) { animation-delay: 0.2s; }
    &:nth-child(3) { animation-delay: 0.4s; }
  }
}

@keyframes thinkingDot {
  0%, 80%, 100% { opacity: 0.3; transform: scale(0.8); }
  40% { opacity: 1; transform: scale(1.2); }
}

.thinking-text {
  font-size: 13px;
  color: var(--text-muted);
}

@keyframes msgFadeIn {
  from { opacity: 0; transform: translateY(8px); }
  to { opacity: 1; transform: translateY(0); }
}

/* ===== 输入区域 ===== */
.input-area {
  padding: 12px 24px 16px;
  border-top: 1px solid var(--glass-border);
  background: transparent;
  flex-shrink: 0;
}

.input-bar {
  display: flex;
  align-items: flex-end;
  gap: 10px;
  max-width: 900px;
  margin: 0 auto;
  padding: 10px 12px 10px 16px;
  background: var(--bg-input);
  border: 1px solid var(--border-base);
  border-radius: var(--radius-xl);
  transition: border-color var(--transition-color), box-shadow var(--transition-color);

  &:hover {
    border-color: var(--border-strong);
  }

  &.focused {
    border-color: var(--brand-primary);
    box-shadow: var(--focus-ring);
  }

  :deep(.el-textarea__inner) {
    background: transparent;
    color: var(--text-primary);
    border: none !important;
    box-shadow: none !important;
    padding: 6px 0 0;
    font-size: 15px;
    resize: none;

    &::placeholder {
      color: var(--text-muted);
    }
  }
}

.input-actions {
  display: flex;
  align-items: flex-end;
  flex-shrink: 0;
}

.send-btn {
  height: 36px;
  width: 36px;
  padding: 0;
  border-radius: 50% !important;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: transform var(--transition-base), box-shadow var(--transition-color), background var(--transition-color), opacity var(--transition-color);
  background: linear-gradient(135deg, var(--brand-primary), var(--brand-primary-active));
  border: none;
  box-shadow: 0 4px 12px rgba(0, 113, 227, 0.3);

  &:hover:not(:disabled) {
    transform: scale(1.05);
    box-shadow: 0 6px 20px rgba(0, 113, 227, 0.4);
  }

  &:disabled {
    background: var(--bg-hover);
    box-shadow: none;
    opacity: 0.6;
  }
}

.tip {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  color: var(--text-muted);
  font-size: 12px;
  margin: 8px 0 0;

  .el-icon {
    font-size: 14px;
  }
}

/* ===== 触屏：会话操作按钮常显（无 hover） ===== */
@media (hover: none) {
  .conv-item .ci-ops {
    opacity: 1;
    visibility: visible;
  }
}

/* ===== 移动端：侧栏改抽屉，聊天区占满 ===== */
.sb-toggle {
  display: none;
}
.sidebar-mask {
  display: none;
}

@media (max-width: 768px) {
  .layout {
    grid-template-columns: 1fr;
  }

  /* 顶栏切换按钮 */
  .sb-toggle {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 36px;
    height: 36px;
    margin-right: 8px;
    border: none;
    border-radius: var(--radius-md);
    background: transparent;
    color: var(--text-primary);
    cursor: pointer;
    flex-shrink: 0;

    &:active {
      background: var(--bg-hover);
    }
  }

  /* 会话列表：off-canvas 抽屉 */
  .sidebar {
    position: fixed;
    top: 0;
    left: 0;
    bottom: 0;
    width: min(78vw, 300px);
    z-index: 150;
    transform: translateX(-100%);
    transition: transform 0.26s var(--ease-out, ease-out);
  }
  .sidebar.open {
    transform: translateX(0);
    box-shadow: 12px 0 40px rgba(0, 0, 0, 0.18);
  }
  .sidebar-mask {
    display: block;
    position: fixed;
    inset: 0;
    z-index: 140;
    background: rgba(0, 0, 0, 0.35);
    backdrop-filter: blur(2px);
    -webkit-backdrop-filter: blur(2px);
  }
  .mask-fade-enter-active,
  .mask-fade-leave-active {
    transition: opacity 0.2s ease;
  }
  .mask-fade-enter-from,
  .mask-fade-leave-to {
    opacity: 0;
  }

  .topbar {
    height: 54px;
    padding: 0 14px;
  }
  .user-name {
    display: none;
  }
  .msgs {
    padding: 12px;
  }

  /* 欢迎页：单列提示卡片 */
  .prompts {
    grid-template-columns: 1fr;
  }
  .hero-title {
    font-size: 24px;
  }
  .hero-desc {
    font-size: 14px;
    margin-bottom: 20px;
  }
  .wl-icon-inner {
    width: 60px;
    height: 60px;
    font-size: 26px;
  }

  /* 输入区：收紧并放大字号避免 iOS 聚焦缩放 */
  .input-area {
    padding: 10px 12px 12px;
  }
  .input-bar {
    padding: 8px 10px 8px 12px;
    gap: 8px;

    :deep(.el-textarea__inner) {
      font-size: 16px;
    }
  }
  .tip {
    font-size: 11px;
  }
}

@media (max-width: 480px) {
  .topbar {
    padding: 0 10px;
  }
  .role-tag {
    display: none;
  }
  .sb-head {
    padding: 14px 12px 12px;
  }
}
</style>
