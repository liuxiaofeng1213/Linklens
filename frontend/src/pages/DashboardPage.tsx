import {
  ArrowRight,
  BarChart3,
  Boxes,
  FileSearch,
  Handshake,
  Layers3,
  Link2,
} from 'lucide-react'
import HeroBanner from '../components/dashboard/HeroBanner'
import QuickAccessCard from '../components/dashboard/QuickAccessCard'
import FocusPanel from '../components/dashboard/FocusPanel'
import CapabilityPanel from '../components/dashboard/CapabilityPanel'
import OpportunityMap from '../components/dashboard/OpportunityMap'
import HotAppsPanel from '../components/dashboard/HotAppsPanel'
import DocumentsPanel from '../components/dashboard/DocumentsPanel'
import AssistantPanel from '../components/dashboard/AssistantPanel'

const quickCards = [
  { title: '能力货架', subtitle: '探索 TECNO OS 的开放能力', tags: ['AI', '多媒体', '影像', '性能', '通信', '安全'], tone: 'blue' as const, icon: Layers3 },
  { title: 'App 生态', subtitle: '已分析的三方 App 全景', tags: ['场景', '用户旅程', '痛点', '合作状态'], tone: 'mint' as const, icon: Boxes },
  { title: 'Deeplink 库', subtitle: '海量 Deeplink 一键查询', tags: ['Scheme', 'Host', 'Path', '参数'], tone: 'violet' as const, icon: Link2 },
  { title: '友商情报', subtitle: '跟踪友商动态，发现机会', tags: ['产品动态', '功能对比', '合作案例'], tone: 'amber' as const, icon: Handshake },
]

export default function DashboardPage() {
  return (
    <div className="dashboard-page">
      <div className="page-intro">
        <div>
          <div className="breadcrumb"><span>工作台</span><ArrowRight size={13} /><strong>首页</strong></div>
          <h1>早上好，张三 <span>👋</span></h1>
          <p>这里是今天的生态情报和合作机会。</p>
        </div>
        <button className="primary-action" type="button"><FileSearch size={17} /> 新建分析任务</button>
      </div>

      <div className="dashboard-body">
        <div className="dashboard-main">
          <HeroBanner />
          <div className="quick-card-grid">
            {quickCards.map((card) => <QuickAccessCard key={card.title} {...card} />)}
          </div>
          <FocusPanel />
          <HotAppsPanel />
        </div>
        <aside className="dashboard-rail">
          <CapabilityPanel />
          <OpportunityMap />
          <DocumentsPanel />
          <AssistantPanel />
        </aside>
      </div>

      <div className="footer-note"><BarChart3 size={14} /> 数据更新时间：2026-09-10 09:30 · 当前为首屏体验版</div>
    </div>
  )
}
