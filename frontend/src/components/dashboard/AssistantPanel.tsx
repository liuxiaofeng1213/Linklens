import { ArrowRight, Bot, Search } from 'lucide-react'

const prompts = [
  '帮我分析 TikTok 最近的功能更新',
  '对比 TECNO 和友商在 AI 拍照方面的能力',
  '查找 Shopee 的所有支付相关 Deeplink',
  '生成一份 App 的合作机会分析报告',
]

export default function AssistantPanel() {
  return (
    <section className="panel assistant-panel">
      <div className="assistant-header">
        <div className="assistant-title"><span className="assistant-icon"><Bot size={20} /></span><h2>AI 助手</h2><span className="beta-badge">Beta</span></div>
        <button className="text-button" type="button">更多场景 <ArrowRight size={14} /></button>
      </div>
      <p className="assistant-subtitle">基于内部知识库的三方生态助手</p>
      <div className="assistant-prompts">
        {prompts.map((prompt) => <button type="button" key={prompt}><Search size={14} />{prompt}</button>)}
      </div>
    </section>
  )
}
