import { useCallback, useEffect, useState } from 'react'
import { useBitableResults } from '../hooks/useBitableResults'
import { BitableSource, BitableRecordSourceDetails } from '../components/BitableSource'
import {
  Drawer,
  Empty,
  Input,
  Select,
  Table,
  Tag,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import {
  AppWindow,
  ArrowRight,
  Handshake,
  Package,
  RefreshCw,
  Search,
  Sparkles,
} from 'lucide-react'
import {
  listCompetitorIntel,
  type CompetitorIntel,
} from '../api'

const PAGE_SIZE = 20

const SOURCE_META: Record<
  NonNullable<CompetitorIntel['source_type']>,
  { label: string; color: string }
> = {
  verified: { label: '已验证', color: 'green' },
  static_code: { label: '代码线索', color: 'blue' },
  public_info: { label: '公开资料', color: 'default' },
}

const STATUS_META: Record<string, { label: string; color: string }> = {
  rumored: { label: '传闻', color: 'default' },
  in_progress: { label: '合作中', color: 'blue' },
  integrated: { label: '已接入', color: 'green' },
  launched: { label: '已上线', color: 'cyan' },
  deprecated: { label: '已下线', color: 'red' },
}

function statusTag(status: string | null) {
  if (!status) return <span className="dl-muted">—</span>
  const meta = STATUS_META[status]
  return <Tag color={meta?.color}>{meta?.label ?? status}</Tag>
}

export default function CompetitorIntelPage() {
  const [page, setPage] = useState(1)

  const [keyword, setKeyword] = useState('')
  const [searchDraft, setSearchDraft] = useState('')
  const [pkg, setPkg] = useState<string | undefined>()
  const [vendor, setVendor] = useState<string | undefined>()
  const [capability, setCapability] = useState<string | undefined>()
  const [active, setActive] = useState<CompetitorIntel | null>(null)

  const load = useCallback((refresh: boolean) => listCompetitorIntel({ package: pkg, vendor, capability, keyword, page, pageSize: PAGE_SIZE, refresh }), [pkg, vendor, capability, keyword, page])
  const { data, loading, refreshing, error, refresh: handleRefresh } = useBitableResults(load)
  const items = data?.items ?? []
  const total = data?.total ?? 0
  const overview = data?.overview
  const apps = overview?.apps ?? []
  const totals = { intel: overview?.total_intel, apps: overview?.total_apps, vendors: overview?.total_vendors }
  const vendorOptions = (overview?.vendors ?? []).map(value => ({ label: value, value }))
  const capabilityOptions = (overview?.capabilities ?? []).map(value => ({ label: value, value }))

  useEffect(() => {
    if (!data) return
    const lastPage = Math.max(1, Math.ceil(data.total / PAGE_SIZE))
    if (page > lastPage) setPage(lastPage)
    setActive(previous => previous ? data.items.find(item => item.id === previous.id) ?? null : null)
  }, [data, page])

  const columns: ColumnsType<CompetitorIntel> = [
    {
      title: 'App',
      dataIndex: 'package_name',
      key: 'app',
      width: 220,
      render: (_: unknown, item) => (
        <div className="dl-app-cell">
          <span className="dl-app-label">{item.app_label ?? '—'}</span>
          <span className="dl-app-pkg">{item.package_name}</span>
        </div>
      ),
    },
    {
      title: '友商 / OEM',
      dataIndex: 'vendor',
      key: 'vendor',
      width: 140,
      render: (value: string) => value || <span className="dl-muted">—</span>,
    },
    {
      title: '合作能力',
      dataIndex: 'capability',
      key: 'capability',
      width: 400,
      render: (_: unknown, item) => (
        <div className="dl-uri-cell">
          <span className="dl-app-label">{item.capability || '—'}</span>
          {item.description ? (
            <span className="dl-guess-text" title={item.description}>
              {item.description}
            </span>
          ) : null}
        </div>
      ),
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 100,
      render: (value: string | null) => statusTag(value),
    },
    {
      title: '证据 / 来源',
      key: 'evidence',
      width: 200,
      render: (_: unknown, item) => {
        const meta = (item.source_type ? SOURCE_META[item.source_type] : undefined) ?? { label: '未知', color: 'default' }
        return (
          <div className="dl-tag-row">
            <Tag color={meta.color}>{meta.label}</Tag>
            {item.confidence === 'confirmed' && <Tag color="cyan">已确认</Tag>}
            {item.confidence === 'inferred' && <Tag color="orange">推测</Tag>}
          </div>
        )
      },
    },
  ]

  const handleFilterChange = (apply: () => void) => {
    setPage(1)
    apply()
  }

  const hasFilters = Boolean(keyword || pkg || vendor || capability)

  return (
    <div className="dl-page">
      <header className="dl-intro">
        <div className="dl-intro-copy">
          <div className="dl-breadcrumb">
            <span>工作台</span>
            <ArrowRight size={12} strokeWidth={2} />
            <strong>友商情报</strong>
          </div>
          <h1>友商情报</h1>
          <p>展示飞书结果表中的友商 / OEM 情报，按 App 与能力查询，并保留证据和所属任务。</p>
        </div>
        <button
          className="dl-refresh"
          type="button"
          disabled={refreshing || loading}
          onClick={() => void handleRefresh()}
        >
          <RefreshCw size={15} className={refreshing ? 'is-spinning' : undefined} />
          刷新
        </button>
      </header>

      <BitableSource data={data} error={error} />

      <section className="dl-stats" aria-label="概览统计">
        <article className="dl-stat">
          <span className="dl-stat-icon tone-violet">
            <Handshake size={20} strokeWidth={1.75} />
          </span>
          <div className="dl-stat-body">
            <strong>{totals.intel ?? '—'}</strong>
            <span>已收集情报</span>
            <em>来自调研 / 逆向任务</em>
          </div>
        </article>
        <article className="dl-stat">
          <span className="dl-stat-icon tone-blue">
            <AppWindow size={20} strokeWidth={1.75} />
          </span>
          <div className="dl-stat-body">
            <strong>{totals.apps ?? '—'}</strong>
            <span>覆盖 App</span>
            <em>按包名归集</em>
          </div>
        </article>
        <article className="dl-stat">
          <span className="dl-stat-icon tone-amber">
            <Sparkles size={20} strokeWidth={1.75} />
          </span>
          <div className="dl-stat-body">
            <strong>{totals.vendors ?? '—'}</strong>
            <span>覆盖友商</span>
            <em>OEM / 厂商</em>
          </div>
        </article>
      </section>

      <section className="dl-panel">
        <div className="dl-toolbar">
          <label className="dl-search">
            <Search size={16} strokeWidth={1.75} />
            <Input
              allowClear
              variant="borderless"
              value={searchDraft}
              placeholder="搜索 App / 友商 / 能力 / 描述"
              onChange={(event) => {
                const next = event.target.value
                setSearchDraft(next)
                if (!next) handleFilterChange(() => setKeyword(''))
              }}
              onPressEnter={() => handleFilterChange(() => setKeyword(searchDraft.trim()))}
            />
          </label>
          <div className="dl-filters">
            <Select
              allowClear
              showSearch
              placeholder="按 App 筛选"
              className="dl-select dl-select-app"
              value={pkg}
              optionFilterProp="label"
              suffixIcon={<Package size={14} />}
              onChange={(value) => handleFilterChange(() => setPkg(value))}
              options={apps.map((app) => ({
                label: `${app.app_label ?? app.package_name}（${app.intel_count}）`,
                value: app.package_name,
              }))}
            />
            <Select
              allowClear
              showSearch
              placeholder="按友商筛选"
              className="dl-select dl-select-scheme"
              value={vendor}
              suffixIcon={<Handshake size={14} />}
              onChange={(value) => handleFilterChange(() => setVendor(value))}
              options={vendorOptions}
            />
            <Select
              allowClear
              showSearch
              placeholder="按能力筛选"
              className="dl-select dl-select-scheme"
              value={capability}
              onChange={(value) => handleFilterChange(() => setCapability(value))}
              options={capabilityOptions}
            />
          </div>
        </div>

        <div className="dl-table-meta">
          <span>
            {hasFilters ? '筛选结果' : '全部情报'}
            <strong>{total}</strong>
          </span>
          {hasFilters && (
            <button
              type="button"
              className="dl-clear-filters"
              onClick={() => {
                setSearchDraft('')
                setKeyword('')
                setPkg(undefined)
                setVendor(undefined)
                setCapability(undefined)
                setPage(1)
              }}
            >
              清除筛选
            </button>
          )}
        </div>

        <Table<CompetitorIntel>
          className="dl-table"
          rowKey="id"
          columns={columns}
          dataSource={items}
          scroll={{ x: 1060 }}
          loading={loading}
          onRow={(record) => ({
            onClick: () => setActive(record),
            className: active?.id === record.id ? 'is-active-row' : undefined,
          })}
          locale={{
            emptyText: loading ? '正在读取飞书结果表…' : error ? <p className="dl-muted">暂未取得结果</p> : (
              <div className="dl-empty">
                <Empty
                  image={Empty.PRESENTED_IMAGE_SIMPLE}
                  description={
                    hasFilters ? (
                      <>
                        <h3>没有匹配的友商情报</h3>
                        <p>试试调整关键词或清除筛选条件</p>
                      </>
                    ) : (
                      <>
                        <h3>还没有收集到友商情报</h3>
                        <p>研究任务写入飞书结果表后，结果会自动出现在这里</p>
                      </>
                    )
                  }
                />
              </div>
            ),
          }}
          pagination={{
            current: page,
            pageSize: PAGE_SIZE,
            total,
            showSizeChanger: false,
            showTotal: (count) => `共 ${count} 条`,
            onChange: setPage,
          }}
        />
      </section>

      <Drawer
        className="dl-drawer"
        width={560}
        open={active !== null}
        onClose={() => setActive(null)}
        title={
          active ? (
            <div className="dl-drawer-title">
              <span className="dl-drawer-kicker">友商情报详情</span>
              <strong>
                {active.app_label ?? active.package_name}
                {active.vendor ? ` · ${active.vendor}` : ''}
                {active.capability ? ` · ${active.capability}` : ''}
              </strong>
            </div>
          ) : (
            ''
          )
        }
      >
        {active && (
          <div className="dl-detail">
            <BitableRecordSourceDetails record={active} />
            <section className="dl-detail-section">
              <h4>合作内容</h4>
              <p className="dl-detail-note">{active.description ?? '暂无描述'}</p>
            </section>

            <section className="dl-detail-section">
              <h4>基本信息</h4>
              <dl className="dl-detail-grid">
                <div>
                  <dt>App</dt>
                  <dd>
                    {active.app_label ? `${active.app_label} · ` : ''}
                    <span className="dl-mono">{active.package_name}</span>
                  </dd>
                </div>
                <div>
                  <dt>友商 / OEM</dt>
                  <dd>{active.vendor || '—'}</dd>
                </div>
                <div>
                  <dt>合作能力</dt>
                  <dd>{active.capability || '—'}</dd>
                </div>
                <div>
                  <dt>状态</dt>
                  <dd>{statusTag(active.status)}</dd>
                </div>
              </dl>
            </section>

            <section className="dl-detail-section">
              <h4>证据与来源</h4>
              <div className="dl-tag-row">
                <Tag color={((active.source_type ? SOURCE_META[active.source_type] : undefined) ?? { label: '未知', color: 'default' }).color}>
                  {((active.source_type ? SOURCE_META[active.source_type] : undefined) ?? { label: '未知', color: 'default' }).label}
                </Tag>
                {active.confidence === 'confirmed' && <Tag color="cyan">已确认</Tag>}
                {active.confidence === 'inferred' && <Tag color="orange">推测</Tag>}
              </div>
              {active.source_url ? (
                <p className="dl-detail-note" style={{ marginTop: 12 }}>
                  <a href={active.source_url} target="_blank" rel="noreferrer">
                    {active.source_url}
                  </a>
                </p>
              ) : (
                <p className="dl-detail-hint" style={{ marginTop: 12 }}>
                  暂无证据链接
                </p>
              )}
            </section>

            {active.note && (
              <section className="dl-detail-section">
                <h4>备注</h4>
                <p className="dl-detail-note">{active.note}</p>
              </section>
            )}
          </div>
        )}
      </Drawer>
    </div>
  )
}
