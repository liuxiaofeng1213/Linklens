import { useEffect, useMemo, useState, type ReactNode } from 'react'
import {
  BarChart3,
  Bot,
  BriefcaseBusiness,
  Handshake,
  Layers,
  Link2,
} from 'lucide-react'
import { ApiError, restoreUser, startSSO, type CurrentUser } from './api'
import AppShell, { type NavItem } from './components/layout/AppShell'
import AssistantPage from './pages/AssistantPage'
import CapabilityShelfPage from './pages/CapabilityShelfPage'
import ComingSoonPage from './pages/ComingSoonPage'
import CompetitorIntelPage from './pages/CompetitorIntelPage'
import DeeplinkPage from './pages/DeeplinkPage'

const navItems: NavItem[] = [
  { key: 'capabilities', label: '能力货架', icon: Layers },
  { key: 'deeplinks', label: 'Deeplink', icon: Link2 },
  { key: 'partners', label: '友商情报', icon: Handshake },
  { key: 'opportunities', label: '合作机会', icon: BriefcaseBusiness },
  { key: 'insights', label: '数据洞察', icon: BarChart3 },
  { key: 'assistant', label: 'AI 助手', icon: Bot },
]

const navKeys = new Set(navItems.map((item) => item.key))
const navLabelByKey = Object.fromEntries(navItems.map((item) => [item.key, item.label]))

function readLaunchState() {
  const params = new URLSearchParams(window.location.search)
  const viewParam = params.get('view') ?? ''
  const view = navKeys.has(viewParam) ? viewParam : 'assistant'
  return {
    view,
    prompt: params.get('q') ?? '',
  }
}

export default function App() {
  const launchState = useMemo(readLaunchState, [])
  const [authError, setAuthError] = useState('')
  const [user, setUser] = useState<CurrentUser | null>(null)
  const [activeKey, setActiveKey] = useState(launchState.view)
  const [assistantPrompt, setAssistantPrompt] = useState(launchState.prompt)
  const [sidebarExpanded, setSidebarExpanded] = useState(false)

  useEffect(() => {
    let cancelled = false

    restoreUser().then((me) => {
      if (!cancelled) {
        const launch = readLaunchState()
        setActiveKey(launch.view)
        setAssistantPrompt(launch.prompt)
        setUser(me)
      }
    }).catch((error: unknown) => {
      if (cancelled) return
      if (error instanceof ApiError && error.status === 401) {
        startSSO()
      } else {
        setAuthError(error instanceof Error ? error.message : '暂时无法连接服务，请重试')
      }
    })
    const onExpired = () => startSSO()
    window.addEventListener('linklens:unauthorized', onExpired)
    return () => {
      cancelled = true
      window.removeEventListener('linklens:unauthorized', onExpired)
    }
  }, [])

  const handleNavSelect = (key: string) => {
    if (sidebarExpanded && activeKey === key) {
      setSidebarExpanded(false)
      return
    }
    setActiveKey(key)
    setSidebarExpanded(true)
  }

  if (!user) {
    return (
      <div className="lc-boot">
        <p role={authError ? 'alert' : undefined}>{authError || '正在连接你的工作空间…'}</p>
        {authError && <>
          <button type="button" onClick={() => window.location.reload()}>重试</button>
          <button type="button" onClick={startSSO}>重新连接 SSO</button>
        </>}
      </div>
    )
  }

  const isAssistant = activeKey === 'assistant'

  // AssistantPage 常驻挂载，切换到其它模块时仅隐藏而不卸载，
  // 以保住进行中的会话状态与 SSE 流（切回来仍能看到之前的任务）。
  let otherContent: ReactNode = null
  if (!isAssistant) {
    otherContent = activeKey === 'capabilities'
      ? <CapabilityShelfPage />
      : activeKey === 'deeplinks'
        ? <DeeplinkPage />
        : activeKey === 'partners'
          ? <CompetitorIntelPage />
          : (
          <ComingSoonPage
            title={navLabelByKey[activeKey] ?? '功能'}
            description="该模块已预留，后续接入业务能力。可先使用左侧「AI 助手」。"
          />
        )
  }

  const content = (
    <>
      <div style={{ height: '100%', display: isAssistant ? undefined : 'none' }}>
        <AssistantPage initialPrompt={assistantPrompt} displayName={user.display_name} />
      </div>
      {otherContent}
    </>
  )

  return (
    <AppShell
      navItems={navItems}
      activeKey={activeKey}
      onSelect={handleNavSelect}
      expanded={sidebarExpanded}
      onToggleExpanded={() => setSidebarExpanded((open) => !open)}
      user={user}
    >
      {content}
    </AppShell>
  )
}
