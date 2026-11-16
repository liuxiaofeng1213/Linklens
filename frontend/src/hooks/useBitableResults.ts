import { useCallback, useEffect, useRef, useState } from 'react'

// 每次筛选独立管理请求；旧筛选的迟到响应不会覆盖当前结果。
export function useBitableResults<T>(load: (refresh: boolean) => Promise<T>) {
  const [data, setData] = useState<T | null>(null)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const refreshRef = useRef<() => Promise<void>>(async () => {})

  useEffect(() => {
    let disposed = false
    let busy = false
    let timer: ReturnType<typeof setTimeout> | undefined
    setData(null)
    setError(null)
    setLoading(true)
    setRefreshing(false)

    const schedule = () => {
      timer = setTimeout(() => {
        if (document.visibilityState === 'visible') void run()
        else schedule()
      }, 10_000)
    }
    const run = async (force = false) => {
      if (busy || disposed) return
      busy = true
      clearTimeout(timer)
      if (force) setRefreshing(true)
      try {
        const next = await load(force)
        if (!disposed) {
          setData(next)
          setError(null)
        }
      } catch (cause) {
        if (!disposed) setError(cause instanceof Error ? cause.message : '读取飞书结果表失败')
      } finally {
        busy = false
        if (!disposed) {
          setLoading(false)
          setRefreshing(false)
          schedule()
        }
      }
    }
    const onVisible = () => {
      if (document.visibilityState === 'visible') void run()
    }
    refreshRef.current = () => run(true)
    void run()
    document.addEventListener('visibilitychange', onVisible)
    return () => {
      disposed = true
      clearTimeout(timer)
      document.removeEventListener('visibilitychange', onVisible)
    }
  }, [load])

  const refresh = useCallback(() => refreshRef.current(), [])
  return { data, loading, refreshing, error, refresh }
}
