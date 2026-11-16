export interface CurrentUser {
  id: string
  employee_no: string
  display_name: string
}

export interface Conversation {
  id: string
  title: string | null
  created_at: string
  updated_at: string
}

export interface AssistantMessagePart {
  id: string
  text: string
  phase: 'commentary' | 'final_answer' | null
}

export interface ConversationMessage {
  id: string
  turn_id: string
  role: 'user' | 'assistant'
  content: string
  reasoning?: string | null
  message_parts?: AssistantMessagePart[]
}

export interface ConversationMessagesResponse {
  conversation_id: string
  messages: ConversationMessage[]
}

export type ChatStreamEventType =
  | 'started'
  | 'activity'
  | 'text_delta'
  | 'message_updated'
  | 'reasoning_delta'
  | 'conversation_updated'
  | 'completed'
  | 'cancelled'
  | 'error'

export type ActivityStatus = 'running' | 'completed' | 'failed' | 'declined'

export interface ChatActivity {
  id: string
  name: string
  kind?: string
  label: string
  status: ActivityStatus | 'cancelled' | 'unknown'
  detail?: string
  durationMs?: number
}

export interface ChatStreamEvent {
  type: ChatStreamEventType
  conversation_id: string
  turn_id?: string | null
  delta?: string | null
  message_id?: string | null
  phase?: AssistantMessagePart['phase']
  text?: string | null
  title?: string | null
  activity_id?: string | null
  activity_kind?: string | null
  activity_name?: string | null
  activity_label?: string | null
  activity_status?: ActivityStatus | null
  detail?: string | null
  duration_ms?: number | null
  message?: string | null
}

export interface BitableRecordSource {
  record_url: string | null
  task_records: { id: string; label: string | null; url: string }[]
}

export interface BitableReadMetadata {
  source_url: string | null
  synced_at: string | null
}

export interface DeeplinkParam {
  name: string
  required?: boolean | null
  meaning?: string | null
  evidence?: string | null
}

export interface Deeplink extends BitableRecordSource {
  id: string
  uri: string | null
  package_name: string
  app_label: string | null
  scheme: string
  host: string
  path_pattern: string
  component: string | null
  exported: boolean | null
  enabled: boolean | null
  permission: string | null
  intent_conditions: unknown[] | null
  params: DeeplinkParam[] | null
  target_action: string | null
  inferred_destination: string | null
  note: string | null
  source_type: 'static_manifest' | 'static_code' | 'verified' | null
  confidence: 'confirmed' | 'inferred' | null
  analysis_depth: 'expanded' | 'discovered' | null
  first_seen_conversation_id: string | null
  created_at: string | null
  updated_at: string | null
}

export interface DeeplinkListResponse extends BitableReadMetadata {
  overview: DeeplinkAppsResponse
  total: number
  page: number
  page_size: number
  items: Deeplink[]
}

export interface DeeplinkAppFacet {
  package_name: string
  app_label: string | null
  deeplink_count: number
}

export interface DeeplinkAppsResponse extends BitableReadMetadata {
  schemes: string[]
  total_deeplinks: number
  total_apps: number
  apps: DeeplinkAppFacet[]
}

export type CompetitorIntelSourceType = 'public_info' | 'static_code' | 'verified'
export type CompetitorIntelStatus =
  | 'rumored'
  | 'in_progress'
  | 'integrated'
  | 'launched'
  | 'deprecated'
  | string

export interface CompetitorIntel extends BitableRecordSource {
  id: string
  package_name: string
  app_label: string | null
  vendor: string
  capability: string
  description: string | null
  status: CompetitorIntelStatus | null
  source_type: CompetitorIntelSourceType | null
  confidence: 'confirmed' | 'inferred' | null
  source_url: string | null
  note: string | null
  first_seen_conversation_id: string | null
  created_at: string | null
  updated_at: string | null
}

export interface CompetitorIntelListResponse extends BitableReadMetadata {
  overview: CompetitorIntelAppsResponse
  total: number
  page: number
  page_size: number
  items: CompetitorIntel[]
}

export interface CompetitorIntelAppFacet {
  package_name: string
  app_label: string | null
  intel_count: number
}

export interface CompetitorIntelAppsResponse extends BitableReadMetadata {
  vendors: string[]
  capabilities: string[]
  total_intel: number
  total_apps: number
  total_vendors: number
  apps: CompetitorIntelAppFacet[]
}

export class ApiError extends Error {
  status: number
  detail: string

  constructor(status: number, detail: string) {
    super(detail)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
  }
}
