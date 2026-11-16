import { useId, useState } from 'react'
import { ChevronDown } from 'lucide-react'
import type { Capability, CapabilityCategory } from '../../data/capabilities'
import CapabilityCard from './CapabilityCard'

interface CapabilityCategorySectionProps {
  category: CapabilityCategory
  capabilities: Capability[]
}

export default function CapabilityCategorySection({ category, capabilities }: CapabilityCategorySectionProps) {
  const [collapsed, setCollapsed] = useState(false)
  const contentId = useId()
  return (
    <section className={`capability-category capability-tone-${category.tone}`}>
      <button className="capability-category-header" type="button" onClick={() => setCollapsed((value) => !value)} aria-expanded={!collapsed} aria-controls={contentId}>
        <span className="capability-category-title"><i /><h2>{category.name}</h2><span>{capabilities.length} 项能力</span></span>
        <ChevronDown size={18} style={{ transform: collapsed ? 'rotate(-90deg)' : undefined }} />
      </button>
      <div id={contentId} className="capability-card-grid" hidden={collapsed}>
        {capabilities.map((capability) => <CapabilityCard capability={capability} key={capability.id} />)}
      </div>
    </section>
  )
}
