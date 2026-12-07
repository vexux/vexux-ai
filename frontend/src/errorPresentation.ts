import type { FraudResponse } from './types'

const categoryMessages: Record<string, string> = {
  authorization: 'You are not authorized to access this information.',
  configuration: 'The investigation service is not fully configured. Contact support.',
  context_window_exceeded: 'The request is too large to process safely. Please narrow the question and try again.',
  infrastructure: 'The investigation could not be completed because a required data source is unavailable.',
  internal_error: 'The request could not be completed. Please try again.',
  missing_customer: 'A customer ID is required for this investigation request.',
  not_found: 'The requested customer was not found in the authoritative customer graph.',
  planning_failed: 'The request could not be planned safely. Please try again.',
  provider_unavailable: 'Response generation is temporarily unavailable. Please try again.',
  response_generation_failed: 'A response could not be generated from the available evidence. Please try again.',
  retrieval_failed: 'Policy references could not be retrieved. Please try again.',
  workflow_contract: 'The investigation workflow returned an invalid result. Please try again.',
}

export function isPartialResponse(response: FraudResponse | undefined): boolean {
  if (!response) return false
  return response.metadata.request_status === 'partial'
    || response.metadata.status === 'partial'
    || response.investigation?.summary.status === 'partial'
    || response.aggregate_investigation?.outcome === 'partial'
}

export function getResponseMessage(response: FraudResponse): string {
  if (isPartialResponse(response) && response.error) return response.error
  if (response.failure?.message) return response.failure.message

  const category = response.failure?.category
    ?? (typeof response.metadata.failure_category === 'string'
      ? response.metadata.failure_category
      : undefined)
  if (category && categoryMessages[category]) return categoryMessages[category]
  return 'The request could not be completed. Please try again.'
}

export function getFailureHeading(response: FraudResponse | undefined): string {
  if (!response) return 'Request could not be completed'
  if (isPartialResponse(response)) return 'Partial results'
  if (response.failure?.category === 'response_generation_failed') {
    return 'Answer generation failed'
  }
  return 'Request could not be completed'
}

export function canRenderInvestigation(response: FraudResponse | undefined): boolean {
  if (!response) return false
  if (response.success === true || isPartialResponse(response)) return true

  const failureCategory = response.failure?.category
    ?? (typeof response.metadata.failure_category === 'string'
      ? response.metadata.failure_category
      : undefined)
  if (failureCategory !== 'response_generation_failed') return false

  return response.investigation?.deterministic_assessment === true
    || response.aggregate_investigation?.entity_results.some(
      (report) => report.deterministic_assessment === true,
    ) === true
}

export function canRenderRagReferences(response: FraudResponse | undefined): boolean {
  return response?.metadata.rag_references_safe === true
}
