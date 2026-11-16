import { apiRequest, apiStream } from './client'
import type {
  ChatStreamEvent,
  Conversation,
  ConversationMessagesResponse,
} from './types'

export function listConversations(): Promise<Conversation[]> {
  return apiRequest<Conversation[]>('/api/conversations')
}

export function createConversation(): Promise<Conversation> {
  return apiRequest<Conversation>('/api/conversations', { method: 'POST' })
}

export function deleteConversation(conversationId: string): Promise<void> {
  return apiRequest<void>(`/api/conversations/${conversationId}`, {
    method: 'DELETE',
  })
}

export function listMessages(conversationId: string): Promise<ConversationMessagesResponse> {
  return apiRequest<ConversationMessagesResponse>(
    `/api/conversations/${conversationId}/messages`,
  )
}

/** 请求停止当前会话正在执行的 Turn。202 表示已请求停止，204 表示无进行中任务。 */
export function cancelConversationTurn(conversationId: string): Promise<void> {
  return apiRequest<void>(`/api/conversations/${conversationId}/cancel`, {
    method: 'POST',
  })
}

export async function streamMessage(
  conversationId: string,
  message: string,
  onEvent: (event: ChatStreamEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const response = await apiStream(`/api/conversations/${conversationId}/messages/stream`, {
    method: 'POST',
    body: { message },
    signal,
  })

  if (!response.body) {
    throw new Error('浏览器不支持流式响应')
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  while (true) {
    const { done, value } = await reader.read()
    if (done) break

    buffer += decoder.decode(value, { stream: true })
    const chunks = buffer.split('\n\n')
    buffer = chunks.pop() ?? ''

    for (const chunk of chunks) {
      const event = parseSseChunk(chunk)
      if (event) onEvent(event)
    }
  }

  if (buffer.trim()) {
    const event = parseSseChunk(buffer)
    if (event) onEvent(event)
  }
}

function parseSseChunk(chunk: string): ChatStreamEvent | null {
  const lines = chunk.split(/\r?\n/)
  let eventType = ''
  const dataLines: string[] = []

  for (const line of lines) {
    if (!line || line.startsWith(':')) continue
    if (line.startsWith('event:')) {
      eventType = line.slice(6).trim()
      continue
    }
    if (line.startsWith('data:')) {
      dataLines.push(line.slice(5).trimStart())
    }
  }

  if (!dataLines.length) return null

  try {
    const payload = JSON.parse(dataLines.join('\n')) as ChatStreamEvent
    if (eventType && !payload.type) {
      payload.type = eventType as ChatStreamEvent['type']
    }
    return payload
  } catch {
    return null
  }
}
