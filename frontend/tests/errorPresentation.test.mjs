import assert from 'node:assert/strict'
import test from 'node:test'
import {
  canRenderInvestigation,
  canRenderRagReferences,
  getFailureHeading,
  getResponseMessage,
  getResponsePresentation,
  isPartialResponse,
  shouldRenderRagSection,
} from '../src/errorPresentation.ts'

function response(category, message = '', overrides = {}) {
  return {
    request_id: 'request-1',
    session_id: 'session-1',
    user_id: 'admin',
    success: false,
    rag_references: [],
    trace: [],
    metadata: {},
    failure: {
      category,
      request_id: 'request-1',
      message,
      retryable: false,
    },
    ...overrides,
  }
}

test('unsupported Admin scope guidance is neutral and retains known safe backend text', () => {
  const result = response(
    'unsupported_query',
    'This interface supports fraud investigations, customer activity and suspicious transaction analysis, alerts and connected-entity evidence, risk assessments, and fraud investigation policies.',
  )

  assert.deepEqual(getResponsePresentation(result), {
    variant: 'neutral',
    heading: 'Outside this assistant’s scope',
    message: result.failure.message,
    role: 'status',
  })
})

test('unsupported Support guidance is neutral and role-accurate', () => {
  const result = response(
    'unsupported_query',
    'Support access is limited to fraud policies and investigation procedures. Customer-specific requests are not available.',
  )

  assert.equal(getResponsePresentation(result).variant, 'neutral')
  assert.equal(getResponseMessage(result), result.failure.message)
})

test('unsupported Support general knowledge has a policy-specific scope explanation', () => {
  const result = response(
    'unsupported_query',
    'Support access is limited to approved fraud policies and investigation procedures. General knowledge and customer-specific fraud investigations are outside this scope.',
  )

  assert.equal(getResponsePresentation(result).variant, 'neutral')
  assert.match(getResponseMessage(result), /approved fraud policies and investigation procedures/i)
  assert.doesNotMatch(getResponseMessage(result), /customer-specific requests are not available/i)
})

test('clarification is presented as conversational guidance, not an alert', () => {
  const result = response(
    'clarification_required',
    'Please clarify the fraud-related request or provide a supported customer ID.',
  )

  assert.equal(getResponsePresentation(result).variant, 'neutral')
  assert.equal(getFailureHeading(result), 'Could you clarify?')
  assert.equal(getResponsePresentation(result).role, 'status')
})

test('missing customer ID is actionable information', () => {
  const result = response('missing_customer')

  assert.equal(getResponsePresentation(result).variant, 'info')
  assert.match(getResponseMessage(result), /customer ID/i)
  assert.equal(getResponsePresentation(result).role, 'status')
})

test('authorization failure is a distinct warning', () => {
  const result = response('authorization')

  assert.equal(getResponsePresentation(result).variant, 'warning')
  assert.equal(getFailureHeading(result), 'Access restricted')
  assert.equal(getResponsePresentation(result).role, 'status')
})

test('provider, infrastructure, internal, and generation failures are errors', () => {
  for (const category of [
    'provider_unavailable',
    'infrastructure',
    'internal_error',
    'response_generation_failed',
  ]) {
    assert.equal(getResponsePresentation(response(category)).variant, 'error')
    assert.equal(getResponsePresentation(response(category)).role, 'alert')
  }
  assert.equal(
    getFailureHeading(response('response_generation_failed')),
    'Answer generation failed',
  )
})

test('partial results remain visible with a safe amber explanation', () => {
  const result = response('infrastructure', 'private database stack trace', {
    metadata: { request_status: 'partial' },
    investigation: { summary: { status: 'partial' } },
    error: 'secret exception details',
  })

  assert.equal(isPartialResponse(result), true)
  assert.equal(canRenderInvestigation(result), true)
  assert.equal(getFailureHeading(result), 'Partial results')
  assert.equal(getResponsePresentation(result).variant, 'warning')
  assert.doesNotMatch(getResponseMessage(result), /secret|stack trace/i)
})

test('completed deterministic evidence remains visible after narrative failure', () => {
  const result = response('response_generation_failed', '', {
    investigation: {
      deterministic_assessment: true,
      summary: { status: 'complete' },
    },
  })

  assert.equal(canRenderInvestigation(result), true)
  assert.equal(canRenderRagReferences(result), false)
})

test('RAG section is hidden unless retrieval was requested or attempted', () => {
  assert.equal(shouldRenderRagSection(response('provider_unavailable', '', {
    success: true,
    rag_retrieval: { status: 'not_requested', returned_count: 0, references: [] },
  })), false)
  assert.equal(shouldRenderRagSection(response('provider_unavailable', '', {
    success: true,
    rag_retrieval: { status: 'retrieved', returned_count: 2, references: [] },
  })), true)
  assert.equal(shouldRenderRagSection(response('provider_unavailable', '', {
    success: false,
    rag_retrieval: { status: 'error', returned_count: 0, references: [] },
  })), true)
})

test('RAG references require the explicit safe-display contract', () => {
  assert.equal(canRenderRagReferences(response('provider_unavailable')), false)
  assert.equal(
    canRenderRagReferences(response('provider_unavailable', '', {
      metadata: { rag_references_safe: true },
    })),
    true,
  )
})

test('safe fallback is used when structured messages are missing or unsafe', () => {
  const missing = response('provider_unavailable', '')
  const unsafe = response('provider_unavailable', 'Traceback: private token and DB error')

  assert.equal(getResponseMessage(missing), 'Response generation is temporarily unavailable. Please try again.')
  assert.equal(getResponseMessage(unsafe), getResponseMessage(missing))
  assert.doesNotMatch(getResponseMessage(unsafe), /Traceback|private token|DB error/)
})

test('unknown failure categories use generic safe error presentation', () => {
  const result = response('future_private_failure', 'raw provider exception details')

  assert.equal(getResponsePresentation(result).variant, 'error')
  assert.equal(getResponseMessage(result), 'The request could not be completed. Please try again.')
  assert.doesNotMatch(getResponseMessage(result), /provider exception/)
})

test('metadata-only categories retain safe fallback presentation', () => {
  const result = response(undefined, '', {
    failure: undefined,
    metadata: { failure_category: 'internal_error' },
    error: 'private exception detail',
  })

  assert.equal(getResponsePresentation(result).variant, 'error')
  assert.equal(getResponseMessage(result), 'The request could not be completed. Please try again.')
})

test('missing failure information never falls back to raw error text', () => {
  const result = response(undefined, '', {
    failure: undefined,
    error: 'private connection string or stack detail',
  })

  assert.equal(
    getResponseMessage(result),
    'The request could not be completed. Please try again.',
  )
})
