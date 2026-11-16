import { useCallback, useEffect, useMemo, useRef, useState, type ClipboardEvent } from 'react'
import {
  ArrowUp,
  ChevronDown,
  Mic,
  Plus,
  Trash2,
  X,
} from 'lucide-react'
import {
  ApiError,
  cancelConversationTurn,
  createConversation,
  deleteConversation,
  listConversations,
  listMessages,
  streamMessage,
  type Conversation,
} from '../api'
import BrandMark from '../components/BrandMark'
import MarkdownMessage from '../components/chat/MarkdownMessage'
import ThinkingBlock from '../components/chat/ThinkingBlock'
import ActivityBlock from '../components/chat/ActivityBlock'
import type { AssistantMessagePart, ChatActivity } from '../api/types'
import { splitMessageParts, updateMessageParts } from '../components/chat/messageParts'

const prompts = [
  '帮我分析 TikTok 最近的功能更新',
  '对比 TECNO 和友商在 AI 拍照方面的能力',
  '查找 Shopee 的所有支付相关 Deeplink',
  '生成一份 App 的合作机会分析报告',
]

interface ChatAttachment {
  id: string
  preview: string
  name: string
}

interface ChatMessage {
  id: string
  role: 'user' | 'assistant'
  text: string
  reasoning?: string
  activities?: ChatActivity[]
  messageParts?: AssistantMessagePart[]
  images?: ChatAttachment[]
}

interface AssistantPageProps {
  initialPrompt?: string
  displayName: string
}

function uid() {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`
}

function titleFromPrompt(text: string) {
  const compact = text.trim().replace(/\s+/g, ' ')
  return compact.length > 28 ? `${compact.slice(0, 28)}…` : compact || '新对话'
}

function filesFromClipboard(event: ClipboardEvent): File[] {
  const files: File[] = []
  const items = event.clipboardData?.items
  if (!items) return files
  for (const item of Array.from(items)) {
    if (item.kind === 'file' && item.type.startsWith('image/')) {
      const file = item.getAsFile()
      if (file) files.push(file)
    }
  }
  return files
}

function conversationUpdatedAt(conversation: Conversation) {
  return new Date(conversation.updated_at).getTime()
}

export default function AssistantPage({
  initialPrompt = '',
  displayName,
}: AssistantPageProps) {
  const seeded = useRef(false)
  const [conversations, setConversations] = useState<Conversation[]>([])
  const [activeId, setActiveId] = useState<string | null>(null)
  const [messagesById, setMessagesById] = useState<Record<string, ChatMessage[]>>({})
  const [draft, setDraft] = useState('')
  const [pendingImages, setPendingImages] = useState<ChatAttachment[]>([])
  const [typingId, setTypingId] = useState<string | null>(null)
  const [loadingList, setLoadingList] = useState(true)
  const [loadingMessages, setLoadingMessages] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const threadRef = useRef<HTMLDivElement>(null)
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const pendingImagesRef = useRef(pendingImages)
  const streamAbortRef = useRef<AbortController | null>(null)
  const streamingConversationIdRef = useRef<string | null>(null)
  pendingImagesRef.current = pendingImages

  const activeMessages = activeId ? messagesById[activeId] ?? [] : []
  const hasThread = activeMessages.length > 0
  const isGenerating = Boolean(typingId)
  const canSend = Boolean(draft.trim() || pendingImages.length) && !isGenerating

  const loadConversations = useCallback(async () => {
    setLoadingList(true)
    setError(null)
    try {
      const items = await listConversations()
      setConversations(items)
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : '会话列表加载失败')
    } finally {
      setLoadingList(false)
    }
  }, [])

  useEffect(() => {
    void loadConversations()
    return () => {
      // 只断开本页 SSE 读取；不要 cancel 后端 Turn。
      // 刷新 / 关页后任务应继续跑（与 LibreChat 一致），仅「停止」按钮会停。
      streamAbortRef.current?.abort()
    }
  }, [loadConversations])

  useEffect(() => {
    // 新建对话 / 本地已有缓存：不要保留上一次未完成加载留下的 loading 状态
    if (!activeId || messagesById[activeId]) {
      setLoadingMessages(false)
      return
    }

    let cancelled = false
    setLoadingMessages(true)
    void listMessages(activeId)
      .then((response) => {
        if (cancelled) return
        setMessagesById((current) => ({
          ...current,
          [activeId]: response.messages.map((message) => ({
            id: message.id,
            role: message.role,
            text: message.content,
            reasoning: message.reasoning ?? undefined,
            messageParts: message.message_parts,
          })),
        }))
      })
      .catch((err) => {
        if (cancelled) return
        setError(err instanceof ApiError ? err.detail : '会话历史加载失败')
      })
      .finally(() => {
        if (!cancelled) setLoadingMessages(false)
      })

    return () => {
      cancelled = true
      setLoadingMessages(false)
    }
  }, [activeId, messagesById])

  const upsertConversation = useCallback((conversation: Conversation) => {
    setConversations((current) => {
      const without = current.filter((item) => item.id !== conversation.id)
      return [conversation, ...without].sort(
        (a, b) => conversationUpdatedAt(b) - conversationUpdatedAt(a),
      )
    })
  }, [])

  const sendPrompt = useCallback(async (text: string) => {
    const next = text.trim()
    const images = pendingImagesRef.current
    if ((!next && images.length === 0) || typingId) return

    if (!next) {
      setError('当前后端暂不支持仅发送图片，请补充文字说明。')
      return
    }

    setError(null)
    setDraft('')
    setPendingImages([])

    const userMessage: ChatMessage = {
      id: uid(),
      role: 'user',
      text: next,
      images: images.length ? images.map((image) => ({ ...image })) : undefined,
    }
    const assistantId = uid()
    const assistantMessage: ChatMessage = { id: assistantId, role: 'assistant', text: '' }

    let wasCancelled = false
    let conversationId = activeId

    try {
      if (!conversationId) {
        const conversation = await createConversation()
        conversationId = conversation.id
        upsertConversation({
          ...conversation,
          title: conversation.title ?? titleFromPrompt(next),
          updated_at: new Date().toISOString(),
        })
        // 先写入本地消息再切 activeId，避免触发「加载历史」effect 覆盖乐观更新
        setMessagesById((current) => ({
          ...current,
          [conversationId!]: [userMessage, assistantMessage],
        }))
        setActiveId(conversationId)
      } else {
        setMessagesById((current) => ({
          ...current,
          [conversationId!]: [...(current[conversationId!] ?? []), userMessage, assistantMessage],
        }))
        setConversations((current) =>
          current.map((item) =>
            item.id === conversationId
              ? {
                  ...item,
                  title: item.title ?? titleFromPrompt(next),
                  updated_at: new Date().toISOString(),
                }
              : item,
          ),
        )
      }

      setTypingId(assistantId)
      const abort = new AbortController()
      streamAbortRef.current = abort
      streamingConversationIdRef.current = conversationId

      await streamMessage(
        conversationId,
        next,
        (event) => {
          if (event.type === 'text_delta' || event.type === 'message_updated') {
            setMessagesById((current) => ({
              ...current,
              [conversationId!]: (current[conversationId!] ?? []).map((message) => {
                if (message.id !== assistantId) return message
                const messageParts = updateMessageParts(message.messageParts ?? [], event)
                return { ...message, messageParts, text: splitMessageParts(messageParts).text }
              }),
            }))
            return
          }

          if (event.type === 'reasoning_delta' && event.delta) {
            setMessagesById((current) => ({
              ...current,
              [conversationId!]: (current[conversationId!] ?? []).map((message) =>
                message.id === assistantId
                  ? {
                      ...message,
                      reasoning: `${message.reasoning ?? ''}${event.delta}`,
                    }
                  : message,
              ),
            }))
            return
          }

          if (event.type === 'activity') {
            if (!event.activity_id) return
            setMessagesById((current) => ({
              ...current,
              [conversationId!]: (current[conversationId!] ?? []).map((message) => {
                if (message.id !== assistantId) return message
                const activities = [...(message.activities ?? [])]
                const index = activities.findIndex((activity) => activity.id === event.activity_id)
                const previous = activities[index]
                const activity: ChatActivity = {
                  id: event.activity_id!,
                  name: event.activity_name ?? previous?.name ?? '工具',
                  kind: event.activity_kind ?? previous?.kind,
                  label: event.activity_label ?? previous?.label ?? event.detail ?? '正在执行工具…',
                  status: event.activity_status ?? previous?.status ?? 'running',
                  detail: event.detail ?? previous?.detail,
                  durationMs: event.duration_ms ?? previous?.durationMs,
                }
                if (index < 0) activities.push(activity)
                else activities[index] = activity
                return { ...message, activities }
              }),
            }))
            return
          }

          if (event.type === 'conversation_updated' && event.title) {
            setConversations((current) =>
              current.map((item) =>
                item.id === conversationId
                  ? { ...item, title: event.title ?? item.title, updated_at: new Date().toISOString() }
                  : item,
              ),
            )
            return
          }

          if (event.type === 'cancelled') {
            wasCancelled = true
            return
          }

          if (event.type === 'error') {
            setError(event.message ?? '聊天执行失败')
            setMessagesById((current) => ({
              ...current,
              [conversationId!]: (current[conversationId!] ?? []).map((message) =>
                message.id === assistantId && !message.text
                  ? { ...message, text: event.message ?? '聊天执行失败' }
                  : message,
              ),
            }))
          }
        },
        abort.signal,
      )
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') return
      const message = err instanceof ApiError ? err.detail : '发送失败，请稍后重试'
      setError(message)
      if (conversationId) {
        setMessagesById((current) => ({
          ...current,
          [conversationId!]: (current[conversationId!] ?? []).map((item) =>
            item.id === assistantId && !item.text
              ? { ...item, text: message }
              : item,
          ),
        }))
      }
    } finally {
      if (conversationId) {
        setMessagesById((current) => ({
          ...current,
          [conversationId!]: (current[conversationId!] ?? []).map((message) =>
            message.id !== assistantId ? message : {
              ...message,
              activities: message.activities?.map((activity) => activity.status !== 'running'
                ? activity
                : {
                    ...activity,
                    status: wasCancelled ? 'cancelled' : 'unknown',
                    label: `${activity.name} · ${wasCancelled ? '已停止（未收到工具终态）' : '状态未确认'}`,
                  }),
            },
          ),
        }))
      }
      setTypingId(null)
      streamAbortRef.current = null
      streamingConversationIdRef.current = null
    }
  }, [activeId, typingId, upsertConversation])

  useEffect(() => {
    if (seeded.current) return
    const prompt = initialPrompt.trim()
    if (!prompt || loadingList || typingId) return
    seeded.current = true
    void sendPrompt(prompt)
  }, [initialPrompt, loadingList, typingId, sendPrompt])

  useEffect(() => {
    threadRef.current?.scrollTo({ top: threadRef.current.scrollHeight, behavior: 'smooth' })
  }, [activeMessages, typingId])

  useEffect(() => {
    const node = textareaRef.current
    if (!node) return
    node.style.height = '0px'
    node.style.height = `${Math.min(node.scrollHeight, 160)}px`
  }, [draft])

  useEffect(() => () => {
    pendingImagesRef.current.forEach((image) => URL.revokeObjectURL(image.preview))
  }, [])

  const clearPendingImages = () => {
    setPendingImages((current) => {
      current.forEach((image) => URL.revokeObjectURL(image.preview))
      return []
    })
  }

  const addImageFiles = (files: File[]) => {
    if (!files.length) return
    const next = files.map((file) => ({
      id: uid(),
      preview: URL.createObjectURL(file),
      name: file.name || 'pasted-image.png',
    }))
    setPendingImages((current) => [...current, ...next])
  }

  const removePendingImage = (id: string) => {
    setPendingImages((current) => {
      const target = current.find((image) => image.id === id)
      if (target) URL.revokeObjectURL(target.preview)
      return current.filter((image) => image.id !== id)
    })
  }

  const stopGenerating = useCallback(async () => {
    const conversationId = streamingConversationIdRef.current
    if (!conversationId && !streamAbortRef.current) return

    if (conversationId) {
      try {
        await cancelConversationTurn(conversationId)
      } catch (err) {
        if (!(err instanceof ApiError && (err.status === 404 || err.status === 204))) {
          setError(err instanceof ApiError ? err.detail : '停止失败，请稍后重试')
        }
      }
    }

    streamAbortRef.current?.abort()
  }, [])

  const createNewChat = () => {
    void stopGenerating()
    setActiveId(null)
    setDraft('')
    clearPendingImages()
    setTypingId(null)
    setError(null)
  }

  const handleDelete = async (id: string) => {
    try {
      await deleteConversation(id)
      setConversations((current) => current.filter((item) => item.id !== id))
      setMessagesById((current) => {
        const next = { ...current }
        delete next[id]
        return next
      })
      if (id === activeId) setActiveId(null)
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : '删除会话失败')
    }
  }

  const onPaste = (event: ClipboardEvent<HTMLTextAreaElement>) => {
    const files = filesFromClipboard(event)
    if (!files.length) return
    event.preventDefault()
    addImageFiles(files)
  }

  const sortedConversations = useMemo(
    () => [...conversations].sort((a, b) => conversationUpdatedAt(b) - conversationUpdatedAt(a)),
    [conversations],
  )

  return (
    <div className="lc-chat">
      <aside className="lc-chat-rail" aria-label="会话列表">
        <div className="lc-chat-rail-head">
          <span>对话</span>
        </div>
        <button className="lc-new-chat" type="button" onClick={createNewChat}>
          <Plus size={15} strokeWidth={1.8} />
          <span>新建对话</span>
        </button>
        <div className="lc-session-list">
          {loadingList ? (
            <p className="lc-session-empty">加载中…</p>
          ) : sortedConversations.length === 0 ? (
            <p className="lc-session-empty">No chats yet</p>
          ) : (
            sortedConversations.map((conversation) => {
              const active = conversation.id === activeId
              return (
                <div key={conversation.id} className={`lc-session-item${active ? ' is-active' : ''}`}>
                  <button
                    type="button"
                    className="lc-session-main"
                    onClick={() => setActiveId(conversation.id)}
                  >
                    <span>{conversation.title?.trim() || '新对话'}</span>
                  </button>
                  <button
                    type="button"
                    className="lc-session-delete"
                    aria-label="删除会话"
                    onClick={() => {
                      void handleDelete(conversation.id)
                    }}
                  >
                    <Trash2 size={14} />
                  </button>
                </div>
              )
            })
          )}
        </div>
      </aside>

      <section className="lc-chat-panel">
        <header className="lc-chat-top">
          <button className="lc-model-pill" type="button" title="当前助手">
            <span>默认助手</span>
            <ChevronDown size={14} strokeWidth={1.8} />
          </button>
        </header>

        {error ? <p className="lc-chat-error" role="alert">{error}</p> : null}

        <div className="lc-chat-scroll" ref={threadRef}>
          {hasThread ? (
            <div className="lc-thread">
              {activeMessages.map((message) => {
                const isTyping = typingId === message.id
                const isAssistant = message.role === 'assistant'
                const hasReasoning = Boolean(message.reasoning?.trim())
                const progress = splitMessageParts(message.messageParts ?? []).progress
                const showPlaceholder =
                  isAssistant && isTyping && !message.text && !hasReasoning && !message.activities?.length && !progress.length
                return (
                  <article
                    key={message.id}
                    className={`lc-message lc-message-${message.role}`}
                    aria-label={isAssistant ? 'Linklens 回复' : '你的消息'}
                  >
                    {isAssistant ? (
                      <div className="lc-message-stack">
                        <div className="lc-message-header">
                          <span className="lc-message-avatar" aria-hidden="true">
                            <BrandMark size={20} />
                          </span>
                          <span className={`lc-message-role${isTyping ? ' is-streaming' : ''}`}>
                            Linklens
                          </span>
                        </div>
                        {hasReasoning ? (
                          <ThinkingBlock
                            reasoning={message.reasoning ?? ''}
                            streaming={isTyping && !message.text}
                          />
                        ) : null}
                        {message.activities?.length || progress.length ? (
                          <ActivityBlock activities={message.activities ?? []} progress={progress} streaming={isTyping} />
                        ) : null}
                        {message.text ? (
                          <div className="lc-message-body">
                            <MarkdownMessage text={message.text} caret={isTyping} />
                          </div>
                        ) : showPlaceholder ? (
                          <div className="lc-message-body lc-message-body-placeholder">
                            正在思考…
                          </div>
                        ) : null}
                      </div>
                    ) : (
                      <div className="lc-message-row lc-message-row-user">
                        <div className="lc-message-stack">
                          {message.images?.length ? (
                            <div className="lc-message-images">
                              {message.images.map((image) => (
                                <img key={image.id} src={image.preview} alt={image.name} />
                              ))}
                            </div>
                          ) : null}
                          {message.text ? (
                            <div className="lc-message-bubble">
                              {message.text}
                            </div>
                          ) : null}
                        </div>
                      </div>
                    )}
                  </article>
                )
              })}
            </div>
          ) : loadingMessages ? (
            <div className="lc-empty">
              <p className="lc-session-empty">正在加载历史…</p>
            </div>
          ) : (
            <div className="lc-empty">
              <div className="lc-empty-logo" aria-hidden="true">
                <BrandMark size={28} />
              </div>
              <h1>准备好了吗，{displayName}？</h1>
              <div className="lc-suggestions">
                {prompts.map((prompt) => (
                  <button
                    key={prompt}
                    type="button"
                    onClick={() => {
                      void sendPrompt(prompt)
                    }}
                  >
                    {prompt}
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>

        <form
          className="lc-composer"
          onSubmit={(event) => {
            event.preventDefault()
            void sendPrompt(draft)
          }}
        >
          <div className="lc-composer-box">
            {pendingImages.length > 0 && (
              <div className="lc-attach-row">
                {pendingImages.map((image) => (
                  <div className="lc-attach-thumb" key={image.id}>
                    <img src={image.preview} alt={image.name} />
                    <button
                      type="button"
                      className="lc-attach-remove"
                      aria-label="移除图片"
                      onClick={() => removePendingImage(image.id)}
                    >
                      <X size={12} strokeWidth={2.2} />
                    </button>
                  </div>
                ))}
              </div>
            )}
            <div className="lc-composer-row">
              <textarea
                ref={textareaRef}
                value={draft}
                rows={1}
                placeholder={pendingImages.length ? '添加说明，或直接发送图片…' : '发送消息给 Linklens…'}
                aria-label="向 AI 助手提问"
                onChange={(event) => setDraft(event.target.value)}
                onPaste={onPaste}
                onKeyDown={(event) => {
                  if (event.key === 'Enter' && !event.shiftKey) {
                    event.preventDefault()
                    void sendPrompt(draft)
                  }
                }}
              />
              <div className="lc-composer-actions">
                <button type="button" className="lc-tool" aria-label="语音输入" title="语音输入">
                  <Mic size={18} strokeWidth={1.7} />
                </button>
                {isGenerating ? (
                  <button
                    className="lc-send"
                    type="button"
                    data-testid="stop-generation-button"
                    aria-label="停止生成"
                    title="停止生成"
                    onClick={() => {
                      void stopGenerating()
                    }}
                  >
                    <svg
                      width="18"
                      height="18"
                      viewBox="0 0 24 24"
                      fill="none"
                      xmlns="http://www.w3.org/2000/svg"
                      aria-hidden="true"
                    >
                      <rect x="7" y="7" width="10" height="10" rx="1.25" fill="currentColor" />
                    </svg>
                  </button>
                ) : (
                  <button
                    className="lc-send"
                    type="submit"
                    disabled={!canSend}
                    aria-label="发送"
                  >
                    <ArrowUp size={18} strokeWidth={2.2} />
                  </button>
                )}
              </div>
            </div>
          </div>
          <p className="lc-composer-hint">Linklens · 基于内部知识库的三方生态助手</p>
        </form>
      </section>
    </div>
  )
}
