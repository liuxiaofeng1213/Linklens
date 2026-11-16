import { useEffect, useState } from 'react'
import { Brain, ChevronDown, ChevronRight } from 'lucide-react'
import MarkdownMessage from './MarkdownMessage'

interface ThinkingBlockProps {
  reasoning: string
  streaming?: boolean
}

/**
 * 折叠展示助手的思考摘要。流式过程中默认展开，结束后默认折叠。
 * 只影响本组件自身，不会污染正文渲染。
 */
export default function ThinkingBlock({ reasoning, streaming = false }: ThinkingBlockProps) {
  const [open, setOpen] = useState<boolean>(streaming)
  // 从 streaming 切回非 streaming 时，自动收起。
  useEffect(() => {
    setOpen(streaming)
  }, [streaming])

  const title = streaming ? '思考中…' : '已思考'

  return (
    <section className={`lc-thinking${open ? ' is-open' : ''}${streaming ? ' is-streaming' : ''}`}>
      <button
        type="button"
        className="lc-thinking-head"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        <Brain size={14} strokeWidth={1.8} className="lc-thinking-icon" />
        <span className="lc-thinking-title">{title}</span>
        {open ? (
          <ChevronDown size={14} strokeWidth={1.8} className="lc-thinking-caret" />
        ) : (
          <ChevronRight size={14} strokeWidth={1.8} className="lc-thinking-caret" />
        )}
      </button>
      {open ? (
        <div className="lc-thinking-body">
          <MarkdownMessage text={reasoning} muted />
        </div>
      ) : null}
    </section>
  )
}
