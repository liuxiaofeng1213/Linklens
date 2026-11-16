interface ComingSoonPageProps {
  title: string
  description?: string
}

export default function ComingSoonPage({
  title,
  description = '功能建设中，敬请期待。',
}: ComingSoonPageProps) {
  return (
    <div className="lc-placeholder">
      <div className="lc-placeholder-card">
        <p className="lc-placeholder-kicker">预留模块</p>
        <h1>{title}</h1>
        <p>{description}</p>
      </div>
    </div>
  )
}
