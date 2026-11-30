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

export interface FraudResponse {
  request_id: string
  session_id: string
  user_id: string
  success: boolean
  output?: unknown
  investigation?: InvestigationReport
  rag_references: Record<string, unknown>[]
  trace: Record<string, unknown>[]
  error?: string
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
