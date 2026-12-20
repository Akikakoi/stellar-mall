import { ref, reactive, computed, type Ref } from 'vue'
import { getAdminSpu, saveSpu, updateSpu, listEnabledServices, uploadImages } from '@/api/admin'
import { apiKbUploadWithChunks, apiKbPreview, apiKbGet, apiKbMatch, apiKbDelete } from '@/api/rag'
import { ElMessage, ElMessageBox } from 'element-plus'

export function useSpuForm(options: {
  categories: Ref<any[]>
  onSaved: () => void
  onKbDocRemoved: () => void
}) {
  const dialogVisible = ref(false)
  const dialogMode = ref('create')
  const formRef = ref<any>(null)
  const form = reactive<any>({ id: null, name: '', categoryId: null, price: 0, image: '', mainImage: '', subImages: '', description: '', status: 1, perUserLimit: 0, serviceIds: [], skuList: [] })
  const submitting = ref(false)

  /** 可选保障服务（启用中的服务字典，打开弹窗时加载） */
  const serviceOptions = ref<any[]>([])

  async function loadServiceOptions() {
    try {
      serviceOptions.value = (await listEnabledServices()) || []
    } catch {
      serviceOptions.value = []
    }
  }
  const formRules: Record<string, any> = {
    name: [{ required: true, message: '请输入商品名称', trigger: 'blur' }],
    categoryId: [{ required: true, message: '请选择分类', trigger: 'change' }],
    price: [{ required: true, message: '请输入价格', trigger: 'blur' }]
  }

  // KB upload
  const kbFile = ref<any>(null)
  const kbFileList = ref<any[]>([])
  const kbChunkSize = ref(512)
  const kbChunkOverlap = ref(64)
  const kbTags = ref('')
  const kbPreviewing = ref(false)
  const kbPreviewResult = ref<any>(null)
  const kbUploadProgress = ref(0)
  const kbExistingDoc = ref<any>(null)
  const kbExistingDocId = ref<any>(null)
  /** 关联文档来源：marker=商品描述里的 [KB_DOC_ID] 显式绑定，name=按商品名自动匹配 */
  const kbDocSource = ref<'' | 'marker' | 'name'>('')
  const kbDocLoading = ref(false)
  /** 弹窗文档查询序号：快速切换商品时丢弃过期响应 */
  const kbReqSeq = ref(0)

  // 图片上传
  const imageUploading = ref(false)
  const uploadedImages = ref<any[]>([])  // { url, name } 数组：第0项为主图，其余为副图

  /** 移除指定索引的已上传图片，并同步到表单字段 */
  function removeUploadedImage(idx: any) {
    uploadedImages.value.splice(idx, 1)
    syncImagesToForm()
  }
  /** 将已上传图片列表同步到表单的 mainImage 和 subImages 字段 */
  function syncImagesToForm() {
    const urls = uploadedImages.value.map((i: any) => i.url)
    form.mainImage = urls[0] || ''
    form.image = urls[0] || ''
    form.subImages = urls.slice(1).join(';')
  }
  /** 上传单张图片到服务器，成功后添加到已上传列表 */
  async function doImageUpload(options: any) {
    const { file } = options
    imageUploading.value = true
    try {
      const urls = await uploadImages([file], 'spu')
      if (urls && urls.length > 0) {
        uploadedImages.value.push({ url: urls[0], name: file.name })
        syncImagesToForm()
      }
      ElMessage.success(`${file.name} 上传成功`)
    } catch (e: any) {
      ElMessage.error(`${file.name} 上传失败：${e?.message || '未知错误'}`)
    } finally {
      imageUploading.value = false
    }
  }
  /** 从表单的 mainImage 和 subImages 字段初始化已上传图片预览列表 */
  function initUploadedImages() {
    const images: any[] = []
    const main = form.mainImage || form.image || ''
    if (main) images.push({ url: main, name: '主图' })
    const subs = form.subImages || ''
    if (subs) {
      subs.split(';').filter(Boolean).forEach((u: any, i: any) => {
        images.push({ url: u.trim(), name: `副图${i + 1}` })
      })
    }
    uploadedImages.value = images
  }

  // Spec groups
  const presetSpecNames = ['颜色', '存储', '内存', '尺寸', '配置', '型号', '版本', '材质', '尺码', '容量', '规格']
  const specGroups = ref<{ name: string; values: string[]; newValue: string }[]>([{ name: '', values: [], newValue: '' }])
  const generatedCount = ref(0)

  const canGenerateSkus = computed(() => {
    const valid = specGroups.value.filter((g: any) => g.name && g.name.trim() && g.values.length > 0)
    return valid.length >= 1
  })

  /** 添加一个新的规格组 */
  function addSpecGroup() {
    specGroups.value.push({ name: '', values: [], newValue: '' })
  }

  /** 向指定规格组添加一个规格值 */
  function addSpecValue(gi: any) {
    const group = specGroups.value[gi]
    if (!group) return
    const val = (group.newValue || '').trim()
    if (!val) return
    if (!group.values.includes(val)) {
      group.values.push(val)
    }
    group.newValue = ''
  }

  /** 根据规格组的笛卡尔积自动生成 SKU 组合列表 */
  function generateSkus() {
    const valid = specGroups.value.filter((g: any) => g.name && g.name.trim() && g.values.length > 0)
    if (valid.length === 0) {
      ElMessage.warning('请至少添加一个有效的规格组（含名称和至少一个值）')
      return
    }
    const combinations = cartesianProduct(valid)
    const spuName = form.name || '商品'
    const basePrice = Number(form.price ?? 0)
    form.skuList = combinations.map((combo: any, idx: any) => ({
      _uid: Date.now() + idx + Math.random(),
      name: combo.name ? `${spuName} · ${combo.name}` : `${spuName} · 规格${idx + 1}`,
      specs: combo.specs,
      price: basePrice,
      stock: 0,
      sort: idx,
      status: 1
    }))
    generatedCount.value = form.skuList.length
    ElMessage.success(`已生成 ${form.skuList.length} 个规格组合`)
  }

  /** 计算多个规格组的笛卡尔积，生成所有规格组合 */
  function cartesianProduct(groups: any) {
    if (groups.length === 0) return []
    let result = [{ specs: '', name: '' }]
    for (const group of groups) {
      const next: any[] = []
      for (const item of result) {
        for (const val of group.values) {
          const specs = item.specs ? `${item.specs};${group.name}:${val}` : `${group.name}:${val}`
          const name = item.name ? `${item.name} · ${val}` : val
          next.push({ specs, name })
        }
      }
      result = next
    }
    return result
  }

  /** 从已有的 SKU 列表中反推规格组定义，用于编辑时回填 */
  function inferSpecGroups(skuList: any) {
    if (!skuList || skuList.length === 0) {
      specGroups.value = [{ name: '', values: [], newValue: '' }]
      generatedCount.value = 0
      return
    }
    const groupMap = new Map()
    let allSameStructure = true
    for (const sku of skuList) {
      const specs = sku.specs || ''
      if (!specs) { allSameStructure = false; continue }
      const pairs = specs.split(';').map((s: any) => s.trim()).filter(Boolean)
      for (const pair of pairs) {
        const colonIdx = pair.indexOf(':')
        if (colonIdx === -1) continue
        const key = pair.substring(0, colonIdx).trim()
        const val = pair.substring(colonIdx + 1).trim()
        if (!key || !val) continue
        if (!groupMap.has(key)) groupMap.set(key, new Set())
        groupMap.get(key).add(val)
      }
    }
    if (groupMap.size > 0 && allSameStructure) {
      specGroups.value = Array.from(groupMap.entries()).map(([name, values]) => ({
        name, values: Array.from(values), newValue: ''
      }))
      generatedCount.value = skuList.length
    } else {
      specGroups.value = [{ name: '', values: [], newValue: '' }]
      generatedCount.value = skuList.length
    }
  }

  /** 手动添加一个空 SKU 规格 */
  function addManualSku() {
    form.skuList.push({
      _uid: Date.now() + Math.random(),
      name: '', specs: '',
      price: Number(form.price ?? 0), stock: 0, sort: form.skuList.length, status: 1
    })
  }

  /** 移除指定索引的 SKU */
  function removeSku(index: any) {
    form.skuList.splice(index, 1)
  }

  // KB functions
  /** 知识库文件变更时，保存文件引用并自动填充标签 */
  function onKbFileChange(f: any) {
    const raw = f?.raw
    if (!raw) return
    kbFile.value = raw
    kbFileList.value = [f]
    kbPreviewResult.value = null
    const cat = options.categories.value.find((c: any) => c.id === form.categoryId)
    const parts: any[] = []
    if (cat) parts.push(cat.name)
    if (form.name) parts.push(form.name)
    kbTags.value = parts.join(',')
  }

  /** 知识库文件被移除时，清空相关状态 */
  function onKbFileRemove() {
    kbFile.value = null
    kbFileList.value = []
    kbPreviewResult.value = null
  }

  /** 预览知识库文档的分块切分结果 */
  async function doKbPreview() {
    if (!kbFile.value) return
    kbPreviewing.value = true
    try {
      const fd = new FormData()
      fd.append('file', kbFile.value)
      fd.append('chunk_size', String(kbChunkSize.value))
      fd.append('chunk_overlap', String(kbChunkOverlap.value))
      fd.append('limit', '30')
      const res = await apiKbPreview(fd)
      kbPreviewResult.value = res?.data || res
    } catch (e: any) {
      ElMessage.error('预览失败：' + (e?.message || '未知错误'))
    } finally {
      kbPreviewing.value = false
    }
  }

  /** 上传知识库文档到 RAG 服务，返回文档 ID */
  async function uploadKbDoc() {
    if (!kbFile.value) return null
    kbUploadProgress.value = 10
    try {
      const res = await apiKbUploadWithChunks(
        kbFile.value, kbTags.value || '', kbChunkSize.value, kbChunkOverlap.value,
        (pct: any) => { kbUploadProgress.value = 10 + Math.round(pct * 0.7) }
      )
      kbUploadProgress.value = 100
      return res?.data?.id || null
    } catch (e: any) {
      kbUploadProgress.value = 0
      throw e
    }
  }

  /** 去除描述中的知识库文档标记（兼容历史脏数据：可能出现多个重复标记） */
  function stripKbMarkers(text: any) {
    return String(text || '').replace(/\s*\[KB_DOC_ID:\d+\]/g, '').trim()
  }

  /** 打开新增/编辑商品对话框，create 模式初始化空表单，edit 模式加载详情 */
  async function openDialog(mode: any, row?: any) {
    dialogMode.value = mode
    specGroups.value = [{ name: '', values: [], newValue: '' }]
    generatedCount.value = 0
    kbFile.value = null
    kbFileList.value = []
    kbPreviewResult.value = null
    kbUploadProgress.value = 0
    kbTags.value = ''
    kbExistingDoc.value = null
    kbExistingDocId.value = null
    kbDocSource.value = ''
    kbDocLoading.value = false
    kbReqSeq.value++
    if (mode === 'create') {
      Object.assign(form, { id: null, name: '', categoryId: null, price: 0, image: '', mainImage: '', subImages: '', description: '', status: 1, perUserLimit: 0, serviceIds: [], skuList: [] })
      uploadedImages.value = []
      loadServiceOptions()
      addManualSku()
      dialogVisible.value = true
    } else {
      submitting.value = true
      try {
        const detail: any = await getAdminSpu(row.id)
        const mdText = detail.descriptionMd || ''
        const kbMatch = mdText.match(/\[KB_DOC_ID:(\d+)\]/)
        if (kbMatch) {
          kbExistingDocId.value = kbMatch[1]
          try {
            const docRes = await apiKbGet(kbExistingDocId.value)
            kbExistingDoc.value = docRes?.data || docRes
            kbDocSource.value = 'marker'
          } catch (e: any) {
            // 标记指向的文档已被删除：清掉标记信息，下面走按商品名回查
            kbExistingDocId.value = null
          }
        }
        if (!kbExistingDoc.value) {
          // 从知识库管理页（或脚本）直接上传的文档不会往描述里写 [KB_DOC_ID]，
          // 这里按商品名回查真实文档，保证「关联文档」一栏有状态可看。
          // 异步执行：知识库服务慢/挂掉时不拖慢弹窗打开，用 seq 防止串商品。
          const seq = ++kbReqSeq.value
          kbDocLoading.value = true
          apiKbMatch(detail.name)
            .then((matched: any) => {
              if (seq !== kbReqSeq.value) return
              const payload: any = matched?.data || matched
              if (payload?.matched && payload.document) {
                kbExistingDoc.value = payload.document
                kbExistingDocId.value = payload.document.id
                kbDocSource.value = 'name'
              }
            })
            .catch(() => { /* 知识库不可用时静默降级，不阻断商品编辑 */ })
            .finally(() => {
              if (seq === kbReqSeq.value) kbDocLoading.value = false
            })
        }
        const cleanDescription = stripKbMarkers(mdText)
        Object.assign(form, {
          id: detail.id, name: detail.name, categoryId: detail.categoryId,
          price: Number(detail.minPrice ?? detail.price ?? 0),
          image: detail.mainImage || detail.image || detail.pic || '',
          mainImage: detail.mainImage || detail.image || detail.pic || '',
          subImages: detail.subImages || '',
          description: stripKbMarkers(detail.description) || cleanDescription,
          status: detail.status ?? 1,
          perUserLimit: Number(detail.perUserLimit ?? 0) || 0,
          serviceIds: (detail.services || []).map((s: any) => s.id),
          skuList: []
        })
        loadServiceOptions()
        initUploadedImages()
        const skus = detail.skuList || detail.skus || []
        if (skus.length) {
          form.skuList = skus.map((s: any, idx: any) => ({
            _uid: s.id || (Date.now() + idx), id: s.id,
            name: s.name || '', specs: s.specs || '',
            price: Number(s.price ?? 0), stock: Number(s.stock ?? 0),
            sort: Number(s.sort ?? 0), status: s.status ?? 1,
            originalPrice: s.originalPrice, image: s.image
          }))
          inferSpecGroups(form.skuList)
        } else {
          addManualSku()
        }
        dialogVisible.value = true
      } catch (e: any) {
        ElMessage.error('加载商品详情失败')
      } finally {
        submitting.value = false
      }
    }
  }

  /** 构建提交给后端的商品数据对象 */
  function buildPayload() {
    const priceNum = Number(form.price ?? 0)
    const imageStr = form.mainImage || form.image || ''
    const descStr = form.description || ''
    const subImagesStr = form.subImages || ''
    const skuPayload = form.skuList && form.skuList.length
      ? form.skuList.map((s: any) => ({
          id: s.id, name: s.name || '', specs: s.specs || '',
          price: Number(s.price ?? 0) || 0, originalPrice: Number(s.price ?? 0) || 0,
          stock: Number(s.stock ?? 0) || 0, sort: Number(s.sort ?? 0) || 0,
          status: s.status ?? 1, image: s.image || imageStr
        }))
      : []
    return {
      id: form.id ?? undefined, name: form.name, categoryId: form.categoryId,
      status: form.status ?? 1, sort: form.sort ?? 0,
      perUserLimit: Number(form.perUserLimit ?? 0) || 0,
      serviceIds: (form.serviceIds || []).map(Number),
      subtitle: form.subtitle ?? '', image: imageStr, mainImage: imageStr,
      subImages: subImagesStr, description: descStr, descriptionMd: descStr,
      price: isNaN(priceNum) ? null : priceNum,
      minPrice: isNaN(priceNum) ? null : priceNum,
      maxPrice: isNaN(priceNum) ? null : priceNum,
      totalStock: form.totalStock ?? 0, skuList: skuPayload
    }
  }

  /** 提交商品表单：校验、上传知识库文档、保存或更新商品 */
  async function submitForm() {
    if (!formRef.value) return
    try { await formRef.value.validate() } catch (e: any) { return }
    if (dialogMode.value === 'create' && !kbFile.value) {
      ElMessage.warning('请上传商品关联文档（产品参数/说明）到知识库')
      return
    }
    submitting.value = true
    try {
      let kbDocId: any = null
      if (kbFile.value) {
        try {
          kbDocId = await uploadKbDoc()
          ElMessage.success('知识库文档上传成功')
        } catch (e: any) {
          ElMessage.error('知识库文档上传失败：' + (e?.message || '未知错误'))
          return
        }
      } else if (kbExistingDocId.value) {
        kbDocId = kbExistingDocId.value
      }
      const payload = buildPayload()
      if (kbDocId) {
        payload.descriptionMd = (payload.descriptionMd || '') + `\n\n[KB_DOC_ID:${kbDocId}]`
      }
      if (dialogMode.value === 'create') await saveSpu(payload)
      else await updateSpu(payload)
      ElMessage.success(dialogMode.value === 'create' ? '新增成功' : '更新成功')
      dialogVisible.value = false
      options.onSaved()
    } finally {
      submitting.value = false
    }
  }

  /** 从知识库删除该商品的文档（连带清空向量），并同步列表状态 */
  async function removeExistingDoc() {
    const doc = kbExistingDoc.value
    if (!doc) return
    try {
      await ElMessageBox.confirm(
        `确定从知识库删除文档「${doc.filename}」？\n删除后 AI 助手将无法回答该商品的咨询，需要时可重新上传。`,
        '移除关联文档', { type: 'warning', confirmButtonText: '确定删除', cancelButtonText: '取消' }
      )
    } catch (e: any) { return }
    try {
      await apiKbDelete(doc.id)
      kbExistingDoc.value = null
      kbExistingDocId.value = null
      kbDocSource.value = ''
      ElMessage.success('已从知识库移除')
      options.onKbDocRemoved()
    } catch (e: any) {
      ElMessage.error(e?.message || '移除失败')
    }
  }

  return {
    dialogVisible,
    dialogMode,
    formRef,
    form,
    formRules,
    submitting,
    serviceOptions,
    kbFile,
    kbFileList,
    kbChunkSize,
    kbChunkOverlap,
    kbTags,
    kbPreviewing,
    kbPreviewResult,
    kbUploadProgress,
    kbExistingDoc,
    kbDocSource,
    kbDocLoading,
    imageUploading,
    uploadedImages,
    removeUploadedImage,
    doImageUpload,
    initUploadedImages,
    presetSpecNames,
    specGroups,
    generatedCount,
    canGenerateSkus,
    addSpecGroup,
    addSpecValue,
    generateSkus,
    addManualSku,
    removeSku,
    onKbFileChange,
    onKbFileRemove,
    doKbPreview,
    openDialog,
    submitForm,
    removeExistingDoc,
  }
}
