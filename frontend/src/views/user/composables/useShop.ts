import { ref, reactive, computed, watch, onMounted, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useUserStore } from '@/stores/user'
import { useCartStore } from '@/stores/cart'
import { listSpu, listCategory, addFavorite, removeFavorite, batchCheckFavorites, getSpu, addCart } from '@/api/mall'
import { ElMessage } from 'element-plus'
import { useSearchHistory } from '@/composables/useSearchHistory'
import { useFlip } from '@/composables/useFlip'
import { track } from '@/utils/tracker'
import DOMPurify from 'dompurify'

export function useShop() {
  const route = useRoute()
  const router = useRouter()

  // 是否分类页（URL 带 categoryId 时隐藏顶部搜索框）
  const isCategoryPage = computed(() => !!route.query.categoryId)
  const userStore = useUserStore()
  const cartStore = useCartStore()

  /** 商品网格容器：排序 / 分类切换时用它做 FLIP 重排 */
  const gridRef = ref<HTMLElement | null>(null)
  const { capture: captureGrid, play: playGrid } = useFlip(gridRef)

  const columns = ref(Number(localStorage.getItem('stellar_shop_cols')) || 4)
  function setColumns(n: any) {
    localStorage.setItem('stellar_shop_cols', String(n))
  }

  const loading = ref(false)
  const loadingMore = ref(false)
  const keyword = ref('')
  // 纠错建议词（后端返回）
  const correction = ref('')
  // 后端已按纠错词返回结果；此时展示「仍然搜索原词」而不是建议链接
  const corrected = ref(false)
  // true = 用户坚持按原词搜索，请求时跳过后端自动纠错
  const literalMode = ref(false)
  const searchKeyword = ref('')  // 顶部大搜索框的输入绑定
  const historyOpen = ref(false) // 搜索历史面板是否展开
  // 搜索历史（与导航栏/主页搜索框共享同一份数据，按用户隔离）
  const { searchHistory, addToHistory, clearHistory } = useSearchHistory()
  const categoryId = ref<any>(null)
  const categoryName = ref('')
  const spus = ref<any[]>([])
  const favSet = reactive(new Set())
  const page = ref(1)
  const pageSize = ref(20)
  const total = ref(0)
  const hasMore = computed(() => spus.value.length < total.value)

  // 高亮映射
  const highlights = ref<any>({})

  // 聚合数据
  const aggCategories = ref<any[]>([])
  const initialAggCategories = ref<any[]>([]) // 保存初始（无筛选）聚合，用于始终显示全部分类数量
  const activeCategoryId = ref<any>(null)
  // 自定义价格筛选
  const customPriceFrom = ref('')
  const customPriceTo = ref('')

  // 排序
  const activeSort = ref('default') // 'default' | 'price_asc' | 'price_desc' | 'sales_desc' | 'comments_desc'

  // 所有分类（用于名称映射）
  const allCategories = ref<any[]>([])
  const categoryMap = reactive<any>({})

  const hasActiveFilters = computed(() => !!activeCategoryId.value || customPriceFrom.value !== '' || customPriceTo.value !== '' || activeSort.value !== 'default')

  // 展示所有分类，合并聚合中的商品数量
  // 使用 initialAggCategories（初始无筛选聚合）确保数量始终显示全量，不受后续筛选影响
  const displayCategories = computed(() => {
    const aggMap: Record<string, any> = {}
    const source = initialAggCategories.value.length > 0 ? initialAggCategories.value : aggCategories.value
    source.forEach((a: any) => { aggMap[Number(a.key)] = a.docCount })
    return allCategories.value.map((c: any) => ({
      key: c.id,
      name: c.name,
      docCount: aggMap[c.id] || 0
    }))
  })

  // --- 规格弹窗（选型号统一复用详情页 SkuSpecSelector：仅规格 + 数量，不含保障服务） ---
  const skuDialogVisible = ref(false)
  const currentSpu = ref<any>(null)
  const currentSkus = ref<any[]>([])
  const cartQty = ref(1)          // 数量，由 SkuSpecSelector 通过 v-model 同步
  const addingCart = ref(false)
  const selectedSku = ref<any>(null)   // 由 SkuSpecSelector 的 sku-change 事件填充
  function onSkuChange(sku: any) { selectedSku.value = sku }

  // --- 高亮渲染 ---
  /**
   * 渲染商品名称，优先使用搜索高亮片段，否则返回 HTML 转义后的原始名称
   */
  function highlightedName(spuId: any, fallback: any) {
    const hl = highlights.value[String(spuId)]
    if (hl && hl.length > 0) {
      // 高亮片段来自后端搜索接口（可能包含商家可控内容），必须经 DOMPurify 净化后才能 v-html
      return DOMPurify.sanitize(String(hl[0]))
    }
    // 用内置 HTML 转义后的 fallback
    return escapeHtml(String(fallback || ''))
  }
  /**
   * HTML 特殊字符转义，防止 XSS
   */
  function escapeHtml(str: any) {
    return str.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;')
  }

  // --- 搜索历史交互 ---
  /**
   * 关闭搜索历史面板（延迟执行，避免点击面板项时先触发 blur 导致无法选中）
   */
  function closeHistory() {
    setTimeout(() => { historyOpen.value = false }, 120)
  }

  /**
   * 选中一条搜索历史：填入输入框并立即搜索
   */
  function pickHistory(kw: any) {
    searchKeyword.value = kw
    historyOpen.value = false
    doShopSearch()
  }

  /**
   * 清空全部搜索历史（确认弹窗在 composable 内），清空后收起面板
   */
  async function clearHistoryAll() {
    const ok = await clearHistory()
    if (ok) historyOpen.value = false
  }

  // --- 聚合交互 ---
  /**
   * 执行商城搜索，更新 URL 并重置筛选条件后重新加载商品列表
   */
  function doShopSearch() {
    const kw = searchKeyword.value.trim()
    if (!kw) return
    addToHistory(kw)
    historyOpen.value = false
    keyword.value = kw
    literalMode.value = false
    // 更新 URL 但不跳转新页面
    router.replace({ query: { ...route.query, keyword: kw } })
    // 重置并重新加载
    activeCategoryId.value = null
    customPriceFrom.value = ''
    customPriceTo.value = ''
    activeSort.value = 'default'
    initialAggCategories.value = []
    aggCategories.value = []
    page.value = 1
    loadSpu()
    track('search', { keyword: kw, scene: 'search' })
  }

  /**
   * 应用「您是不是要找」的纠错建议：以建议词重新搜索，并记录一次纠错点击埋点
   */
  function applyCorrection() {
    const suggested = correction.value
    if (!suggested) return
    track('search_correction_click', {
      keyword: keyword.value,
      scene: 'search',
      extra: { correction: suggested }
    })
    searchKeyword.value = suggested
    doShopSearch()
  }

  /**
   * 仍然搜索原词：跳过后端自动纠错，展示原词的真实结果（通常为空）
   */
  function searchLiteral() {
    literalMode.value = true
    page.value = 1
    loadSpu()
  }

  /**
   * 切换排序方式，再次点击同一排序则恢复默认排序
   */
  function setSort(sortKey: any) {
    if (activeSort.value === sortKey) {
      activeSort.value = 'default'
    } else {
      activeSort.value = sortKey
    }
    page.value = 1
    loadSpu()
  }

  /**
   * 应用价格区间筛选：校验最低价不高于最高价后，回到第一页重新加载
   */
  function applyPriceFilter() {
    const from = customPriceFrom.value === '' ? null : Number(customPriceFrom.value)
    const to = customPriceTo.value === '' ? null : Number(customPriceTo.value)
    if (from !== null && to !== null && from > to) {
      ElMessage.warning('最低价不能高于最高价')
      return
    }
    page.value = 1
    loadSpu()
  }

  /**
   * 清除价格区间筛选
   */
  function resetPriceFilter() {
    customPriceFrom.value = ''
    customPriceTo.value = ''
    page.value = 1
    loadSpu()
  }

  /**
   * 切换分类筛选，再次点击同一分类则取消筛选
   */
  function toggleCategoryFilter(catId: any) {
    if (activeCategoryId.value === catId) {
      activeCategoryId.value = null
      router.replace({ query: { ...route.query, categoryId: undefined } })
    } else {
      activeCategoryId.value = catId
      router.replace({ query: { ...route.query, categoryId: catId } })
    }
    page.value = 1
    loadSpu()
  }

  /**
   * 根据 URL 中的 categoryId 刷新分类上下文：分类名 + 浏览器标签标题
   * 分类页标签显示分类名，避免与搜索页的“商品搜索”重复
   */
  function refreshCategoryContext() {
    const cat = allCategories.value.find((c: any) => c.id == route.query.categoryId)
    categoryName.value = cat ? cat.name : ''
    document.title = cat
      ? `${cat.name} - 星耀商城`
      : '商品搜索 - 星耀商城'
  }

  // URL 中 categoryId 变化时（进入分类页 / 侧栏切换分类 / 清除分类）更新分类上下文
  watch(
    () => route.query.categoryId,
    () => { refreshCategoryContext() }
  )

  // --- 价格区间 → 请求参数 ---
  function priceFilterParams() {
    const params: Record<string, any> = {}
    if (customPriceFrom.value !== '') {
      const v = Number(customPriceFrom.value)
      if (!Number.isNaN(v) && v >= 0) params.priceFrom = v
    }
    if (customPriceTo.value !== '') {
      const v = Number(customPriceTo.value)
      if (!Number.isNaN(v) && v >= 0) params.priceTo = v
    }
    return params
  }

  // --- 排序 → 请求参数 ---
  function sortParams() {
    switch (activeSort.value) {
      case 'price_asc': return { sortBy: 'minPrice', sortOrder: 'asc' }
      case 'price_desc': return { sortBy: 'minPrice', sortOrder: 'desc' }
      case 'sales_desc': return { sortBy: 'saleCount', sortOrder: 'desc' }
      case 'comments_desc': return { sortBy: 'commentCount', sortOrder: 'desc' }
      default: return {}
    }
  }

  // --- 数据加载 ---
  /**
   * 加载商品列表，支持追加模式（滚动加载更多）和首次加载模式
   */
  async function loadSpu(append = false) {
    if (append) {
      loadingMore.value = true
    } else {
      loading.value = true
      page.value = 1
      favSet.clear()
      highlights.value = {}
      correction.value = ''
      corrected.value = false
      // 聚合数据不重置，保持初始全量数据
      // 旧卡片先留在原地作为 FLIP 的起点（首次加载时列表为空，骨架屏照常显示）；
      // total 不归零，避免把「共 N 件」清成 0 再跳回来
      captureGrid()
    }
    try {
      const params: Record<string, any> = { page: page.value, pageSize: pageSize.value }
      if (keyword.value) {
        params.name = keyword.value
        if (literalMode.value) params.literalSearch = true
      }
      if (categoryId.value) params.categoryId = categoryId.value

      // 聚合筛选参数
      if (activeCategoryId.value) params.categoryId = Number(activeCategoryId.value)
      const pf = priceFilterParams()
      if (pf.priceFrom !== undefined) params.priceFrom = pf.priceFrom
      if (pf.priceTo !== undefined) params.priceTo = pf.priceTo
      // 排序参数
      const sp = sortParams()
      if (sp.sortBy) params.sortBy = sp.sortBy
      if (sp.sortOrder) params.sortOrder = sp.sortOrder

      const res: any = await listSpu(params)
      if (res && typeof res === 'object') {
        total.value = res.total || 0
        if (!append) {
          correction.value = keyword.value ? String(res.correction || '') : ''
          corrected.value = Boolean(res.corrected)
        }
        const records = Array.isArray(res.records) ? res.records
          : Array.isArray(res.list) ? res.list
          : Array.isArray(res) ? res : []
        if (append) {
          spus.value.push(...records)
          if (records.length) await batchCheckFavs(records)
        } else {
          spus.value = [...records]
          // 高亮
          if (res.highlights) {
            highlights.value = res.highlights
          }
          // 聚合：首次加载时保存全量聚合数据，后续不再更新
          const isFirstLoad = initialAggCategories.value.length === 0 && aggCategories.value.length === 0
          if (res.aggregations && !append && isFirstLoad) {
            if (res.aggregations.categories && res.aggregations.categories.length > 0) {
              aggCategories.value = res.aggregations.categories
              initialAggCategories.value = res.aggregations.categories
            } else {
              console.warn('[Shop] categories is null/empty in response')
            }
          }
          await batchCheckFavs()
          // 埋点：列表曝光（非追加加载）。scene 区分 搜索 / 分类浏览
          if (records.length) {
            const scene = keyword.value ? 'search' : 'category'
            track('view_item_list', {
              keyword: keyword.value || null,
              categoryId: Number(categoryId.value || activeCategoryId.value) || null,
              scene,
              extra: { sortBy: params.sortBy || 'default', page: 1 }
            })
          }
        }
      }
    } catch (e: any) {
      console.error('loadSpu error:', e)
    } finally {
      loading.value = false
      loadingMore.value = false
      // 新列表渲染完成后，把卡片从旧位置滑到新位置（追加加载不参与）
      if (!append) {
        await nextTick()
        playGrid()
      }
    }
  }

  /**
   * 滚动加载更多商品，页码递增后调用 loadSpu 追加模式
   */
  async function loadMore() {
    if (loading.value || loadingMore.value || !hasMore.value) return
    page.value += 1
    await loadSpu(true)
  }

  /**
   * 批量检查商品收藏状态，仅登录用户生效
   */
  async function batchCheckFavs(items?: any[]) {
    const target = items || spus.value
    if (!userStore.token || target.length === 0) return
    try {
      const ids = target.map((s: any) => s.id)
      const res = await batchCheckFavorites(ids)
      if (Array.isArray(res)) res.forEach((id: any) => favSet.add(id))
    } catch (e: any) { }
  }

  /**
   * 切换商品收藏状态，未登录时跳转登录页
   */
  async function toggleFav(spu: any) {
    if (!userStore.token) { ElMessage.warning('请先登录'); router.push('/login'); return }
    try {
      if (favSet.has(spu.id)) {
        await removeFavorite(spu.id)
        favSet.delete(spu.id)
        track('favorite', { spuId: spu.id, scene: 'list', extra: { fav: 0 } })
        ElMessage.success('已取消收藏')
      } else {
        await addFavorite(spu.id)
        favSet.add(spu.id)
        track('favorite', { spuId: spu.id, scene: 'list', extra: { fav: 1 } })
        ElMessage.success('已添加收藏')
      }
    } catch (e: any) { ElMessage.error('操作失败') }
  }

  function goDetail(id: any) {
    const r = router.resolve(`/spu/${id}`)
    window.open(r.href, '_blank')
  }

  /**
   * 处理加入购物车：获取商品 SKU 列表，单个 SKU 直接加入，多个 SKU 弹出规格选择弹窗
   */
  async function handleAddToCart(spu: any) {
    if (!userStore.token) { ElMessage.warning('请先登录'); router.push('/login'); return }
    try {
      const res = await getSpu(spu.id)
      const detail: any = res || {}
      const skuList = detail.skuList || detail.skuListVo || []
      if (!skuList.length) { ElMessage.warning('该商品暂无规格可选'); return }
      if (skuList.length === 1) {
        track('add_to_cart', { spuId: spu.id, skuId: skuList[0].id, scene: 'list' })
        await doAddCart(skuList[0].id)
        return
      }
      currentSpu.value = detail
      currentSkus.value = skuList.filter((s: any) => s.status !== 0)
      cartQty.value = 1
      selectedSku.value = null
      skuDialogVisible.value = true
    } catch (e: any) {
      ElMessage.error(e?.response?.data?.msg || e?.message || '加载商品规格失败')
    }
  }

  /**
   * 执行加入购物车操作，调用接口并刷新购物车数据
   */
  async function doAddCart(skuId: any, qty = 1) {
    if (!skuId) { ElMessage.warning('请选择商品规格'); return }
    addingCart.value = true
    try {
      await addCart({ skuId, qty })
      ElMessage.success('已加入购物车')
      skuDialogVisible.value = false
      await cartStore.load()
    } catch (e: any) {
      ElMessage.error(e?.response?.data?.msg || e?.message || '加入购物车失败')
    } finally { addingCart.value = false }
  }

  function confirmAddToCart() {
    track('add_to_cart', { spuId: currentSpu.value?.id, skuId: selectedSku.value?.id, scene: 'list' })
    doAddCart(selectedSku.value?.id, cartQty.value)
  }

  // --- 初始化 ---
  onMounted(async () => {
    const q = route.query.keyword
    if (q) {
      keyword.value = q as string
      searchKeyword.value = q as string      // 顶部搜索框预填
    }
    categoryId.value = route.query.categoryId || null

    // 加载分类列表（用于聚合面板名称映射）
    try {
      const cats = await listCategory()
      const flat: any[] = []
      function walk(list: any) {
        if (!list) return
        for (const c of list) {
          flat.push(c)
          walk(c.children)
        }
      }
      walk(cats || [])
      allCategories.value = flat
      flat.forEach((c: any) => { categoryMap[c.id] = c.name })
      refreshCategoryContext()
    } catch (e: any) { }

    if (userStore.token && !userStore.nickname) { try { await userStore.fetchProfile() } catch (e: any) { } }
    try { await cartStore.load() } catch (e: any) { }
    await loadSpu()
  })

  return {
    isCategoryPage,
    gridRef,
    columns,
    setColumns,
    loading,
    loadingMore,
    keyword,
    correction,
    corrected,
    searchKeyword,
    historyOpen,
    searchHistory,
    categoryName,
    spus,
    favSet,
    total,
    hasMore,
    highlights,
    activeCategoryId,
    customPriceFrom,
    customPriceTo,
    activeSort,
    allCategories,
    hasActiveFilters,
    displayCategories,
    skuDialogVisible,
    currentSpu,
    currentSkus,
    cartQty,
    addingCart,
    selectedSku,
    onSkuChange,
    highlightedName,
    closeHistory,
    pickHistory,
    clearHistoryAll,
    doShopSearch,
    applyCorrection,
    searchLiteral,
    setSort,
    applyPriceFilter,
    resetPriceFilter,
    toggleCategoryFilter,
    loadMore,
    toggleFav,
    goDetail,
    handleAddToCart,
    confirmAddToCart,
  }
}
