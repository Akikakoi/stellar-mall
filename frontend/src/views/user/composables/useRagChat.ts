import { computed, nextTick, onBeforeUnmount, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter, onBeforeRouteLeave } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useUserStore } from '@/stores/user'
import { useChatStore } from '@/stores/chat'
import { getAccessToken } from '@/api/request'
import { apiSuggestions } from '@/api/rag'

export function useRagChat() {
  const userStore = useUserStore()
  const chatStore = useChatStore()
  const router = useRouter()
  const route = useRoute()
  let activeController: any = null
  let leaving = false

  const input = ref('')
  const msgsRef = ref<any>(null)
  const loadingList = ref(false)
  const loadingMsgs = ref(false)
  const inputFocused = ref(false)
  // 移动端会话抽屉开关（≤768px 侧栏变为 off-canvas 抽屉）
  const sidebarOpen = ref(false)
  const lastAssistantStreaming = computed(() =>
    chatStore.messages.some((m: any) => m.streaming)
  )

  const currentConvTitle = computed(() => {
    const c = chatStore.conversations.find((x: any) => x.id === chatStore.activeId)
    return c?.title
  })

  /**
   * 后端不可用时的兜底示例：不包含具体商品名，避免展示不存在的商品。
   */
  const FALLBACK_PROMPTS = [
    '帮我推荐几款热门商品',
    '最近有哪些新品上架？',
    '怎么查看商品的规格参数？',
    '平台商品支持几天无理由退货？',
    '商品保修政策是怎么样的？',
    '有哪些优惠活动值得关注？',
    '帮我查一下订单状态',
    '我想申请售后退货，怎么操作？',
  ]

  /** 欢迎页提问示例（由后端基于真实商品库动态生成） */
  const prompts = ref<string[]>([])
  const loadingPrompts = ref(true)
  let promptsLoading = false

  /**
   * 拉取动态提问示例。
   * 后端会基于真实上架商品生成问题池并随机抽样，每次打开结果不同；
   * 请求失败时回退到本地兜底文案。
   */
  async function loadPrompts() {
    if (promptsLoading) return
    promptsLoading = true
    loadingPrompts.value = true
    try {
      const res: any = await apiSuggestions(8)
      const items = res?.data?.items
      if (Array.isArray(items) && items.length) {
        prompts.value = items.slice(0, 8)
      }
    } catch (e: any) {
      /* 网络异常或未登录时保留兜底文案 */
    } finally {
      if (!prompts.value.length) prompts.value = FALLBACK_PROMPTS
      loadingPrompts.value = false
      promptsLoading = false
    }
  }

  /**
   * 获取助手消息对应的用户问题文本
   */
  function currentQueryOf(m: any) {
    if (m.role !== 'assistant') return ''
    const idx = chatStore.messages.indexOf(m)
    for (let i = idx - 1; i >= 0; i--) {
      if (chatStore.messages[i]!.role === 'user') return chatStore.messages[i]!.content
    }
    return ''
  }

  /**
   * 是否显示推荐追问 chips：仅最后一条消息、非流式中、且有建议数据时显示。
   * 发送新问题后上一条的 chips 自动收起，避免界面堆砌。
   */
  function showSuggestionsOf(m: any) {
    if (m.role !== 'assistant' || m.streaming) return false
    const msgs = chatStore.messages
    const last = msgs[msgs.length - 1]
    return last === m && Array.isArray(m.suggestions) && m.suggestions.length > 0
  }

  /**
   * 将当前活跃会话 ID 同步到 URL 路由参数
   * 地址栏无变化时跳过，避免重复 replace
   */
  function syncUrlWithActiveId() {
    if (leaving) return
    const urlId = route.params.conversationId || null
    const activeId = chatStore.activeId || null
    if (String(urlId || '') === String(activeId || '')) return
    const target = activeId ? `/rag/chat/${activeId}` : '/rag/chat'
    router.replace(target).catch(() => {})
  }

  /**
   * 根据 URL 中的 conversationId 参数恢复活跃会话
   * 如果会话列表未加载则先拉取，存在则设置为当前活跃会话
   */
  async function ensureActiveFromUrl() {
    const urlId = route.params.conversationId
    if (!urlId) return
    if (!chatStore.conversations.length) await fetchConvs()
    const exists = chatStore.conversations.some((c: any) => String(c.id) === String(urlId))
    if (exists && String(chatStore.activeId || '') !== String(urlId)) {
      chatStore.setActive(String(urlId) as any)
    }
  }

  /**
   * 判断用户是否停留在消息列表底部附近（40px 容差）。
   * 须在内容变化「之前」调用，读到的是上一帧的滚动位置。
   */
  function isNearBottom(): boolean {
    const el = msgsRef.value
    if (!el) return true
    return el.scrollHeight - el.scrollTop - el.clientHeight < 40
  }

  /**
   * 滚动消息列表至底部
   * @param force true 强制滚底（用户发消息/加载会话）；
   *   false 仅当用户本来就停留在底部附近时才跟随滚动，
   *   流式输出期间用户向上回看历史时不会被拽回。
   */
  function scrollToBottom(force = false) {
    nextTick(() => {
      if (msgsRef.value && (force || isNearBottom())) {
        msgsRef.value.scrollTop = msgsRef.value.scrollHeight
      }
    })
  }

  /**
   * 从后端拉取会话列表并写入 store
   */
  async function fetchConvs() {
    loadingList.value = true
    try { await chatStore.fetchConversations() }
    catch (e: any) { /* 静默处理，不影响主流程 */ }
    finally { loadingList.value = false }
  }

  /**
   * 加载当前活跃会话的消息列表
   * 若加载失败则清空消息并回退到新会话状态
   */
  async function loadActiveMsgs() {
    if (!chatStore.activeId) { chatStore.messages = []; return }
    loadingMsgs.value = true
    try { await chatStore.loadActive() }
    catch (e: any) {
      console.warn('[RagChat] 加载消息失败，跳转到新会话:', e)
      chatStore.messages = []
      chatStore.activeId = null
      syncUrlWithActiveId()
      if (chatStore.conversations.length > 0) {
        chatStore.setActive(chatStore.conversations[0]!.id)
      }
    }
    finally { loadingMsgs.value = false; scrollToBottom(true) }
  }

  // 同步设置，避免 onMounted 异步执行时 scrollbar 已参与 100vh 计算导致底部空白
  document.body.style.overflow = 'hidden'

  /**
   * 根据窗口高度动态计算并设置布局 CSS 变量
   * 用于响应窗口大小变化，保持聊天界面正确的高度
   *
   * 移动端软键盘：iOS/Android 默认 resizes-visual —— 键盘弹出时 window.innerHeight
   * 不变，布局若不收缩，浏览器会平移可视区，输入框会被顶到屏幕上方或被键盘遮挡。
   * 因此取 window.innerHeight 与 visualViewport.height 的较小值：键盘弹出时
   * visualViewport.height 收缩 → 布局随之收缩，输入框始终贴在键盘上方。
   */
  function updateLayoutHeight() {
    // 以实际顶栏高度计算（移动端顶栏为 56/52px，固定 64 会在底部留白）
    const headerEl = document.querySelector('.top-bar') as HTMLElement | null
    const headerHeight = headerEl?.offsetHeight || 64
    const vv = window.visualViewport
    const availableH = vv ? Math.min(window.innerHeight, vv.height) : window.innerHeight
    document.documentElement.style.setProperty('--rag-layout-height', `${availableH - headerHeight}px`)
  }

  onMounted(async () => {
    leaving = false
    updateLayoutHeight()
    window.addEventListener('resize', updateLayoutHeight)
    // visualViewport 的 resize/scroll：软键盘弹出收起、iOS 视口平移时触发
    window.visualViewport?.addEventListener('resize', updateLayoutHeight)
    window.visualViewport?.addEventListener('scroll', updateLayoutHeight)
    loadPrompts()
    try {
      await fetchConvs()
    } catch (e: any) { /* 网络异常不影响页面加载 */ }
    const urlId = route.params.conversationId
    if (urlId) {
      await ensureActiveFromUrl()
    }
    if (!chatStore.activeId && chatStore.conversations.length) {
      chatStore.setActive(chatStore.conversations[0]!.id)
    }
    syncUrlWithActiveId()
    try {
      await loadActiveMsgs()
    } catch (e: any) { /* 加载消息失败不影响页面 */ }
  })

  // 路由离开前标记 leaving，不再中止 SSE 连接
  // SSE 会在后台继续流式传输，确保消息不丢失
  onBeforeRouteLeave((_to: any, _from: any, next: any) => {
    leaving = true
    document.body.style.overflow = ''
    next()
  })

  onUnmounted(() => {
    document.body.style.overflow = ''
  })

  onBeforeUnmount(() => {
    leaving = true
    window.removeEventListener('resize', updateLayoutHeight)
    window.visualViewport?.removeEventListener('resize', updateLayoutHeight)
    window.visualViewport?.removeEventListener('scroll', updateLayoutHeight)
    // 不再中止 SSE，让后台流式传输自然完成
    document.body.style.overflow = ''
  })

  watch(
    () => route.params.conversationId,
    () => {
      ensureActiveFromUrl()
    },
  )

  const loadingMsgRef = ref(false)
  watch(() => chatStore.activeId, () => {
    if (leaving) return
    syncUrlWithActiveId()
    if (!loadingMsgRef.value) {
      loadActiveMsgs()
    }
  })

  /**
   * 创建新的对话会话
   */
  async function startNew() {
    sidebarOpen.value = false
    await chatStore.createConversation('新的对话')
    input.value = ''
    loadPrompts()
    scrollToBottom(true)
  }

  /**
   * 切换到指定会话
   */
  async function switchConv(id: any) {
    sidebarOpen.value = false
    if (id === chatStore.activeId) return
    chatStore.setActive(id)
    input.value = ''
  }

  /**
   * 弹出对话框重命名会话
   */
  async function onRename(c: any) {
    try {
      const { value } = await ElMessageBox.prompt('会话标题', '重命名', {
        inputValue: c.title, inputPattern: /.+/, inputErrorMessage: '不能为空',
      })
      await chatStore.rename(c.id, value)
    } catch {}
  }
  /**
   * 删除指定会话
   */
  async function onDelete(id: any) {
    await chatStore.remove(id)
    input.value = ''
    scrollToBottom(true)
  }

  /**
   * 处理用户下拉菜单命令，分发路由跳转或退出登录
   */
  function onUserCmd(cmd: any) {
    if (cmd === 'profile') router.push('/me')
    else if (cmd === 'kb') router.push('/admin/kb')
    else if (cmd === 'dash') router.push('/admin/dashboard')
    else if (cmd === 'logout') onLogout()
  }
  /**
   * 退出登录，清除用户状态并跳转至登录页
   */
  function onLogout() {
    userStore.logout()
    router.replace('/login')
  }
  /**
   * 返回首页（新建会话状态），清空活跃会话
   */
  function goHome() {
    chatStore.setActive(null as any)
    router.replace('/rag/chat').catch(() => {})
    loadPrompts()
  }

  /**
   * 发送输入框中的消息
   * 校验输入内容后调用 send 进行实际发送
   */
  async function onSend() {
    const q = input.value.trim()
    if (!q || chatStore.loading) return
    await send(q)
  }

  /**
   * 核心发送逻辑：通过 SSE 流式与后端 RAG 服务对话
   * 自动创建会话（如无活跃会话）、发送用户消息、建立 SSE 连接、
   * 实时解析 token 流并更新助手消息，处理 sources / done 等事件
   */
  async function send(text: any) {
    input.value = text
    if (chatStore.loading) return
    loadingMsgRef.value = true
    try {
      if (!chatStore.activeId) {
        await chatStore.createConversation('新的对话')
      }
    } catch (e: any) {
      loadingMsgRef.value = false
      ElMessage.error('创建会话失败，请重试')
      return
    }
    const query = input.value.trim()
    input.value = ''
    chatStore.pushUserMessage(query)
    const asstId = chatStore.pushAssistantPlaceholder().id
    chatStore.loading = true
    scrollToBottom(true) // 用户主动发消息，强制滚底看回显
    const controller = new AbortController()
    activeController = controller

    try {
      const token = getAccessToken()
      const headers = new Headers()
      headers.set('Content-Type', 'application/json')
      headers.set('Authorization', `Bearer ${token}`)

      const resp = await fetch('/ragapi/api/chat', {
        method: 'POST',
        headers: headers,
        body: JSON.stringify({
          conversation_id: chatStore.activeId,
          query,
          stream: true,
        }),
        signal: controller.signal,
      })

      if (!resp.ok) {
        throw new Error('请求失败')
      }

      const reader = resp.body!.getReader()
      const decoder = new TextDecoder()
      let buffer = ''
      let fullContent = ''
      let sourcesData: any[] = []
      let suggestionsData: string[] = []
      let tokensUsed = 0
      let latencyMs = 0
      const mode = 'smart'
      const toolCalls: any[] = []    // ReAct 工具调用链: [{type:'call'|'result', tool, params, success}]
      let reactThinking = ''         // 当前思考(agent_thought),可选展示

      while (true) {
        const { done, value } = await reader.read()
        if (done) break

        buffer += decoder.decode(value, { stream: true })
        const parts = buffer.split('\n\n')
        buffer = parts.pop() || ''

        for (const block of parts) {
          if (!block.trim()) continue
          const ev = parseEvent(block)
          if (!ev) continue

          if (ev.event === 'token') {
            const chunk = typeof ev.data === 'string' ? ev.data : (ev.data?.content || '')
            fullContent += chunk
            const stick = isNearBottom()
            chatStore.updateAssistant(asstId, {
              content: fullContent,
              streaming: true,
            })
            scrollToBottom(stick)
          } else if (ev.event === 'sources') {
            sourcesData = Array.isArray(ev.data) ? ev.data : []
          } else if (ev.event === 'suggestions') {
            // 推荐追问：done 事件前到达，随最终消息一起落库到本地消息对象
            suggestionsData = Array.isArray(ev.data) ? ev.data : []
          } else if (ev.event === 'agent_thought') {
            reactThinking = typeof ev.data === 'string' ? ev.data : (ev.data?.content || '')
            const stick = isNearBottom()
            chatStore.updateAssistant(asstId, { thinking: reactThinking, streaming: true })
            scrollToBottom(stick)
          } else if (ev.event === 'tool_call') {
            toolCalls.push({
              type: 'call',
              tool: ev.data?.tool || '',
              params: ev.data?.params || {},
              success: false,
            })
            const stick = isNearBottom()
            chatStore.updateAssistant(asstId, { tool_calls: toolCalls, streaming: true })
            scrollToBottom(stick)
          } else if (ev.event === 'tool_result') {
            toolCalls.push({ type: 'result', tool: ev.data?.tool || '', success: !!ev.data?.success })
            const stick = isNearBottom()
            chatStore.updateAssistant(asstId, { tool_calls: toolCalls, streaming: true })
            scrollToBottom(stick)
          } else if (ev.event === 'done') {
            if (ev.data && typeof ev.data === 'object') {
              tokensUsed = ev.data.tokens || 0
              latencyMs = ev.data.latency_ms || 0
            }
          }
        }
      }

      chatStore.updateAssistant(asstId, {
        content: fullContent,
        sources: sourcesData,
        suggestions: suggestionsData,
        tool_calls: toolCalls,
        thinking: '',
        streaming: false,
        tokens_used: tokensUsed,
        latency_ms: latencyMs,
        mode,
      })
      scrollToBottom(true)
    } catch (e: any) {
      if (e?.name !== 'AbortError') {
        ElMessage.error('生成失败：' + (e?.message || '未知错误'))
        chatStore.updateAssistant(asstId, {
          content: `❌ 请求失败：${e?.message || '未知错误'}，请重试或稍后再试`,
          streaming: false,
        })
      }
    } finally {
      chatStore.loading = false
      loadingMsgRef.value = false
      if (activeController === controller) activeController = null
      fetchConvs().catch(() => {})
    }
  }

  /**
   * 解析单个 SSE 事件块，提取 event 和 data 字段
   * data 字段尝试 JSON 解析，失败则保留原始字符串
   */
  function parseEvent(block: any) {
    if (!block) return null
    let event = 'token'; let data: any = null
    const lines = block.split(/\r?\n/)
    for (const line of lines) {
      if (!line) continue
      if (line.startsWith('event:')) event = line.slice(6).trim()
      else if (line.startsWith('data:')) {
        try { data = JSON.parse(line.slice(5).trim()) }
        catch { data = line.slice(5).trim() }
      }
    }
    return { event, data }
  }

  return {
    userStore,
    chatStore,
    router,
    input,
    msgsRef,
    loadingList,
    loadingMsgs,
    inputFocused,
    sidebarOpen,
    lastAssistantStreaming,
    currentConvTitle,
    prompts,
    loadingPrompts,
    currentQueryOf,
    showSuggestionsOf,
    startNew,
    switchConv,
    onRename,
    onDelete,
    onUserCmd,
    onLogout,
    goHome,
    onSend,
    send,
  }
}
