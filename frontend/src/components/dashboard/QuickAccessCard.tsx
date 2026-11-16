import type { LucideIcon } from 'lucide-react'
import { ArrowUpRight } from 'lucide-react'
import type { Tone } from '../../data/dashboard'

interface QuickAccessCardProps {
  title: string
  subtitle: string
  tags: string[]
  tone: Tone
  icon: LucideIcon
}

export default function QuickAccessCard({ title, subtitle, tags, tone, icon: Icon }: QuickAccessCardProps) {
  return (
    <button className={`quick-card quick-card-${tone}`} type="button">
      <div className="quick-card-top">
        <div>
          <h2>{title}</h2>
          <p>{subtitle}</p>
        </div>
        <span className="quick-icon"><Icon size={23} strokeWidth={1.7} /></span>
      </div>
      <div className="quick-card-bottom">
        <div className="tag-row">
          {tags.map((tag) => <span key={tag}>{tag}</span>)}
        </div>
        <ArrowUpRight size={16} className="quick-arrow" />
      </div>
    </button>
  )
}
