import type { FraudResponse } from './types'

export type PresentationVariant = 'neutral' | 'info' | 'warning' | 'error'

export interface ResponsePresentation {
  variant: PresentationVariant
  heading: string
  message: string
  role: 'status' | 'alert'
}

const categoryMessages: Record<string, string> = {
  authorization: 'You are not authorized to access this information.',
  configuration: 'The investigation service is not fully configured. Contact support.',
  context_window_exceeded: 'The request is too large to process safely. Please narrow the question and try again.',
  http_client_error: 'The request could not be accepted. Check it and try again.',
  infrastructure: 'The investigation could not be completed because a required data source is unavailable.',
  internal_error: 'The request could not be completed. Please try again.',
  malformed_response: 'The service returned an unexpected response. Please try again.',
  missing_customer: 'A customer ID is required for this investigation request.',
  network_error: 'The service could not be reached. Check the connection and try again.',
  not_found: 'The requested customer was not found in the authoritative customer graph.',
  planning_failed: 'The request could not be planned safely. Please try again.',
  provider_unavailable: 'Response generation is temporarily unavailable. Please try again.',
  response_generation_failed: 'A response could not be generated from the available evidence. Please try again.',
  retrieval_failed: 'Policy references could not be retrieved. Please try again.',
  server_error: 'The service encountered a problem. Please try again.',
  unsupported_identifier: 'One or more requested identifiers are not supported. Check the identifier and try again.',
  unsupported_query: 'This request is outside the assistant’s supported fraud investigation and policy scope.',
  workflow_contract: 'The investigation workflow returned an invalid result. Please try again.',
}

const safeStructuredMessages: Record<string, ReadonlySet<string>> = {
  clarification_required: new Set([
    'Please clarify the fraud-related request or provide a supported customer ID.',
    'Please clarify whether you want a full investigation or a specific customer data query.',
  ]),
  missing_customer: new Set([
    'A customer ID is required for this investigation request.',
  ]),
  unsupported_query: new Set([
    'Support access is limited to fraud policies and investigation procedures. Customer-specific requests are not available.',
    'Support access is limited to approved fraud policies and investigation procedures. General knowledge and customer-specific fraud investigations are outside this scope.',
    'Customer-specific fraud investigations are not available to Support.',
    'This interface supports fraud investigations, customer activity and suspicious transaction analysis, alerts and connected-entity evidence, risk assessments, and fraud investigation policies.',
  ]),
}

const categoryHeadings: Record<string, string> = {
  authorization: 'Access restricted',
  clarification_required: 'Could you clarify?',
  configuration: 'Service configuration issue',
  context_window_exceeded: 'Request is too large',
  http_client_error: 'Request not accepted',
  infrastructure: 'Data source unavailable',
  internal_error: 'Request could not be completed',
  malformed_response: 'Unexpected service response',
  missing_customer: 'Customer ID needed',
  network_error: 'Connection problem',
  not_found: 'Customer not found',
  planning_failed: 'Request could not be planned',
  provider_unavailable: 'Response generation unavailable',
  response_generation_failed: 'Answer generation failed',
  retrieval_failed: 'Policy retrieval failed',
  server_error: 'Service error',
  unsupported_identifier: 'Unsupported identifier',
  unsupported_query: 'Outside this assistant’s scope',
  workflow_contract: 'Investigation could not be completed',
}

function failureCategory(response: FraudResponse): string | undefined {
  return response.failure?.category
    ?? (typeof response.metadata.failure_category === 'string'
      ? response.metadata.failure_category
      : undefined)
}

function safeFailureMessage(
  response: FraudResponse | undefined,
  category: string,
): string {
  const supplied = response?.failure?.message
  if (
    typeof supplied === 'string'
    && supplied.length > 0
    && supplied.length <= 240
    && (
      supplied === categoryMessages[category]
      || safeStructuredMessages[category]?.has(supplied)
    )
  ) {
    return supplied
  }
  return categoryMessages[category]
    ?? 'The request could not be completed. Please try again.'
}

export function isPartialResponse(response: FraudResponse | undefined): boolean {
  if (!response) return false
  return response.metadata.request_status === 'partial'
    || response.metadata.status === 'partial'
    || response.investigation?.summary.status === 'partial'
    || response.aggregate_investigation?.outcome === 'partial'
}

export function getResponsePresentation(
  response: FraudResponse | undefined,
): ResponsePresentation {
  const category = response ? failureCategory(response) : undefined
  const partial = response
    && isPartialResponse(response)
    && ![
      'authorization',
      'clarification_required',
      'missing_customer',
      'unsupported_query',
    ].includes(category ?? '')

  if (partial) {
    return {
      variant: 'warning',
      heading: 'Partial results',
      message: 'The request was partially completed. Available results are shown below; some requested evidence may be unavailable.',
      role: 'status',
    }
  }

  if (!category) {
    return {
      variant: 'error',
      heading: 'Request could not be completed',
      message: 'The request could not be completed. Please try again.',
      role: 'alert',
    }
  }

  switch (category) {
    case 'unsupported_query':
      return {
        variant: 'neutral',
        heading: categoryHeadings[category],
        message: safeFailureMessage(response, category),
        role: 'status',
      }
    case 'clarification_required':
      return {
        variant: 'neutral',
        heading: categoryHeadings[category],
        message: safeFailureMessage(response, category),
        role: 'status',
      }
    case 'missing_customer':
      return {
        variant: 'info',
        heading: categoryHeadings[category],
        message: safeFailureMessage(response, category),
        role: 'status',
      }
    case 'authorization':
      return {
        variant: 'warning',
        heading: categoryHeadings[category],
        message: safeFailureMessage(response, category),
        role: 'status',
      }
    default:
      return {
        variant: 'error',
        heading: categoryHeadings[category]
          ?? 'Request could not be completed',
        message: safeFailureMessage(response, category),
        role: 'alert',
      }
  }
}

export function getResponseMessage(response: FraudResponse): string {
  return getResponsePresentation(response).message
}

export function getFailureHeading(response: FraudResponse | undefined): string {
  return getResponsePresentation(response).heading
}

export function canRenderInvestigation(response: FraudResponse | undefined): boolean {
  if (!response) return false
  if (response.success === true || isPartialResponse(response)) return true

  if (failureCategory(response) !== 'response_generation_failed') return false

  return response.investigation?.deterministic_assessment === true
    || response.aggregate_investigation?.entity_results.some(
      (report) => report.deterministic_assessment === true,
    ) === true
}

export function shouldRenderRagSection(response: FraudResponse | undefined): boolean {
  const status = response?.rag_retrieval?.status
  return typeof status === 'string'
    && status !== 'not_requested'
    && status !== 'not_checked'
}

export function canRenderRagReferences(response: FraudResponse | undefined): boolean {
  return response?.metadata.rag_references_safe === true
}
