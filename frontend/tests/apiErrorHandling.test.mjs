import assert from 'node:assert/strict'
import test from 'node:test'
import { getResponseMessage } from '../src/errorPresentation.ts'

const apiPromise = import('../src/api.ts')

function apiResponse(status, body, raw = false) {
  return {
    ok: status >= 200 && status < 300,
    status,
    async json() {
      if (raw) throw new SyntaxError('private body parsing details')
      return body
    },
  }
}

async function withFetch(fetchImpl, callback) {
  const originalFetch = globalThis.fetch
  const originalWindow = globalThis.window
  globalThis.fetch = fetchImpl
  globalThis.window = { dispatchEvent() {} }
  try {
    const { investigate } = await apiPromise
    await callback(await investigate('Investigate C1001', 'session-1'))
  } finally {
    globalThis.fetch = originalFetch
    if (originalWindow === undefined) delete globalThis.window
    else globalThis.window = originalWindow
  }
}

function structuredFailure(category, message, requestId = 'request-1') {
  return {
    request_id: requestId,
    failure: {
      category,
      request_id: requestId,
      message,
      retryable: true,
    },
  }
}

test('HTTP 403 becomes a safe authorization failure', async () => {
  await withFetch(
    async () => apiResponse(403, { detail: 'private permission implementation detail' }),
    (result) => {
      assert.equal(result.failure.category, 'authorization')
      assert.equal(getResponseMessage(result), 'You are not authorized to access this information.')
      assert.doesNotMatch(JSON.stringify(result), /private permission/)
    },
  )
})

test('HTTP 403 structured failure keeps category and only a safe known message', async () => {
  await withFetch(
    async () => apiResponse(403, structuredFailure(
      'authorization',
      'You are not authorized to access this information.',
    )),
    (result) => {
      assert.equal(result.failure.category, 'authorization')
      assert.equal(result.failure.request_id, 'request-1')
      assert.equal(getResponseMessage(result), 'You are not authorized to access this information.')
    },
  )
})

test('HTTP 4xx structured clarification is preserved as safe guidance', async () => {
  const message = 'Please clarify the fraud-related request or provide a supported customer ID.'
  await withFetch(
    async () => apiResponse(422, structuredFailure('clarification_required', message)),
    (result) => {
      assert.equal(result.failure.category, 'clarification_required')
      assert.equal(getResponseMessage(result), message)
    },
  )
})

test('HTTP 4xx without a structured failure has a safe client-error category', async () => {
  await withFetch(
    async () => apiResponse(422, { detail: 'raw validation exception text' }),
    (result) => {
      assert.equal(result.failure.category, 'http_client_error')
      assert.equal(getResponseMessage(result), 'The request could not be accepted. Check it and try again.')
      assert.doesNotMatch(JSON.stringify(result), /raw validation/)
    },
  )
})

test('HTTP 500 with a structured infrastructure failure uses its safe category', async () => {
  await withFetch(
    async () => apiResponse(500, structuredFailure(
      'infrastructure',
      'The investigation could not be completed because a required data source is unavailable.',
    )),
    (result) => {
      assert.equal(result.failure.category, 'infrastructure')
      assert.equal(getResponseMessage(result), 'The investigation could not be completed because a required data source is unavailable.')
    },
  )
})

test('HTTP 500 without a valid contract is a safe server failure', async () => {
  await withFetch(
    async () => apiResponse(500, { detail: 'database password and traceback' }),
    (result) => {
      assert.equal(result.failure.category, 'server_error')
      assert.equal(getResponseMessage(result), 'The service encountered a problem. Please try again.')
      assert.doesNotMatch(JSON.stringify(result), /password|traceback/)
    },
  )
})

test('HTTP structured messages that are not trusted are replaced with a safe fallback', async () => {
  await withFetch(
    async () => apiResponse(500, structuredFailure(
      'provider_unavailable',
      'Traceback: private provider endpoint and credential',
    )),
    (result) => {
      assert.equal(result.failure.category, 'provider_unavailable')
      assert.equal(getResponseMessage(result), 'Response generation is temporarily unavailable. Please try again.')
      assert.doesNotMatch(JSON.stringify(result), /Traceback|credential/)
    },
  )
})

test('successful HTTP status cannot expose an unsafe structured failure message', async () => {
  const payload = {
    request_id: 'request-1',
    session_id: 'session-1',
    user_id: 'admin',
    success: false,
    output: 'The deterministic assessment remains available.',
    rag_references: [],
    trace: [],
    failure: {
      category: 'response_generation_failed',
      request_id: 'request-1',
      message: 'Traceback: private provider endpoint and credential',
      retryable: true,
    },
    error: 'raw provider exception detail',
    metadata: {},
  }
  await withFetch(
    async () => apiResponse(200, payload),
    (result) => {
      assert.equal(result.success, false)
      assert.equal(result.output, payload.output)
      assert.equal(result.failure.message, '')
      assert.equal(getResponseMessage(result), 'A response could not be generated from the available evidence. Please try again.')
      assert.doesNotMatch(JSON.stringify(result), /Traceback|credential|exception detail/)
    },
  )
})

test('HTTP 403 structured detail is mapped to authorization with its request ID', async () => {
  await withFetch(
    async () => apiResponse(403, {
      detail: structuredFailure(
        'authorization',
        'Customer-specific fraud investigations are not available to Support.',
        'support-request-1',
      ),
    }),
    (result) => {
      assert.equal(result.success, false)
      assert.equal(result.failure.category, 'authorization')
      assert.equal(result.request_id, 'support-request-1')
      assert.equal(getResponseMessage(result), 'You are not authorized to access this information.')
    },
  )
})

test('valid HTTP 200 payload with a null failure field is accepted', async () => {
  await withFetch(
    async () => apiResponse(200, {
      request_id: 'investigation-request-1',
      session_id: 'session-1',
      user_id: 'admin',
      success: true,
      output: null,
      investigation: { summary: { customer_id: 'C1001', status: 'complete' } },
      rag_references: [],
      trace: [],
      failure: null,
      metadata: { request_status: 'completed' },
    }),
    (result) => {
      assert.equal(result.success, true)
      assert.equal(result.request_id, 'investigation-request-1')
      assert.equal(result.investigation.summary.customer_id, 'C1001')
    },
  )
})

test('network connectivity failures are distinct from HTTP failures', async () => {
  await withFetch(
    async () => { throw new TypeError('secret low-level fetch diagnostic') },
    (result) => {
      assert.equal(result.failure.category, 'network_error')
      assert.equal(getResponseMessage(result), 'The service could not be reached. Check the connection and try again.')
      assert.doesNotMatch(JSON.stringify(result), /low-level fetch/)
    },
  )
})

test('malformed success JSON is reported as an unexpected response', async () => {
  await withFetch(
    async () => apiResponse(200, undefined, true),
    (result) => {
      assert.equal(result.failure.category, 'malformed_response')
      assert.equal(getResponseMessage(result), 'The service returned an unexpected response. Please try again.')
      assert.doesNotMatch(JSON.stringify(result), /body parsing details/)
    },
  )
})

test('Support overview uses its dedicated safe API response', async () => {
  const originalFetch = globalThis.fetch
  const expected = {
    conversation_count: 2,
    recent_activity: [{
      title: 'Internal policy question',
      updated_at: '2026-12-08T10:05:00+00:00',
    }],
    customer_lookup_state: 'pending_approval',
    policy_library_state: 'not_configured',
    knowledge_retrieval_state: 'unavailable',
  }
  globalThis.fetch = async (url, init) => {
    assert.equal(new URL(url).pathname, '/api/v1/support/overview')
    assert.equal(init.credentials, 'include')
    return apiResponse(200, expected)
  }
  try {
    const { getSupportOverview } = await apiPromise
    assert.deepEqual(await getSupportOverview(), expected)
  } finally {
    globalThis.fetch = originalFetch
  }
})

test('malformed fraud response contracts are rejected without exposing body details', async () => {
  await withFetch(
    async () => apiResponse(200, {
      request_id: 'request-1',
      success: true,
      output: 'unvalidated private response body',
      error: 'private server exception details',
      rag_references: [],
      metadata: {},
    }),
    (result) => {
      assert.equal(result.success, false)
      assert.equal(result.failure.category, 'malformed_response')
      assert.equal(getResponseMessage(result), 'The service returned an unexpected response. Please try again.')
      assert.doesNotMatch(JSON.stringify(result), /private response body|private server exception/)
    },
  )
})

test('valid success payloads remain compatible with the fraud response contract', async () => {
  const payload = {
    request_id: 'request-1',
    session_id: 'session-1',
    user_id: 'admin',
    success: true,
    output: 'Investigation completed.',
    rag_references: [],
    trace: [],
    metadata: {},
  }
  await withFetch(
    async () => apiResponse(200, payload),
    (result) => {
      assert.equal(result.success, true)
      assert.equal(result.output, payload.output)
    },
  )
})
