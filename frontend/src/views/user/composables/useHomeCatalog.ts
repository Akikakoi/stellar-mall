import { ref, reactive, computed, nextTick } from 'vue'
import { useRouter } from 'vue-router'
import type { SlideTabItem } from '@/components/SlidingTabs.vue'
import { listSpu, listCategory, batchCheckFavorites, getSpu } from '@/api/mall'
import { userRequest } from '@/api/request'
import { track } from '@/utils/tracker'
import { useUserStore } from '@/stores/user'

export function useHomeCatalog() {
  const router = useRouter()
  const userStore = useUserStore()

  // ========== 动态模块 ==========
  const modules = ref<any[]>([])
  const modulesLoaded = ref(false)
  const flatCategories = ref<any[]>([])
  const favSet = reactive(new Set())

  function getCfg(mod: any) {
    try { return JSON.parse(mod.config || '{}') } catch { return {} }
  }

  function getCatName(mod: any) {
    const cfg = getCfg(mod)
    return cfg.categoryName || ''
  }

  /**
   * 获取分类信息（id + level）。
   * 优先取 config.categoryId；
   * 缺失时从 flatCategories 按名称匹配（防御模块配置不完整的情况）。
   */
  function resolveCategoryInfo(cfg: any) {
    // 支持 categoryIds 数组配置（多分类聚合展示）
    if (cfg.categoryIds && cfg.categoryIds.length > 0) {
      const firstId = cfg.categoryIds[0]
      const node = flatCategories.value.find((c: any) => c.id === firstId)
      if (node) return { id: node.id, level: node.level, categoryIds: cfg.categoryIds }
      return { id: firstId, level: 1, categoryIds: cfg.categoryIds }
    }
    if (cfg.categoryId) {
      const node = flatCategories.value.find((c: any) => c.id === cfg.categoryId)
      if (node) return { id: node.id, level: node.level }
    }
    if (!cfg.categoryName || !flatCategories.value.length) return null
    const node = flatCategories.value.find((c: any) => c.name === cfg.categoryName)
    if (!node) return null
    return { id: node.id, level: node.level }
  }

  /**
   * 获取模块关联分类下的子分类列表
   */
  function getSubCats(mod: any) {
    const cfg = getCfg(mod)
    // 支持 categoryIds 数组配置（多分类聚合展示）
    if (cfg.categoryIds && cfg.categoryIds.length > 0) {
      return cfg.categoryIds
        .map((id: any) => flatCategories.value.find((c: any) => c.id === id) || null)
        .filter(Boolean)
    }
    return []
  }

  /**
   * 模块子分类 → 滑动标签的数据（「全部」只在未配置 categoryIds 时出现）
   */
  function moduleSubTabs(mod: any): SlideTabItem[] {
    const items: SlideTabItem[] = []
    if (!getCfg(mod).categoryIds) items.push({ value: null, label: '全部' })
    for (const sub of getSubCats(mod)) items.push({ value: sub.id, label: sub.name })
    return items
  }

  /**
   * 兜底分区的子分类 → 滑动标签的数据（始终带「全部」）
   */
  function sectionSubTabs(sec: any): SlideTabItem[] {
    return [
      { value: null, label: '全部' },
      ...sec.subs.map((sub: any) => ({ value: sub.id, label: sub.name }))
    ]
  }

  /**
   * 加载首页动态模块配置，为每个模块附加运行时状态字段
   */
  async function loadModules() {
    try {
      const res: any = await userRequest({ url: '/user/home-module/list', method: 'get', __silent: true })
      const list = Array.isArray(res) ? res : (res?.data || [])
      // 为每个模块附加运行时状态
      modules.value = list.map((m: any) => {
        let cfg: Record<string, any> = {}
        try { cfg = JSON.parse(m.config || '{}') } catch {}
        // categoryIds 模式默认选中第一个分类
        const defaultSub = (cfg.categoryIds && cfg.categoryIds.length > 0) ? cfg.categoryIds[0] : null
        return {
          ...m,
          _products: [],
          _total: 0,
          _loading: false,
          _loaded: false,
          _activeSub: defaultSub,
          _activeSubLabel: ''
        }
      })
    } catch (e: any) {
      modules.value = []
    } finally {
      modulesLoaded.value = true
    }
  }

  /**
   * 根据模块类型加载对应的商品数据，支持 CATEGORY_SHOWCASE、HOT_PRODUCTS、NEW_PRODUCTS 和 PRODUCT_GRID
   */
  async function loadModuleProducts(mod: any) {
    mod._loading = true
    const cfg = getCfg(mod)
    /** 将 bannerSpuId 指定的商品置顶 */
    async function applyBanner() {
      if (!cfg.bannerSpuId || mod._products.length === 0) return
      try {
        const banner = await getSpu(cfg.bannerSpuId)
        if (banner) {
          mod._products = mod._products.filter((p: any) => p.id !== cfg.bannerSpuId)
          mod._products.unshift(banner)
          mod._total = Math.max(mod._total, mod._products.length)
        }
      } catch { /* 获取失败不影响正常展示 */ }
    }
    try {
      if (mod.type === 'CATEGORY_SHOWCASE') {
        const catNode = resolveCategoryInfo(cfg)
        if (!catNode) { mod._products = []; mod._total = 0; mod._loading = false; return }
        const params: Record<string, any> = { page: 1, pageSize: cfg.displayCount || 8 }
        if (catNode.categoryIds) {
          // 多分类聚合模式（categoryIds）：按选中的子分类或并发加载全部分类
          if (mod._activeSub) {
            params.categoryId = mod._activeSub
          } else {
            const results = await Promise.allSettled(
              catNode.categoryIds.map((id: any) => listSpu({ ...params, categoryId: id }))
            )
            const allProducts: any[] = []
            results.forEach((r: any) => {
              if (r.status === 'fulfilled' && r.value) {
                const products = r.value?.records || r.value?.list || (Array.isArray(r.value) ? r.value : [])
                allProducts.push(...products)
              }
            })
            mod._products = allProducts.slice(0, params.pageSize)
            mod._total = allProducts.length
            await applyBanner()
            mod._loading = false
            return
          }
        } else if (mod._activeSub) {
          params.categoryId = mod._activeSub
        } else {
          params.categoryId = catNode.id
        }
        const res = await listSpu(params)
        mod._products = res?.records || (res as any)?.list || (Array.isArray(res) ? res : [])
        mod._total = res?.total || mod._products.length
        await applyBanner()
      } else if (mod.type === 'HOT_PRODUCTS') {
        const res = await listSpu({ page: 1, pageSize: cfg.displayCount || 10, sortBy: 'saleCount', sortOrder: 'desc' })
        mod._products = res?.records || (res as any)?.list || (Array.isArray(res) ? res : [])
        mod._total = res?.total || mod._products.length
      } else if (mod.type === 'NEW_PRODUCTS') {
        const res = await listSpu({ page: 1, pageSize: cfg.displayCount || 10, sortBy: 'createTime', sortOrder: 'desc' })
        mod._products = res?.records || (res as any)?.list || (Array.isArray(res) ? res : [])
        mod._total = res?.total || mod._products.length
      } else if (mod.type === 'PRODUCT_GRID' && cfg.spuIds?.length) {
        const results = await Promise.allSettled(cfg.spuIds.map((id: any) => getSpu(id)))
        mod._products = results
          .filter((r: any) => r.status === 'fulfilled' && r.value)
          .map((r: any) => r.value)
          .filter(Boolean)
        mod._total = mod._products.length
      }
    } catch (e: any) {
      mod._products = []
    } finally {
      mod._loading = false
      mod._loaded = true
      void syncFavoriteState(mod._products)
      // 懒加载提前 180px 触发，这里只补报“已经进入/滚过视口”的模块
      nextTick(() => maybeReportModuleIfVisible(mod))
    }
  }

  /**
   * 切换模块的子分类筛选并重新加载商品
   */
  async function switchModuleSub(mod: any, subId: any) {
    if (mod._activeSub === subId) return
    mod._activeSub = subId
    mod._activeSubLabel = subId ? (getSubCats(mod).find((s: any) => s.id === subId)?.name || '') : mod.title
    await loadModuleProducts(mod)
  }

  /**
   * 在新标签页打开商城搜索页
   */
  function openShopSearch(query = {}) {
    const route = router.resolve({ path: '/shop/search', query })
    window.open(route.href, '_blank')
  }

  /**
   * 查看模块更多商品，解析分类信息后跳转到商城搜索页
   */
  function viewMoreModule(mod: any) {
    const cfg = getCfg(mod)
    const catNode = resolveCategoryInfo(cfg)
    if (!catNode) return
    const query: Record<string, any> = {}
    if (catNode.categoryIds) {
      // 多分类聚合模式
      query.categoryId = mod._activeSub || catNode.categoryIds[0]
    } else if (mod._activeSub) {
      query.categoryId = mod._activeSub
    } else {
      query.categoryId = catNode.id
    }
    openShopSearch(query)
  }

  /**
   * 批量检查当前加载商品的收藏状态
   */
  async function syncFavoriteState(products: any[]) {
    const ids = (products || []).map((p: any) => p?.id).filter(Boolean)
    if (ids.length === 0 || !userStore.token) return
    try {
      const res = await batchCheckFavorites(ids)
      if (Array.isArray(res)) res.forEach((id: any) => favSet.add(id))
    } catch (e: any) {}
  }

  // ========== 回退：分类分区 ==========
  const sections = ref<any[]>([])
  /** 右侧竖排滚动条内容：取顶部一级分类 */
  const tickerCategories = computed(() => sections.value.map((s: any) => ({ id: s.id, name: s.name })))

  /**
   * 根据分类树构建回退分区列表，每个分类对应一个展示区域
   */
  function buildSections(tree: any) {
    sections.value = (tree || []).map((c: any) => ({
      id: c.id, name: c.name,
      subs: Array.isArray(c.children) ? c.children : [],
      activeSubId: null, products: [], total: 0, loading: false, loaded: false
    }))
    sections.value.sort((a: any, b: any) => a.name === '智能手机' ? -1 : b.name === '智能手机' ? 1 : 0)
  }

  /**
   * 加载指定分类分区的商品列表，支持子分类筛选
   */
  async function loadSectionProducts(sec: any) {
    sec.loading = true
    try {
      const params: Record<string, any> = { page: 1, pageSize: 8, categoryId: sec.activeSubId || sec.id }
      const res = await listSpu(params)
      sec.products = res?.records || (res as any)?.list || (Array.isArray(res) ? res : [])
      sec.total = res?.total || sec.products.length
    } catch (e: any) { sec.products = [] } finally {
      sec.loading = false
      sec.loaded = true
      // 加载完成时区块可能已经在视口内（懒加载提前 180px 触发），需要立即补报曝光
      nextTick(() => maybeReportSectionIfVisible(sec))
    }
  }

  /**
   * 切换分类分区的子分类，带防抖延迟后重新加载商品
   */
  function switchSub(sec: any, subId: any) {
    if (sec.activeSubId === subId) return
    clearTimeout(sec._hoverTimer)
    sec._hoverTimer = setTimeout(() => { sec.activeSubId = subId; loadSectionProducts(sec) }, 200)
  }

  function activeSubName(sec: any) {
    return sec.name
  }

  /**
   * 查看分区更多商品，跳转到商城搜索页
   */
  function viewMore(sec: any) {
    openShopSearch({ categoryId: sec.activeSubId || sec.id })
  }

  // ========== 分类数据 ==========
  /**
   * 加载商品分类数据，构建平铺列表并构建回退分区
   */
  async function loadCategory() {
    try {
      const res = await listCategory()
      flatCategories.value = flattenCats(res || [])
      buildSections(res || [])
    } catch (e: any) {}
  }

  /**
   * 将分类树平铺为一维数组
   */
  function flattenCats(tree: any) {
    const result: any[] = []
    function traverse(list: any) {
      if (!list) return
      for (const item of list) {
        result.push({ ...item })
        traverse(item.children)
      }
    }
    traverse(tree)
    return result
  }

  // ========== 商品区曝光（首页模块 + 降级分类区块）==========
  // 两条渲染路径共用一套观察器：有后台模块走 modules，没有模块时才回退到 sections。
  let productExposureObserver: IntersectionObserver | null = null
  /** 已上报过的曝光 key，避免同一批商品被重复计数 */
  const exposureReported = new Set<string>()

  function exposureKey(prefix: string, ids: any[]): string {
    return `${prefix}:${ids.join('-')}`
  }

  /**
   * 商品模块曝光：只上报进入过视口的模块。
   * 原来在加载完成时直接上报，而懒加载提前 180px 就触发，会把用户没看到的模块也算曝光，
   * 进而让“曝光未点击”的负反馈误伤商品。
   */
  function reportProductExposure(mod: any) {
    if (!mod._loaded) return
    const ids = Array.from(new Set((mod._products || []).map((p: any) => p?.id).filter(Boolean)))
    if (ids.length === 0) return
    const key = exposureKey(`m:${mod.id}`, ids)
    if (exposureReported.has(key)) return
    exposureReported.add(key)
    track('view_item_list', {
      scene: 'home',
      extra: { moduleType: mod.type, spuIds: ids.slice(0, 50) }
    })
  }

  /** 分类区块曝光：只上报模板实际渲染的前 8 个商品 */
  function reportSectionExposure(sec: any) {
    if (!sec.loaded || !sec.products?.length) return
    const ids = sec.products.slice(0, 8).map((p: any) => p?.id).filter(Boolean)
    if (ids.length === 0) return
    const key = exposureKey(`s:${sec.id}:${sec.activeSubId ?? ''}`, ids)
    if (exposureReported.has(key)) return
    exposureReported.add(key)
    track('view_item_list', {
      scene: 'home',
      extra: {
        moduleType: 'CATEGORY_SECTION',
        categoryId: sec.activeSubId || sec.id,
        categoryName: sec.name,
        spuIds: ids
      }
    })
  }

  function ensureProductExposureObserver() {
    if (productExposureObserver || typeof IntersectionObserver === 'undefined') return
    productExposureObserver = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        if (!entry.isIntersecting) return
        const el = entry.target as HTMLElement
        const lazy = el.getAttribute('data-product-lazy') || ''
        if (lazy.startsWith('module-')) {
          const mod = modules.value.find((m: any) => `module-${m.id}` === lazy)
          if (!mod?._loaded) return
          reportProductExposure(mod)
        } else if (lazy.startsWith('section-')) {
          const sec = sections.value.find((s: any) => `section-${s.id}` === lazy)
          if (!sec?.loaded) return
          reportSectionExposure(sec)
        } else {
          return
        }
        productExposureObserver?.unobserve(el)
      })
    }, { threshold: 0.25 })
  }

  /**
   * 元素加载完成后：已经进入过视口（含被快速滚动滚过）就立即上报，否则等它滚进来。
   * 判据用 rect.top < innerHeight 而不是完整相交，避免快速滚动时区块在加载完成前就被滚过而永久漏报。
   */
  function maybeReportIfVisible(el: Element | null, report: () => void) {
    if (!el) return
    if (el.getBoundingClientRect().top < window.innerHeight) {
      report()
      return
    }
    ensureProductExposureObserver()
    productExposureObserver?.observe(el)
  }

  function maybeReportModuleIfVisible(mod: any) {
    maybeReportIfVisible(
      document.querySelector(`[data-product-lazy="module-${mod.id}"]`),
      () => reportProductExposure(mod)
    )
  }

  /** 区块加载完成后：若已进入/滚过视口立即上报；否则交给观察器等滚动 */
  function maybeReportSectionIfVisible(sec: any) {
    maybeReportIfVisible(
      document.querySelector(`[data-product-lazy="section-${sec.id}"]`),
      () => reportSectionExposure(sec)
    )
  }

  // ========== 商品模块滚动懒加载 ==========
  let lazyProductObserver: IntersectionObserver | null = null
  const lazyProductTargets = new Map<string, Element>()

  /**
   * 执行某个商品区块的首次加载；重复进入视口或切换子分类不受影响
   */
  async function runLazyProductSection(key: string) {
    if (key.startsWith('module-')) {
      const mod = modules.value.find((m: any) => `module-${m.id}` === key)
      if (!mod || mod._loaded || mod._loading) return
      await loadModuleProducts(mod)
      return
    }
    if (key.startsWith('section-')) {
      const sec = sections.value.find((s: any) => `section-${s.id}` === key)
      if (!sec || sec.loaded || sec.loading) return
      await loadSectionProducts(sec)
    }
  }

  /**
   * 监听商品区块进入视口附近，再请求对应分类/模块商品。
   * rootMargin 预留 180px，让用户滚动到标题附近时数据已经开始加载。
   */
  function ensureLazyProductObserver() {
    if (lazyProductObserver || typeof IntersectionObserver === 'undefined') return
    lazyProductObserver = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        if (!entry.isIntersecting) return
        const key = entry.target.getAttribute('data-product-lazy')
        lazyProductObserver?.unobserve(entry.target)
        if (key) void runLazyProductSection(key)
      })
    }, { rootMargin: '180px 0px', threshold: 0.05 })
  }

  /**
   * 扫描当前商品区块并注册滚动监听；DOM 变化后可重复调用
   */
  function refreshLazyProductSections() {
    void nextTick(() => {
      const nodes = Array.from(document.querySelectorAll('[data-product-lazy]'))
      if (typeof IntersectionObserver === 'undefined') {
        nodes.forEach((el) => {
          const key = el.getAttribute('data-product-lazy')
          if (key) void runLazyProductSection(key)
        })
        return
      }
      ensureLazyProductObserver()
      const activeKeys = new Set<string>()
      nodes.forEach((el) => {
        const key = el.getAttribute('data-product-lazy')
        if (!key || !lazyProductObserver) return
        activeKeys.add(key)
        const previous = lazyProductTargets.get(key)
        if (previous !== el) {
          if (previous) lazyProductObserver.unobserve(previous)
          lazyProductTargets.set(key, el)
          lazyProductObserver.observe(el)
        }
      })
      lazyProductTargets.forEach((el, key) => {
        if (activeKeys.has(key) || !lazyProductObserver) return
        lazyProductObserver.unobserve(el)
        lazyProductTargets.delete(key)
      })
    })
  }

  function cleanupCatalogObservers() {
    lazyProductObserver?.disconnect()
    lazyProductObserver = null
    lazyProductTargets.clear()
    productExposureObserver?.disconnect()
    productExposureObserver = null
  }

  return {
    router,
    modules,
    modulesLoaded,
    flatCategories,
    favSet,
    getCfg,
    getCatName,
    resolveCategoryInfo,
    getSubCats,
    moduleSubTabs,
    sectionSubTabs,
    loadModules,
    loadModuleProducts,
    switchModuleSub,
    openShopSearch,
    viewMoreModule,
    syncFavoriteState,
    sections,
    tickerCategories,
    buildSections,
    loadSectionProducts,
    switchSub,
    activeSubName,
    viewMore,
    loadCategory,
    flattenCats,
    refreshLazyProductSections,
    cleanupCatalogObservers,
  }
}
