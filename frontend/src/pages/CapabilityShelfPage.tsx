import { useEffect, useMemo, useState } from 'react'
import { Alert, Spin } from 'antd'
import { ArrowUpRight, BookOpen, CheckCircle2, Layers3, RefreshCw, Search, Shapes } from 'lucide-react'
import { listCapabilities, type CapabilityListResponse } from '../api'
import CapabilityCategorySection from '../components/capabilities/CapabilityCategorySection'
import CapabilityFilters from '../components/capabilities/CapabilityFilters'
import { buildCapabilityCategories, formatCapabilityTime } from '../data/capabilities'
import './CapabilityShelfPage.css'

export default function CapabilityShelfPage() {
  const [data, setData] = useState<CapabilityListResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [refreshVersion, setRefreshVersion] = useState(0)
  const [query, setQuery] = useState('')
  const [category, setCategory] = useState('all')
  const [status, setStatus] = useState('all')

  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    setError(null)
    void listCapabilities({ refresh: refreshVersion > 0, signal: controller.signal })
      .then((result) => {
        if (!controller.signal.aborted) setData(result)
      })
      .catch((reason: unknown) => {
        if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : '能力列表加载失败，请重试')
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })
    return () => controller.abort()
  }, [refreshVersion])

  const categories = useMemo(() => buildCapabilityCategories(data?.items ?? []), [data])
  const statuses = useMemo(() => [...new Set((data?.items ?? []).map((item) => item.status ?? '状态待补充'))], [data])
  // 更新后原领域或状态可能被移除，自动退回全部，避免留在无效筛选上。
  const activeCategory = categories.some((item) => item.id === category) ? category : 'all'
  const activeStatus = statuses.includes(status) ? status : 'all'
  const filteredCategories = useMemo(() => {
    const keyword = query.trim().toLowerCase()
    return categories
      .filter((item) => activeCategory === 'all' || item.id === activeCategory)
      .map((item) => ({
        ...item,
        capabilities: item.capabilities.filter((capability) => (
          (activeStatus === 'all' || (capability.status ?? '状态待补充') === activeStatus)
          && [capability.name, capability.alias, capability.description, capability.domain, capability.scenarios, ...capability.owners]
            .join(' ').toLowerCase().includes(keyword)
        )),
      }))
      .filter((item) => item.capabilities.length > 0)
  }, [categories, activeCategory, activeStatus, query])
  const resultCount = filteredCategories.reduce((sum, item) => sum + item.capabilities.length, 0)
  const resetFilters = () => { setQuery(''); setCategory('all'); setStatus('all') }
  const refresh = () => setRefreshVersion((value) => value + 1)
  const stats = [
    { label: '能力总数', value: data?.total, Icon: Layers3 },
    { label: '已开放', value: data?.items.filter((item) => item.status === '已开放').length, Icon: CheckCircle2 },
    { label: '能力领域', value: data ? categories.length : undefined, Icon: Shapes },
    { label: '已提供文档', value: data?.items.filter((item) => item.document_url).length, Icon: BookOpen },
  ]

  return (
    <div className="capability-page" aria-busy={loading}>
      <header className="capability-page-intro">
        <div><span className="capability-eyebrow">能力中心 / 能力货架</span><h1>发现可合作的能力</h1><p>按领域和场景浏览能力，查看负责人及相关文档。</p></div>
        <div className="capability-page-actions">
          {data && <a href={data.source_url} target="_blank" rel="noopener noreferrer">飞书能力总表 <ArrowUpRight size={15} /></a>}
          <button type="button" onClick={refresh} disabled={loading}><RefreshCw size={15} className={loading ? 'capability-spinning' : ''} />{loading ? '读取中' : '刷新数据'}</button>
        </div>
      </header>
      {error && <Alert type="error" showIcon message={error} description={data ? '当前保留的是上次成功读取的内容。' : '尚未加载能力数据。'} action={<button className="capability-retry" type="button" onClick={refresh} disabled={loading}>重试</button>} />}
      <section className="capability-stat-strip" aria-label="能力概览">
        {stats.map(({ label, value, Icon }) => <div className="capability-stat-item" key={label}><Icon size={21} /><div><strong>{value ?? '—'}</strong><span>{label}</span></div></div>)}
      </section>
      <CapabilityFilters query={query} category={activeCategory} status={activeStatus} categories={categories} statuses={statuses} total={data?.total ?? 0} onQueryChange={setQuery} onCategoryChange={setCategory} onStatusChange={setStatus} />
      <div className="capability-content-head"><h2>能力目录</h2><span>{data ? `${resultCount} 项结果` : '等待数据'}</span></div>
      {loading && !data ? <div className="capability-empty" role="status"><Spin /><p>正在读取飞书能力表…</p></div> : (
        <>
          <div className="capability-category-list">{filteredCategories.map((item) => <CapabilityCategorySection category={item} capabilities={item.capabilities} key={item.id} />)}</div>
          {data && resultCount === 0 && <div className="capability-empty"><Search size={28} /><h3>{data.total === 0 ? '能力表暂无可展示内容' : '暂未找到匹配能力'}</h3><p>{data.total === 0 ? '请在飞书能力索引表补充能力名称和内容后刷新。' : '试试其他关键词，或清除筛选条件。'}</p>{data.total > 0 && <button type="button" onClick={resetFilters}>清除筛选</button>}</div>}
        </>
      )}
      <footer className="capability-page-note">数据来自飞书能力总表{data ? ` · 读取于 ${formatCapabilityTime(data.synced_at, true)}` : ''} · 接入前请以相关文档为准</footer>
    </div>
  )
}
