import { ref, reactive } from 'vue'
import { getAdminSpu } from '@/api/admin'
import { adminRequest } from '@/api/request'
import { ElMessage } from 'element-plus'

export function useSpuStock() {
  const stockDialogVisible = ref(false)
  const stockLoading = ref(false)
  const stockSpuName = ref('')
  const stockSkuList = ref<any[]>([])

  const adjustDialogVisible = ref(false)
  const adjustSubmitting = ref(false)
  const adjustForm = reactive<any>({ skuId: null, skuName: '', currentStock: 0, delta: 0, warnStock: 10, remark: '' })

  /** 打开库存管理弹窗，加载该商品的所有 SKU 库存信息 */
  async function openStockDialog(row: any) {
    stockSpuName.value = row.name
    stockDialogVisible.value = true
    stockLoading.value = true
    stockSkuList.value = []
    try {
      const detail: any = await getAdminSpu(row.id)
      const skus = detail.skuList || detail.skus || []
      stockSkuList.value = skus.map((s: any) => ({
        id: s.id,
        name: s.name || '',
        specs: s.specs || '',
        stock: Number(s.stock ?? 0),
        warnStock: Number(s.warnStock ?? 10),
        price: Number(s.price ?? 0)
      }))
    } catch (e: any) {
      ElMessage.error('加载库存信息失败')
    } finally {
      stockLoading.value = false
    }
  }

  /** 打开调整库存弹窗 */
  function openStockAdjust(sku: any) {
    adjustForm.skuId = sku.id
    adjustForm.skuName = sku.name
    adjustForm.currentStock = sku.stock || 0
    adjustForm.delta = 0
    adjustForm.warnStock = sku.warnStock || 10
    adjustForm.remark = ''
    adjustDialogVisible.value = true
  }

  /** 执行库存调整 */
  async function handleStockAdjust() {
    adjustSubmitting.value = true
    try {
      await adminRequest({ url: '/admin/inventory/stock', method: 'put', data: { ...adjustForm } })
      ElMessage.success('库存已更新')
      adjustDialogVisible.value = false
      // 刷新 SKU 列表
      stockLoading.value = true
      try {
        const detail: any = await getAdminSpu(stockSkuList.value[0]?.spuId)
        const skus = detail.skuList || detail.skus || []
        stockSkuList.value = skus.map((s: any) => ({
          id: s.id,
          name: s.name || '',
          specs: s.specs || '',
          stock: Number(s.stock ?? 0),
          warnStock: Number(s.warnStock ?? 10),
          price: Number(s.price ?? 0)
        }))
      } catch (e: any) { /* ignore */ } finally { stockLoading.value = false }
    } catch (e: any) {
      ElMessage.error('调整失败')
    } finally {
      adjustSubmitting.value = false
    }
  }

  return {
    stockDialogVisible,
    stockLoading,
    stockSpuName,
    stockSkuList,
    adjustDialogVisible,
    adjustSubmitting,
    adjustForm,
    openStockDialog,
    openStockAdjust,
    handleStockAdjust,
  }
}
