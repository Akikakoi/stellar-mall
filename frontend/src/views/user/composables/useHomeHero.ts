import { ref, reactive, computed } from 'vue'
import { getSiteOrbit, getRandomSpus, getOrbitSpus } from '@/api/mall'
import { userRequest } from '@/api/request'
import { loadOrbitRecent, rememberOrbitRecent } from '@/utils/orbitRecent'

/**
 * 首屏环绕商品的会话级缓存。
 * 放在模块作用域（而非组件实例内）：路由离开再回到首页时仍可复用同一批卡片。
 * TTL 只保留 60s：快速前进/后退时复用同一批卡片，避免闪烁；正常逛一会再回来
 * 会重新抽取（配合 orbitRecent 的近期去重，尽量看到不同商品）。
 */
const ORBIT_CACHE_TTL = 60 * 1000
let orbitCache: { products: any[]; at: number } | null = null

/** 星系橱窗环绕商品总数：8 条轨道内 4 环各 1 件、外 4 环各 2 件，共 12 件（后端 count 上限 20） */
const ORBIT_DISPLAY_COUNT = 12

export function useHomeHero(fallbackProducts: () => any[]) {
  const subtitleText = ref('')
  const showCursor = ref(true)
  const fullSubtitle = '把星河，装入购物车'
  let typewriterTimer: ReturnType<typeof setInterval> | null = null
  let cursorTimer: ReturnType<typeof setTimeout> | null = null

  /** Hero 环绕轨道商品（管理端配置候选池；未配置时每次刷新从整个商品库随机抽取） */
  const orbitProducts = ref<any[]>([])
  /** 首屏环绕商品 id：传给「猜你喜欢」避免同一商品在首屏和底部重复出现 */
  const orbitIds = computed(() => orbitProducts.value.map((p: any) => Number(p.id)).filter(Boolean))
  /** 悬停/聚焦商品卡时暂停整圈公转，避免只剩单卡停转而打乱队形 */
  const orbitPaused = ref(false)
  /** 首轮取数是否已结束：结束且无商品时撤掉骨架环，避免空环一直转 */
  const orbitSettled = ref(false)
  /** 已加载完成的商品主图 id：未完成前卡片保持骨架底，避免图未到先露白 */
  const orbitImageLoaded = reactive(new Set<number>())

  /**
   * 环绕槽位：数据未就绪时用 null 占位，保证环的结构首帧就成立；
   * 数据到达后槽位数量与角度一次性确定，图片再逐张淡入。
   */
  const orbitSlots = computed<(any | null)[]>(() => {
    if (orbitProducts.value.length > 0) return orbitProducts.value
    return orbitSettled.value ? [] : new Array(ORBIT_DISPLAY_COUNT).fill(null)
  })

  function markOrbitImageLoaded(id: number) {
    if (id != null) orbitImageLoaded.add(id)
  }

  // ========== 持续旋转的暂停策略 ==========
  /** 页面切到后台（其他标签/窗口）时暂停 */
  const pageHidden = ref(typeof document !== 'undefined' ? document.hidden : false)
  /** Hero 是否还在视口内：滚到下面商品区后暂停旋转，省电省 GPU */
  const heroInView = ref(true)
  const heroRef = ref<HTMLElement | null>(null)
  /** 空闲暂停：后台标签页 / 首屏已滚出视口时，环、卡片高光、右侧分类条一并停转 */
  const heroIdle = computed(() => pageHidden.value || !heroInView.value)
  let heroVisibilityHandler: (() => void) | null = null
  let heroObserver: IntersectionObserver | null = null

  /**
   * 注册「离开可见区域就停转」的监听。
   * 路由切到其他页面时组件会卸载，动画本身会随之消失；这里额外覆盖
   * 「切到其他浏览器标签/窗口」和「在首页向下滚出首屏」两种不可见场景。
   */
  function setupHeroIdleWatchers() {
    heroVisibilityHandler = () => { pageHidden.value = document.hidden }
    document.addEventListener('visibilitychange', heroVisibilityHandler)
    if (typeof IntersectionObserver === 'undefined' || !heroRef.value) return
    heroObserver = new IntersectionObserver((entries) => {
      heroInView.value = entries.some((entry) => entry.isIntersecting)
    }, { threshold: 0 })
    heroObserver.observe(heroRef.value)
  }

  function stopTypewriter() {
    if (typewriterTimer !== null) {
      clearInterval(typewriterTimer)
      typewriterTimer = null
    }
    if (cursorTimer !== null) {
      clearTimeout(cursorTimer)
      cursorTimer = null
    }
  }

  /**
   * 启动 Hero 区域打字机动画效果，逐字显示副标题文本。
   * 系统开启减少动态效果时直接给出完整文案，不逐字跳动。
   */
  function startTypewriter() {
    stopTypewriter()
    if (typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) {
      subtitleText.value = fullSubtitle
      showCursor.value = false
      return
    }
    subtitleText.value = ''
    showCursor.value = true
    let i = 0
    typewriterTimer = setInterval(() => {
      if (i < fullSubtitle.length) { subtitleText.value += fullSubtitle[i]; i++ }
      else {
        stopTypewriter()
        cursorTimer = setTimeout(() => { showCursor.value = false; cursorTimer = null }, 3000)
      }
    }, 120)
  }

  function cleanupHero() {
    stopTypewriter()
    if (heroVisibilityHandler) {
      document.removeEventListener('visibilitychange', heroVisibilityHandler)
      heroVisibilityHandler = null
    }
    heroObserver?.disconnect()
    heroObserver = null
  }

  // ========== 首屏环绕商品 ==========
  /**
   * 加载首屏环绕商品（独立启动，不阻塞首屏其它请求）：
   * 1. 优先请求后端合并接口 /user/spu/orbit（候选池 + 随机兜底一次算完，轻量字段）；
   * 2. 旧后端没有该接口时回退：读候选池配置 → 拉候选详情 / 调用随机接口；
   * 3. 接口全部异常 → 回退首页已加载商品。
   * 数据一到就挂卡（槽位已由骨架占住），单张图片由卡片自己加载淡入；
   * 不再等全部图片 decode 后整圈一次性出现，避免始终比标题慢一拍。
   */
  async function loadOrbitProducts() {
    // 同一会话内（如从商品详情返回首页）直接复用上次结果：图片走浏览器缓存，基本瞬间出图
    if (orbitCache && Date.now() - orbitCache.at < ORBIT_CACHE_TTL) {
      orbitImageLoaded.clear()
      orbitProducts.value = orbitCache.products
      orbitSettled.value = true
      return
    }
    let pool: any[] = []
    // 优先走后端合并接口：一次 RTT 拿到最终卡片数据（弱网下省掉 2~9 次串行请求）；
    // 同时把最近展示过的商品 id 传给后端，让它优先从没出现过的商品里抽
    try {
      const list = await getOrbitSpus(ORBIT_DISPLAY_COUNT, loadOrbitRecent())
      pool = Array.isArray(list) ? list : []
    } catch (e: any) {}
    // 回退：旧后端未部署 /user/spu/orbit（接口 404）或请求异常时，仍走旧的两步流程
    if (pool.length === 0) {
      try {
        const cfg: any = await getSiteOrbit()
        const ids: number[] = Array.isArray(cfg?.spuIds) ? cfg.spuIds : []
        if (ids.length > 0) {
          const results = await Promise.allSettled(
            ids.map((id: number) => userRequest({ url: `/user/spu/${id}`, method: 'get', __silent: true }))
          )
          pool = results
            .filter((r: any) => r.status === 'fulfilled' && r.value)
            .map((r: any) => r.value)
        }
      } catch (e: any) {}
    }
    if (pool.length === 0) {
      try {
        const list = await getRandomSpus(ORBIT_DISPLAY_COUNT)
        pool = Array.isArray(list) ? list : []
      } catch (e: any) {}
    }
    if (pool.length === 0) pool = pickDefaultOrbitProducts()
    // 管理端候选池配置不足 12 件时，从随机商品补足差额，避免外环出现空占位符
    if (pool.length > 0 && pool.length < ORBIT_DISPLAY_COUNT) {
      try {
        const extra = await getRandomSpus(ORBIT_DISPLAY_COUNT)
        if (Array.isArray(extra) && extra.length > 0) {
          const seen = new Set(pool.map((p: any) => Number(p.id)))
          for (const p of extra) {
            if (pool.length >= ORBIT_DISPLAY_COUNT) break
            if (p?.id && !seen.has(Number(p.id))) { seen.add(Number(p.id)); pool.push(p) }
          }
        }
      } catch (e: any) {}
    }
    const chosen = shuffle(pool).slice(0, ORBIT_DISPLAY_COUNT)
    orbitSettled.value = true
    if (chosen.length === 0) {
      // 全部兜底失败：撤掉骨架环，别让空环一直转
      orbitProducts.value = []
      return
    }
    orbitImageLoaded.clear()
    orbitProducts.value = chosen
    // 记录本轮展示，下一次抽取时排除，保证连续刷新尽量不重样
    rememberOrbitRecent(chosen.map((p: any) => p.id).filter(Boolean))
    orbitCache = { products: chosen, at: Date.now() }
  }

  /**
   * 随机打乱数组（Fisher-Yates），保证每次刷新抽到不同商品。
   */
  function shuffle<T>(list: T[]): T[] {
    const arr = [...list]
    for (let i = arr.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1))
      const tmp = arr[i]!
      arr[i] = arr[j]!
      arr[j] = tmp
    }
    return arr
  }

  /**
   * 接口全部失败时的兜底：从首页已加载商品中取有主图的商品。
   */
  function pickDefaultOrbitProducts() {
    const pools = fallbackProducts()
    const seen = new Set<number>()
    const picked: any[] = []
    for (const p of pools) {
      if (p?.id && p?.mainImage && !seen.has(p.id)) {
        seen.add(p.id)
        picked.push(p)
      }
    }
    return picked
  }

  return {
    subtitleText,
    showCursor,
    orbitProducts,
    orbitIds,
    orbitPaused,
    orbitSettled,
    orbitImageLoaded,
    orbitSlots,
    markOrbitImageLoaded,
    heroRef,
    heroIdle,
    setupHeroIdleWatchers,
    startTypewriter,
    loadOrbitProducts,
    cleanupHero,
  }
}
