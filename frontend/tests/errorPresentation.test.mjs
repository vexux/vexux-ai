import assert from 'node:assert/strict'
import test from 'node:test'
import {
  canRenderRagReferences,
  canRenderInvestigation,
  getFailureHeading,
  getResponseMessage,
  isPartialResponse,
} from '../src/errorPresentation.ts'

function response(overrides = {}) {
  return {
    request_id: 'request-1',
    session_id: 'session-1',
    user_id: 'admin',
    success: false,
    rag_references: [],
    trace: [],
    metadata: {},
    ...overrides,
  }
}

test('structured failure controls the user-facing message and heading', () => {
  const result = response({
    error: 'internal provider details',
    investigation: { summary: { status: 'complete' } },
    failure: {
      category: 'provider_unavailable',
      request_id: 'request-1',
      message: 'Response generation is temporarily unavailable. Please try again.',
      retryable: true,
    },
  })

  assert.equal(getResponseMessage(result), result.failure.message)
  assert.equal(getFailureHeading(result), 'Request could not be completed')
  assert.equal(canRenderInvestigation(result), false)
})

test('response-generation failures have a specific heading', () => {
  const result = response({
    failure: {
      category: 'response_generation_failed',
      request_id: 'request-1',
      message: 'A response could not be generated from the available evidence. Please try again.',
      retryable: true,
    },
  })

  assert.equal(getFailureHeading(result), 'Answer generation failed')
})

test('partial investigation responses retain their report and domain explanation', () => {
  const result = response({
    error: 'Some evidence sources were unavailable.',
    investigation: { summary: { status: 'partial' } },
  })

  assert.equal(isPartialResponse(result), true)
  assert.equal(canRenderInvestigation(result), true)
  assert.equal(getFailureHeading(result), 'Partial results')
  assert.equal(getResponseMessage(result), result.error)
})

test('completed deterministic evidence remains visible when narrative generation fails', () => {
  const result = response({
    failure: {
      category: 'response_generation_failed',
      request_id: 'request-1',
      message: 'A response could not be generated from the available evidence. Please try again.',
      retryable: true,
    },
    investigation: {
      deterministic_assessment: true,
      summary: { status: 'complete' },
    },
  })

  assert.equal(canRenderInvestigation(result), true)
  assert.equal(canRenderRagReferences(result), false)
})

test('RAG references require an explicit safe-display contract', () => {
  assert.equal(canRenderRagReferences(response()), false)
  assert.equal(
    canRenderRagReferences(response({ metadata: { rag_references_safe: true } })),
    true,
  )
})

test('unstructured failures use a safe generic message instead of raw details', () => {
  const result = response({ error: 'private connection string or stack detail' })

  assert.equal(
    getResponseMessage(result),
    'The request could not be completed. Please try again.',
  )
})
