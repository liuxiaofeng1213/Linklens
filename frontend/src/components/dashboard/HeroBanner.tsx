import { useEffect, useState } from 'react'
import { ArrowRight, Sparkles } from 'lucide-react'
import { listDeeplinkApps } from '../../api'

export default function HeroBanner() {
  const [deeplinkCount, setDeeplinkCount] = useState<number | null>(null)

  useEffect(() => {
    let cancelled = false
    listDeeplinkApps()
      .then((res) => {
        if (!cancelled) setDeeplinkCount(res.total_deeplinks)
      })
      .catch(() => {
        // 统计失败时回退到占位展示。
      })
    return () => {
      cancelled = true
    }
  }, [])

  const stats: [string, string][] = [
    ['286', '已分析 App'],
    [deeplinkCount === null ? '—' : deeplinkCount.toLocaleString(), '已识别 Deeplink'],
    ['568', '沉淀文档'],
    ['27', '进行中机会'],
  ]

  return (
    <section className="hero-banner">
      <div className="chip">
        <Sparkles size={14} />
        Linklens intelligence workspace
      </div>
      <h1>
        <span className="ln"><span>让全球新兴市场的用户</span></span>
        <span className="ln"><span>享受更智能的生活</span></span>
      </h1>
      <p className="hero-blurb">Open Capabilities · Co-create a Better Tomorrow.</p>
      <button className="hero-cta" type="button">
        开始一次可行性分析 <ArrowRight size={15} />
      </button>
      <div className="hero-aside">
        <div className="hero-motto">“ Think Global<br />Act Local<br />Create Together ”</div>
        <div className="hero-line" />
      </div>
      <div className="hero-stats">
        {stats.map(([value, label]) => (
          <div className="hero-stat" key={label}>
            <strong>{value}</strong>
            <span>{label}</span>
          </div>
        ))}
      </div>
    </section>
  )
}
