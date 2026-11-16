import { apiRequest } from './client'
import type { CompetitorIntelAppsResponse, CompetitorIntelListResponse } from './types'

export interface ListCompetitorIntelParams {
  package?: string
  vendor?: string
  capability?: string
  keyword?: string
  page?: number
  refresh?: boolean
  pageSize?: number
}

export function listCompetitorIntel(
  params: ListCompetitorIntelParams = {},
): Promise<CompetitorIntelListResponse> {
  const query = new URLSearchParams()
  if (params.refresh) query.set('refresh', 'true')
  if (params.package) query.set('package', params.package)
  if (params.vendor) query.set('vendor', params.vendor)
  if (params.capability) query.set('capability', params.capability)
  if (params.keyword) query.set('keyword', params.keyword)
  if (params.page) query.set('page', String(params.page))
  if (params.pageSize) query.set('page_size', String(params.pageSize))
  const suffix = query.toString()
  return apiRequest<CompetitorIntelListResponse>(
    `/api/competitor-intel${suffix ? `?${suffix}` : ''}`,
  )
}

export function listCompetitorIntelApps(): Promise<CompetitorIntelAppsResponse> {
  return apiRequest<CompetitorIntelAppsResponse>('/api/competitor-intel/apps')
}
