import { ArrowRight } from 'lucide-react'
import { mapPoints } from '../../data/dashboard'

const pointColors: Record<string, string> = {
  blue: '#4a96ff',
  amber: '#ffbb43',
  mint: '#18bd86',
  red: '#ff6666',
}

export default function OpportunityMap() {
  return (
    <section className="panel opportunity-panel">
      <div className="panel-heading">
        <div>
          <h2>全球市场机会地图</h2>
          <p>发现 App、能力和区域机会的交汇点</p>
        </div>
        <button className="text-button" type="button">进入洞察 <ArrowRight size={14} /></button>
      </div>
      <div className="map-tabs">
        <button className="map-tab is-selected" type="button">机会热度</button>
        <button className="map-tab" type="button">已覆盖 App</button>
        <button className="map-tab" type="button">用户痛点</button>
      </div>
      <div className="world-map" aria-label="全球市场机会示意图">
        <svg viewBox="0 0 620 290" role="img" aria-hidden="true">
          <path className="continent" d="M90 92l33-26 45 4 25 26-13 26-36-1-25 23-30-17zM172 144l30 4 17 35-14 26-23-10-8-31zM284 80l31-18 49 7 29 22-17 25-39-2-23 22-32-11zM364 126l31-4 28 27-15 28-35-8-22-24zM422 83l48-21 62 13 24 26-19 19-55-8-27 18-33-10zM477 157l52 1 32 29-21 30-54-8-27-28z" />
          <path className="continent continent-light" d="M90 207l44-25 52 14 30 31-35 25-62-7-33-19zM278 213l45-20 61 6 45 28-37 29-74-3-38-21zM495 224l47-9 41 21-24 24-56-1-29-18z" />
          <path className="map-route" d="M130 135C220 93 284 102 350 134S468 118 506 95" />
          <path className="map-route map-route-faint" d="M171 198C259 161 337 164 431 192" />
        </svg>
        {mapPoints.map((point) => (
          <div className={`map-point map-point-${point.tone}`} key={point.label} style={{ left: `${point.x}%`, top: `${point.y}%` }}>
            <span className="map-point-core" style={{ background: pointColors[point.tone] }} />
            <span className="map-point-label">{point.label}</span>
          </div>
        ))}
      </div>
      <div className="map-legend">
        <span><i className="legend-dot high" />高</span>
        <span><i className="legend-dot medium" />中</span>
        <span><i className="legend-dot low" />低</span>
      </div>
    </section>
  )
}
