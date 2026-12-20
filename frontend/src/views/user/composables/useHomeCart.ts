import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { useUserStore } from '@/stores/user'
import { useCartStore } from '@/stores/cart'
import { addFavorite, removeFavorite, getSpu, addCart } from '@/api/mall'
import { track } from '@/utils/tracker'
import { ElMessage } from 'element-plus'

export function useHomeCart(favSet: Set<any>) {
  const router = useRouter()
  const userStore = useUserStore()
  const cartStore = useCartStore()

  /**
   * 在新标签页打开商品详情页
   */
  function goDetail(id: any) {
    const route = router.resolve(`/spu/${id}`)
    window.open(route.href, '_blank')
  }

  /**
   * 切换商品收藏状态，未登录时跳转登录页
   */
  async function toggleFav(spu: any) {
    if (!userStore.token) { ElMessage.warning('请先登录'); router.push('/login'); return }
    try {
      if (favSet.has(spu.id)) { await removeFavorite(spu.id); favSet.delete(spu.id); track('favorite', { spuId: spu.id, scene: 'home', extra: { fav: 0 } }); ElMessage.success('已取消收藏') }
      else { await addFavorite(spu.id); favSet.add(spu.id); track('favorite', { spuId: spu.id, scene: 'home', extra: { fav: 1 } }); ElMessage.success('已添加收藏') }
    } catch (e: any) { ElMessage.error('操作失败') }
  }

  // SKU dialog（选型号统一复用详情页 SkuSpecSelector：仅规格 + 数量，不含保障服务）
  const skuDialogVisible = ref(false)
  const currentSpu = ref<any>(null)
  const currentSkus = ref<any[]>([])
  const cartQty = ref(1)          // 数量，由 SkuSpecSelector 通过 v-model 同步
  const addingCart = ref(false)
  // 当前弹窗商品是否配置了保障服务（快捷加购不选服务，成功后提示去详情页）
  const currentSpuHasServices = ref(false)
  const selectedSku = ref<any>(null)   // 由 SkuSpecSelector 的 sku-change 事件填充
  function onSkuChange(sku: any) { selectedSku.value = sku }

  /**
   * 处理加入购物车：获取商品 SKU 列表，单个 SKU 直接加入，多个 SKU 弹出规格选择弹窗
   */
  async function handleAddToCart(spu: any) {
    if (!userStore.token) { ElMessage.warning('请先登录'); router.push('/login'); return }
    try {
      const res = await getSpu(spu.id)
      const skuList = res?.skuList || (res as any)?.skuListVo || []
      if (!skuList.length) { ElMessage.warning('该商品暂无规格可选'); return }
      const hasServices = Array.isArray((res as any)?.services) && (res as any).services.length > 0
      if (skuList.length === 1) {
        track('add_to_cart', { spuId: spu.id, skuId: skuList[0].id, scene: 'home' })
        await doAddCart(skuList[0].id, 1, hasServices)
        return
      }
      currentSpu.value = res
      currentSkus.value = skuList.filter((s: any) => s.status !== 0)
      currentSpuHasServices.value = hasServices
      cartQty.value = 1
      selectedSku.value = null
      skuDialogVisible.value = true
    } catch (e: any) { ElMessage.error(e?.response?.data?.msg || e?.message || '加载商品规格失败') }
  }

  /**
   * 执行加入购物车操作，调用接口并刷新购物车数据
   */
  async function doAddCart(skuId: any, qty = 1, hasServices = false) {
    if (!skuId) { ElMessage.warning('请选择商品规格'); return }
    addingCart.value = true
    try {
      await addCart({ skuId, qty })
      ElMessage.success(hasServices ? '已加入购物车，保障服务可在商品详情页选择' : '已加入购物车')
      skuDialogVisible.value = false
      await cartStore.load()
    } catch (e: any) { ElMessage.error(e?.response?.data?.msg || e?.message || '加入购物车失败') } finally { addingCart.value = false }
  }

  function confirmAddToCart() {
    track('add_to_cart', { spuId: currentSpu.value?.id, skuId: selectedSku.value?.id, scene: 'home' })
    doAddCart(selectedSku.value?.id, cartQty.value, currentSpuHasServices.value)
  }

  return {
    goDetail,
    toggleFav,
    skuDialogVisible,
    currentSpu,
    currentSkus,
    cartQty,
    addingCart,
    currentSpuHasServices,
    selectedSku,
    onSkuChange,
    handleAddToCart,
    doAddCart,
    confirmAddToCart,
  }
}
