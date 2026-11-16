import { useCallback, useEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import type { LucideIcon } from 'lucide-react'
import { PanelLeft } from 'lucide-react'
import type { CurrentUser } from '../../api'
import BrandMark from '../BrandMark'

export interface NavItem {
  key: string
  label: string
  icon: LucideIcon
}

interface AppShellProps {
  navItems: NavItem[]
  activeKey: string
  onSelect: (key: string) => void
  expanded: boolean
  onToggleExpanded: () => void
  user: CurrentUser
  children: ReactNode
}

const SIDEBAR_KEY = 'linklens.sidebarWidth'
const DEFAULT_WIDTH = 260
const MIN_WIDTH = 200
const MAX_WIDTH = 480
const COLLAPSED_WIDTH = 60

function readStoredWidth() {
  const raw = window.localStorage.getItem(SIDEBAR_KEY)
  const value = Number(raw)
  if (!Number.isFinite(value)) return DEFAULT_WIDTH
  return Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, value))
}

function avatarGlyph(name: string) {
  const trimmed = name.trim()
  return trimmed ? trimmed.slice(0, 1) : '?'
}

export default function AppShell({
  navItems,
  activeKey,
  onSelect,
  expanded,
  onToggleExpanded,
  user,
  children,
}: AppShellProps) {
  const [width, setWidth] = useState(DEFAULT_WIDTH)
  const [dragging, setDragging] = useState(false)
  const dragRef = useRef({ startX: 0, startWidth: DEFAULT_WIDTH })

  useEffect(() => {
    setWidth(readStoredWidth())
  }, [])

  const onResizeStart = useCallback((event: { preventDefault: () => void; clientX: number }) => {
    if (!expanded) return
    event.preventDefault()
    dragRef.current = { startX: event.clientX, startWidth: width }
    setDragging(true)
  }, [expanded, width])

  useEffect(() => {
    if (!dragging) return

    const onMove = (event: globalThis.MouseEvent) => {
      const next = dragRef.current.startWidth + (event.clientX - dragRef.current.startX)
      setWidth(Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, next)))
    }

    const onUp = () => {
      setDragging(false)
      setWidth((current) => {
        window.localStorage.setItem(SIDEBAR_KEY, String(current))
        return current
      })
    }

    document.body.style.cursor = 'col-resize'
    document.body.style.userSelect = 'none'
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
    return () => {
      document.body.style.cursor = ''
      document.body.style.userSelect = ''
      window.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp)
    }
  }, [dragging])

  const sidebarWidth = expanded ? width : COLLAPSED_WIDTH

  return (
    <div
      className={`lc-app${expanded ? ' is-expanded' : ' is-collapsed'}${dragging ? ' is-resizing' : ''}`}
      style={{ '--lc-side-width': `${sidebarWidth}px` } as CSSProperties}
    >
      <aside className="lc-sidebar" aria-label="主导航">
        <div className="lc-sidebar-inner" style={{ width: expanded ? width : COLLAPSED_WIDTH }}>
          <div className="lc-sidebar-top">
            <button
              className="lc-toggle"
              type="button"
              aria-label={expanded ? '收起侧栏' : '展开侧栏'}
              aria-expanded={expanded}
              onClick={onToggleExpanded}
            >
              <PanelLeft size={18} strokeWidth={1.65} />
            </button>
            <div className="lc-brand" aria-hidden={!expanded}>
              <BrandMark />
              <span className="lc-brand-label">Linklens</span>
            </div>
          </div>

          <nav className="lc-nav">
            {navItems.map((item) => {
              const Icon = item.icon
              const active = activeKey === item.key
              return (
                <button
                  key={item.key}
                  type="button"
                  className={`lc-nav-item${active ? ' is-active' : ''}`}
                  data-nav={item.key}
                  title={item.label}
                  aria-label={item.label}
                  aria-current={active ? 'page' : undefined}
                  onClick={() => onSelect(item.key)}
                >
                  <Icon size={18} strokeWidth={1.65} className="lc-nav-icon" />
                  <span className="lc-nav-label">{item.label}</span>
                </button>
              )
            })}
          </nav>

          <div className="lc-sidebar-footer">
            <div className="lc-user" title={user.display_name}>
              <span className="lc-avatar">{avatarGlyph(user.display_name)}</span>
              <span className="lc-user-meta">
                <strong>{user.display_name}</strong>
                <small>{user.employee_no}</small>
              </span>
            </div>
          </div>
        </div>

        {expanded && (
          <div
            className="lc-sidebar-resizer"
            role="separator"
            aria-orientation="vertical"
            aria-label="调整侧栏宽度"
            aria-valuemin={MIN_WIDTH}
            aria-valuemax={MAX_WIDTH}
            aria-valuenow={Math.round(width)}
            onMouseDown={onResizeStart}
          />
        )}
      </aside>

      <div className="lc-workspace">{children}</div>
    </div>
  )
}
