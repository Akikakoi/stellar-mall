import { ref, reactive, watch, onMounted, onBeforeUnmount } from 'vue'
import { pageSpu, deleteSpu, setSpuStatus, batchSetSpuStatus, listAdminCategory } from '@/api/admin'
import { apiKbMatchBatch } from '@/api/rag'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useRowFlash } from '@/composables/useRowFlash'
import { storage } from '@/utils/storage'

const SORT_STORAGE_KEY = 'stellar:admin:spu-mgmt:sort:v1'
const SORT_BY_ALLOWED = new Set(['createTime', 'name'])
const SORT_ORDER_ALLOWED = new Set(['asc', 'desc'])

export function useSpuList() {
  /** 上下架后让被改的行闪一下，批量操作时能对上号 */
  const { flashRows, rowClass } = useRowFlash()

  const loading = ref(false)
  const records = ref<any[]>([])
  const selectedRows = ref<any[]>([])
  const total = ref(0)
  const categories = ref<any[]>([])

  const query = reactive<any>({ page: 1, pageSize: 10, name: '', categoryId: null, status: null, sortBy: null, sortOrder: null })

  /** 从 localStorage 恢复上次选择的排序维度与方向 */
  function restoreSort() {
    const obj: any = storage.local.getObject(SORT_STORAGE_KEY)
    if (obj && SORT_BY_ALLOWED.has(obj.sortBy)) {
      query.sortBy = obj.sortBy
      if (SORT_ORDER_ALLOWED.has(obj.sortOrder)) query.sortOrder = obj.sortOrder
      else query.sortOrder = null
    }
  }

  /** 将当前排序维度与方向写入 localStorage，缺失任一则清除 */
  function persistSort() {
    if (query.sortBy && SORT_BY_ALLOWED.has(query.sortBy) && query.sortOrder && SORT_ORDER_ALLOWED.has(query.sortOrder)) {
      storage.local.setObject(SORT_STORAGE_KEY, { sortBy: query.sortBy, sortOrder: query.sortOrder })
    } else {
      storage.local.remove(SORT_STORAGE_KEY)
    }
  }

  /** 切换排序字段，若未选方向则默认升序，重置到第1页并重新加载 */
  function onSortByChange() {
    if (query.sortBy && !query.sortOrder) query.sortOrder = 'asc'
    query.page = 1
    persistSort()
    loadPage()
  }

  /** 切换排序方向，重置到第1页并重新加载 */
  function onSortChange() {
    query.page = 1
    persistSort()
    loadPage()
  }

  /* ===== 名称搜索：输入即查 =====
   * 400ms 防抖，避免每个字符都打一次接口；回车 / 点「查询」立即触发。
   * 另外用 requestSeq 丢弃过期响应——连续输入时先发的请求可能后回，
   * 不做序号校验会把旧关键词的结果盖回表格。 */
  const NAME_DEBOUNCE_MS = 400
  let nameTimer: ReturnType<typeof setTimeout> | null = null
  let requestSeq = 0

  function cancelPendingNameSearch() {
    if (nameTimer) {
      clearTimeout(nameTimer)
      nameTimer = null
    }
  }

  watch(
    () => query.name,
    () => {
      cancelPendingNameSearch()
      nameTimer = setTimeout(() => {
        nameTimer = null
        query.page = 1
        loadPage()
      }, NAME_DEBOUNCE_MS)
    }
  )

  onBeforeUnmount(cancelPendingNameSearch)

  /** 点击查询按钮（或回车），重置到第1页并立即加载 */
  function onQueryClick() {
    cancelPendingNameSearch()
    query.page = 1
    loadPage()
  }

  /** 列表页「关联文档」状态：商品名 -> 匹配结果 */
  const kbDocStatusMap = ref<Record<string, any>>({})

  /** 加载分类列表元数据 */
  async function loadMeta() {
    try {
      const c = await listAdminCategory()
      categories.value = c || []
    } catch (e: any) {}
  }

  /** 加载商品分页列表，根据当前查询条件筛选
   * requestSeq 自增取号：输入即查时请求可能乱序返回，只认最后一次发起的结果 */
  async function loadPage() {
    const seq = ++requestSeq
    loading.value = true
    try {
      const res = await pageSpu({ ...query })
      if (seq !== requestSeq) return // 已有更新的请求在途，丢弃本次结果
      const d: any = res || {}
      records.value = d.records || d.list || []
      total.value = d.total || 0
    } finally {
      if (seq === requestSeq) loading.value = false
    }
    // 文档状态单独异步拉取：不阻塞表格渲染，失败也只影响这一列的显示
    loadKbDocStatus()
  }

  /** 批量同步当前页商品的「关联文档」状态（一次请求，避免 N+1） */
  async function loadKbDocStatus() {
    const names = records.value.map((r: any) => r.name).filter(Boolean)
    if (!names.length) { kbDocStatusMap.value = {}; return }
    try {
      const res: any = await apiKbMatchBatch(names)
      const payload: any = res?.data || res
      kbDocStatusMap.value = payload?.items || {}
    } catch (e: any) {
      kbDocStatusMap.value = {}
    }
  }

  /** 列表行对应的知识库文档（未匹配返回 null） */
  function kbDocOfRow(row: any) {
    const m = kbDocStatusMap.value[row?.name]
    return m && m.matched ? m.document : null
  }

  function handleSelectionChange(rows: any) { selectedRows.value = rows }
  function tableRowClassName({ row }: { row: any }) { return rowClass(row.id, row.status === 0 ? 'row-off-shelf' : '') }

  /** 下架单个商品，二次确认后执行 */
  async function handleShelfOff(row: any) {
    const name = row.name || ('商品#' + row.id)
    try { await ElMessageBox.confirm(`确定下架商品「${name}」？\n下架后用户将无法搜索和购买该商品。`, '下架确认', { type: 'warning' }) } catch (e: any) { return }
    try { await setSpuStatus(row.id, 0); ElMessage.success(`「${name}」已下架`); flashRows([row.id]); loadPage() }
    catch (e: any) { ElMessage.error((e?.response?.data?.msg) || e?.message || '下架失败') }
  }

  /** 上架单个商品，二次确认后执行 */
  async function handleShelfOn(row: any) {
    const name = row.name || ('商品#' + row.id)
    try { await ElMessageBox.confirm(`确定上架商品「${name}」？`, '上架确认', { type: 'warning' }) } catch (e: any) { return }
    try { await setSpuStatus(row.id, 1); ElMessage.success(`「${name}」已上架`); flashRows([row.id]); loadPage() }
    catch (e: any) { ElMessage.error((e?.response?.data?.msg) || e?.message || '上架失败') }
  }

  /** 批量下架选中的商品，二次确认后执行 */
  async function handleBatchShelfOff() {
    const names = selectedRows.value.map((r: any) => r.name).join('、')
    try { await ElMessageBox.confirm(`确定批量下架以下 ${selectedRows.value.length} 件商品？\n${names}\n\n下架后用户将无法搜索和购买这些商品。`, '批量下架确认', { type: 'warning', confirmButtonText: '确定下架', cancelButtonText: '取消' }) } catch (e: any) { return }
    try {
      const ids = selectedRows.value.map((r: any) => r.id)
      await batchSetSpuStatus(ids, 0)
      ElMessage.success(`已成功下架 ${selectedRows.value.length} 件商品`)
      flashRows(ids)
      selectedRows.value = []
      loadPage()
    } catch (e: any) { ElMessage.error((e?.response?.data?.msg) || e?.message || '批量下架失败') }
  }

  /** 批量上架选中的商品，二次确认后执行 */
  async function handleBatchShelfOn() {
    const names = selectedRows.value.map((r: any) => r.name).join('、')
    try { await ElMessageBox.confirm(`确定批量上架以下 ${selectedRows.value.length} 件商品？\n${names}`, '批量上架确认', { type: 'warning', confirmButtonText: '确定上架', cancelButtonText: '取消' }) } catch (e: any) { return }
    try {
      const ids = selectedRows.value.map((r: any) => r.id)
      await batchSetSpuStatus(ids, 1)
      ElMessage.success(`已成功上架 ${selectedRows.value.length} 件商品`)
      flashRows(ids)
      selectedRows.value = []
      loadPage()
    } catch (e: any) { ElMessage.error((e?.response?.data?.msg) || e?.message || '批量上架失败') }
  }

  /** 删除商品，二次确认后执行 */
  async function handleDelete(row: any) {
    try { await ElMessageBox.confirm(`确定删除商品「${row.name}」？`, '提示', { type: 'warning' }); await deleteSpu(row.id); ElMessage.success('已删除'); loadPage() } catch (e: any) {}
  }

  /* ===== 商品评价抽屉 =====
   * 商品视角的评价入口：抽屉内只查该 spuId 的评价，全站队列仍走「评价管理」页。 */
  const reviewDrawerVisible = ref(false)
  const reviewSpu = ref<any>(null)
  /** 抽屉里回复/隐藏过评价 → 关闭时回刷列表（隐藏会同步改 comment_count） */
  let reviewDirty = false

  function openReviewDrawer(row: any) {
    reviewSpu.value = row
    reviewDrawerVisible.value = true
  }

  function onReviewChanged() {
    reviewDirty = true
  }

  watch(reviewDrawerVisible, (visible) => {
    if (visible || !reviewDirty) return
    reviewDirty = false
    loadPage()
  })

  onMounted(() => { restoreSort(); loadMeta(); loadPage() })

  // Import/Export
  const exporting = ref(false); const importing = ref(false); const importVisible = ref(false)
  const importFile = ref<any>(null); const importResult = ref<any>(null); const uploadRef = ref<any>(null)

  function openImport() { importVisible.value = true; importResult.value = null; importFile.value = null }
  function onFileChange(file: any) { importFile.value = file.raw; importResult.value = null }
  function onFileRemove() { importFile.value = null }

  /** 下载商品导入模板 Excel 文件 */
  async function downloadTemplate() {
    try {
      const resp = await fetch('/admin/spu/import-export/template', { headers: { token: localStorage.getItem('stellar_admin_token') || '' } })
      if (!resp.ok) throw new Error('下载失败')
      const blob = await resp.blob(); const url = URL.createObjectURL(blob)
      const a = document.createElement('a'); a.href = url; a.download = '商品导入模板.xlsx'; a.click(); URL.revokeObjectURL(url)
      ElMessage.success('模板下载成功')
    } catch (e: any) { ElMessage.error('下载模板失败') }
  }

  /** 导出全部商品数据为 Excel 文件 */
  async function handleExport() {
    exporting.value = true
    try {
      const resp = await fetch('/admin/spu/import-export/export', { headers: { token: localStorage.getItem('stellar_admin_token') || '' } })
      if (!resp.ok) throw new Error('导出失败')
      const blob = await resp.blob(); const url = URL.createObjectURL(blob)
      const a = document.createElement('a'); a.href = url; a.download = '商品数据导出.xlsx'; a.click(); URL.revokeObjectURL(url)
      ElMessage.success('导出成功')
    } catch (e: any) { ElMessage.error('导出失败') } finally { exporting.value = false }
  }

  /** 导入 Excel 文件批量创建商品和 SKU */
  async function handleImport() {
    if (!importFile.value) { ElMessage.warning('请先选择文件'); return }
    importing.value = true; importResult.value = null
    try {
      const formData = new FormData(); formData.append('file', importFile.value)
      const token = localStorage.getItem('stellar_admin_token') || ''
      const resp = await fetch('/admin/spu/import-export/import', { method: 'POST', headers: { token }, body: formData })
      const json = await resp.json(); importResult.value = json?.data || json
      if (importResult.value?.success) {
        ElMessage.success(`导入成功：${importResult.value.newSpuCount} 个商品，${importResult.value.newSkuCount} 个规格`)
        loadPage(); importFile.value = null; uploadRef.value?.clearFiles()
      }
    } catch (e: any) { ElMessage.error('导入失败') } finally { importing.value = false }
  }

  return {
    loading,
    records,
    selectedRows,
    total,
    categories,
    query,
    kbDocOfRow,
    loadPage,
    loadKbDocStatus,
    onQueryClick,
    onSortByChange,
    onSortChange,
    handleSelectionChange,
    tableRowClassName,
    handleShelfOff,
    handleShelfOn,
    handleBatchShelfOff,
    handleBatchShelfOn,
    handleDelete,
    openReviewDrawer,
    reviewDrawerVisible,
    reviewSpu,
    onReviewChanged,
    exporting,
    importing,
    importVisible,
    importFile,
    importResult,
    uploadRef,
    openImport,
    onFileChange,
    onFileRemove,
    downloadTemplate,
    handleExport,
    handleImport,
  }
}
