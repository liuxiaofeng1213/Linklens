import { Search } from 'lucide-react'
import type { CapabilityCategory } from '../../data/capabilities'

interface CapabilityFiltersProps {
  query: string
  category: string
  status: string
  categories: CapabilityCategory[]
  statuses: string[]
  total: number
  onQueryChange: (value: string) => void
  onCategoryChange: (value: string) => void
  onStatusChange: (value: string) => void
}

export default function CapabilityFilters({
  query, category, status, categories, statuses, total,
  onQueryChange, onCategoryChange, onStatusChange,
}: CapabilityFiltersProps) {
  const tabs = [{ id: 'all', name: '全部能力' }, ...categories]
  return (
    <section className="capability-filters" aria-label="能力筛选">
      <div className="capability-search-row">
        <label className="capability-search">
          <Search size={17} />
          <input aria-label="搜索能力" value={query} onChange={(event) => onQueryChange(event.target.value)} placeholder="搜索名称、别名、场景或负责人…" />
        </label>
        <select aria-label="能力状态" value={status} onChange={(event) => onStatusChange(event.target.value)}>
          <option value="all">全部状态</option>
          {statuses.map((item) => <option key={item} value={item}>{item}</option>)}
        </select>
      </div>
      <div className="capability-filter-tabs" aria-label="能力领域">
        {tabs.map((tab) => (
          <button className={`capability-filter-tab ${category === tab.id ? 'is-selected' : ''}`} key={tab.id} onClick={() => onCategoryChange(tab.id)} type="button" aria-pressed={category === tab.id}>
            {tab.name}{tab.id === 'all' && <span>{total}</span>}
          </button>
        ))}
      </div>
    </section>
  )
}
