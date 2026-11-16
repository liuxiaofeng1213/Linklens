import { ArrowRight } from 'lucide-react'
import { hotApps } from '../../data/dashboard'

const categories = ['全部', '社交', '娱乐', '工具', '支付', '电商']

export default function HotAppsPanel() {
  return (
    <section className="panel hot-apps-panel">
      <div className="panel-heading">
        <div>
          <h2>热门 App</h2>
          <p>生态分析和 Deeplink 资料库中的高频对象</p>
        </div>
        <button className="text-button" type="button">查看更多 <ArrowRight size={14} /></button>
      </div>
      <div className="tab-row app-category-tabs">
        {categories.map((category, index) => <button className={`filter-tab ${index === 0 ? 'is-selected' : ''}`} type="button" key={category}>{category}</button>)}
      </div>
      <div className="hot-app-list">
        {hotApps.map((app) => (
          <button className="hot-app" type="button" key={app.name}>
            <span className="hot-app-icon" style={{ background: app.color, color: app.color === '#fff' ? '#4285f4' : '#fff' }}>{app.glyph}</span>
            <span>{app.name}</span>
          </button>
        ))}
        <button className="hot-app more-app" type="button"><span className="hot-app-icon">•••</span><span>更多</span></button>
      </div>
    </section>
  )
}
