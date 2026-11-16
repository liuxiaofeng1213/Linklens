import { ArrowRight, ChevronDown } from 'lucide-react'
import { capabilityItems } from '../../data/dashboard'

export default function CapabilityPanel() {
  return (
    <section className="panel capability-panel">
      <div className="panel-heading">
        <div>
          <h2>能力使用热度</h2>
          <p>基于最近 30 天的生态分析任务</p>
        </div>
        <button className="period-select" type="button">本月 <ChevronDown size={14} /></button>
      </div>
      <div className="capability-list">
        {capabilityItems.map((item) => (
          <div className="capability-row" key={item.name}>
            <span className="capability-icon" style={{ color: item.color, background: `${item.color}16` }}>{item.icon}</span>
            <span className="capability-name">{item.name}</span>
            <span className="capability-bar"><i style={{ width: `${(item.value / 128) * 100}%`, background: item.color }} /></span>
            <span className="capability-value">{item.value}</span>
          </div>
        ))}
      </div>
      <button className="panel-footer-link" type="button">查看更多能力 <ArrowRight size={14} /></button>
    </section>
  )
}
