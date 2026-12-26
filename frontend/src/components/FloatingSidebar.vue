<template>
  <div class="floating-sidebar" ref="sidebarRef" :class="{ 'is-hidden': !showSidebar }">
    <div class="sidebar-inner">
      <button v-for="item in items" :key="item.key" type="button" class="sidebar-item" :title="item.label" :aria-label="item.label" @click="item.action">
        <el-badge :value="item.badge" :hidden="!item.badge" :max="99">
          <el-icon :size="22"><component :is="item.icon" /></el-icon>
        </el-badge>
        <span class="sidebar-label">{{ item.label }}</span>
      </button>

      <div class="sidebar-divider" v-show="showBackTop"></div>

      <button type="button" class="sidebar-item" v-show="showBackTop" title="回到顶部" aria-label="回到顶部" @click="scrollToTop">
        <el-icon :size="22"><Top /></el-icon>
        <span class="sidebar-label">顶部</span>
      </button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, onMounted, onUnmounted, watch, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  ShoppingCartFull,
  Star,
  List,
  Headset,
  Top
} from '@element-plus/icons-vue'
import { useCartStore } from '@/stores/cart'

const router = useRouter()
const route = useRoute()
const cartStore = useCartStore()

/**
 * 角标常显购物车件数。
 * 旧逻辑为「有商品且未点开过购物车」才显示（badgeSeen 收口），
 * 用户点过一次购物车后角标就永久消失，与「车里有东西」的直觉不符，故改为常显；
 * 新增商品仍由下方 watch 的弹跳动效提示。cart store 的 badgeSeen 暂保留未使用。
 */
const cartCount = computed(() => cartStore.totalCount)
const showBackTop = ref(false)

/** 侧栏根节点：加购后对购物车角标做一次弹跳 */
const sidebarRef = ref<HTMLElement | null>(null)

/**
 * 角标弹跳：只在数量增加时播一次（浏览、轮询导致的数字变化不跳）。
 * 直接对 Element Plus 的 sup 元素做「移除 class → 强制 reflow → 加回」，
 * 动画才会重播；减少动效下全局规则把动画压成 0.01ms，等于不跳。
 */
function bumpCartBadge() {
  const sup = sidebarRef.value?.querySelector<HTMLElement>('.sidebar-item .el-badge__content')
  if (!sup) return
  sup.classList.remove('is-bump')
  void sup.offsetWidth
  sup.classList.add('is-bump')
}

watch(cartCount, (next, prev) => {
  if (next > (prev || 0)) nextTick(bumpCartBadge)
})

/** 首页顶部（Hero 区域）先隐藏快捷栏，等商品模块进入视口后再出现 */
const isHome = computed(() => route.path === '/')
const showHomeSidebar = ref(false)
const showSidebar = computed(() => !isHome.value || showHomeSidebar.value)
let syncTimer: number | undefined

function updateHomeSidebar() {
  if (!isHome.value) {
    showHomeSidebar.value = true
    return
  }
  const content = document.querySelector('.home-content') as HTMLElement | null
  if (!content) {
    showHomeSidebar.value = false
    return
  }
  // 商品模块进入视口下 1/4 后，快捷栏再淡入
  showHomeSidebar.value = content.getBoundingClientRect().top <= window.innerHeight * 0.25
}

function scheduleSync() {
  if (syncTimer) clearTimeout(syncTimer)
  syncTimer = window.setTimeout(updateHomeSidebar, 300)
}

const items = computed(() => [
  {
    key: 'cart',
    label: '购物车',
    icon: ShoppingCartFull,
    badge: cartCount.value || null,
    action: () => router.push('/cart')
  },
  {
    key: 'favorites',
    label: '我的收藏',
    icon: Star,
    badge: null,
    action: () => router.push('/favorites')
  },
  {
    key: 'orders',
    label: '我的订单',
    icon: List,
    badge: null,
    action: () => router.push('/order/list')
  },
  {
    key: 'service',
    label: 'AI助手',
    icon: Headset,
    badge: null,
    action: () => router.push('/rag')
  }
])

function scrollToTop() {
  // 减少动态效果偏好下退化为瞬时跳转
  const reduceMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  window.scrollTo({ top: 0, behavior: reduceMotion ? 'auto' : 'smooth' })
}

function onScroll() {
  showBackTop.value = window.scrollY > 400
  updateHomeSidebar()
}

onMounted(() => {
  window.addEventListener('scroll', onScroll, { passive: true })
  window.addEventListener('resize', onScroll, { passive: true })
  // 移动端底部横条占据高度，通知页面留出底部空间
  document.body.classList.add('has-mobile-dock')
  onScroll()
  // 路由懒加载的 Home 可能晚于本组件挂载，延迟补一次同步
  scheduleSync()
})

onUnmounted(() => {
  window.removeEventListener('scroll', onScroll)
  window.removeEventListener('resize', onScroll)
  document.body.classList.remove('has-mobile-dock')
  if (syncTimer) clearTimeout(syncTimer)
})

watch(() => route.path, () => {
  showHomeSidebar.value = false
  onScroll()
  scheduleSync()
})
</script>

<style scoped>
.floating-sidebar {
  position: fixed;
  right: 16px;
  top: 50%;
  transform: translateY(-50%);
  z-index: 200;
  transition: opacity 0.24s var(--ease-out), transform 0.24s var(--ease-out), visibility 0.24s;
}
.floating-sidebar.is-hidden {
  opacity: 0;
  transform: translate(18px, -50%);
  visibility: hidden;
  pointer-events: none;
}

.sidebar-inner {
  display: flex;
  flex-direction: column;
  gap: 2px;
  background: var(--glass-bg);
  border: 1px solid var(--glass-border);
  border-radius: var(--radius-lg);
  padding: 6px;
  box-shadow: var(--glass-shadow), inset 0 1px 0 var(--glass-highlight);
  backdrop-filter: var(--backdrop-blur);
  -webkit-backdrop-filter: var(--backdrop-blur);
}

.sidebar-item {
  appearance: none;
  border: 0;
  background: transparent;
  font-family: inherit;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 4px;
  padding: 10px 12px;
  border-radius: var(--radius-md);
  cursor: pointer;
  color: var(--text-secondary);
  transition: background var(--transition-color), color var(--transition-color), transform 160ms var(--ease-out);
  min-width: 60px;
}
.sidebar-item:focus-visible {
  outline: 2px solid var(--brand-primary);
  outline-offset: 2px;
}
.sidebar-item:hover {
  background: var(--glass-hover);
  color: var(--brand-primary);
}

.sidebar-label {
  font-size: 11px;
  white-space: nowrap;
  line-height: 1;
}

.sidebar-divider {
  height: 1px;
  background: var(--glass-border);
  margin: 4px 8px;
}

/* 角标弹跳：保留 EP 用来定位 sup 的 translate，只叠加 scale */
.sidebar-item :deep(.el-badge__content.is-bump) {
  animation: badge-bump var(--dur-4) var(--ease-out);
}
@keyframes badge-bump {
  0% { transform: translateY(-50%) translateX(100%) scale(1); }
  35% { transform: translateY(-50%) translateX(100%) scale(1.35); }
  70% { transform: translateY(-50%) translateX(100%) scale(0.94); }
  100% { transform: translateY(-50%) translateX(100%) scale(1); }
}

/* 中宽桌面（1264–1359px）：收成纯图标窄轨，避开 1200px 内容列右侧 */
@media (min-width: 1264px) and (max-width: 1359px) {
  .floating-sidebar { right: 8px; }
  .sidebar-inner { padding: 4px; }
  .sidebar-item { min-width: 0; width: 38px; height: 38px; padding: 0; }
  .sidebar-label { display: none; }
  .sidebar-divider { margin: 2px 4px; }
}

/* 769–1263px：固定侧栏会压住容器右列卡片，隐藏竖向浮栏（顶栏「我的 → 购物车」保留入口）。
   移动端 ≤768px 仍沿用底部横条，不受影响。 */
@media (min-width: 769px) and (max-width: 1263px) {
  .floating-sidebar { display: none; }
}

/* ===== 移动端：右侧悬浮栏改为底部横条，不遮挡竖向内容 ===== */
@media (max-width: 768px) {
  .floating-sidebar {
    right: 0;
    left: 0;
    top: auto;
    bottom: 0;
    transform: translateY(0);
  }
  .floating-sidebar.is-hidden {
    transform: translateY(100%);
  }
  .sidebar-inner {
    flex-direction: row;
    justify-content: space-around;
    gap: 0;
    border-radius: var(--radius-lg) var(--radius-lg) 0 0;
    padding: 6px 8px calc(6px + env(safe-area-inset-bottom));
    box-shadow: 0 -8px 32px rgba(0, 0, 0, 0.08), inset 0 1px 0 var(--glass-highlight);
  }
  .sidebar-item {
    flex: 1;
    flex-direction: row;
    gap: 6px;
    padding: 8px 4px;
    min-width: 0;
  }
  .sidebar-label {
    font-size: 12px;
  }
  .sidebar-divider {
    width: 1px;
    height: auto;
    margin: 8px 4px;
  }
}
</style>
