<template>
  <div class="home-page">
    <!-- Hero 区域：标题居于闭环星环正中心（轨道保持现有闭环星环结构） -->
    <section ref="heroRef" class="hero" :class="{ 'hero-idle': heroIdle, 'is-spotlight': activePlanetIdx !== null }">
      <!-- 闭环星环舞台：商品沿 3 条扭转闭合轨道贴线飞行 -->
      <div ref="galaxyStageRef" class="galaxy-stage">
        <svg class="silk-svg silk-back-svg" :viewBox="`0 0 ${stageSize.w} ${stageSize.h}`" aria-hidden="true">
          <g>
            <path
              v-for="loop in orbitLoops"
              :key="loop.key"
              :ref="(el) => setMotionPathEl(el, loop.trackIndex)"
              :d="loop.d"
              fill="none"
              class="orbit-loop-path"
            />
          </g>
        </svg>

        <!-- 商品展品：上半圈绕到中心标题后，下半圈从标题前方掠过 -->
        <div
          v-for="(item, i) in planetItems"
          :key="item.slotKey"
          :ref="(el) => setPlanetNode(el, i)"
          class="planet-node"
          :class="{ 'is-hovered': activePlanetIdx === i }"
        >
          <a
            v-if="item.p"
            class="planet-card"
            :class="{ 'is-loading': !orbitImageLoaded.has(item.p.id) }"
            :href="`/spu/${item.p.id}`"
            target="_blank"
            rel="noopener"
            :title="item.p.name"
            :aria-label="item.p.minPrice != null ? `查看商品：${item.p.name}，¥${formatPrice(item.p.minPrice)}（新标签页打开）` : `查看商品：${item.p.name}（新标签页打开）`"
            @mouseenter="onPlanetEnter(i, item.p)"
            @mouseleave="onPlanetLeave(i)"
            @focus="onPlanetEnter(i, item.p)"
            @blur="onPlanetLeave(i)"
          >
            <img
              :src="ossThumb(item.p.mainImage, 320) || __PH"
              :alt="item.p.name"
              decoding="async"
              v-placeholder
              @load="markOrbitImageLoaded(item.p.id)"
            />
          </a>
          <span class="planet-tag" aria-hidden="true">
            <template v-if="item.p">
              <span class="tag-name">{{ item.p.name }}</span>
              <span v-if="item.p.minPrice != null" class="tag-price">¥{{ formatPrice(item.p.minPrice) }}</span>
              <span v-else class="tag-go">查看详情</span>
            </template>
          </span>
        </div>

      </div>

      <!-- 中心标题：替代原月球位置，放在闭环星环正中心 -->
      <div class="hero-sun">
        <svg class="sun-star" viewBox="0 0 32 32" aria-hidden="true">
          <path d="M16 2.5c.9 7.9 5.6 12.6 13.5 13.5-7.9.9-12.6 5.6-13.5 13.5-.9-7.9-5.6-12.6-13.5-13.5 7.9-.9 12.6-5.6 13.5-13.5Z" fill="currentColor" />
        </svg>
        <p class="sun-eyebrow">STELLAR MALL</p>
        <h1 class="sun-title">星耀商城</h1>
        <p class="sun-subtitle">把星河，装入购物车</p>
        <div class="sun-actions">
          <el-button type="primary" size="large" class="hero-cta" @click="goShop">进店逛逛</el-button>
          <button type="button" class="hero-secondary" @click="scrollToContent">浏览分类精选</button>
        </div>
      </div>
    </section>

    <!-- 动态模块区域 -->
    <div ref="contentRef" class="home-content">
      <template v-if="!filterMode">
        <!-- 品类橱窗：把后台多个 CATEGORY_SHOWCASE 模块收拢为一个渐进披露面板，
             只渲染当前选中的品类（避免 7 面同构 10 格长墙），切换品类自动走懒加载 -->
        <section v-if="activeShowcase" class="container home-section showcase-catalog" aria-label="分类精选">
          <div class="cat-header">
            <h2 class="cat-title">{{ activeShowcase.title || getCatName(activeShowcase) }}</h2>
            <div class="cat-side">
              <SlidingTabs
                v-if="getSubCats(activeShowcase).length > 0"
                :items="moduleSubTabs(activeShowcase)"
                :model-value="activeShowcase._activeSub"
                label="模块子分类"
                @update:model-value="(v) => switchModuleSub(activeShowcase, v)"
              />
              <button type="button" class="view-more" @click="viewMoreModule(activeShowcase)">
                查看全部
                <svg class="arrow-icon" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="9 18 15 12 9 6"/></svg>
              </button>
            </div>
          </div>

          <div
            ref="catalogTabsRef"
            class="catalog-tabs"
            role="tablist"
            aria-label="选择商品品类"
            @keydown="onCatalogTabsKeydown"
          >
            <button
              v-for="m in showcaseModules"
              :key="m.id"
              :id="`catalog-tab-${m.id}`"
              type="button"
              role="tab"
              class="catalog-tab"
              :class="{ active: m.id === activeShowcase.id }"
              :aria-selected="m.id === activeShowcase.id"
              :tabindex="m.id === activeShowcase.id ? 0 : -1"
              @click="selectShowcase(m.id)"
            >{{ m.title || getCatName(m) }}</button>
          </div>

          <div
            :key="activeShowcase.id"
            :data-product-lazy="`module-${activeShowcase.id}`"
            :aria-labelledby="`catalog-tab-${activeShowcase.id}`"
            class="showcase-grid"
            role="tabpanel"
            v-loading="activeShowcase._loading && !activeShowcase._products.length"
          >
            <a
              v-for="p in activeShowcase._products.slice(0, 4)"
              :key="p.id"
              class="p-card"
              :href="`/spu/${p.id}`"
              target="_blank"
              rel="noopener"
            >
              <div class="card-img">
                <img :src="ossThumb(p.mainImage, 480) || __PH" :alt="p.name" loading="lazy" v-placeholder />
              </div>
              <div class="card-body">
                <div class="p-name" :title="p.name">{{ p.name }}</div>
                <div class="p-bottom">
                  <span class="p-price">¥{{ formatPrice(p.minPrice) }}</span>
                  <span class="p-sales">已售 {{ p.saleCount || 0 }}</span>
                </div>
              </div>
            </a>
            <!-- 加载占位骨架：仅在首次加载未完成且还没有商品时出现 -->
            <template v-if="!activeShowcase._products.length">
              <div v-for="i in 4" :key="`sk-${i}`" class="p-card sk-card" aria-hidden="true"></div>
            </template>
          </div>
        </section>

        <!-- 非品类型动态模块（热门/新品/精选网格、领券、单图广告） -->
        <template v-for="mod in nonShowcaseModules" :key="mod.id">
          <section
            v-if="mod.type === 'HOT_PRODUCTS' || mod.type === 'NEW_PRODUCTS' || mod.type === 'PRODUCT_GRID'"
            v-show="mod._loading || !mod._loaded || mod._products.length > 0"
            :data-product-lazy="`module-${mod.id}`"
            class="container home-section"
            :class="{ 'product-pending': !mod._loaded }"
          >
            <div class="cat-header">
              <h2 class="cat-title">{{ mod.title }}</h2>
              <button type="button" class="view-more" @click="openShopSearch()">
                查看全部
                <svg class="arrow-icon" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="9 18 15 12 9 6"/></svg>
              </button>
            </div>
            <div class="spu-grid" v-loading="mod._loading">
              <article v-for="spu in mod._products" :key="spu.id" class="spu-card">
                <div class="spu-image">
                  <img :src="ossThumb(spu.mainImage, 640) || __PH" :alt="spu.name" loading="lazy" v-placeholder />
                  <button type="button" class="fav-btn" :class="{ active: favSet.has(spu.id) }" :aria-label="favSet.has(spu.id) ? `取消收藏 ${spu.name}` : `收藏 ${spu.name}`" @click.stop="toggleFav(spu)">{{ favSet.has(spu.id) ? '♥' : '♡' }}</button>
                </div>
                <div class="spu-info">
                  <h3 class="spu-name"><a class="stretched-link" :href="`/spu/${spu.id}`" target="_blank" rel="noopener">{{ spu.name }}</a></h3>
                  <div class="spu-bottom">
                    <div class="spu-price">¥{{ formatPrice(spu.minPrice) }}</div>
                    <el-button size="small" type="primary" class="add-cart-btn" @click.stop="handleAddToCart(spu)">加入购物车</el-button>
                  </div>
                </div>
              </article>
            </div>
          </section>

          <!-- 领券入口：磨砂玻璃 + 内联矢量图标，替代 emoji 与写死浅米黄底 -->
          <section v-else-if="mod.type === 'COUPON_ENTRY'" class="container home-section">
            <button type="button" class="coupon-entry-card" @click="router.push('/coupons')">
              <span class="coupon-entry-icon" aria-hidden="true">
                <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 7.5A1.5 1.5 0 0 1 4.5 6h15A1.5 1.5 0 0 1 21 7.5V10a2 2 0 0 0 0 4v2.5a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 16.5V14a2 2 0 0 0 0-4V7.5Z"/><path d="M13 6v2m0 3v2m0 3v2" stroke-dasharray="1.5 2"/></svg>
              </span>
              <span class="coupon-entry-text">
                <span class="coupon-entry-title">{{ mod.title || '领券中心' }}</span>
                <span class="coupon-entry-desc">先领券，再下单更划算</span>
              </span>
              <span class="coupon-entry-arrow" aria-hidden="true">&rarr;</span>
            </button>
          </section>

          <!-- 单图广告 -->
          <section v-else-if="mod.type === 'SINGLE_IMAGE' && getCfg(mod).imageUrl" class="container home-section">
            <a :href="getCfg(mod).linkUrl || undefined" :target="getCfg(mod).linkUrl ? '_blank' : undefined" rel="noopener" class="ad-banner-link" :class="{ clickable: !!getCfg(mod).linkUrl }">
              <img :src="getCfg(mod).imageUrl" :alt="mod.title || '活动海报'" class="ad-banner-img" loading="lazy" />
            </a>
          </section>
        </template>

        <!-- 无模块或加载失败回退：同样使用紧凑橱窗网格，避免重复 10 格长墙 -->
        <template v-if="!modulesLoaded || modules.length === 0">
          <main class="container fallback-main">
            <section
              v-for="sec in sections"
              :key="sec.id"
              v-show="sec.loading || !sec.loaded || sec.products.length > 0"
              :data-product-lazy="`section-${sec.id}`"
              :data-section-id="sec.id"
              class="home-section cat-section"
              :class="{ 'product-pending': !sec.loaded }"
            >
              <div class="cat-header">
                <h2 class="cat-title">{{ sec.name }}</h2>
                <div class="cat-side">
                  <SlidingTabs
                    v-if="sec.subs.length > 0"
                    :items="sectionSubTabs(sec)"
                    :model-value="sec.activeSubId"
                    label="分区子分类"
                    hover-switch
                    @update:model-value="(v) => switchSub(sec, v)"
                    @hover="(v) => switchSub(sec, v)"
                  />
                  <button type="button" class="view-more" @click="viewMore(sec)">
                    查看全部
                    <svg class="arrow-icon" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="9 18 15 12 9 6"/></svg>
                  </button>
                </div>
              </div>
              <div class="showcase-grid" v-loading="sec.loading">
                <a
                  v-for="p in sec.products.slice(0, 4)"
                  :key="p.id"
                  class="p-card"
                  :href="`/spu/${p.id}`"
                  target="_blank"
                  rel="noopener"
                >
                  <div class="card-img">
                    <img :src="ossThumb(p.mainImage, 480) || __PH" :alt="p.name" loading="lazy" v-placeholder />
                  </div>
                  <div class="card-body">
                    <div class="p-name" :title="p.name">{{ p.name }}</div>
                    <div class="p-bottom">
                      <span class="p-price">¥{{ formatPrice(p.minPrice) }}</span>
                      <span class="p-sales">已售 {{ p.saleCount || 0 }}</span>
                    </div>
                  </div>
                </a>
              </div>
            </section>
            <el-empty v-if="modulesLoaded && sections.every((s: any) => s.loaded && s.products.length === 0)" class="glass-empty" description="暂无商品" />
          </main>
        </template>

        <RecommendRail
          title="猜你喜欢"
          :limit="8"
          :exclude-ids="orbitIds"
          scene="recommend_home"
        />
      </template>

      <!-- 筛选模式：平铺网格 -->
      <div v-if="filterMode" class="spu-grid container" v-loading="loading" v-infinite-scroll="loadMore" :infinite-scroll-disabled="!hasMore || loading || loadingMore" :infinite-scroll-distance="120" :infinite-scroll-immediate="false">
        <article v-for="spu in spus" :key="spu.id" class="spu-card">
          <div class="spu-image">
            <img :src="ossThumb(spu.mainImage, 640) || __PH" :alt="spu.name" loading="lazy" v-placeholder />
            <button type="button" class="fav-btn" :class="{ active: favSet.has(spu.id) }" @click.stop="toggleFav(spu)">{{ favSet.has(spu.id) ? '♥' : '♡' }}</button>
          </div>
          <div class="spu-info">
            <h3 class="spu-name"><a class="stretched-link" :href="`/spu/${spu.id}`" target="_blank" rel="noopener">{{ spu.name }}</a></h3>
            <div class="spu-meta">已售 {{ spu.saleCount || 0 }} · 评论 {{ spu.commentCount || 0 }}</div>
            <div class="spu-bottom">
              <div class="spu-price">¥{{ formatPrice(spu.minPrice) }}</div>
              <el-button size="small" type="primary" class="add-cart-btn" @click.stop="handleAddToCart(spu)">加入购物车</el-button>
            </div>
          </div>
        </article>
        <el-empty v-if="!loading && spus.length === 0" class="glass-empty" description="暂无商品" />
        <div v-if="loadingMore" class="load-more-tip"><el-icon class="is-loading"><Loading /></el-icon><span>加载更多商品中...</span></div>
        <div v-else-if="!hasMore && spus.length > 0" class="load-more-tip no-more">已经到底啦</div>
      </div>
    </div>

    <!-- SKU 选择弹窗 -->
    <el-dialog class="glass-dialog" modal-class="glass-overlay" v-model="skuDialogVisible" :title="`选择规格 - ${currentSpu?.name || ''}`" width="520px" destroy-on-close>
      <SkuSpecSelector
        v-if="currentSkus.length"
        :spu="currentSpu"
        :skus="currentSkus"
        v-model="cartQty"
        @sku-change="onSkuChange"
      />
      <template #footer>
        <el-button @click="skuDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="addingCart" :disabled="!selectedSku" @click="confirmAddToCart">加入购物车</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, computed, watch, onMounted, onUnmounted, nextTick } from 'vue'
import { Loading } from '@element-plus/icons-vue'
import { useUserStore } from '@/stores/user'
import { useCartStore } from '@/stores/cart'
import { ossThumb } from '@/utils/imgThumb'
import SkuSpecSelector from '@/components/SkuSpecSelector.vue'
import SlidingTabs from '@/components/SlidingTabs.vue'
import RecommendRail from '@/components/RecommendRail.vue'
import { useHomeHero } from './composables/useHomeHero'
import { useHomeCatalog } from './composables/useHomeCatalog'
import { useHomeCart } from './composables/useHomeCart'

const __PH = window.__PH
const userStore = useUserStore()
const cartStore = useCartStore()

const contentRef = ref<HTMLElement | null>(null)
const catalogTabsRef = ref<HTMLElement | null>(null)
const loading = ref(false)
const loadingMore = ref(false)
const filterMode = ref(false)
/** 筛选模式无限滚动回调(当前 filterMode 恒为 false,保留占位实现供模板引用) */
const loadMore = () => {}

const {
  router,
  modules,
  modulesLoaded,
  favSet,
  getCfg,
  getCatName,
  getSubCats,
  moduleSubTabs,
  sectionSubTabs,
  loadModules,
  switchModuleSub,
  openShopSearch,
  viewMoreModule,
  sections,
  switchSub,
  viewMore,
  loadCategory,
  refreshLazyProductSections,
  cleanupCatalogObservers,
} = useHomeCatalog()

const {
  orbitIds,
  orbitImageLoaded,
  orbitSlots,
  markOrbitImageLoaded,
  heroRef,
  heroIdle,
  setupHeroIdleWatchers,
  loadOrbitProducts,
  cleanupHero,
} = useHomeHero(() => [
  ...modules.value.flatMap((m: any) => m._products || []),
  ...sections.value.flatMap((s: any) => s.products || []),
])

const {
  toggleFav,
  skuDialogVisible,
  currentSpu,
  currentSkus,
  cartQty,
  addingCart,
  selectedSku,
  onSkuChange,
  handleAddToCart,
  confirmAddToCart,
} = useHomeCart(favSet)

// ========== 品类橱窗：一次聚焦一个品类，切换走原有懒加载 ==========
const activeShowcaseId = ref<number | null>(null)
const showcaseModules = computed(() => modules.value.filter((m: any) => m.type === 'CATEGORY_SHOWCASE'))
const activeShowcase = computed(() =>
  showcaseModules.value.find((m: any) => m.id === activeShowcaseId.value) || showcaseModules.value[0] || null
)
const nonShowcaseModules = computed(() =>
  modules.value.filter((m: any) => m.type !== 'CATEGORY_SHOWCASE')
)

function selectShowcase(id: number) {
  if (activeShowcaseId.value === id) return
  activeShowcaseId.value = id
}

watch(activeShowcaseId, () => {
  // DOM key 替换后让懒加载观察器重新认领当前可见的 section；已加载过的品类直接命中内存数据
  refreshLazyProductSections()
})

function onCatalogTabsKeydown(e: KeyboardEvent) {
  const list = showcaseModules.value
  if (!list.length || !['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) return
  e.preventDefault()
  const cur = list.findIndex((m: any) => m.id === activeShowcase.value?.id)
  let next = cur
  if (e.key === 'ArrowRight') next = (cur + 1) % list.length
  else if (e.key === 'ArrowLeft') next = (cur - 1 + list.length) % list.length
  else if (e.key === 'Home') next = 0
  else if (e.key === 'End') next = list.length - 1
  selectShowcase(list[next].id)
  requestAnimationFrame(() => {
    catalogTabsRef.value?.querySelectorAll<HTMLButtonElement>('.catalog-tab')[next]?.focus()
  })
}

// ========== 月球迷航橱窗：样条流丝 + 闭合扭转轨道贴线飞行 ==========
type Pt = { x: number; y: number }

interface LoopSpec {
  key: string
  trackIndex: number
  d: string
  rx: number
  ry: number
  periodSec: number
}

const planetItems = computed(() => {
  return orbitSlots.value.slice(0, 7).map((p: any, i: number) => ({
    key: `planet-slot-${i}`,
    slotKey: `planet-slot-${i}`,
    p,
  }))
})

const galaxyStageRef = ref<HTMLElement | null>(null)
const stageSize = reactive({ w: 1440, h: 800 })
const isMobileStage = ref(false)
const moonLayout = reactive({ x: 720, y: 380 })
const orbitLoops = ref<LoopSpec[]>([])

// Catmull-Rom 样条转三次贝塞尔路径：平滑无折角，形成自然扭转的流丝
function catmullRom(points: Pt[], closed = false): string {
  const n = points.length
  if (n < 2) return ''
  const at = (i: number): Pt => {
    if (closed) return points[((i % n) + n) % n]!
    return points[Math.max(0, Math.min(n - 1, i))]!
  }
  let d = `M ${at(0).x.toFixed(1)} ${at(0).y.toFixed(1)}`
  const segments = closed ? n : n - 1
  for (let i = 0; i < segments; i++) {
    const p0 = at(i - 1)
    const p1 = at(i)
    const p2 = at(i + 1)
    const p3 = at(i + 2)
    const c1x = p1.x + (p2.x - p0.x) / 6
    const c1y = p1.y + (p2.y - p0.y) / 6
    const c2x = p2.x - (p3.x - p1.x) / 6
    const c2y = p2.y - (p3.y - p1.y) / 6
    d += ` C ${c1x.toFixed(1)} ${c1y.toFixed(1)}, ${c2x.toFixed(1)} ${c2y.toFixed(1)}, ${p2.x.toFixed(1)} ${p2.y.toFixed(1)}`
  }
  if (closed) d += ' Z'
  return d
}

function buildScene() {
  const stage = galaxyStageRef.value
  if (!stage) return
  const w = stage.clientWidth || window.innerWidth
  const h = stage.clientHeight || 760
  stageSize.w = w
  stageSize.h = h
  const mobile = w < 960
  isMobileStage.value = mobile

  // 轨道与中心标题都以页面正中为圆心；手机端标题在上方、轨道在下方舞台居中
  const mx = w * 0.5
  const my = h * 0.5
  moonLayout.x = mx
  moonLayout.y = my

  // 3 条闭合扭转椭圆轨道：内/中/外倾角各异（-17° / 15° / -6°），周期内快外慢。
  // 每条轨道配两条紧邻细闭环（companionA/B），frontArcs 为各环的前半环弧线，全部严格沿闭合椭圆生成。
  // 中心要放下标题+按钮组，内轨半径整体放大到能稳稳包住中心文字块，外轨不越出首屏
  const loopRadii = mobile
    ? [
        { rx: 86, ry: 60, tilt: -12, periodSec: 20 },
        { rx: 128, ry: 88, tilt: 9, periodSec: 34 },
        { rx: 168, ry: 114, tilt: -5, periodSec: 56 },
      ]
    : [
        // 轨道间距拉开（纵向间距 ~80px、横向间距 ~120–135px），减少拥挤感
        { rx: 350, ry: 228, tilt: -6, periodSec: 22 },
        { rx: 476, ry: 306, tilt: 8, periodSec: 36 },
        { rx: 602, ry: 362, tilt: -3, periodSec: 58 },
      ]
  const baseOuterRx = loopRadii[2]!.rx
  const baseOuterRy = loopRadii[2]!.ry
  // 外轨纵向最大投影约含倾角贡献，预留卡片半高安全边距，保证不裁切
  const s = mobile
    ? Math.min(1, (w / 2 - 38) / baseOuterRx, (h / 2 - 46) / baseOuterRy)
    : Math.max(0.55, Math.min(1.04, (w / 2 - 86) / baseOuterRx, (my - 68) / baseOuterRy, (h - my - 68) / baseOuterRy))

  const pointAt = (rx: number, ry: number, rad: number, a: number): Pt => {
    const lx = rx * Math.cos(a)
    const ly = ry * Math.sin(a)
    return { x: mx + lx * Math.cos(rad) - ly * Math.sin(rad), y: my + lx * Math.sin(rad) + ly * Math.cos(rad) }
  }

  const loops: LoopSpec[] = loopRadii.map((sp, idx) => {
    const rad = (sp.tilt * Math.PI) / 180
    // 每条轨道一根完整闭合路径（24 点 Catmull-Rom + Z），只画一次，运动也直接用它取点
    const pts: Pt[] = []
    for (let k = 0; k < 24; k++) pts.push(pointAt(sp.rx * s, sp.ry * s, rad, (k / 24) * Math.PI * 2))
    return {
      key: `loop-${idx}`,
      trackIndex: idx,
      d: catmullRom(pts, true),
      rx: sp.rx * s,
      ry: sp.ry * s,
      periodSec: sp.periodSec,
    }
  })
  orbitLoops.value = loops
  nextTick(() => cachePathLengths())

  nextTick(() => {
    cachePathLengths()
    if (reducedMotion) renderStaticPositions()
  })
}

// 直接引用页面上这 3 根唯一闭合轨道 <path>，运动与视觉共用同一条路径，绝无重画
const loopPathEls: Array<SVGPathElement | null> = [null, null, null]
const loopPathLengths = [1, 1, 1]
function setMotionPathEl(el: Element | any, i: number) {
  loopPathEls[i] = el instanceof SVGPathElement ? el : null
  if (el instanceof SVGPathElement) loopPathLengths[i] = el.getTotalLength() || 1
}
function cachePathLengths() {
  loopPathEls.forEach((p, i) => {
    if (p) loopPathLengths[i] = p.getTotalLength() || 1
  })
}

// 运动状态：rAF 主时钟积分弧长进度 u（0..1），速度指数平滑趋近
const SLOT_TRACK = [0, 1, 1, 2, 2, 2, 2]
const INITIAL_U = [0.16, 0.06, 0.56, 0.03, 0.27, 0.53, 0.78]
let uPhase: number[] = [...INITIAL_U]
let speedFactor = 1
let globalHoverMix = 0
const hoverMix = [0, 0, 0, 0, 0, 0, 0]
let rafId: number | null = null
let lastFrameTime = 0
let stageObserver: ResizeObserver | null = null
const planetNodes: (HTMLElement | null)[] = Array(7).fill(null)
let reducedMotion = false
let motionQuery: MediaQueryList | null = null

function poseAt(u: number, trackIdx: number): { x: number; y: number } {
  const path = loopPathEls[trackIdx]
  if (!path) return { x: moonLayout.x, y: moonLayout.y }
  const len = loopPathLengths[trackIdx] || 1
  const pt = path.getPointAtLength(((u % 1) + 1) % 1 * len)
  return { x: pt.x, y: pt.y }
}

const smoothPos: Array<{ x: number; y: number; scale: number; opacity: number } | null> = Array(7).fill(null)

function setPlanetNode(el: Element | any, i: number) {
  planetNodes[i] = el instanceof HTMLElement ? el : null
  // ref 挂载同帧同步写入坐标，防止新插入节点在 (0,0) 画出一帧再跳回轨道
  if (planetNodes[i] && !reducedMotion) writeNodeImmediate(i)
}

const activePlanetIdx = ref<number | null>(null)
function onPlanetEnter(i: number, _p: any) {
  activePlanetIdx.value = i
}
function onPlanetLeave(i: number) {
  if (activePlanetIdx.value === i) activePlanetIdx.value = null
}

function applyNodePose(i: number, x: number, y: number, scale: number, opacity: number, z: number) {
  const el = planetNodes[i]
  if (!el) return
  el.style.transform = `translate3d(${x.toFixed(2)}px, ${y.toFixed(2)}px, 0) scale(${scale.toFixed(4)})`
  el.style.opacity = opacity.toFixed(3)
  el.style.zIndex = String(z)

  // 展签沿相对中心标题的主方向径向朝外弹出，远离标题块
  const dx = x - moonLayout.x
  const dy = y - moonLayout.y
  const tip = Math.abs(dx) / 165 > Math.abs(dy) / 105 ? (dx < 0 ? 'left' : 'right') : (dy < 0 ? 'top' : 'bottom')
  if (el.dataset.tipPos !== tip) el.dataset.tipPos = tip
}

interface RawPose { x: number; y: number; scale: number; opacity: number; z: number }

// 先按当前 uPhase 算各轨道原始目标点与深度，再做柔和的间距偏移（连续函数）
function computeRawTargets(): RawPose[] {
  const out: RawPose[] = []
  for (let i = 0; i < 7; i++) {
    const ti = SLOT_TRACK[i] ?? 2
    const loop = orbitLoops.value[ti] || { ry: 160 }
    const p = poseAt(uPhase[i] ?? 0, ti)
    const relY = Math.max(-1, Math.min(1, (p.y - moonLayout.y) / (loop.ry || 160)))
    const depth = (relY + 1) / 2
    const scale = 0.6 + 0.48 * depth
    const opacity = 0.46 + 0.54 * depth
    const z = relY < 0 ? 8 + Math.round(depth * 8) : 30 + Math.round(depth * 8)
    out.push({ x: p.x, y: p.y, scale, opacity, z })
  }

  // 两轮柔和排斥偏移（相对于原始点的偏移量连续，无阈值跳变）
  for (let pass = 0; pass < 2; pass++) {
    for (let i = 0; i < 7; i++) {
      for (let j = i + 1; j < 7; j++) {
        const a = out[i]!
        const b = out[j]!
        const dx = b.x - a.x
        const dy = b.y - a.y
        const d = Math.hypot(dx, dy)
        const minDist = 146
        if (d < minDist) {
          const ux = d > 0.5 ? dx / d : Math.cos(i * 2.1 + j)
          const uy = d > 0.5 ? dy / d : Math.sin(i * 2.1 + j)
          const push = (minDist - d) * 0.28
          a.x -= ux * push
          a.y -= uy * push
          b.x += ux * push
          b.y += uy * push
        }
      }
    }
  }
  return out
}

function writeNodeImmediate(i: number) {
  const targets = computeRawTargets()
  const t = targets[i]
  const el = planetNodes[i]
  if (!t || !el) return
  const isMob = isMobileStage.value
  const hw = (isMob ? 28 : 48) * t.scale
  const hh = (isMob ? 32 : 54) * t.scale
  const x = Math.min(stageSize.w - hw - 4, Math.max(hw + 4, t.x))
  const y = Math.min(stageSize.h - hh - 4, Math.max(hh + 4, t.y))
  smoothPos[i] = { x, y, scale: t.scale, opacity: t.opacity }
  applyNodePose(i, x, y, t.scale, t.opacity, t.z)
}

function renderStaticPositions() {
  for (let i = 0; i < 7; i++) writeNodeImmediate(i)
}

function tick(now: number) {
  rafId = null
  const dt = Math.min(0.05, lastFrameTime ? (now - lastFrameTime) / 1000 : 0.016)
  lastFrameTime = now

  const targetSpeed = activePlanetIdx.value !== null ? 0 : 1
  speedFactor += (targetSpeed - speedFactor) * (1 - Math.exp(-dt * 5.2))
  if (targetSpeed === 0 && speedFactor < 0.002) speedFactor = 0
  globalHoverMix += ((activePlanetIdx.value !== null ? 1 : 0) - globalHoverMix) * (1 - Math.exp(-dt * 8))

  for (let i = 0; i < 7; i++) {
    const ti = SLOT_TRACK[i] ?? 2
    const loop = orbitLoops.value[ti]
    if (!loop) continue
    uPhase[i] = ((uPhase[i] ?? 0) + (dt * speedFactor) / loop.periodSec) % 1
    hoverMix[i] = (hoverMix[i] ?? 0) + ((activePlanetIdx.value === i ? 1 : 0) - (hoverMix[i] ?? 0)) * (1 - Math.exp(-dt * 12))
  }

  const targets = computeRawTargets()
  // 对位置与缩放做指数阻尼平滑（时间常数约 45ms）：吸收软排斥/避碰产生的任何细小折点，杜绝瞬跳
  const alpha = 1 - Math.exp(-dt * 34)
  const isMob = isMobileStage.value
  for (let i = 0; i < 7; i++) {
    const t = targets[i]!
    const hw = (isMob ? 28 : 48) * t.scale
    const hh = (isMob ? 32 : 54) * t.scale
    const tx = Math.min(stageSize.w - hw - 4, Math.max(hw + 4, t.x))
    const ty = Math.min(stageSize.h - hh - 4, Math.max(hh + 4, t.y))
    const prev = smoothPos[i]
    const cur = prev
      ? {
          x: prev.x + (tx - prev.x) * alpha,
          y: prev.y + (ty - prev.y) * alpha,
          scale: prev.scale + (t.scale - prev.scale) * alpha,
          opacity: prev.opacity + (t.opacity - prev.opacity) * alpha,
        }
      : { x: tx, y: ty, scale: t.scale, opacity: t.opacity }
    smoothPos[i] = cur
    applyNodePose(i, cur.x, cur.y, cur.scale, cur.opacity, t.z)
  }
  if (!reducedMotion) rafId = requestAnimationFrame(tick)
}

function stopLoop() {
  if (rafId !== null) cancelAnimationFrame(rafId)
  rafId = null
}
function startLoop() {
  stopLoop()
  lastFrameTime = 0
  if (reducedMotion) {
    renderStaticPositions()
    return
  }
  if (!heroIdle.value) rafId = requestAnimationFrame(tick)
}

watch(heroIdle, (idle) => {
  if (idle) stopLoop()
  else startLoop()
})
watch(planetItems, () => {
  nextTick(() => {
    // 新商品内容写入已复用的 DOM 节点后，立即对齐一次平滑位置缓存，不闪旧坐标
    for (let i = 0; i < 7; i++) writeNodeImmediate(i)
  })
})

function onMotionChange(e: MediaQueryListEvent) {
  reducedMotion = e.matches
  startLoop()
}

function onResize() {
  buildScene()
}

function formatPrice(v: any): string {
  return Number(v || 0).toFixed(2)
}

function scrollToContent() {
  contentRef.value?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}
function goShop() {
  router.push('/shop/search')
}

// ========== 筛选模式保留占位 ==========
const spus = ref<any[]>([])
const total = ref(0)
const hasMore = computed(() => spus.value.length < total.value)

onMounted(() => {
  setupHeroIdleWatchers()
  motionQuery = window.matchMedia('(prefers-reduced-motion: reduce)')
  reducedMotion = motionQuery.matches
  motionQuery.addEventListener?.('change', onMotionChange)
  buildScene()
  void nextTick(() => {
    buildScene()
    cachePathLengths()
    startLoop()
  })
  if (typeof ResizeObserver !== 'undefined' && galaxyStageRef.value) {
    stageObserver = new ResizeObserver(() => onResize())
    stageObserver.observe(galaxyStageRef.value)
  }
  window.addEventListener('resize', onResize)
  void loadOrbitProducts()
  void Promise.all([loadCategory(), loadModules()]).finally(() => {
    if (activeShowcaseId.value == null && showcaseModules.value.length > 0) {
      activeShowcaseId.value = showcaseModules.value[0].id
    }
    refreshLazyProductSections()
  })
  if (userStore.token && !userStore.nickname) {
    void userStore.fetchProfile().catch(() => {})
  }
  // 游客态不拉服务端购物车（/user/cart 需登录，401 会触发全局登出跳转登录页）
  if (userStore.token) void cartStore.load().catch(() => {})
})

onUnmounted(() => {
  stopLoop()
  stageObserver?.disconnect()
  stageObserver = null
  motionQuery?.removeEventListener?.('change', onMotionChange)
  window.removeEventListener('resize', onResize)
  cleanupHero()
  cleanupCatalogObservers()
})
</script>

<style scoped>
.home-page {
  min-height: 100vh;
  /* 价格与强调文字在深色玻璃面上的可读色：浅色沿用品牌蓝，深色提亮避免低对比 */
  --price-accent: var(--brand-primary);
  --link-accent: var(--brand-primary);
}
html.theme-dark .home-page {
  --link-accent: #6cb8ff;
}

.container { max-width: 1200px; margin: 0 auto; padding: 0 24px; }

/* ================= 首屏：月球迷航 · 成束流丝橱窗 ================= */
.hero {
  position: relative;
  min-height: max(780px, calc(100vh - 64px));
  min-height: max(780px, calc(100dvh - 64px));
  overflow: hidden;
}

/* 中心标题（替代月球，居于星环正中） */
.hero-sun {
  position: absolute;
  left: 50%;
  top: 50%;
  transform: translate(-50%, -50%);
  z-index: 20;
  width: 270px;
  display: flex;
  flex-direction: column;
  align-items: center;
  text-align: center;
  pointer-events: none;
}
.hero-sun .hero-cta,
.hero-sun .hero-secondary { pointer-events: auto; }
.sun-star { width: 18px; height: 18px; color: var(--brand-primary); margin-bottom: 6px; }
html.theme-dark .sun-star { color: #7cc4ff; }
.sun-eyebrow {
  margin: 0 0 6px;
  font-size: 10px;
  font-weight: 600;
  letter-spacing: 0.3em;
  text-indent: 0.3em;
  color: #5a6474;
}
html.theme-dark .sun-eyebrow { color: rgba(198, 214, 240, 0.76); }
.sun-title {
  margin: 0 0 8px;
  font-family: "Smiley Sans Oblique", MiSans, "Alibaba PuHuiTi 3.0", "PingFang SC", sans-serif;
  font-size: 52px;
  font-weight: 400;
  line-height: 1.06;
  letter-spacing: 0.02em;
  color: var(--text-primary);
  white-space: nowrap;
}
html.theme-dark .sun-title { color: #f7f9fc; }
.sun-subtitle {
  margin: 0 0 13px;
  font-size: 15px;
  font-weight: 400;
  letter-spacing: 0.16em;
  text-indent: 0.16em;
  color: #4a5464;
}
html.theme-dark .sun-subtitle { color: rgba(228, 236, 248, 0.86); }
.sun-actions { display: flex; align-items: center; justify-content: center; gap: 10px; }
.hero-cta.el-button {
  height: 44px;
  padding: 0 22px;
  font-size: 14px;
  font-weight: 600;
  border-radius: 999px;
  background: var(--brand-primary);
  border-color: var(--brand-primary);
  box-shadow: 0 10px 24px -10px rgba(0, 113, 227, 0.5);
}
.hero-cta.el-button:hover { background: var(--brand-primary-hover); border-color: var(--brand-primary-hover); }
.hero-secondary {
  appearance: none;
  height: 44px;
  padding: 0 16px;
  border-radius: 999px;
  border: 1px solid var(--glass-border);
  background: var(--glass-bg);
  backdrop-filter: var(--backdrop-blur);
  -webkit-backdrop-filter: var(--backdrop-blur);
  color: var(--text-primary);
  font-family: inherit;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  transition: border-color var(--transition-color), color var(--transition-color);
}
.hero-secondary:hover { border-color: var(--brand-primary-border); color: var(--link-accent); }
.hero-secondary:focus-visible { outline: none; box-shadow: var(--focus-ring); }

/* 舞台与 SVG 流丝 */
.galaxy-stage {
  position: absolute;
  inset: 0;
  z-index: 1;
  pointer-events: none;
}
.silk-svg {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  overflow: visible;
}
.silk-back-svg { z-index: 5; }
.silk-front-svg { z-index: 22; }

/* 单条完整闭环轨道：每轨一根闭合路径，单一颜色与线宽，背景均匀无色差 */
.galaxy-stage { --orbit-line-stroke: rgba(42, 62, 92, 0.38); }
html.theme-dark .galaxy-stage { --orbit-line-stroke: rgba(214, 229, 255, 0.62); }
.orbit-loop-path {
  fill: none;
  stroke: var(--orbit-line-stroke);
  stroke-width: 1.2;
  vector-effect: non-scaling-stroke;
}

/* 商品展品节点：贴轨道曲线飞行 */
.planet-node {
  position: absolute;
  left: 0;
  top: 0;
  width: 0;
  height: 0;
  will-change: transform, opacity;
}
.planet-card {
  position: absolute;
  left: 0;
  top: 0;
  translate: -50% -50%;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 96px;
  height: 108px;
  padding: 10px;
  border-radius: 20px;
  background: rgba(255, 255, 255, 0.96);
  border: 1px solid rgba(255, 255, 255, 0.95);
  box-shadow:
    0 20px 38px -16px rgba(10, 18, 36, 0.32),
    0 4px 12px -4px rgba(10, 18, 36, 0.14),
    0 0 0 1px rgba(15, 23, 42, 0.05);
  pointer-events: auto;
  cursor: pointer;
  text-decoration: none;
  transition: box-shadow var(--transition-base);
}
.planet-card img {
  width: 100%;
  height: 100%;
  object-fit: contain;
  display: block;
  opacity: 0;
  transition: opacity 0.3s var(--ease-out);
  pointer-events: none;
}
.planet-card:not(.is-loading) img { opacity: 1; }
.planet-card.is-loading {
  pointer-events: none;
  background: linear-gradient(100deg, rgba(255,255,255,0.96) 25%, rgba(230,236,245,0.96) 50%, rgba(255,255,255,0.96) 75%);
  background-size: 200% 100%;
  animation: planet-shimmer 1.5s linear infinite;
}
@keyframes planet-shimmer { to { background-position: -200% 0; } }
.planet-card:focus-visible {
  outline: none;
  box-shadow: 0 0 0 3px var(--brand-primary), 0 20px 38px -14px rgba(0, 113, 227, 0.35);
}

.planet-tag {
  position: absolute;
  bottom: calc(100% + 10px);
  left: 50%;
  translate: -50% 0;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  max-width: 220px;
  padding: 8px 13px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.95);
  backdrop-filter: blur(16px) saturate(160%);
  -webkit-backdrop-filter: blur(16px) saturate(160%);
  border: 1px solid rgba(15, 23, 42, 0.08);
  box-shadow: 0 10px 28px -8px rgba(15, 23, 42, 0.24);
  color: #1d1d1f;
  font-size: 12px;
  line-height: 1.2;
  white-space: nowrap;
  opacity: 0;
  pointer-events: none;
  transition: opacity var(--dur-2) var(--ease-out);
}
html.theme-dark .planet-tag { background: rgba(24, 30, 44, 0.95); color: #f5f7fb; border-color: rgba(255, 255, 255, 0.12); }
.planet-node[data-tip-pos="bottom"] .planet-tag { bottom: auto; top: calc(100% + 10px); }
.planet-node[data-tip-pos="left"] .planet-tag { bottom: auto; top: 50%; left: auto; right: calc(100% + 10px); translate: 0 -50%; }
.planet-node[data-tip-pos="right"] .planet-tag { bottom: auto; top: 50%; left: calc(100% + 10px); right: auto; translate: 0 -50%; }
.planet-node.is-hovered .planet-tag { opacity: 1; }
.tag-name { max-width: 170px; overflow: hidden; text-overflow: ellipsis; font-weight: 500; }
.tag-price, .tag-go { font-weight: 700; color: var(--brand-primary); }
html.theme-dark .tag-price, html.theme-dark .tag-go { color: #6cb8ff; }

/* ================= 商品区 ================= */
.home-content { padding: 16px 0 24px; }
.home-section { margin-bottom: 40px; }
.fallback-main { padding: 0; }
.cat-section { margin-bottom: 36px; }

.cat-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 18px;
}
.cat-title {
  margin: 0;
  font-size: 24px;
  font-weight: 600;
  letter-spacing: -0.01em;
  line-height: 1.3;
  color: var(--text-primary);
}
.cat-side { display: flex; align-items: center; gap: 22px; flex-wrap: wrap; }

/* 单一“查看全部”文字链接：替代重复的蓝胶囊与大号空格“更多卡” */
.view-more {
  appearance: none;
  border: 0;
  background: transparent;
  margin: 0;
  padding: 6px 2px;
  font-family: inherit;
  font-size: 14px;
  font-weight: 500;
  line-height: 1.4;
  color: #4d5665;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  transition: color var(--transition-color);
}
html.theme-dark .view-more { color: #e2e6ee; }
.view-more:hover { color: var(--link-accent); }
.view-more .arrow-icon { transition: transform var(--dur-2) var(--ease-out); }
.view-more:hover .arrow-icon { transform: translateX(3px); }
.view-more:focus-visible { outline: none; color: var(--link-accent); box-shadow: 0 2px 0 var(--brand-primary); }

/* 品类切换胶囊：单色反白选中态，把品牌蓝留给真正的主行动 */
.catalog-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 20px;
}
.catalog-tab {
  appearance: none;
  border: 1px solid var(--glass-border);
  background: rgba(255, 255, 255, 0.62);
  backdrop-filter: blur(14px);
  -webkit-backdrop-filter: blur(14px);
  color: #4d5665;
  font-family: inherit;
  font-size: 14px;
  font-weight: 500;
  line-height: 1.2;
  min-height: 40px;
  padding: 0 18px;
  border-radius: 999px;
  cursor: pointer;
  white-space: nowrap;
  transition: background-color var(--transition-color), color var(--transition-color), border-color var(--transition-color), transform var(--dur-1) var(--ease-out);
}
html.theme-dark .catalog-tab {
  background: rgba(20, 24, 32, 0.58);
  color: #d8dde6;
  border-color: rgba(255, 255, 255, 0.1);
}
.catalog-tab:hover { color: var(--text-primary); }
html.theme-dark .catalog-tab:hover { color: #ffffff; }
.catalog-tab.active,
html.theme-dark .catalog-tab.active {
  background: #1d1d1f;
  color: #f5f5f7;
  border-color: #1d1d1f;
  font-weight: 600;
}
html.theme-dark .catalog-tab.active {
  background: #f5f5f7;
  color: #1d1d1f;
  border-color: #f5f5f7;
}
.catalog-tab:active { transform: scale(0.97); }
.catalog-tab:focus-visible { outline: none; box-shadow: var(--focus-ring); }

/* 品类橱窗：一排 4 张等高方图卡，图片 1:1 contain 完整呈现不裁切 */
.showcase-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  grid-auto-rows: auto;
  gap: 20px;
}
.p-card {
  display: flex;
  flex-direction: column;
  min-width: 0;
  border-radius: var(--radius-lg);
  background: var(--glass-bg);
  border: 1px solid var(--glass-border);
  box-shadow: var(--glass-shadow), inset 0 1px 0 var(--glass-highlight);
  backdrop-filter: var(--backdrop-blur);
  -webkit-backdrop-filter: var(--backdrop-blur);
  overflow: hidden;
  color: var(--text-primary);
  text-decoration: none;
  cursor: pointer;
  /* 玻璃卡自身不做 opacity 入场动画，避免 backdrop-filter 采样闪帧 */
  transition: transform var(--transition-base), box-shadow var(--transition-base), border-color var(--transition-base);
}
@media (hover: hover) {
  .p-card:hover {
    transform: translateY(-3px);
    border-color: var(--brand-primary-border);
    box-shadow: var(--shadow-md), inset 0 1px 0 var(--glass-highlight);
  }
}
.p-card:focus-visible {
  outline: none;
  box-shadow: var(--focus-ring), inset 0 1px 0 var(--glass-highlight);
}
.card-img {
  width: 100%;
  aspect-ratio: 1 / 1;
  flex: none;
  overflow: hidden;
  background: #ffffff;
}
.card-img img {
  width: 100%;
  height: 100%;
  object-fit: contain;
  display: block;
  transition: transform 0.3s var(--ease-out);
}
@media (hover: hover) {
  .p-card:hover .card-img img { transform: scale(1.035); }
}
.card-body {
  padding: 14px 16px 16px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  flex: 1;
  justify-content: space-between;
}
.p-name {
  font-size: 14px;
  font-weight: 500;
  line-height: 1.4;
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.p-bottom { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; }
.p-price { font-size: 17px; font-weight: 700; color: var(--text-primary); line-height: 1.25; }
.p-sales { font-size: 12px; color: var(--text-secondary); white-space: nowrap; }

/* 首次加载骨架：复用 .skeleton 流光，不闪白 */
.sk-card { pointer-events: none; background: var(--glass-bg); min-height: 340px; }
.sk-card::after {
  content: '';
  display: block;
  flex: 1;
  margin: 12px;
  border-radius: var(--radius-md);
  background: var(--glass-hover);
}

/* 非品类网格卡（后台开启热门/新品模块时使用） */
.spu-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 20px;
}
.spu-card {
  position: relative;
  border-radius: var(--radius-lg);
  overflow: hidden;
  background: var(--glass-bg);
  border: 1px solid var(--glass-border);
  box-shadow: var(--glass-shadow), inset 0 1px 0 var(--glass-highlight);
  backdrop-filter: var(--backdrop-blur);
  -webkit-backdrop-filter: var(--backdrop-blur);
  transition: transform var(--transition-base), box-shadow var(--transition-base), border-color var(--transition-base);
}
@media (hover: hover) {
  .spu-card:hover { transform: translateY(-3px); border-color: var(--brand-primary-border); box-shadow: var(--shadow-md), inset 0 1px 0 var(--glass-highlight); }
}
.spu-card:focus-within { box-shadow: var(--focus-ring), inset 0 1px 0 var(--glass-highlight); }
.spu-image { aspect-ratio: 1; overflow: hidden; background: #f4f6f9; position: relative; }
.spu-image img { width: 100%; height: 100%; object-fit: cover; }
.fav-btn {
  position: absolute; top: 12px; right: 12px; width: 34px; height: 34px;
  border-radius: 50%; border: none; z-index: 2;
  background: rgba(0,0,0,0.38); backdrop-filter: blur(8px);
  color: rgba(255,255,255,0.92); font-size: 18px;
  cursor: pointer; display: flex; align-items: center; justify-content: center; line-height: 1; padding: 0;
}
.fav-btn.active { color: #ff6b64; background: rgba(255,59,48,0.22); }
.spu-info { padding: 16px 18px 18px; }
.spu-name { font-size: 15px; color: var(--text-primary); margin: 0 0 12px; line-height: 1.45; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; min-height: 43px; }
.stretched-link { color: inherit; text-decoration: none; }
.stretched-link::after { content: ''; position: absolute; inset: 0; }
.stretched-link:focus-visible { outline: none; }
.spu-meta { font-size: 12px; color: var(--text-muted); margin: -4px 0 8px; }
.spu-bottom { display: flex; justify-content: space-between; align-items: center; position: relative; z-index: 2; }
.spu-bottom .spu-price { pointer-events: none; }
.spu-price { color: var(--text-primary); font-size: 18px; font-weight: 700; }
.add-cart-btn { border-radius: 8px; }

.load-more-tip { grid-column: 1 / -1; display: flex; align-items: center; justify-content: center; gap: 8px; padding: 24px 0; color: var(--text-secondary); font-size: 14px; }
.load-more-tip.no-more { color: var(--text-muted); }

/* 领券入口：玻璃卡 + 克制的暖色图标底 */
.coupon-entry-card {
  appearance: none;
  width: 100%;
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 22px 26px;
  border-radius: var(--radius-lg);
  border: 1px solid var(--glass-border);
  background: var(--glass-bg);
  backdrop-filter: var(--backdrop-blur);
  -webkit-backdrop-filter: var(--backdrop-blur);
  box-shadow: var(--glass-shadow), inset 0 1px 0 var(--glass-highlight);
  font-family: inherit;
  text-align: left;
  cursor: pointer;
  transition: transform var(--transition-base), border-color var(--transition-color);
}
.coupon-entry-card:hover { border-color: rgba(255, 149, 0, 0.4); }
.coupon-entry-card:focus-visible { outline: none; box-shadow: var(--focus-ring); }
.coupon-entry-icon {
  flex: none;
  width: 44px; height: 44px;
  border-radius: 12px;
  display: inline-flex; align-items: center; justify-content: center;
  color: #d97706;
  background: rgba(255, 149, 0, 0.14);
}
.coupon-entry-text { display: flex; flex-direction: column; gap: 4px; }
.coupon-entry-title { font-size: 17px; font-weight: 600; color: var(--text-primary); }
.coupon-entry-desc { font-size: 13px; color: var(--text-secondary); }
.coupon-entry-arrow { font-size: 22px; color: var(--text-secondary); margin-left: auto; }

.ad-banner-img { width: 100%; border-radius: var(--radius-lg); display: block; }
.ad-banner-link.clickable { display: block; cursor: pointer; }
.ad-banner-link:focus-visible { outline: 2px solid var(--brand-primary); outline-offset: 4px; border-radius: var(--radius-lg); }

/* ================= 响应式 ================= */
@media (max-width: 1200px) and (min-width: 961px) {
  .sun-title { font-size: 46px; }
  .hero-sun { width: 246px; }
  .sun-subtitle { font-size: 14px; margin-bottom: 14px; }
  .hero-cta.el-button { height: 42px; padding: 0 18px; font-size: 13px; }
  .hero-secondary { height: 42px; padding: 0 13px; font-size: 12px; }
}
@media (max-width: 1080px) {
  .showcase-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); grid-auto-rows: auto; }
}

@media (max-width: 960px) {
  /* 手机端：上方中心标题，下方一盘闭合星环（轨道中心即舞台中心） */
  .hero {
    min-height: auto;
    padding: 36px 12px 32px;
    display: flex;
    flex-direction: column;
    align-items: center;
  }
  .hero-sun {
    position: relative;
    left: auto;
    top: auto;
    transform: none;
    order: 1;
    width: 100%;
  }
  .sun-title { font-size: 42px; }
  .sun-subtitle { font-size: 14px; }
  .galaxy-stage {
    position: relative;
    inset: auto;
    order: 2;
    width: 100%;
    height: 300px;
    margin-top: 12px;
  }
  .planet-card { width: 56px; height: 64px; padding: 6px; border-radius: 14px; }
  .planet-tag { display: none; }
}
@media (max-width: 768px) {
  .container { padding: 0 16px; }
  .home-content { padding-top: 4px; }
  .home-section { margin-bottom: 30px; }
  .cat-title { font-size: 20px; }
  .cat-header { margin-bottom: 14px; }

  /* 手机端品类胶囊横滑不换行，保持单列清爽节奏 */
  .catalog-tabs {
    flex-wrap: nowrap;
    overflow-x: auto;
    padding-bottom: 4px;
    margin-bottom: 16px;
    scrollbar-width: none;
    -webkit-overflow-scrolling: touch;
  }
  .catalog-tabs::-webkit-scrollbar { display: none; }
  .catalog-tab { min-height: 38px; padding: 0 15px; font-size: 13px; flex-shrink: 0; }

  .showcase-grid { gap: 12px; }
  .card-body { padding: 10px 12px 12px; gap: 6px; }
  .p-name { font-size: 13px; }
  .p-price { font-size: 15px; }
  .p-sales { font-size: 11px; }
  .spu-info { padding: 12px 12px 14px; }
  .spu-name { font-size: 14px; min-height: auto; }
  .add-cart-btn { transform: scale(0.92); transform-origin: right center; }
}

@media (prefers-reduced-motion: reduce) {
  .planet-card.is-loading { animation: none; }
  .planet-tag { transition: none; }
}
</style>
