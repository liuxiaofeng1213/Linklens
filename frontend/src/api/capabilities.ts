import { apiRequest } from './client'

export interface CapabilityRecord {
  id: string
  name: string
  alias: string
  description: string
  domain: string
  status: string | null
  scenarios: string
  opening_time: string | null
  owners: string[]
  document_url: string | null
  updated_at: string | null
}

export interface CapabilityListResponse {
  items: CapabilityRecord[]
  total: number
  source_url: string
  synced_at: string
}

export function listCapabilities(
  options: { refresh?: boolean; signal?: AbortSignal } = {},
): Promise<CapabilityListResponse> {
  return apiRequest<CapabilityListResponse>(
    `/api/capabilities${options.refresh ? '?refresh=true' : ''}`,
    { signal: options.signal },
  )
}
