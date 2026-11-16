import type { AssistantMessagePart, ChatStreamEvent } from '../../api/types'

// Same selection as history: explicit final answers, or the last unclassified
// message for older providers. Everything else remains available in progress.
export function splitMessageParts(parts: AssistantMessagePart[]) {
  const finals = parts.filter((part) => part.phase === 'final_answer')
  const unknown = parts.filter((part) => part.phase == null)
  const answers = finals.length ? finals : unknown.slice(-1)
  const answerIds = new Set(answers.map((part) => part.id))
  return {
    text: answers.map((part) => part.text).join('\n\n'),
    progress: parts.filter((part) => !answerIds.has(part.id) && part.text.trim()),
  }
}

export function updateMessageParts(parts: AssistantMessagePart[], event: ChatStreamEvent) {
  const id = event.message_id ?? 'legacy-message'
  const previous = parts.find((part) => part.id === id)
  const next: AssistantMessagePart = {
    id,
    phase: event.phase ?? previous?.phase ?? null,
    text: event.type === 'message_updated'
      ? event.text ?? previous?.text ?? ''
      : `${previous?.text ?? ''}${event.delta ?? ''}`,
  }
  return previous ? parts.map((part) => part.id === id ? next : part) : [...parts, next]
}
