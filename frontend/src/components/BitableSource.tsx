import { Alert } from 'antd'
import type { BitableReadMetadata, BitableRecordSource } from '../api/types'

export function BitableSource({ data, error }: { data: BitableReadMetadata | null; error: string | null }) {
  return (
    <div style={{ marginBottom: 16 }} aria-live="polite">
      <p className="dl-muted">
        数据来源：{data?.source_url
          ? <a href={data.source_url} target="_blank" rel="noreferrer">飞书多维表格 ↗</a>
          : '飞书多维表格'}
        {' · '}{data?.synced_at ? `最近读取 ${new Date(data.synced_at).toLocaleString()}` : '尚未成功读取'}
        {' · 页面打开时自动刷新'}
      </p>
      {error && <Alert type="error" showIcon message={error}
        description={data ? '当前保留上次成功读取的内容，暂未确认最新数据。可点击刷新重试。' : '尚未取得表格内容，可点击刷新重试。'} />}
    </div>
  )
}

export function BitableRecordSourceDetails({ record }: { record: BitableRecordSource }) {
  return (
    <section className="dl-detail-section">
      <h4>表格来源与任务</h4>
      {record.record_url && <p><a href={record.record_url} target="_blank" rel="noreferrer">打开飞书原记录 ↗</a></p>}
      {record.task_records.length ? record.task_records.map(task => (
        <p key={task.id}><a href={task.url} target="_blank" rel="noreferrer">所属任务：{task.label || task.id} ↗</a></p>
      )) : <p className="dl-detail-hint">未关联任务</p>}
    </section>
  )
}
