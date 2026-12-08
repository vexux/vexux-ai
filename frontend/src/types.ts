export type RiskLevel = 'low' | 'medium' | 'high'

export type AvailabilityState = 'available' | 'unavailable' | 'partial' | 'not_checked' | 'unknown' | string

export interface InvestigationNarrative {
  headline: string
  overview: string
  risk_explanation: string
  key_observations: {
    text: string
    classification?: string
    evidence_sources?: string[]
    interpretation?: string
  }[]
  rationale: string[]
  recommended_follow_up: string[]
  limitations: string[]
  deterministic_assessment: boolean
}

export interface InvestigationActivity {
  event_type: string
  stage: string
  timestamp?: string
  status?: string
  task_id?: string
  resource_name?: string
  action?: string
  duration_ms?: number
}

export interface InvestigationSummary {
  customer_id: string
  customer_name?: string | null
  risk_assessment: RiskLevel | null
  status?: 'complete' | 'partial' | string
  evidence_availability?: {
    sqlite?: AvailabilityState
    neo4j?: Record<string, AvailabilityState>
  }
  unavailable_resources?: string[]
  findings: string[]
  contributing_signals: string[]
  resources_consulted: string[]
  metadata: Record<string, unknown>
  narrative?: InvestigationNarrative
}

export interface InvestigationReport {
  summary: InvestigationSummary
  narrative?: InvestigationNarrative
  sqlite?: {
    transactions: Record<string, unknown>[]
    fraud_alerts: Record<string, unknown>[]
    investigation_records: Record<string, unknown>[]
  }
  mysql: {
    transactions: Record<string, unknown>[]
    fraud_alerts: Record<string, unknown>[]
    investigation_records: Record<string, unknown>[]
  }
  neo4j: {
    nodes: Record<string, unknown>[]
    relationships: Record<string, unknown>[]
  }
  rag_references: Record<string, unknown>[]
  evidence: Record<string, unknown>[]
  deterministic_assessment: boolean
  request_id: string
  activity?: InvestigationActivity[]
}

export interface RAGReference {
  source?: string
  document_name?: string
  section_title?: string
  chunk_index?: number
  score?: number
  excerpt?: string | null
}

export interface RAGRetrieval {
  status: 'retrieved' | 'no_results' | 'error' | 'not_requested' | string
  returned_count: number
  references: RAGReference[]
  candidate_count?: number
  filtered_count?: number
  relevance_filter_removed_results?: boolean
  error?: string | null
}

export interface AggregateInvestigation {
  outcome: 'complete' | 'partial' | string
  original_query: string
  requested_entities: string[]
  resolved_entities: string[]
  unresolved_entities: string[]
  entity_results: InvestigationReport[]
  narrative: InvestigationNarrative
}

export interface FraudResponse {
  request_id: string
  session_id: string
  user_id: string
  success: boolean
  output?: unknown
  investigation?: InvestigationReport
  aggregate_investigation?: AggregateInvestigation
  rag_references: Record<string, unknown>[]
  rag_retrieval?: RAGRetrieval
  trace: Record<string, unknown>[]
  error?: string
  failure?: {
    category: string
    request_id: string
    message: string
    retryable: boolean
  }
  metadata: Record<string, unknown>
}

export interface StatusComponent {
  state: 'available' | 'configured' | 'unavailable' | 'unknown'
  detail: string
}

export interface SystemStatus {
  status: string
  components: Record<string, StatusComponent>
}

export interface SupportOverview {
  conversation_count: number
  case_count: number
  open_case_count: number
  pending_escalation_count: number
  active_referral_count: number
  approved_policy_count: number
  recent_activity: {
    title: string
    updated_at: string
  }[]
  customer_lookup_state: 'pending_approval'
  policy_library_state: 'not_configured' | 'available' | 'indexing' | 'degraded'
  knowledge_retrieval_state: 'available' | 'unavailable'
}

export type SupportCaseStatus =
  | 'open'
  | 'in_progress'
  | 'pending'
  | 'resolved'
  | 'closed'

export type SupportCasePriority = 'low' | 'normal' | 'high' | 'urgent'

export interface SupportCase {
  case_id: string
  title: string
  description: string
  category: string
  priority: SupportCasePriority
  status: SupportCaseStatus
  created_by: string
  assigned_to: string | null
  customer_reference: null
  created_at: string
  updated_at: string
  resolved_at: string | null
}

export interface SupportCaseNote {
  note_id: string
  author_id: string
  content: string
  created_at: string
}

export interface SupportCaseDetail extends SupportCase {
  notes: SupportCaseNote[]
  activity: {
    activity_id: string
    actor_id: string
    event_type: string
    from_value: string | null
    to_value: string | null
    created_at: string
  }[]
  assignments: {
    assignment_id: string
    assigned_by: string
    previous_assignee: string | null
    new_assignee: string | null
    created_at: string
  }[]
  escalations: {
    escalation_id: string
    recipient_id: string
    status: 'pending' | 'acknowledged' | 'resolved'
    created_by: string
    created_at: string
    updated_at: string
    resolved_at: string | null
  }[]
  referrals: {
    referral_id: string
    category: string
    status:
      | 'submitted'
      | 'under_review'
      | 'accepted'
      | 'rejected'
      | 'more_information_requested'
      | 'completed'
    created_at: string
    updated_at: string
  }[]
}

export interface SupportReferral {
  referral_id: string
  case_id: string
  reason: string
  category: string
  contextual_summary?: string
  created_by: string
  created_at: string
  status:
    | 'submitted'
    | 'under_review'
    | 'accepted'
    | 'rejected'
    | 'more_information_requested'
    | 'completed'
  assigned_investigator: string | null
  updated_at: string
  latest_information_request?: string | null
  history?: {
    event_id: string
    actor_id: string
    event_type: string
    from_status: string | null
    to_status: string | null
    message: string | null
    created_at: string
  }[]
}

export interface SupportPolicyCitation {
  document_id: string
  title: string
  version: string
  section: string
  page_number: number | null
}

export interface SupportChatResponse {
  request_id: string
  success: boolean
  status: 'grounded' | 'no_evidence'
  output: string
  citations: SupportPolicyCitation[]
}

export interface SupportPolicyDocument {
  document_id: string
  filename: string
  title: string
  version: string
  format: 'md' | 'txt'
  approval_status: 'pending' | 'approved'
  index_status: 'not_indexed' | 'indexing' | 'indexed' | 'failed'
  created_at: string
  updated_at: string
}

export interface SupportPolicyDocumentDetail extends SupportPolicyDocument {
  content: string
}

export interface SupportPolicyDocumentList {
  documents: SupportPolicyDocument[]
  manager_mode: boolean
}

export interface SupportPolicySearchResult {
  document_id: string
  title: string
  version: string
  section: string
  page_number: number | null
  score: number
  excerpt: string
}

export interface DashboardSourceStatus {
  state: 'available' | 'degraded' | 'unavailable' | 'unknown'
  detail: string
}

export interface DashboardOverview {
  metrics: {
    alerts_total: number | null
    alerts_open: number | null
    high_severity_open_alerts: number | null
    investigations_closed: number | null
    investigations_in_progress: number | null
  }
  case_severity_distribution: {
    high: number
    medium: number
    low: number
  } | null
  activity: {
    date: string
    alerts: number
    investigations: number
  }[]
  recent_investigations: {
    investigation_id: string
    customer_id: string
    full_name: string
    case_severity: string
    status: string
    opened_at: string
    closed_at: string | null
  }[]
  priority_alerts: {
    alert_id: string
    customer_id: string
    full_name: string
    alert_type: string
    severity: string
    created_at: string
  }[]
  data_sources: {
    sqlite: DashboardSourceStatus
    neo4j: DashboardSourceStatus
    investigation_service: DashboardSourceStatus
  }
}
