import { ArrowRight, FileText } from 'lucide-react'
import { documents } from '../../data/dashboard'

export default function DocumentsPanel() {
  return (
    <section className="panel documents-panel">
      <div className="panel-heading">
        <div>
          <h2>最新文档</h2>
          <p>团队最近沉淀的研究与方案</p>
        </div>
        <button className="text-button" type="button">查看更多 <ArrowRight size={14} /></button>
      </div>
      <div className="document-list">
        {documents.map((document) => (
          <button className="document-row" type="button" key={document.name}>
            <span className={`document-icon document-icon-${document.tone}`}><FileText size={17} /></span>
            <span className="document-copy"><strong>{document.name}</strong><small>{document.type} · {document.size}</small></span>
            <time>{document.date}</time>
          </button>
        ))}
      </div>
    </section>
  )
}
