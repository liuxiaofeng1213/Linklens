import { useEffect, useId, useState } from 'react'
import { Check, ChevronDown, ChevronRight, CircleHelp, ListChecks, LoaderCircle, OctagonX, TriangleAlert } from 'lucide-react'
import type { AssistantMessagePart, ChatActivity } from '../../api/types'
import MarkdownMessage from './MarkdownMessage'

export default function ActivityBlock({ activities, progress = [], streaming = false }: {
  activities: ChatActivity[]
  progress?: AssistantMessagePart[]
  streaming?: boolean
}) {
  const [open, setOpen] = useState(false)
  useEffect(() => {
    if (!streaming) setOpen(false)
  }, [streaming])
  const bodyId = useId()
  const running = activities.filter((activity) => activity.status === 'running')
  const failed = activities.filter((activity) => activity.status === 'failed').length
  const latest = running[running.length - 1] ?? activities[activities.length - 1]
  const latestProgress = progress[progress.length - 1]?.text.replace(/\s+/g, ' ').trim()
  const summary = streaming && latestProgress
    ? latestProgress.slice(0, 80) + (latestProgress.length > 80 ? '…' : '')
    : latest?.label ?? '过程记录'
  if (!latest && !progress.length) return null

  return (
    <section className="lc-activity">
      <button className="lc-activity-head" type="button" aria-expanded={open} aria-controls={bodyId} onClick={() => setOpen(!open)}>
        <ListChecks size={14} aria-hidden="true" />
        <span className="lc-activity-title" role="status">
          执行过程 · {summary}{running.length > 1 ? `（${running.length} 项进行中）` : ''}
          {failed > 0 ? ` · ${failed} 项失败` : ''}
        </span>
        {open ? <ChevronDown size={14} aria-hidden="true" /> : <ChevronRight size={14} aria-hidden="true" />}
      </button>
      <div id={bodyId} hidden={!open}>
        <ul className="lc-activity-list">
          {progress.map((part) => (
            <li key={`message-${part.id}`} className="lc-activity-row">
              <div className="lc-activity-content">
                <div className="lc-activity-label">{part.phase === 'commentary' ? '进展播报' : '未分类消息'}</div>
                <MarkdownMessage text={part.text} muted />
              </div>
            </li>
          ))}
          {activities.map((activity) => {
            const Icon = activity.status === 'running' ? LoaderCircle
              : activity.status === 'completed' ? Check
              : activity.status === 'failed' ? TriangleAlert
              : activity.status === 'unknown' ? CircleHelp : OctagonX
            return (
              <li key={activity.id} className={`lc-activity-row is-${activity.status}`}>
                <Icon size={14} className="lc-activity-icon" aria-hidden="true" />
                <div className="lc-activity-content">
                  <div className="lc-activity-label">{activity.label}</div>
                  {activity.detail && activity.detail !== activity.label ? <div className="lc-activity-detail">{activity.detail}</div> : null}
                </div>
                {activity.durationMs != null ? <span className="lc-activity-duration">{(activity.durationMs / 1000).toFixed(1)} 秒</span> : null}
              </li>
            )
          })}
        </ul>
      </div>
    </section>
  )
}
