import type { CapabilityRecord } from '../api/capabilities'

export type CapabilityTone = 'blue' | 'violet' | 'mint' | 'amber' | 'cyan'

export interface Capability extends CapabilityRecord {
  tone: CapabilityTone
  icon: 'island' | 'suggestion' | 'video' | 'image' | 'device' | 'network'
}

export interface CapabilityCategory {
  id: string
  name: string
  tone: CapabilityTone
  capabilities: Capability[]
}

// 仅定义领域的展示样式；领域列表和能力内容均来自飞书记录。
const domainStyles: Record<string, Pick<Capability, 'tone' | 'icon'>> = {
  原子化: { tone: 'blue', icon: 'island' },
  移动互联: { tone: 'cyan', icon: 'network' },
  多媒体: { tone: 'amber', icon: 'video' },
  影像: { tone: 'mint', icon: 'image' },
  AI: { tone: 'violet', icon: 'suggestion' },
}

export function buildCapabilityCategories(items: CapabilityRecord[]): CapabilityCategory[] {
  const categories = new Map<string, CapabilityCategory>()
  for (const item of items) {
    const style = Object.prototype.hasOwnProperty.call(domainStyles, item.domain)
      ? domainStyles[item.domain]
      : { tone: 'blue' as const, icon: 'device' as const }
    let category = categories.get(item.domain)
    if (!category) {
      category = { id: `domain:${item.domain}`, name: item.domain, tone: style.tone, capabilities: [] }
      categories.set(item.domain, category)
    }
    category.capabilities.push({ ...item, ...style })
  }
  return [...categories.values()]
}

export function formatCapabilityTime(value: string | null, includeTime = false): string {
  if (!value) return '待补充'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '待补充'
  return new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric', month: '2-digit', day: '2-digit',
    ...(includeTime ? { hour: '2-digit', minute: '2-digit', second: '2-digit' } as const : {}),
  }).format(date)
}
