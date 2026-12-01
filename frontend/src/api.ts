import type { DashboardOverview, FraudResponse, SystemStatus } from './types'
import type { Conversation, ConversationMessage } from './conversationState'

const configuredApiUrl = (import.meta.env.VITE_API_URL as string | undefined)?.replace(/\/$/, '')
const baseUrl = import.meta.env.DEV ? '' : configuredApiUrl || 'http://localhost:8000'
let dashboardRequest: Promise<DashboardOverview> | null = null
let csrfToken: string | null = null

export interface AuthenticatedUser {
  username: string
  display_name: string
  role: 'admin' | 'support' | string
  security_role: 'investigator' | 'support'
  scopes: string[]
  synthetic_identity: boolean
  expires_at: number
}

export interface AuthSession {
  user: AuthenticatedUser
  csrf_token: string
}

export interface AuthConfiguration {
  auth_mode: string
  demo_enabled: boolean
  synthetic_identities: string[]
  demo_shortcuts_enabled: boolean
}

function setCsrfToken(token: string | null) {
  csrfToken = token
}

export function clearCsrfToken() {
  setCsrfToken(null)
}

async function request(path: string, init: RequestInit = {}, notifyUnauthorized = true) {
  const headers = new Headers(init.headers)
  const method = (init.method || 'GET').toUpperCase()
  if (method !== 'GET' && method !== 'HEAD' && csrfToken) {
    headers.set('X-CSRF-Token', csrfToken)
  }
  const response = await fetch(`${baseUrl}${path}`, {
    ...init,
    headers,
    credentials: 'include',
  })
  if (response.status === 401 && notifyUnauthorized) {
    setCsrfToken(null)
    window.dispatchEvent(new CustomEvent('vexux:session-expired'))
  }
  return response
}

async function checkedJson<T>(response: Response, label: string): Promise<T> {
  if (!response.ok) {
    let detail = ''
    try {
      const body = await response.json() as { detail?: unknown }
      if (typeof body.detail === 'string') detail = `: ${body.detail}`
    } catch {
      // Use the status code when the response is not a JSON error.
    }
    throw new Error(`${label} (${response.status})${detail}`)
  }
  return response.json() as Promise<T>
}

export async function getAuthConfiguration(): Promise<AuthConfiguration> {
  return checkedJson(await request('/api/v1/auth/config', {}, false), 'Auth configuration failed')
}

export async function getCurrentSession(): Promise<AuthSession> {
  const session = await checkedJson<AuthSession>(
    await request('/api/v1/auth/session', {}, false),
    'Session lookup failed',
  )
  setCsrfToken(session.csrf_token)
  return session
}

export async function loginDemo(username: string, password: string): Promise<AuthSession> {
  const session = await checkedJson<AuthSession>(
    await request('/api/v1/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password }),
    }, false),
    'Login failed',
  )
  setCsrfToken(session.csrf_token)
  return session
}

export async function logoutDemo(): Promise<void> {
  await checkedJson<{ logged_out: boolean }>(
    await request('/api/v1/auth/logout', { method: 'POST' }, false),
    'Logout failed',
  )
  setCsrfToken(null)
}

export async function investigate(query: string, sessionId: string) {
  const response = await request('/api/v1/fraud/investigate', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ query, session_id: sessionId })
  })
  return checkedJson<FraudResponse>(response, 'Backend request failed')
}

export async function getConversations(): Promise<Conversation[]> {
  return checkedJson(
    await request('/api/v1/conversations'),
    'Conversation lookup failed',
  )
}

export async function createConversationRecord(conversation: Conversation): Promise<Conversation> {
  return checkedJson(
    await request('/api/v1/conversations', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(conversation),
    }),
    'Conversation creation failed',
  )
}

export async function renameConversationRecord(
  conversationId: string,
  title: string,
): Promise<Conversation> {
  return checkedJson(
    await request(`/api/v1/conversations/${encodeURIComponent(conversationId)}/title`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title }),
    }),
    'Conversation rename failed',
  )
}

export async function appendConversationRecordMessage(
  conversationId: string,
  message: ConversationMessage,
): Promise<Conversation> {
  return checkedJson(
    await request(`/api/v1/conversations/${encodeURIComponent(conversationId)}/messages`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(message),
    }),
    'Conversation message save failed',
  )
}

export async function deleteConversationRecord(conversationId: string): Promise<void> {
  const response = await request(
    `/api/v1/conversations/${encodeURIComponent(conversationId)}`,
    { method: 'DELETE' },
  )
  if (!response.ok) {
    await checkedJson<never>(response, 'Conversation deletion failed')
  }
}

export async function getSystemStatus(): Promise<SystemStatus> {
  return checkedJson(await request('/api/v1/status'), 'Status request failed')
}

export function getDashboardOverview(): Promise<DashboardOverview> {
  if (!dashboardRequest) {
    dashboardRequest = request('/api/v1/dashboard/overview')
      .then((response) => checkedJson<DashboardOverview>(response, 'Dashboard request failed'))
      .finally(() => {
        dashboardRequest = null
      })
  }
  return dashboardRequest
}

export async function checkHealth(): Promise<boolean> {
  try {
    const response = await request('/health', {}, false)
    return response.ok
  } catch {
    return false
  }
}
