import { ArrowRight, ChevronRight } from 'lucide-react'
import { focusItems } from '../../data/dashboard'

const tabs = ['App 动态', '友商动态', '合作机会', '待办事项']

export default function FocusPanel() {
  return (
    <section className="panel focus-panel">
      <div className="panel-heading">
        <div>
          <h2>重点关注</h2>
          <p>值得今天打开和跟进的生态变化</p>
        </div>
        <button className="text-button" type="button">查看更多 <ArrowRight size={14} /></button>
      </div>
      <div className="tab-row">
        {tabs.map((tab, index) => (
          <button className={`filter-tab ${index === 0 ? 'is-selected' : ''}`} key={tab} type="button">
            {tab}
            {tab === '合作机会' && <span className="tab-count tab-count-amber">8</span>}
            {tab === '待办事项' && <span className="tab-count tab-count-red">6</span>}
          </button>
        ))}
      </div>
      <div className="focus-list">
        {focusItems.map((item) => (
          <button className="focus-row" key={`${item.app}-${item.title}`} type="button">
            <span className="app-badge" style={{ background: item.color }}>{item.initials}</span>
            <span className="focus-copy">
              <strong>{item.app}</strong>
              <span>{item.title}</span>
            </span>
            <span className={`status-pill pill-${item.tagTone}`}>{item.tag}</span>
            <span className="region-pill">{item.region}</span>
            <time>{item.time}</time>
            <ChevronRight size={15} className="row-chevron" />
          </button>
        ))}
      </div>
    </section>
  )
}
