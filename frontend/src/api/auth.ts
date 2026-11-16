import { API_BASE, apiRequest } from './client'
import type { CurrentUser } from './types'

const RETURN_KEY = 'linklens.ssoReturn'

export function startSSO(): void {
  const params = new URLSearchParams(window.location.search)
  params.delete('code')
  params.delete('state')
  params.delete('error')
  params.delete('error_description')
  window.sessionStorage.setItem(RETURN_KEY, params.toString())
  window.location.replace(`${API_BASE}/api/auth/sso/login`)
}

export function getMe(): Promise<CurrentUser> {
  return apiRequest<CurrentUser>('/api/auth/me', { auth: false })
}

// Share the one-time code exchange across React StrictMode's repeated effects.
let bootstrap: Promise<CurrentUser> | undefined
export function restoreUser(): Promise<CurrentUser> {
  if (bootstrap) return bootstrap
  window.localStorage.removeItem('linklens.accessToken')
  const params = new URLSearchParams(window.location.search)
  const code = params.get('code')
  const state = params.get('state')
  const error = params.get('error')
  if (code || state || error) {
    const saved = window.sessionStorage.getItem(RETURN_KEY) ?? ''
    window.sessionStorage.removeItem(RETURN_KEY)
    window.history.replaceState(null, '', window.location.pathname + (saved ? `?${saved}` : ''))
    bootstrap = code && state && !error
      ? apiRequest<CurrentUser>('/api/auth/sso/callback', {
          method: 'POST', auth: false, body: { code, state },
        })
      : Promise.reject(new Error('SSO 登录未完成，请重新连接'))
  } else {
    bootstrap = getMe()
  }
  return bootstrap
}
