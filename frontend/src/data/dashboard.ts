export type Tone = 'blue' | 'mint' | 'violet' | 'amber'

export interface FocusItem {
  app: string
  initials: string
  color: string
  title: string
  description: string
  tag: string
  tagTone: Tone
  region: string
  time: string
}

export interface CapabilityItem {
  name: string
  value: number
  color: string
  icon: string
}

export interface AppItem {
  name: string
  category: string
  color: string
  glyph: string
}

export const focusItems: FocusItem[] = [
  {
    app: 'TikTok',
    initials: '♪',
    color: '#111827',
    title: '测试 AI 直播互动新功能，已在印尼灰度',
    description: '新增能力已进入小范围验证，关注设备侧联动表现。',
    tag: '新功能',
    tagTone: 'blue',
    region: '印尼',
    time: '今天',
  },
  {
    app: 'WhatsApp',
    initials: '◔',
    color: '#13c66a',
    title: '发布通话翻译增强功能（v2.24.20）',
    description: '语音与系统级能力的组合方式值得跟进。',
    tag: '版本更新',
    tagTone: 'mint',
    region: '全球',
    time: '昨天',
  },
  {
    app: 'CapCut',
    initials: '✦',
    color: '#090b13',
    title: '新增 AI 模板生成，支持本地离线',
    description: '视频创作场景对端侧算力和存储提出新要求。',
    tag: '新功能',
    tagTone: 'amber',
    region: '东南亚',
    time: '昨天',
  },
  {
    app: 'Samsung',
    initials: 'S',
    color: '#0d4ca3',
    title: 'One UI 7 正式发布，强化 Galaxy AI 能力',
    description: '系统级入口和设备能力组合正在持续开放。',
    tag: '版本发布',
    tagTone: 'violet',
    region: '友商',
    time: '10-08',
  },
  {
    app: 'Shopee',
    initials: 'S',
    color: '#ee4c2b',
    title: '上线 AI 商品搜索功能',
    description: '电商搜索链路出现新的智能化合作窗口。',
    tag: '新功能',
    tagTone: 'blue',
    region: '印尼',
    time: '10-07',
  },
]

export const capabilityItems: CapabilityItem[] = [
  { name: 'AI 图像理解', value: 128, color: '#7659ff', icon: '✣' },
  { name: '系统级意图识别', value: 96, color: '#3787f7', icon: '◫' },
  { name: '语音能力', value: 72, color: '#28a9e8', icon: '♩' },
  { name: '多媒体编解码', value: 64, color: '#f6a51b', icon: '◈' },
  { name: '设备信息获取', value: 52, color: '#34b9a1', icon: '▣' },
  { name: '网络优化', value: 46, color: '#28a9c2', icon: '⌁' },
  { name: '安全风控', value: 38, color: '#20ae73', icon: '◆' },
  { name: '性能调度', value: 33, color: '#7183e8', icon: '↕' },
]

export const hotApps: AppItem[] = [
  { name: 'WhatsApp', category: '社交', color: '#16c86b', glyph: '◔' },
  { name: 'TikTok', category: '社交', color: '#111827', glyph: '♪' },
  { name: 'Facebook', category: '社交', color: '#2d75ef', glyph: 'f' },
  { name: 'Instagram', category: '社交', color: '#e83f87', glyph: '◎' },
  { name: 'YouTube', category: '娱乐', color: '#f21e35', glyph: '▶' },
  { name: 'Shopee', category: '电商', color: '#f1512d', glyph: 'S' },
  { name: 'CapCut', category: '工具', color: '#111827', glyph: '✦' },
  { name: 'Google', category: '工具', color: '#fff', glyph: 'G' },
]

export const documents = [
  { name: 'TECNO AI 能力开放平台介绍', type: 'PDF', size: '2.4 MB', date: '10-10', tone: 'blue' as Tone },
  { name: 'TikTok 合作技术方案（V1.2）', type: 'PDF', size: '1.8 MB', date: '10-08', tone: 'violet' as Tone },
  { name: '印尼支付场景分析报告', type: 'PPT', size: '3.1 MB', date: '10-05', tone: 'amber' as Tone },
  { name: 'Android 16 三方适配指南', type: 'PDF', size: '1.2 MB', date: '10-03', tone: 'amber' as Tone },
]

export const mapPoints = [
  { label: 'KE 7', x: 31, y: 56, tone: 'blue' },
  { label: 'NE 9', x: 42, y: 62, tone: 'amber' },
  { label: 'IN 8', x: 62, y: 55, tone: 'blue' },
  { label: 'BN 10', x: 70, y: 42, tone: 'mint' },
  { label: 'HN 8', x: 80, y: 42, tone: 'red' },
]
