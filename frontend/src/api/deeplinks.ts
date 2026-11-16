import { apiRequest } from './client'
import type { DeeplinkAppsResponse, DeeplinkListResponse } from './types'

export interface ListDeeplinksParams {
  package?: string
  scheme?: string
  keyword?: string
  page?: number
  refresh?: boolean
  pageSize?: number
}

export function listDeeplinks(
  params: ListDeeplinksParams = {},
): Promise<DeeplinkListResponse> {
  const query = new URLSearchParams()
  if (params.refresh) query.set('refresh', 'true')
  if (params.package) query.set('package', params.package)
  if (params.scheme) query.set('scheme', params.scheme)
  if (params.keyword) query.set('keyword', params.keyword)
  if (params.page) query.set('page', String(params.page))
  if (params.pageSize) query.set('page_size', String(params.pageSize))
  const suffix = query.toString()
  return apiRequest<DeeplinkListResponse>(
    `/api/deeplinks${suffix ? `?${suffix}` : ''}`,
  )
}

export function listDeeplinkApps(): Promise<DeeplinkAppsResponse> {
  return apiRequest<DeeplinkAppsResponse>('/api/deeplinks/apps')
}
