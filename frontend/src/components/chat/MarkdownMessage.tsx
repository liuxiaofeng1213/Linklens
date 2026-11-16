import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import rehypeSanitize from 'rehype-sanitize'

interface MarkdownMessageProps {
  text: string
  /** true 时使用较淡的排版（Thinking 面板内使用） */
  muted?: boolean
  /** 结尾附加一个光标 */
  caret?: boolean
}

/**
 * 助手正文 / 思考文本的 Markdown 渲染器。
 * GFM 支持表格、任务列表、删除线；rehype-sanitize 兜住 XSS。
 */
export default function MarkdownMessage({ text, muted = false, caret = false }: MarkdownMessageProps) {
  return (
    <div className={`lc-md${muted ? ' lc-md-muted' : ''}`}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[rehypeSanitize]}
        components={{
          a: ({ node: _node, ...props }) => (
            <a {...props} target="_blank" rel="noreferrer noopener" />
          ),
        }}
      >
        {text}
      </ReactMarkdown>
      {caret ? <span className="lc-caret" /> : null}
    </div>
  )
}
