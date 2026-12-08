import type {
  DashboardOverview,
  FraudResponse,
  SupportChatResponse,
  SupportOverview,
  SupportPolicyCitation,
  SupportPolicyDocument,
  SupportPolicyDocumentDetail,
  SupportPolicyDocumentList,
  SupportPolicySearchResult,
  SupportCase,
  SupportCaseDetail,
  SupportCasePriority,
  SupportCaseStatus,
  SupportReferral,
  SystemStatus,
} from './types'
import type { Conversation, ConversationMessage } from './conversationState'

const viteEnv = (import.meta as ImportMeta & {
  env?: { DEV?: boolean; VITE_API_URL?: string }
}).env
const configuredApiUrl = viteEnv?.VITE_API_URL?.replace(/\/$/, '')
const baseUrl = viteEnv?.DEV ? '' : configuredApiUrl || 'http://localhost:8000'
let dashboardRequest: Promise<DashboardOverview> | null = null
let csrfToken: string | null = null

interface StructuredFailure {
  category: string
  request_id: string
  message: string
  retryable: boolean
}

const safeStructuredMessages: Record<string, ReadonlySet<string>> = {
  authorization: new Set([
    'You are not authorized to access this information.',
  ]),
  clarification_required: new Set([
    'Please clarify the fraud-related request or provide a supported customer ID.',
    'Please clarify whether you want a full investigation or a specific customer data query.',
  ]),
  infrastructure: new Set([
    'The investigation could not be completed because a required data source is unavailable.',
  ]),
  missing_customer: new Set([
    'A customer ID is required for this investigation request.',
  ]),
  not_found: new Set([
    'The request was not found.',
  ]),
  provider_unavailable: new Set([
    'Response generation is temporarily unavailable. Please try again.',
  ]),
  response_generation_failed: new Set([
    'A response could not be generated from the available evidence. Please try again.',
  ]),
  unsupported_query: new Set([
    'Support access is limited to fraud policies and investigation procedures. Customer-specific requests are not available.',
    'Support access is limited to approved fraud policies and investigation procedures. General knowledge and customer-specific fraud investigations are outside this scope.',
    'Customer-specific fraud investigations are not available to Support.',
    'This interface supports fraud investigations, customer activity and suspicious transaction analysis, alerts and connected-entity evidence, risk assessments, and fraud investigation policies.',
  ]),
}

type ApiRequestErrorKind =
  | 'network_error'
  | 'authorization'
  | 'http_client_error'
  | 'server_error'
  | 'malformed_response'

export class ApiRequestError extends Error {
  readonly kind: ApiRequestErrorKind
  readonly status?: number
  readonly failure?: StructuredFailure
  readonly cause?: unknown

  constructor(
    kind: ApiRequestErrorKind,
    options: { status?: number; failure?: StructuredFailure; cause?: unknown } = {},
  ) {
    super(kind)
    this.name = 'ApiRequestError'
    this.kind = kind
    this.status = options.status
    this.failure = options.failure
    this.cause = options.cause
  }
}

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
  let response: Response
  try {
    response = await fetch(`${baseUrl}${path}`, {
      ...init,
      headers,
      credentials: 'include',
    })
  } catch (cause) {
    throw new ApiRequestError('network_error', { cause })
  }
  if (response.status === 401 && notifyUnauthorized) {
    setCsrfToken(null)
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('vexux:session-expired'))
    }
  }
  return response
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isSupportPolicyCitation(value: unknown): value is SupportPolicyCitation {
  return isRecord(value)
    && typeof value.document_id === 'string'
    && typeof value.title === 'string'
    && typeof value.version === 'string'
    && typeof value.section === 'string'
    && (value.page_number === null
      || (typeof value.page_number === 'number'
        && Number.isInteger(value.page_number)
        && value.page_number > 0))
}

function isStructuredFailure(
  value: unknown,
): value is Record<string, unknown> & { failure: StructuredFailure } {
  if (!isRecord(value)) return false
  const envelope = isRecord(value.detail) ? value.detail : value
  const failure = envelope.failure
  if (!isRecord(failure)) return false
  if (
    typeof failure.category !== 'string'
    || !failure.category.trim()
    || failure.category.length > 80
    || typeof failure.request_id !== 'string'
    || !failure.request_id.trim()
    || failure.request_id.length > 200
    || typeof failure.message !== 'string'
    || failure.message.length > 1000
    || typeof failure.retryable !== 'boolean'
  ) return false
  return typeof envelope.request_id !== 'string'
    || envelope.request_id === failure.request_id
}

function isFraudResponse(value: unknown): value is FraudResponse {
  if (!isRecord(value)) return false
  return typeof value.request_id === 'string'
    && value.request_id.trim().length > 0
    && typeof value.success === 'boolean'
    && Array.isArray(value.rag_references)
    && Array.isArray(value.trace)
    && isRecord(value.metadata)
    && (value.failure === undefined || value.failure === null || isStructuredFailure(value))
}

function httpErrorKind(status: number): ApiRequestErrorKind {
  if (status === 401 || status === 403) return 'authorization'
  if (status >= 500) return 'server_error'
  return 'http_client_error'
}

function safeFailureMessage(category: string, message: string): string {
  return safeStructuredMessages[category]?.has(message) ? message : ''
}

async function checkedJson<T>(response: Response, _label: string): Promise<T> {
  if (!response.ok) {
    let body: unknown
    try {
      body = await response.json() as unknown
    } catch {
      body = undefined
    }
    const envelope = isRecord(body) && isRecord(body.detail) ? body.detail : body
    throw new ApiRequestError(httpErrorKind(response.status), {
      status: response.status,
      failure: isStructuredFailure(envelope) ? envelope.failure : undefined,
    })
  }
  try {
    return await response.json() as T
  } catch (cause) {
    throw new ApiRequestError('malformed_response', { cause })
  }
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
  try {
    const response = await request('/api/v1/fraud/investigate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query, session_id: sessionId })
    })
    const body = await checkedJson<unknown>(response, 'Backend request failed')
    if (!isFraudResponse(body)) {
      throw new ApiRequestError('malformed_response')
    }
    if (body.success) return body

    const category = body.failure?.category
      ?? (typeof body.metadata.failure_category === 'string'
        ? body.metadata.failure_category
        : '')
    const safeMessage = body.failure
      ? safeFailureMessage(category, body.failure.message)
      : ''
    return {
      ...body,
      error: safeMessage,
      ...(body.failure
        ? { failure: { ...body.failure, message: safeMessage } }
        : {}),
    }
  } catch (error) {
    if (!(error instanceof ApiRequestError)) throw error
    const structuredFailure = error.failure
    const category = error.kind === 'authorization'
      ? 'authorization'
      : structuredFailure?.category ?? error.kind
    const requestId = structuredFailure?.request_id ?? 'unavailable'
    const safeMessage = structuredFailure
      ? safeFailureMessage(category, structuredFailure.message)
      : ''
    return {
      request_id: requestId,
      session_id: sessionId,
      user_id: '',
      success: false,
      rag_references: [],
      trace: [],
      error: safeMessage,
      failure: {
        category,
        request_id: requestId,
        message: safeMessage,
        retryable: structuredFailure?.retryable
          ?? (error.kind === 'network_error' || error.kind === 'server_error'),
      },
      metadata: { failure_category: category },
    } satisfies FraudResponse
  }
}

export async function supportChat(query: string): Promise<SupportChatResponse> {
  const response = await checkedJson<unknown>(
    await request('/api/v1/support/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query }),
    }),
    'Support chat request failed',
  )
  if (
    !isRecord(response)
    || typeof response.request_id !== 'string'
    || !response.request_id.trim()
    || typeof response.success !== 'boolean'
    || typeof response.output !== 'string'
    || (response.status !== 'grounded' && response.status !== 'no_evidence')
    || !Array.isArray(response.citations)
    || !response.citations.every(isSupportPolicyCitation)
  ) {
    throw new ApiRequestError('malformed_response')
  }
  return {
    request_id: response.request_id,
    success: response.success,
    status: response.status,
    output: response.output,
    citations: response.citations,
  }
}

export async function getSupportOverview(): Promise<SupportOverview> {
  return checkedJson(
    await request('/api/v1/support/overview'),
    'Support overview failed',
  )
}

export interface SupportCaseFilters {
  status?: SupportCaseStatus
  priority?: SupportCasePriority
  assigned_to?: string
  escalation_status?: 'pending' | 'acknowledged' | 'resolved'
  referral_status?: SupportReferral['status']
  query?: string
}

export interface SupportCaseInput {
  title: string
  description: string
  category: string
  priority: SupportCasePriority
}

export async function getSupportCases(
  filters: SupportCaseFilters = {},
): Promise<SupportCase[]> {
  const search = new URLSearchParams()
  Object.entries(filters).forEach(([key, value]) => {
    if (value) search.set(key, value)
  })
  const suffix = search.size ? `?${search.toString()}` : ''
  const response = await checkedJson<{ cases: SupportCase[] }>(
    await request(`/api/v1/support/cases${suffix}`),
    'Support case lookup failed',
  )
  return response.cases
}

export async function createSupportCase(
  input: SupportCaseInput,
): Promise<SupportCaseDetail> {
  return checkedJson(
    await request('/api/v1/support/cases', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(input),
    }),
    'Support case creation failed',
  )
}

export async function getSupportCase(caseId: string): Promise<SupportCaseDetail> {
  return checkedJson(
    await request(`/api/v1/support/cases/${encodeURIComponent(caseId)}`),
    'Support case lookup failed',
  )
}

export async function updateSupportCase(
  caseId: string,
  updates: Partial<Pick<SupportCase, 'title' | 'description' | 'category' | 'priority' | 'status'>>,
): Promise<SupportCaseDetail> {
  return checkedJson(
    await request(`/api/v1/support/cases/${encodeURIComponent(caseId)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(updates),
    }),
    'Support case update failed',
  )
}

export async function assignSupportCase(
  caseId: string,
  assigneeId: string,
): Promise<SupportCaseDetail> {
  return checkedJson(
    await request(`/api/v1/support/cases/${encodeURIComponent(caseId)}/assignment`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ assignee_id: assigneeId }),
    }),
    'Support case assignment failed',
  )
}

export async function addSupportCaseNote(
  caseId: string,
  content: string,
): Promise<void> {
  await checkedJson(
    await request(`/api/v1/support/cases/${encodeURIComponent(caseId)}/notes`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content }),
    }),
    'Support case note could not be saved',
  )
}

export async function createSupportEscalation(
  caseId: string,
  reason: string,
  recipientId: string,
): Promise<void> {
  await checkedJson(
    await request(`/api/v1/support/cases/${encodeURIComponent(caseId)}/escalations`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reason, recipient_id: recipientId }),
    }),
    'Support escalation could not be created',
  )
}

export async function getSupportReferralCategories(): Promise<string[]> {
  const response = await checkedJson<{ categories: string[] }>(
    await request('/api/v1/support/referral-categories'),
    'Referral category lookup failed',
  )
  return response.categories
}

export async function getSupportEscalationRecipients(): Promise<string[]> {
  const response = await checkedJson<{ recipients: string[] }>(
    await request('/api/v1/support/escalation-recipients'),
    'Escalation recipient lookup failed',
  )
  return response.recipients
}

export async function transitionSupportEscalation(
  escalationId: string,
  action: 'acknowledge' | 'resolve',
): Promise<void> {
  await checkedJson(
    await request(
      `/api/v1/support/escalations/${encodeURIComponent(escalationId)}/${action}`,
      { method: 'POST' },
    ),
    'Support escalation update failed',
  )
}

export async function createSupportReferral(
  caseId: string,
  input: { reason: string; category: string; contextual_summary: string },
): Promise<SupportReferral> {
  const response = await checkedJson<{ referral: SupportReferral }>(
    await request(`/api/v1/support/cases/${encodeURIComponent(caseId)}/referrals`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(input),
    }),
    'Investigator referral could not be submitted',
  )
  return response.referral
}

export async function getSupportCaseReferrals(caseId: string): Promise<SupportReferral[]> {
  const response = await checkedJson<{ referrals: SupportReferral[] }>(
    await request(`/api/v1/support/cases/${encodeURIComponent(caseId)}/referrals`),
    'Support referral lookup failed',
  )
  return response.referrals
}

export async function respondToSupportReferral(
  referralId: string,
  responseText: string,
): Promise<SupportReferral> {
  const response = await checkedJson<{ referral: SupportReferral }>(
    await request(`/api/v1/support/referrals/${encodeURIComponent(referralId)}/responses`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ response: responseText }),
    }),
    'Referral response could not be saved',
  )
  return response.referral
}

export async function getInvestigatorReferrals(
  status?: SupportReferral['status'],
): Promise<SupportReferral[]> {
  const suffix = status ? `?status=${encodeURIComponent(status)}` : ''
  const response = await checkedJson<{ referrals: SupportReferral[] }>(
    await request(`/api/v1/investigator/referrals${suffix}`),
    'Investigator referral lookup failed',
  )
  return response.referrals
}

export async function getInvestigatorReferral(referralId: string): Promise<SupportReferral> {
  return checkedJson(
    await request(`/api/v1/investigator/referrals/${encodeURIComponent(referralId)}`),
    'Investigator referral lookup failed',
  )
}

export async function performInvestigatorReferralAction(
  referralId: string,
  action: 'review' | 'accept' | 'reject' | 'request-information' | 'complete',
  reason?: string,
): Promise<SupportReferral> {
  const body = action === 'reject' || action === 'request-information'
    ? JSON.stringify({ reason })
    : undefined
  return checkedJson(
    await request(
      `/api/v1/investigator/referrals/${encodeURIComponent(referralId)}/${action}`,
      {
        method: 'POST',
        ...(body ? {
          headers: { 'Content-Type': 'application/json' },
          body,
        } : {}),
      },
    ),
    'Investigator referral action failed',
  )
}

export async function assignInvestigatorReferral(
  referralId: string,
  investigatorId: string,
): Promise<SupportReferral> {
  return checkedJson(
    await request(`/api/v1/investigator/referrals/${encodeURIComponent(referralId)}/assignment`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ investigator_id: investigatorId }),
    }),
    'Investigator referral assignment failed',
  )
}

export async function getSupportPolicyDocuments(
  query?: string,
): Promise<SupportPolicyDocumentList> {
  const search = query ? `?query=${encodeURIComponent(query)}` : ''
  return checkedJson(
    await request(`/api/v1/support/policies${search}`),
    'Policy library lookup failed',
  )
}

export async function searchSupportPolicies(
  query: string,
): Promise<SupportPolicySearchResult[]> {
  const response = await checkedJson<{ results: SupportPolicySearchResult[] }>(
    await request(
      `/api/v1/support/policies/search?query=${encodeURIComponent(query)}`,
    ),
    'Policy search failed',
  )
  return response.results
}

export async function getSupportPolicyDocument(
  documentId: string,
): Promise<SupportPolicyDocumentDetail> {
  return checkedJson(
    await request(`/api/v1/support/policies/${encodeURIComponent(documentId)}`),
    'Policy document lookup failed',
  )
}

export interface SupportPolicyDocumentInput {
  filename: string
  title: string
  version: string
  content: string
}

export async function uploadSupportPolicyDocument(
  document: SupportPolicyDocumentInput,
): Promise<SupportPolicyDocument> {
  const response = await checkedJson<{ document: SupportPolicyDocument }>(
    await request('/api/v1/support/policies', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(document),
    }),
    'Policy document upload failed',
  )
  return response.document
}

export async function replaceSupportPolicyDocument(
  documentId: string,
  document: SupportPolicyDocumentInput,
): Promise<SupportPolicyDocument> {
  const response = await checkedJson<{ document: SupportPolicyDocument }>(
    await request(`/api/v1/support/policies/${encodeURIComponent(documentId)}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(document),
    }),
    'Policy document replacement failed',
  )
  return response.document
}

export async function approveSupportPolicyDocument(
  documentId: string,
): Promise<SupportPolicyDocument> {
  const response = await checkedJson<{ document: SupportPolicyDocument }>(
    await request(
      `/api/v1/support/policies/${encodeURIComponent(documentId)}/approve`,
      { method: 'POST' },
    ),
    'Policy document approval failed',
  )
  return response.document
}

export async function reindexSupportPolicyDocument(
  documentId: string,
): Promise<SupportPolicyDocument> {
  const response = await checkedJson<{ document: SupportPolicyDocument }>(
    await request(
      `/api/v1/support/policies/${encodeURIComponent(documentId)}/reindex`,
      { method: 'POST' },
    ),
    'Policy document reindex failed',
  )
  return response.document
}

export async function deleteSupportPolicyDocument(
  documentId: string,
): Promise<void> {
  const response = await request(
    `/api/v1/support/policies/${encodeURIComponent(documentId)}`,
    { method: 'DELETE' },
  )
  if (!response.ok) {
    await checkedJson<unknown>(response, 'Policy document deletion failed')
  }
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
