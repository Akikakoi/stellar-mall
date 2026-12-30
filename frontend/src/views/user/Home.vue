<template>
  <div class="home-page">
    <!-- Hero 区域：W 对角星潮构图 × O 星图符号显影 -->
    <section ref="heroRef" class="hero" :class="{ 'hero-idle': heroIdle, 'is-spotlight': activePlanetIdx !== null }">
      <!-- 星潮舞台：斜贯星潮星点 Canvas + 沿星潮带差速公转的天体符号节点 -->
      <div ref="galaxyStageRef" class="galaxy-stage">
        <canvas ref="trackCanvasRef" class="galaxy-tracks" aria-hidden="true"></canvas>
        <canvas ref="starCanvasRef" class="galaxy-stars" aria-hidden="true"></canvas>

        <div
          v-for="(item, i) in planetItems"
          :key="item.slotKey"
          :ref="(el) => setPlanetNode(el, i)"
          class="planet-node"
          :class="{ 'is-hovered': activePlanetIdx === i, 'has-product': !!item.p }"
        >
          <a
            :ref="(el) => setPlanetCard(el, i)"
            class="planet-card"
            :class="{ 'is-loading': item.p ? !orbitImageLoaded.has(item.p.id) : true, 'is-placeholder': !item.p }"
            :href="item.p ? `/spu/${item.p.id}` : undefined"
            :target="item.p ? '_blank' : undefined"
            :rel="item.p ? 'noopener' : undefined"
            :tabindex="item.p ? 0 : -1"
            :title="item.p ? item.p.name : undefined"
            :aria-label="item.p ? (item.p.minPrice != null ? `查看商品：${item.p.name}，¥${formatPrice(item.p.minPrice)}（新标签页打开）` : `查看商品：${item.p.name}（新标签页打开）`) : '星品加载中'"
            @mouseenter="item.p && onPlanetEnter(i, item.p)"
            @mouseleave="onPlanetLeave(i)"
            @focus="item.p && onPlanetEnter(i, item.p)"
            @blur="onPlanetLeave(i)"
            @click="!item.p && $event.preventDefault()"
          >
            <!-- O 默认态：纯线条星图符号（四芒星 + 倾角小环），未取到商品时也作为首屏骨架 -->
            <span class="planet-glyph" aria-hidden="true">
              <svg viewBox="-36 -36 72 72">
                <circle class="glyph-circle" cx="0" cy="0" r="19" />
                <ellipse class="glyph-orbit" cx="0" cy="0" rx="31" ry="9.5" transform="rotate(-22)" />
                <circle class="glyph-moon" cx="28.5" cy="-11.5" r="1.8" />
                <path class="glyph-star" d="M0 -10 L2.4 -2.4 L10 0 L2.4 2.4 L0 10 L-2.4 2.4 L-10 0 L-2.4 -2.4 Z" />
              </svg>
            </span>
            <!-- 光圈显影层：桌面悬停/聚焦展开全彩商品；触屏端常显小光圈 -->
            <span v-if="item.p" class="planet-aperture" aria-hidden="true">
              <img
                :src="ossThumb(item.p.mainImage, 320) || __PH"
                :alt="item.p.name"
                decoding="async"
                v-placeholder
                @load="markOrbitImageLoaded(item.p.id)"
              />
            </span>
          </a>
          <span class="planet-code" aria-hidden="true">{{ item.p ? `SPU·${item.p.id}` : `NO.${String(i + 1).padStart(2, '0')}` }}</span>
          <span class="planet-tag" aria-hidden="true">
            <template v-if="item.p">
              <span class="tag-name">{{ item.p.name }}</span>
              <span v-if="item.p.minPrice != null" class="tag-price">¥{{ formatPrice(item.p.minPrice) }}</span>
              <span v-else class="tag-go">查看详情</span>
            </template>
          </span>
        </div>
      </div>

      <!-- W 右上对角留白：竖排品牌标题 + CTA -->
      <div class="hero-brand">
        <div class="brand-vert">
          <span class="brand-vert-sub">把星河，装入购物车</span>
          <div class="brand-vert-main">
            <svg class="brand-star" viewBox="0 0 32 32" aria-hidden="true">
              <path d="M16 2.5c.9 7.9 5.6 12.6 13.5 13.5-7.9.9-12.6 5.6-13.5 13.5-.9-7.9-5.6-12.6-13.5-13.5 7.9-.9 12.6-5.6 13.5-13.5Z" fill="currentColor" />
            </svg>
            <h1 class="brand-title">星耀商城</h1>
          </div>
        </div>
        <p class="brand-eyebrow">STELLAR MALL · ORBIT STREAM</p>
        <div class="hero-cta-dock">
          <el-button type="primary" size="large" class="hero-cta" @click="goShop">进店逛逛</el-button>
          <button type="button" class="hero-secondary" @click="scrollToContent">浏览分类精选</button>
        </div>
      </div>

      <p class="hero-hint" aria-hidden="true"><span class="hint-dot"></span>{{ isMobileStage ? '点按星盘商品，直达详情' : '悬停或聚焦星标，显影商品' }}</p>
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
import { useTheme } from '@/composables/useTheme'
import { useHomeCatalog } from './composables/useHomeCatalog'
import { useHomeCart } from './composables/useHomeCart'

const __PH = window.__PH
const { isDark } = useTheme()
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

// ========== W 对角星潮 × O 符号显影：斜贯星潮带 3D 透视与星尘渲染 ==========
const TAU = Math.PI * 2
type Vec3 = [number, number, number]
interface ProjectedPt { x: number; y: number; scale: number; depth: number }
interface PurePose { x: number; y: number; scale: number; opacity: number; z: number; cardScale: number }
interface TideStar { r: number; a: number; period: number; yOff: number; inc: number; bucket: number; size: number }

const MAX_PLANETS = 12
// 8 条等距闭合轨道：内 4 环各 1 件商品，外 4 环各 2 件商品（同环两件同周期、初始错开约半圈，永不互撞）
const TIDE_RADII = [120, 172, 224, 276, 328, 380, 432, 484]
const SLOT_LANES = [0, 1, 2, 3, 4, 4, 5, 5, 6, 6, 7, 7]
const SLOT_PERIODS = SLOT_LANES.map((lane) => 32 * Math.pow(TIDE_RADII[lane]! / 120, 1.5))
const WORLD_STRETCH_X = 1.34
const INITIAL_U = [0.208, 0.058, 0.4, 0.292, 0.675, 0.15, 0.475, 0.942, 0.267, 0.8, 0.125, 0.617]
const MOBILE_INITIAL_U = [0.758, 0.325, 0.042, 0.2, 0.858, 0.367, 0.683, 0.158, 0.975, 0.483, 0.1, 0.592]

const planetItems = computed(() => {
  return Array.from({ length: MAX_PLANETS }, (_, i: number) => ({
    key: `planet-slot-${i}`,
    slotKey: `planet-slot-${i}`,
    p: orbitSlots.value[i] ?? null,
  }))
})

const galaxyStageRef = ref<HTMLElement | null>(null)
const trackCanvasRef = ref<HTMLCanvasElement | null>(null)
const starCanvasRef = ref<HTMLCanvasElement | null>(null)
const isMobileStage = ref(false)
let sceneW = 1440
let sceneH = 840
let tideOriginX = 490
let tideOriginY = 440

let sceneUnit = 1
let projectFn: (x: number, y: number, z: number, out: ProjectedPt) => ProjectedPt = (_x, _y, _z, out) => out
// 投影复用暂存对象：所有逐帧计算立即读取字段或拷贝数值，不对外暴露引用
const projOut: ProjectedPt = { x: 0, y: 0, scale: 1, depth: 1000 }

function mulberry32(seed: number) {
  return function () {
    seed |= 0
    seed = (seed + 0x6D2B79F5) | 0
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}
function gaussRng(rng: () => number): number {
  let u = 0, v = 0
  while (u === 0) u = rng()
  while (v === 0) v = rng()
  return Math.sqrt(-2 * Math.log(u)) * Math.cos(TAU * v)
}

function makeProjector(
  originX: number, originY: number,
  cx: number, cy: number, cz: number,
  tx: number, ty: number, tz: number,
  focal: number, rollRad: number
) {
  let F: Vec3 = [tx - cx, ty - cy, tz - cz]
  const fl = Math.hypot(F[0], F[1], F[2]) || 1
  F = [F[0] / fl, F[1] / fl, F[2] / fl]
  let R: Vec3 = [-F[2], 0, F[0]]
  const rl = Math.hypot(R[0], R[1], R[2]) || 1
  R = [R[0] / rl, R[1] / rl, R[2] / rl]
  const U: Vec3 = [
    R[1] * F[2] - R[2] * F[1],
    R[2] * F[0] - R[0] * F[2],
    R[0] * F[1] - R[1] * F[0],
  ]
  const cr = Math.cos(rollRad), sr = Math.sin(rollRad)
  const Rr: Vec3 = R.map((v, i) => v * cr + U[i]! * sr) as Vec3
  const Ur: Vec3 = U.map((v, i) => v * cr - R[i]! * sr) as Vec3
  return (x: number, y: number, z: number, out: ProjectedPt): ProjectedPt => {
    const dx = x - cx, dy = y - cy, dz = z - cz
    const depth = Math.max(60, dx * F[0] + dy * F[1] + dz * F[2])
    const px = dx * Rr[0] + dy * Rr[1] + dz * Rr[2]
    const py = dx * Ur[0] + dy * Ur[1] + dz * Ur[2]
    const scale = focal / depth
    out.x = originX + px * scale
    out.y = originY - py * scale
    out.scale = scale
    out.depth = depth
    return out
  }
}

// 直接把星系盘面坐标投影到 out：不生成 Vec3 临时数组，逐帧零分配
function projectTide(r: number, ang: number, yOff: number, incRad: number, out: ProjectedPt): ProjectedPt {
  const rr = r * sceneUnit
  const z0 = rr * Math.sin(ang)
  const wx = rr * Math.cos(ang) * WORLD_STRETCH_X
  const wy = yOff * sceneUnit + z0 * Math.sin(incRad)
  const wz = z0 * Math.cos(incRad)
  return projectFn(wx, wy, wz, out)
}

let nearScaleFar = 1
let nearScaleNear = 2
function nearFactorOf(perspScale: number): number {
  return Math.max(0, Math.min(1, (perspScale - nearScaleFar) / Math.max(1e-4, nearScaleNear - nearScaleFar)))
}

const LANE_META = TIDE_RADII.map((r, idx) => ({
  r,
  inc: (((idx % 3) - 1) * 1.2 * Math.PI) / 180,
  yOff: ((idx * 37) % 7) - 3,
}))

function tideOrbitScreenPoint(slotIdx: number, u: number, out: ProjectedPt): ProjectedPt {
  const { r, inc, yOff } = LANE_META[SLOT_LANES[slotIdx] ?? 0]!
  return projectTide(r, u * TAU, yOff, inc, out)
}

// 星点参数只生成一次：resize 只改投影，不重摇星点位置
const tideStars: TideStar[] = []
const tideCrossStars: TideStar[] = []
const bgStars: { x: number; y: number; size: number; alpha: number }[] = []
let starsBuilt = false

function ensureStars() {
  if (starsBuilt) return
  starsBuilt = true
  const rng = mulberry32(20261230)
  // 1) 8 条主轨道带：360° 双臂旋涡密度波替代单侧聚团，保证右下外环与左上同样饱满不断档
  for (let k = 0; k < 4800; k++) {
    const lane = k % TIDE_RADII.length
    const baseR = TIDE_RADII[lane]!
    const r = Math.max(92, baseR + gaussRng(rng) * (6.5 + lane * 0.8))
    const twist = (r - 120) * 0.0085
    let a = rng() * TAU
    if (rng() < 0.52) {
      const arm = Math.floor(rng() * 2) * Math.PI + twist
      a = arm + gaussRng(rng) * 0.38
    }
    tideStars.push({
      r,
      a: ((a % TAU) + TAU) % TAU,
      period: 32 * Math.pow(r / 120, 1.5),
      yOff: gaussRng(rng) * (2 + r * 0.01),
      inc: gaussRng(rng) * 0.015,
      bucket: Math.floor(rng() * 4),
      size: rng() < 0.78 ? 1.45 : 2.15,
    })
  }
  // 2) 星盘中心核球亮团
  for (let k = 0; k < 520; k++) {
    const r = Math.abs(gaussRng(rng)) * 46
    tideStars.push({ r, a: rng() * TAU, period: 18 + r * 0.18, yOff: gaussRng(rng) * 5, inc: gaussRng(rng) * 0.05, bucket: 2 + (rng() < 0.5 ? 1 : 0), size: 1.7 })
  }
  // 3) 面积均匀的弥散外晕星：延伸到最外轨道之外约 10%，补齐右下外圈星野
  for (let k = 0; k < 760; k++) {
    const r = 100 + Math.sqrt(rng()) * 436
    tideStars.push({ r, a: rng() * TAU, period: 32 * Math.pow(r / 120, 1.5), yOff: gaussRng(rng) * 6, inc: gaussRng(rng) * 0.025, bucket: rng() < 0.75 ? 0 : 1, size: 1.3 })
  }
  for (let k = 0; k < 28; k++) {
    const r = 120 + rng() * 390
    tideCrossStars.push({ r, a: rng() * TAU, period: 32 * Math.pow(r / 120, 1.5), yOff: gaussRng(rng) * 3, inc: 0, bucket: 0, size: 3.4 + rng() * 2 })
  }
  for (let k = 0; k < 200; k++) {
    bgStars.push({ x: rng(), y: rng(), size: rng() < 0.88 ? 1 : 1.4, alpha: 0.12 + rng() * 0.2 })
  }
}

function resizeStarCanvas(w: number, h: number) {
  const canvas = starCanvasRef.value
  if (!canvas) return
  const dpr = Math.min(window.devicePixelRatio || 1, 2)
  canvas.width = Math.round(w * dpr)
  canvas.height = Math.round(h * dpr)
  canvas.getContext('2d')?.setTransform(dpr, 0, 0, dpr, 0, 0)
}

function resizeTrackCanvas(w: number, h: number) {
  const canvas = trackCanvasRef.value
  if (!canvas) return
  const dpr = Math.min(window.devicePixelRatio || 1, 2)
  canvas.width = Math.round(w * dpr)
  canvas.height = Math.round(h * dpr)
  canvas.getContext('2d')?.setTransform(dpr, 0, 0, dpr, 0, 0)
}

let starClock = 0

// 独立静态层：背景微星 + 8 条闭合轨道 + 外参考环，仅在 resize / 切主题 / 换悬停轨道时重绘
function drawOrbitTracks() {
  const canvas = trackCanvasRef.value
  if (!canvas) return
  const ctx = canvas.getContext('2d')
  if (!ctx) return
  ctx.clearRect(0, 0, sceneW, sceneH)
  const dark = isDark.value

  ctx.fillStyle = dark ? 'rgba(175,204,250,0.28)' : 'rgba(22,38,72,0.18)'
  for (let i = 0; i < bgStars.length; i++) {
    const b = bgStars[i]!
    ctx.globalAlpha = b.alpha / 0.3
    ctx.fillRect(b.x * sceneW, b.y * sceneH, b.size, b.size)
  }
  ctx.globalAlpha = 1

  const hovered = activePlanetIdx.value
  const hoveredLane = hovered !== null ? (SLOT_LANES[hovered] ?? -1) : -1
  const drawLaneCurve = (laneIdx: number) => {
    const { r, inc, yOff } = LANE_META[laneIdx]!
    const STEPS = 180
    for (let s = 0; s <= STEPS; s++) {
      const p = projectTide(r, (s / STEPS) * TAU, yOff, inc, projOut)
      if (s === 0) ctx.moveTo(p.x, p.y)
      else ctx.lineTo(p.x, p.y)
    }
    ctx.closePath()
  }

  ctx.beginPath()
  for (let idx = 0; idx < LANE_META.length; idx++) {
    if (idx !== hoveredLane) drawLaneCurve(idx)
  }
  ctx.lineWidth = 1
  ctx.strokeStyle = dark ? 'rgba(156,198,255,0.17)' : 'rgba(22,38,72,0.13)'
  ctx.stroke()

  if (hoveredLane >= 0 && hoveredLane < LANE_META.length) {
    ctx.beginPath()
    drawLaneCurve(hoveredLane)
    ctx.strokeStyle = dark ? 'rgba(124,196,255,0.78)' : 'rgba(0,113,227,0.58)'
    ctx.stroke()
  }

  // 最外侧一圈参考细环，收束星盘外轮廓
  ctx.beginPath()
  for (let s = 0; s <= 200; s++) {
    const p = projectTide(528, (s / 200) * TAU, 0, 0, projOut)
    if (s === 0) ctx.moveTo(p.x, p.y)
    else ctx.lineTo(p.x, p.y)
  }
  ctx.closePath()
  ctx.strokeStyle = dark ? 'rgba(156,198,255,0.09)' : 'rgba(22,38,72,0.07)'
  ctx.stroke()
}

function drawTideStars() {
  const canvas = starCanvasRef.value
  if (!canvas) return
  const ctx = canvas.getContext('2d')
  if (!ctx) return
  ctx.clearRect(0, 0, sceneW, sceneH)
  const dark = isDark.value

  const palette = dark
    ? ['rgba(168,202,255,0.38)', 'rgba(198,222,255,0.60)', 'rgba(228,240,255,0.84)', 'rgba(255,255,255,0.98)']
    : ['rgba(22,38,72,0.30)', 'rgba(22,38,72,0.48)', 'rgba(16,32,68,0.68)', 'rgba(10,24,56,0.88)']
  // 用原生 path 缓冲替代每帧 new Path2D()：canvas 内部路径每次 beginPath 即重置，JS 侧零分配
  for (let b = 0; b < 4; b++) {
    ctx.beginPath()
    for (let i = 0; i < tideStars.length; i++) {
      const s = tideStars[i]!
      if (s.bucket !== b) continue
      const a = s.a + (starClock / s.period) * TAU
      const p = projectTide(s.r, a, s.yOff, s.inc, projOut)
      ctx.rect(p.x, p.y, s.size, s.size)
    }
    ctx.fillStyle = palette[b]!
    ctx.fill()
  }

  ctx.strokeStyle = dark ? 'rgba(220,236,255,0.85)' : 'rgba(0,113,227,0.68)'
  ctx.lineWidth = 0.95
  ctx.beginPath()
  for (let i = 0; i < tideCrossStars.length; i++) {
    const c = tideCrossStars[i]!
    const a = c.a + (starClock / c.period) * TAU
    const p = projectTide(c.r, a, c.yOff, 0, projOut)
    const L = c.size * Math.max(0.7, Math.min(1.3, p.scale))
    ctx.moveTo(p.x - L, p.y); ctx.lineTo(p.x + L, p.y)
    ctx.moveTo(p.x, p.y - L); ctx.lineTo(p.x, p.y + L)
  }
  ctx.stroke()
}

function buildScene() {
  const stage = galaxyStageRef.value
  if (!stage) return
  const w = stage.clientWidth || window.innerWidth
  const h = stage.clientHeight || (window.innerWidth < 960 ? 330 : 860)
  sceneW = w
  sceneH = h
  const mobile = w < 960
  isMobileStage.value = mobile

  // 完整椭圆星盘：左/上/下边缘全部留在首屏内，外环伸进右下角且避开右上竖排标题与按钮区
  const narrow = !mobile && w < 1200 ? 0.74 + 0.26 * Math.max(0, (w - 960) / 240) : 1
  const cxScreen = mobile ? w * 0.5 : w * 0.46 - (narrow < 1 ? (1 - narrow) * 90 : 0)
  const cyScreen = mobile ? h * 0.50 : h * 0.46
  tideOriginX = cxScreen
  tideOriginY = cyScreen
  const unit = mobile ? Math.min(w / 1380, h / 640) : Math.min(w / 1560, (h - 16) / 900) * narrow
  sceneUnit = Math.max(0.2, Math.min(1.8, unit))

  const D = 1080 * sceneUnit
  const el = (mobile ? 42 : 28) * Math.PI / 180
  const roll = 20 * Math.PI / 180
  const focal = 1020 * sceneUnit
  projectFn = makeProjector(cxScreen, cyScreen, 0, D * Math.sin(el), D * Math.cos(el), 0, 0, 0, focal, roll)

  if (lastMobileStage !== mobile) {
    lastMobileStage = mobile
    uPhase = [...(mobile ? MOBILE_INITIAL_U : INITIAL_U)]
  }
  ensureStars()
  resizeStarCanvas(w, h)
  resizeTrackCanvas(w, h)
  const outerR = TIDE_RADII[TIDE_RADII.length - 1]!
  nearScaleFar = projectFn(0, 0, -outerR * sceneUnit, projOut).scale
  nearScaleNear = projectFn(0, 0, outerR * sceneUnit, projOut).scale
  writeAllNodesImmediate()
  drawOrbitTracks()
  drawTideStars()
}

let uPhase: number[] = [...INITIAL_U]
let lastMobileStage: boolean | null = null
let speedFactor = 1
let globalHoverMix = 0
const hoverMix: number[] = Array(MAX_PLANETS).fill(0)
let rafId: number | null = null
let lastFrameTime = 0
let stageObserver: ResizeObserver | null = null
const planetNodes: (HTMLElement | null)[] = Array(MAX_PLANETS).fill(null)
const planetCardEls: (HTMLElement | null)[] = Array(MAX_PLANETS).fill(null)
let reducedMotion = false
let motionQuery: MediaQueryList | null = null

const activePlanetIdx = ref<number | null>(null)

function setPlanetNode(el: Element | any, i: number) {
  const nextEl = el instanceof HTMLElement ? el : null
  const isNew = nextEl !== planetNodes[i]
  planetNodes[i] = nextEl
  if (isNew && nextEl) writeAllNodesImmediate()
}
function setPlanetCard(el: Element | any, i: number) {
  planetCardEls[i] = el instanceof HTMLElement ? el : null
}

function onPlanetEnter(i: number, _p: any) { activePlanetIdx.value = i }
function onPlanetLeave(i: number) { if (activePlanetIdx.value === i) activePlanetIdx.value = null }

function applyNodePose(i: number, x: number, y: number, opacity: number, z: number, cardScale: number) {
  const el = planetNodes[i]
  if (!el) return
  // 节点只平移不缩放：保证悬停标签和编号字重始终清晰不糊
  el.style.transform = `translate3d(${x.toFixed(2)}px, ${y.toFixed(2)}px, 0)`
  el.style.opacity = opacity.toFixed(3)
  el.style.zIndex = String(z)
  const card = planetCardEls[i]
  if (card) card.style.transform = `translate(-50%, -50%) scale(${cardScale.toFixed(4)})`

  const code = el.querySelector<HTMLElement>('.planet-code')
  if (code) code.style.transform = `translate(-50%, ${(34 * cardScale + 4).toFixed(1)}px)`

  // 提示气泡优先朝内侧/留白侧展开，避免贴屏幕边缘或被右上标题区遮挡
  const dx = x - tideOriginX
  const dy = y - tideOriginY
  let tip: string
  if (x > sceneW * 0.68) tip = 'left'
  else if (x < sceneW * 0.22) tip = 'right'
  else tip = Math.abs(dx) / 1.4 > Math.abs(dy) ? (dx < 0 ? 'left' : 'right') : (dy < 0 ? 'top' : 'bottom')
  if (el.dataset.tipPos !== tip) el.dataset.tipPos = tip
}

function computePurePoses(): PurePose[] {
  const out: PurePose[] = []
  const mobile = isMobileStage.value
  for (let i = 0; i < MAX_PLANETS; i++) {
    const p = tideOrbitScreenPoint(i, uPhase[i] ?? 0, projOut)
    const nf = nearFactorOf(p.scale)
    const hm = hoverMix[i] ?? 0
    const cardScale = (mobile ? 0.72 + 0.28 * nf : 0.78 + 0.32 * nf) + hm * 0.14
    const opacity = mobile
      ? Math.min(1, 0.86 + 0.14 * nf)
      : Math.min(1, (0.76 + 0.24 * nf) * (1 - 0.2 * globalHoverMix) + hm * 0.24)
    const z = activePlanetIdx.value === i ? 70 : 10 + Math.round(nf * 40)
    out.push({ x: p.x, y: p.y, scale: cardScale, opacity, z, cardScale })
  }
  return out
}

function writeAllNodesImmediate() {
  const poses = computePurePoses()
  for (let i = 0; i < MAX_PLANETS; i++) {
    const ps = poses[i]!
    applyNodePose(i, ps.x, ps.y, ps.opacity, ps.z, ps.cardScale)
  }
}

function renderStaticPositions() {
  writeAllNodesImmediate()
  drawTideStars()
}

function tick(now: number) {
  rafId = null
  const dt = Math.min(0.05, lastFrameTime ? (now - lastFrameTime) / 1000 : 0.016)
  lastFrameTime = now

  // 悬停显影时星潮缓行至 12%，既方便看清商品又不会完全死寂
  const targetSpeed = activePlanetIdx.value !== null ? 0.12 : 1
  speedFactor += (targetSpeed - speedFactor) * (1 - Math.exp(-dt * 5.2))
  const effDt = dt * speedFactor
  starClock += effDt
  globalHoverMix += ((activePlanetIdx.value !== null ? 1 : 0) - globalHoverMix) * (1 - Math.exp(-dt * 8))

  for (let i = 0; i < MAX_PLANETS; i++) {
    uPhase[i] = ((uPhase[i] ?? 0) + effDt / SLOT_PERIODS[i]!) % 1
    hoverMix[i] = (hoverMix[i] ?? 0) + ((activePlanetIdx.value === i ? 1 : 0) - (hoverMix[i] ?? 0)) * (1 - Math.exp(-dt * 12))
  }

  writeAllNodesImmediate()
  drawTideStars()
  if (!reducedMotion && !heroIdle.value) rafId = requestAnimationFrame(tick)
}

function stopLoop() {
  if (rafId !== null) cancelAnimationFrame(rafId)
  rafId = null
}
function startLoop() {
  stopLoop()
  lastFrameTime = 0
  if (reducedMotion || heroIdle.value) { renderStaticPositions(); return }
  rafId = requestAnimationFrame(tick)
}

watch(heroIdle, (idle) => { if (idle) stopLoop(); else startLoop() })
watch(planetItems, () => { nextTick(() => { if (reducedMotion || heroIdle.value) renderStaticPositions(); else writeAllNodesImmediate() }) })
watch(activePlanetIdx, () => drawOrbitTracks())
watch(isDark, () => {
  drawOrbitTracks()
  if (reducedMotion || heroIdle.value || rafId === null) renderStaticPositions()
})

function onMotionChange(e: MediaQueryListEvent) { reducedMotion = e.matches; startLoop() }
function onResize() { buildScene() }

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
    startLoop()
  })
  if (typeof ResizeObserver !== 'undefined' && galaxyStageRef.value) {
    stageObserver = new ResizeObserver(() => onResize())
    stageObserver.observe(galaxyStageRef.value)
  }
  window.addEventListener('resize', onResize)
  document.fonts?.ready.then(() => { if (galaxyStageRef.value) buildScene() }).catch(() => {})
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

/* ================= 首屏：W 对角星潮 × O 符号显影 ================= */
.hero {
  position: relative;
  min-height: max(860px, calc(100vh - 64px));
  min-height: max(860px, calc(100dvh - 64px));
  overflow: hidden;
  border-bottom: 1px solid rgba(22, 38, 72, 0.1);
  /* 浅色主题：纯白星图长卷 */
  background: #ffffff;
  --glyph-stroke: rgba(22, 38, 72, 0.5);
  --glyph-star: #16233d;
  --glyph-moon: #0071e3;
  --code-ink: rgba(22, 38, 72, 0.62);
  --hint-ink: rgba(22, 38, 72, 0.56);
  --title-ink: #16233d;
  --tag-bg: #faf8f2;
  --tag-ink: #16233d;
  --tag-border: rgba(22, 38, 72, 0.2);
  --btn-sub-bg: #faf8f2;
  --btn-sub-ink: #16233d;
  --btn-sub-border: rgba(22, 38, 72, 0.28);
  --aperture-bg: #f8fafc;
  --aperture-border: rgba(0, 113, 227, 0.55);
}
html.theme-dark .hero {
  /* 深色主题：深空冰蓝星潮 */
  background: #081120;
  border-bottom-color: rgba(160, 190, 235, 0.12);
  --glyph-stroke: rgba(176, 210, 255, 0.56);
  --glyph-star: #e8f3ff;
  --glyph-moon: #7cc4ff;
  --code-ink: rgba(188, 216, 255, 0.8);
  --hint-ink: rgba(176, 206, 248, 0.6);
  --title-ink: #f4f8ff;
  --tag-bg: #0d182c;
  --tag-ink: #eef5ff;
  --tag-border: rgba(140, 185, 245, 0.4);
  --btn-sub-bg: #0d182c;
  --btn-sub-ink: #e8f1ff;
  --btn-sub-border: rgba(170, 200, 245, 0.34);
  --aperture-bg: #f8fafc;
  --aperture-border: rgba(140, 192, 255, 0.8);
}

/* 舞台与星点 Canvas */
.galaxy-stage {
  position: absolute;
  inset: 0;
  z-index: 1;
  pointer-events: none;
}
.galaxy-stars,
.galaxy-tracks {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  display: block;
  pointer-events: none;
}

/* W 右上对角留白：竖排品牌标题 + CTA（无文字发光、无玻璃拟态） */
.hero-brand {
  position: absolute;
  right: clamp(36px, 6.4vw, 112px);
  top: clamp(52px, 9.5%, 104px);
  z-index: 80;
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  pointer-events: none;
}
.brand-vert { display: flex; flex-direction: row; align-items: flex-start; gap: 24px; }
.brand-vert-sub {
  writing-mode: vertical-rl;
  margin-top: 40px;
  font-size: 14px;
  letter-spacing: 0.36em;
  color: var(--hint-ink);
  white-space: nowrap;
}
.brand-vert-main { display: flex; flex-direction: column; align-items: center; }
.brand-star { width: 22px; height: 22px; color: var(--brand-primary); margin-bottom: 14px; }
html.theme-dark .brand-star { color: #6ea8ff; }
.brand-title {
  margin: 0;
  writing-mode: vertical-rl;
  text-orientation: upright;
  font-family: MiSans, "PingFang SC", "Microsoft YaHei", system-ui, sans-serif;
  font-size: 56px;
  font-weight: 600;
  line-height: 1.1;
  letter-spacing: 0.2em;
  color: var(--title-ink);
  white-space: nowrap;
}
.brand-eyebrow {
  margin: 22px 0 0;
  font-family: ui-monospace, Consolas, monospace;
  font-size: 10.5px;
  letter-spacing: 0.2em;
  color: var(--code-ink);
}
.hero-cta-dock {
  position: static;
  transform: none;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 12px;
  margin-top: 22px;
  white-space: nowrap;
  pointer-events: auto;
}
.hero-cta.el-button {
  height: 40px;
  padding: 0 22px;
  font-size: 13.5px;
  font-weight: 600;
  border-radius: 999px;
  background: #0071e3;
  border-color: #0071e3;
  box-shadow: none;
}
.hero-cta.el-button:hover { background: #0064cc; border-color: #0064cc; }
.hero-secondary {
  appearance: none;
  height: 40px;
  padding: 0 16px;
  border-radius: 999px;
  border: 1px solid var(--btn-sub-border);
  background: var(--btn-sub-bg);
  color: var(--btn-sub-ink);
  font-family: inherit;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  transition: border-color var(--transition-color), color var(--transition-color);
}
.hero-secondary:hover { border-color: var(--brand-primary); color: var(--brand-primary); }
.hero-secondary:focus-visible { outline: 2px solid var(--brand-primary); outline-offset: 3px; }

/* 左下极淡交互提示 */
.hero-hint {
  position: absolute;
  left: 34px;
  bottom: 24px;
  z-index: 80;
  margin: 0;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-family: ui-monospace, Consolas, "PingFang SC", monospace;
  font-size: 11px;
  letter-spacing: 0.08em;
  color: var(--hint-ink);
  pointer-events: none;
}
.hint-dot { width: 6px; height: 6px; border-radius: 50%; background: #0071e3; display: inline-block; }

/* O 天体符号节点：节点只平移，卡片内部缩放，保证标签字号清晰 */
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
  display: grid;
  place-items: center;
  width: 88px;
  height: 88px;
  padding: 0;
  border-radius: 50%;
  background: transparent;
  border: 0;
  box-shadow: none;
  pointer-events: auto;
  cursor: pointer;
  text-decoration: none;
  will-change: transform;
}
.planet-card.is-placeholder { cursor: default; }
.planet-card:focus-visible { outline: 2px solid var(--brand-primary); outline-offset: 6px; }

.planet-glyph {
  grid-area: 1 / 1;
  width: 100%;
  height: 100%;
  display: block;
  transform: scale(1);
  transition: opacity 0.22s ease, transform 0.24s ease;
}
.planet-glyph svg { width: 100%; height: 100%; overflow: visible; display: block; }
.glyph-circle { fill: none; stroke: var(--glyph-stroke); stroke-width: 1; }
.glyph-orbit { fill: none; stroke: var(--glyph-stroke); stroke-width: 0.95; }
.glyph-star { fill: var(--glyph-star); }
.glyph-moon { fill: var(--glyph-moon); }

/* 光圈显影层：纯色光圈盘 + 1px 描边，无发光无模糊 */
.planet-aperture {
  grid-area: 1 / 1;
  width: 88px;
  height: 88px;
  border-radius: 50%;
  padding: 12px;
  background: var(--aperture-bg);
  border: 1px solid var(--aperture-border);
  display: flex;
  align-items: center;
  justify-content: center;
  opacity: 0;
  transform: scale(0.72);
  transition: opacity 0.22s ease, transform 0.24s ease;
  pointer-events: none;
}
.planet-aperture img {
  width: 100%;
  height: 100%;
  object-fit: contain;
  display: block;
  opacity: 0;
  transition: opacity 0.2s ease;
  pointer-events: none;
}
.planet-card:not(.is-loading) .planet-aperture img { opacity: 1; }

.planet-code {
  position: absolute;
  left: 0;
  top: 0;
  transform: translate(-50%, 38px);
  padding: 2px 5px;
  border-radius: 3px;
  background: #f2efe6;
  font-family: ui-monospace, Consolas, monospace;
  font-size: 10px;
  font-weight: 500;
  letter-spacing: 0.06em;
  color: var(--code-ink);
  white-space: nowrap;
  pointer-events: none;
  transition: opacity 0.18s ease;
}
html.theme-dark .planet-code { background: #081120; }
.planet-node.is-hovered .planet-code { opacity: 0; }
.planet-node.is-hovered .planet-glyph { opacity: 0; transform: scale(0.7) rotate(14deg); }
.planet-node.is-hovered .planet-aperture { opacity: 1; transform: scale(1); }

.planet-tag {
  position: absolute;
  left: 0;
  top: 0;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  max-width: 240px;
  padding: 7px 12px;
  border-radius: 6px;
  background: var(--tag-bg);
  border: 1px solid var(--tag-border);
  box-shadow: none;
  color: var(--tag-ink);
  font-size: 12px;
  line-height: 1.3;
  white-space: nowrap;
  opacity: 0;
  pointer-events: none;
  transform: translate(-50%, -74px);
  transition: opacity 0.16s ease;
}
.planet-node[data-tip-pos="bottom"] .planet-tag { transform: translate(-50%, 52px); }
.planet-node[data-tip-pos="left"] .planet-tag { transform: translate(calc(-100% - 26px), -50%); }
.planet-node[data-tip-pos="right"] .planet-tag { transform: translate(26px, -50%); }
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
@media (max-width: 1280px) and (min-width: 961px) {
  .brand-title { font-size: 48px; }
  .brand-vert { gap: 18px; }
  .brand-vert-sub { font-size: 13px; margin-top: 32px; }
}
@media (max-width: 1080px) {
  .showcase-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); grid-auto-rows: auto; }
}

@media (max-width: 960px) {
  /* 手机端：上方紧凑横排标题与 CTA，下方一盘斜贯星潮 */
  .hero {
    min-height: auto;
    padding: 30px 14px 28px;
    display: flex;
    flex-direction: column;
    align-items: center;
  }
  .hero-brand {
    position: relative;
    right: auto;
    top: auto;
    order: 1;
    width: 100%;
    align-items: center;
    text-align: center;
  }
  .brand-vert { flex-direction: column; align-items: center; gap: 8px; }
  .brand-vert-main { flex-direction: row; gap: 8px; }
  .brand-star { width: 18px; height: 18px; margin-bottom: 0; }
  .brand-title { writing-mode: horizontal-tb; font-size: 32px; letter-spacing: 0.08em; }
  .brand-vert-sub { writing-mode: horizontal-tb; order: 2; margin-top: 4px; font-size: 13px; letter-spacing: 0.14em; }
  .brand-eyebrow { display: none; }
  .hero-cta-dock { order: 3; margin-top: 16px; justify-content: center; }
  .hero-cta.el-button { height: 40px; padding: 0 20px; font-size: 13px; }
  .hero-secondary { height: 40px; padding: 0 14px; font-size: 12.5px; }
  .galaxy-stage {
    position: relative;
    inset: auto;
    order: 2;
    width: 100%;
    height: 330px;
    margin-top: 10px;
  }
  .hero-hint {
    position: relative;
    left: auto;
    bottom: auto;
    order: 3;
    margin-top: 4px;
    font-size: 10.5px;
  }
  .planet-card { width: 68px; height: 68px; }
}

/* 触屏（含平板/触屏本）：默认直接显示小光圈商品图，避免“看不见可点什么” */
@media (max-width: 960px), (hover: none) {
  .planet-aperture { opacity: 1; transform: scale(1); width: 46px; height: 46px; padding: 5px; }
  .planet-glyph { display: none; }
  .planet-tag { display: none; }
  .planet-code { display: none; }
  .planet-node.is-hovered .planet-code { opacity: 0; }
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
