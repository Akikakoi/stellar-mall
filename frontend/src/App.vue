<template>
  <div class="app-root">
    <NavHeader v-if="showHeader" />
    <div :class="{ 'page-bg': !isAdmin && !isRag && !isStorefrontDemo, 'page-bg--rag': isRag, 'page-bg--demo': isStorefrontDemo }">
      <router-view />
    </div>
    <FloatingSidebar v-if="showFloatingSidebar" />
  </div>
</template>

<script setup lang="ts">
import { computed, watchEffect } from 'vue'
import { useRoute } from 'vue-router'
import NavHeader from '@/components/NavHeader.vue'
import FloatingSidebar from '@/components/FloatingSidebar.vue'
import { getSiteBg } from '@/api/mall'

const route = useRoute()
const hideHeaderPaths = ['/login', '/register', '/shop/search', '/me', '/me/messages', '/wallet']
const isAdmin = computed(() => route.path.startsWith('/admin'))
// 商品详情页隐藏顶部导航，沉浸式浏览
const isSpuDetail = computed(() => route.path.startsWith('/spu/'))
const isRag = computed(() => route.path.startsWith('/rag'))
// 重设计 Demo 使用独立的导航、背景和页脚，与现有商城视觉完全隔离
const isStorefrontDemo = computed(() => route.path === '/demo/storefront')
const showHeader = computed(() => !isAdmin.value && !isSpuDetail.value && !isStorefrontDemo.value && !hideHeaderPaths.includes(route.path))
// AI 助手页面本身已有左侧会话栏，右侧浮动栏会遮挡聊天区，故隐藏；商品详情页同样隐藏
const showFloatingSidebar = computed(() =>
  showHeader.value && !isRag.value
)
// 弹层作用域标记：ElMessageBox/Drawer 等 JS 服务弹层 teleport 到 body，
// 无法用 DOM 后代选择器区分 C 端与后台 → 按路由给 body 挂 area-user/area-admin
// 标记，供 main.scss 里 MessageBox 等 C 端玻璃化样式限定作用域（后台保持实底）。
// 商城主页背景图：进入 C 端路由时拉取配置并注入 html 根 CSS 变量 --page-bg-image
// （.page-bg::before 图源由它驱动），带 15s 节流避免每路由跳转都请求；
// 管理端装修保存后切回前台即可看到新背景。接口匿名放行 + 内部静默，任何异常
// 保持默认背景（变量未设置即 CSS fallback 默认图），绝不影响页面渲染。
let lastBgFetch = 0
// 管理端"纯白背景"选项的哨兵值：后台存进 bgImage，前台识别后渲染纯白而非图片
const WHITE_BG = '__white__'
async function applySiteBg() {
  try {
    const cfg = await getSiteBg()
    const url = cfg?.bgImage || ''
    // 根节点标记当前是否纯白背景：让首屏旋转卡片等白底元素收起投影，避免和背景拉出分界
    document.documentElement.classList.toggle('site-bg-white', url === WHITE_BG)
    if (url === WHITE_BG) {
      // 纯白背景：浅色下无图、无压暗层、底色纯白；--page-bg-base 不再内联写死，改由 CSS 限定浅色生效，避免深色模式发白
      document.documentElement.style.setProperty('--page-bg-image', 'none')
      document.documentElement.style.setProperty('--page-bg-dim', '0')
      document.documentElement.style.removeProperty('--page-bg-base')
    } else if (url) {
      document.documentElement.style.setProperty('--page-bg-image', `url("${url}")`)
      document.documentElement.style.removeProperty('--page-bg-dim')
      document.documentElement.style.removeProperty('--page-bg-base')
    } else {
      document.documentElement.style.removeProperty('--page-bg-image')
      document.documentElement.style.removeProperty('--page-bg-dim')
      document.documentElement.style.removeProperty('--page-bg-base')
    }
  } catch {
    // 静默：后端不可用/接口未部署时保持默认背景
  }
}
watchEffect(() => {
  const admin = route.path.startsWith('/admin')
  document.body.classList.toggle('area-admin', admin)
  document.body.classList.toggle('area-user', !admin)
  if (!admin && !route.path.startsWith('/rag') && !route.path.startsWith('/demo/storefront')) {
    const now = Date.now()
    if (now - lastBgFetch > 15000) {
      lastBgFetch = now
      applySiteBg()
    }
  }
})
</script>

<style>
* {
  margin: 0;
  padding: 0;
  box-sizing: border-box;
}

html, body, #app {
  height: 100%;
  width: 100%;
  /* 与 main.scss body 保持一致：正文首选阿里巴巴普惠体 3.0 */
  font-family: 'Alibaba PuHuiTi 3.0', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;
}

.app-root {
  min-height: 100%;
}

a {
  text-decoration: none;
  color: inherit;
}

/* 全站背景（用户端页面）。
 * 背景图放到 ::before / ::after 这两个独立的 position:fixed 图层上，
 * 而非挂在 .page-bg 自身并用 background-attachment: fixed。
 * 这样背景是稳定、独立的合成层：弹窗遮罩层开合时浏览器不会重绘该层，
 * 从根本上避免关闭弹窗瞬间整页闪烁，且视觉上仍是固定背景。 */
.page-bg {
  min-height: 100vh;
  /* --page-bg-base 未设置时回落主题底色 --bg-base */
  background-color: var(--page-bg-base, var(--bg-base));
  position: relative;
}
/* 纯白站点配置：底色纯白只在浅色主题强制，深色主题回落 var(--bg-base)；同步浅色切换擦除层底色 */
html.site-bg-white { --wipe-surface-light: #ffffff; }
html.site-bg-white.theme-light .page-bg { background-color: #ffffff; }
.page-bg::before,
.page-bg::after {
  content: '';
  position: fixed;
  inset: 0;
  z-index: 0;
  pointer-events: none;
}
.page-bg::before {
  /* 背景图源由 CSS 变量驱动：后台装修保存后注入 var(--page-bg-image) 即可即时换图；
     变量未设置/被移除时自动回落默认背景图（= 恢复默认）。 */
  background-image: var(--page-bg-image, url('/images/background-light.webp'));
  background-size: cover;
  background-position: center;
  background-repeat: no-repeat;
}
  .page-bg::after {
    background: var(--bg-base);
    /* --page-bg-dim 由"纯白背景"选项注入 0（关闭压暗层）；未设置时 0.55 */
    opacity: var(--page-bg-dim, 0.55);
  }
  /* 纯白站点背景下：旋转卡片同为白底，投影/描边（含骨架加载态）全部收起，
     卡片完全隐形，商品像悬浮在页面背景上。
     规则写在全局样式块：scoped 样式里 ":global(祖先) 后代" 的混合写法会被编译器丢弃。 */
  html.site-bg-white .hero-orbit .orbit-card {
    box-shadow: none;
    border-color: transparent;
  }
.page-bg > * {
  position: relative;
  z-index: 1;
}

/* AI 助手页面：NavHeader + 布局区 = 视口高，避免底部空白。
   高度用 RagChat 注入的 --rag-layout-height（按实际顶栏高 + 软键盘可视高计算），
   未注入时回落 calc(100vh - 64px) */
.page-bg--rag {
  min-height: auto;
  height: var(--rag-layout-height, calc(100vh - 64px));
}

/* 独立设计预览不继承原商城的全局背景图层 */
.page-bg--demo {
  min-height: 100vh;
}

/* 移动端：底部快捷条（FloatingSidebar）占据高度，页面底部预留空间避免内容被遮挡。
   仅在快捷条实际显示的页面生效（body.has-mobile-dock 由组件挂载时切换） */
@media (max-width: 768px) {
  body.has-mobile-dock .page-bg {
    padding-bottom: 76px;
  }
}

/* 移动端：固定 px 宽度的 el-dialog 在小屏会横向溢出，统一钳制在视口内 */
@media (max-width: 600px) {
  body .el-dialog {
    max-width: calc(100vw - 24px) !important;
  }
}
</style>
