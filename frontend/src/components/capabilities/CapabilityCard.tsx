import { ArrowUpRight, Image, Lightbulb, Radio, Smartphone, Video, Wifi } from 'lucide-react'
import { formatCapabilityTime, type Capability } from '../../data/capabilities'

const iconMap = { island: Radio, suggestion: Lightbulb, video: Video, image: Image, device: Smartphone, network: Wifi } as const

interface CapabilityCardProps {
  capability: Capability
}

export default function CapabilityCard({ capability }: CapabilityCardProps) {
  const Icon = iconMap[capability.icon]
  const statusClass = capability.status === '已开放' ? 'available' : capability.status === '开发中' ? 'developing' : 'unknown'
  return (
    <article className={`capability-card capability-tone-${capability.tone}`}>
      <div className="capability-card-head">
        <span className="capability-card-icon"><Icon size={22} strokeWidth={1.7} /></span>
        <div className="capability-card-title">
          <h3>{capability.name}</h3>
          {capability.alias && <p className="capability-alias">{capability.alias}</p>}
        </div>
        <span className={`capability-status capability-status-${statusClass}`}>{capability.status ?? '状态待补充'}</span>
      </div>
      <p className="capability-description">{capability.description || '能力说明待补充'}</p>
      <dl className="capability-details">
        <div><dt>适用场景</dt><dd>{capability.scenarios || '待补充'}</dd></div>
        <div><dt>开放时间</dt><dd>{capability.opening_time || '待补充'}</dd></div>
        <div><dt>领域负责人</dt><dd>{capability.owners.length ? capability.owners.join('、') : '待补充'}</dd></div>
      </dl>
      <div className="capability-card-footer">
        <small>更新于 {formatCapabilityTime(capability.updated_at)}</small>
        {capability.document_url ? (
          <a href={capability.document_url} target="_blank" rel="noopener noreferrer">查看文档 <ArrowUpRight size={14} /></a>
        ) : <span className="capability-document-missing">文档待补充</span>}
      </div>
    </article>
  )
}
