import { ApiError } from './types'

export const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/$/, '') ?? ''

type RequestOptions = Omit<RequestInit, 'body'> & {
  body?: unknown
  auth?: boolean
}

export async function apiRequest<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { body, auth = true, headers: initHeaders, ...rest } = options
  const headers = new Headers(initHeaders)

  if (body !== undefined && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }

  headers.set('X-LinkLens-Request', '1')

  const response = await fetch(`${API_BASE}${path}`, {
    ...rest,
    credentials: 'include',
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  })

  if (response.status === 401 && auth) {
    window.dispatchEvent(new Event('linklens:unauthorized'))
  }

  if (!response.ok) {
    throw await toApiError(response)
  }

  if (response.status === 204) {
    return undefined as T
  }

  const text = await response.text()
  if (!text.trim()) {
    return undefined as T
  }

  return JSON.parse(text) as T
}

export async function apiStream(
  path: string,
  options: RequestOptions & { signal?: AbortSignal } = {},
): Promise<Response> {
  const { body, auth = true, headers: initHeaders, signal, ...rest } = options
  const headers = new Headers(initHeaders)

  if (body !== undefined && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }

  headers.set('X-LinkLens-Request', '1')

  const response = await fetch(`${API_BASE}${path}`, {
    ...rest,
    credentials: 'include',
    method: options.method ?? 'POST',
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    signal,
  })

  if (response.status === 401 && auth) {
    window.dispatchEvent(new Event('linklens:unauthorized'))
  }

  if (!response.ok) {
    throw await toApiError(response)
  }

  return response
}

async function toApiError(response: Response): Promise<ApiError> {
  let detail = `请求失败（${response.status}）`
  try {
    const payload = (await response.json()) as { detail?: unknown }
    if (typeof payload.detail === 'string' && payload.detail.trim()) {
      detail = payload.detail
    }
  } catch {
    // ignore non-JSON error bodies
  }
  return new ApiError(response.status, detail)
}
