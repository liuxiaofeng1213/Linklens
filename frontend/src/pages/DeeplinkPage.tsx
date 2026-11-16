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
  Tooltip,
  Typography,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import {
  AppWindow,
  ArrowRight,
  Link2,
  Package,
  RefreshCw,
  Search,
  Shield,
  Sparkles,
} from 'lucide-react'
import {
  listDeeplinks,
  type Deeplink,
} from '../api'

const PAGE_SIZE = 20

const SOURCE_META: Record<NonNullable<Deeplink['source_type']>, { label: string; color: string }> = {
  verified: { label: '实机验证', color: 'green' },
  static_code: { label: '代码线索', color: 'blue' },
  static_manifest: { label: 'Manifest', color: 'default' },
}

function formatUri(item: Deeplink): string {
  if (item.uri) return item.uri
  const host = item.host ? `//${item.host}` : '//'
  return `${item.scheme}:${host}${item.path_pattern ?? ''}`
}

function depthTag(item: Deeplink) {
  if (item.analysis_depth === 'expanded') return <Tag color="geekblue">已展开参数</Tag>
  if (item.analysis_depth === 'discovered') return <Tag>已发现</Tag>
  return null
}

export default function DeeplinkPage() {
  const [page, setPage] = useState(1)

  const [keyword, setKeyword] = useState('')
  const [searchDraft, setSearchDraft] = useState('')
  const [pkg, setPkg] = useState<string | undefined>()
  const [scheme, setScheme] = useState<string | undefined>()
  const [active, setActive] = useState<Deeplink | null>(null)

  const load = useCallback((refresh: boolean) => listDeeplinks({ package: pkg, scheme, keyword, page, pageSize: PAGE_SIZE, refresh }), [pkg, scheme, keyword, page])
  const { data, loading, refreshing, error, refresh: handleRefresh } = useBitableResults(load)
  const items = data?.items ?? []
  const total = data?.total ?? 0
  const overview = data?.overview
  const apps = overview?.apps ?? []
  const totals = { deeplinks: overview?.total_deeplinks, apps: overview?.total_apps }
  const schemeOptions = (overview?.schemes ?? []).map(value => ({ label: value, value }))

  useEffect(() => {
    if (!data) return
    const lastPage = Math.max(1, Math.ceil(data.total / PAGE_SIZE))
    if (page > lastPage) setPage(lastPage)
    setActive(previous => previous ? data.items.find(item => item.id === previous.id) ?? null : null)
  }, [data, page])

  const columns: ColumnsType<Deeplink> = [
    {
      title: 'Deeplink',
      dataIndex: 'scheme',
      key: 'uri',
      width: 360,
      render: (_: unknown, item) => {
        const guess = item.inferred_destination ?? item.target_action
        return (
          <div className="dl-uri-cell">
            <Typography.Text code copyable={{ text: formatUri(item) }} className="dl-uri">
              {formatUri(item)}
            </Typography.Text>
            {guess ? (
              <span className="dl-guess" title={guess}>
                <Sparkles size={12} strokeWidth={2} />
                <span className="dl-guess-tag">AI 推测</span>
                <span className="dl-guess-text">{guess}</span>
              </span>
            ) : null}
          </div>
        )
      },
    },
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
      title: '接收组件',
      dataIndex: 'component',
      key: 'component',
      width: 240,
      ellipsis: true,
      render: (value: string | null) =>
        value ? (
          <Tooltip title={value}>
            <span className="dl-mono">{value.split('.').pop()}</span>
          </Tooltip>
        ) : (
          <span className="dl-muted">—</span>
        ),
    },
    {
      title: '导出',
      dataIndex: 'exported',
      key: 'exported',
      width: 100,
      render: (value: boolean | null) =>
        value === null ? (
          <Tag>未知</Tag>
        ) : value ? (
          <Tag color="green">exported</Tag>
        ) : (
          <Tag color="red">internal</Tag>
        ),
    },
    {
      title: '证据 / 深度',
      key: 'evidence',
      width: 220,
      render: (_: unknown, item) => {
        const meta = (item.source_type ? SOURCE_META[item.source_type] : undefined) ?? { label: '未知', color: 'default' }
        return (
          <div className="dl-tag-row">
            <Tag color={meta.color}>{meta.label}</Tag>
            {item.confidence === 'confirmed' && <Tag color="cyan">已确认</Tag>}
            {item.confidence === 'inferred' && <Tag color="orange">推测</Tag>}
            {depthTag(item)}
          </div>
        )
      },
    },
    {
      title: '参数',
      key: 'params',
      width: 72,
      align: 'center',
      render: (_: unknown, item) =>
        item.params?.length ? (
          <span className="dl-param-count">{item.params.length}</span>
        ) : (
          <span className="dl-muted">—</span>
        ),
    },
  ]

  const handleFilterChange = (apply: () => void) => {
    setPage(1)
    apply()
  }

  const hasFilters = Boolean(keyword || pkg || scheme)

  return (
    <div className="dl-page">
      <header className="dl-intro">
        <div className="dl-intro-copy">
          <div className="dl-breadcrumb">
            <span>工作台</span>
            <ArrowRight size={12} strokeWidth={2} />
            <strong>Deeplink 库</strong>
          </div>
          <h1>Deeplink 库</h1>
          <p>展示飞书结果表中的 Deeplink 入口，按 App 查询分析深度与参数；不同任务的记录分别保留。</p>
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
            <Link2 size={20} strokeWidth={1.75} />
          </span>
          <div className="dl-stat-body">
            <strong>{totals.deeplinks ?? '—'}</strong>
            <span>已收集 Deeplink</span>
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
      </section>

      <section className="dl-panel">
        <div className="dl-toolbar">
          <label className="dl-search">
            <Search size={16} strokeWidth={1.75} />
            <Input
              allowClear
              variant="borderless"
              value={searchDraft}
              placeholder="搜索 scheme / host / path / 组件 / App"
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
                label: `${app.app_label ?? app.package_name}（${app.deeplink_count}）`,
                value: app.package_name,
              }))}
            />
            <Select
              allowClear
              placeholder="按 scheme 筛选"
              className="dl-select dl-select-scheme"
              value={scheme}
              suffixIcon={<Link2 size={14} />}
              onChange={(value) => handleFilterChange(() => setScheme(value))}
              options={schemeOptions}
            />
          </div>
        </div>

        <div className="dl-table-meta">
          <span>
            {hasFilters ? '筛选结果' : '全部 Deeplink'}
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
                setScheme(undefined)
                setPage(1)
              }}
            >
              清除筛选
            </button>
          )}
        </div>

        <Table<Deeplink>
          className="dl-table"
          rowKey="id"
          columns={columns}
          dataSource={items}
          scroll={{ x: 1212 }}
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
                        <h3>没有匹配的 Deeplink</h3>
                        <p>试试调整关键词或清除筛选条件</p>
                      </>
                    ) : (
                      <>
                        <h3>还没有收集到 Deeplink</h3>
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
              <span className="dl-drawer-kicker">Deeplink 详情</span>
              <Typography.Text code copyable={{ text: formatUri(active) }} className="dl-uri">
                {formatUri(active)}
              </Typography.Text>
            </div>
          ) : (
            ''
          )
        }
      >
        {active && (
          <div className="dl-detail">
            <BitableRecordSourceDetails record={active} />
            <section className="dl-detail-section dl-guess-section">
              <h4>
                <Sparkles size={14} strokeWidth={2} /> AI 推测跳转界面
              </h4>
              <p className="dl-guess-dest">
                {active.inferred_destination ?? active.target_action ?? '暂无推测'}
              </p>
              <p className="dl-guess-note">
                展示表格中的推测说明，仅供参考；是否经过验证请结合证据类型判断。
              </p>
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
                  <dt>接收组件</dt>
                  <dd className="dl-mono">{active.component ?? '—'}</dd>
                </div>
                {active.target_action && (
                  <div>
                    <dt>目标动作</dt>
                    <dd>{active.target_action}</dd>
                  </div>
                )}
                {active.permission && (
                  <div>
                    <dt>
                      <Shield size={12} /> 权限
                    </dt>
                    <dd className="dl-mono">{active.permission}</dd>
                  </div>
                )}
              </dl>
            </section>

            <section className="dl-detail-section">
              <h4>证据与状态</h4>
              <p className="dl-detail-hint">入口匹配规则不一定是可直接调用的链接；静态声明已确认不代表实机跳转成功。</p>
              <div className="dl-tag-row">
                <Tag color={((active.source_type ? SOURCE_META[active.source_type] : undefined) ?? { color: 'default' }).color}>
                  {((active.source_type ? SOURCE_META[active.source_type] : undefined) ?? { label: '未知' }).label}
                </Tag>
                {active.confidence === 'confirmed' && <Tag color="cyan">已确认</Tag>}
                {active.confidence === 'inferred' && <Tag color="orange">推测</Tag>}
                {depthTag(active)}
                {active.exported === true && <Tag color="green">exported</Tag>}
                {active.exported === false && <Tag color="red">internal</Tag>}
                {active.enabled === false && <Tag>disabled</Tag>}
                {active.permission && <Tag color="gold">需权限</Tag>}
              </div>
            </section>

            <section className="dl-detail-section">
              <h4>参数{active.params?.length ? `（${active.params.length}）` : ''}</h4>
              {active.params?.length ? (
                <Table
                  size="small"
                  className="dl-param-table"
                  rowKey={(row) => row.name}
                  pagination={false}
                  columns={[
                    { title: '名称', dataIndex: 'name', key: 'name', render: (v: string) => <code>{v}</code> },
                    {
                      title: '必选',
                      dataIndex: 'required',
                      key: 'required',
                      width: 72,
                      render: (value: boolean | null) =>
                        value === null || value === undefined ? '—' : value ? '是' : '否',
                    },
                    { title: '含义', dataIndex: 'meaning', key: 'meaning' },
                    { title: '证据', dataIndex: 'evidence', key: 'evidence' },
                  ]}
                  dataSource={active.params}
                />
              ) : (
                <p className="dl-detail-hint">已发现入口，参数尚未展开</p>
              )}
            </section>

            {active.note && (
              <section className="dl-detail-section">
                <h4>备注</h4>
                <p className="dl-detail-note">{active.note}</p>
              </section>
            )}

            {active.intent_conditions && active.intent_conditions.length > 0 && (
              <section className="dl-detail-section">
                <h4>Intent 匹配条件</h4>
                <pre className="dl-json">{JSON.stringify(active.intent_conditions, null, 2)}</pre>
              </section>
            )}
          </div>
        )}
      </Drawer>
    </div>
  )
}
