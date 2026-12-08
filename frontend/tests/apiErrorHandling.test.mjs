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
    case_count: 1,
    open_case_count: 1,
    pending_escalation_count: 0,
    active_referral_count: 0,
    approved_policy_count: 0,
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

test('Support case filters are sent to the owner-scoped case API', async () => {
  const originalFetch = globalThis.fetch
  let requestedUrl
  globalThis.fetch = async (url, init) => {
    requestedUrl = new URL(url)
    assert.equal(init.credentials, 'include')
    return apiResponse(200, { cases: [] })
  }
  try {
    const { getSupportCases } = await apiPromise
    assert.deepEqual(await getSupportCases({
      query: 'access issue',
      status: 'open',
      priority: 'high',
      referral_status: 'submitted',
    }), [])
    assert.equal(requestedUrl.pathname, '/api/v1/support/cases')
    assert.equal(requestedUrl.searchParams.get('query'), 'access issue')
    assert.equal(requestedUrl.searchParams.get('status'), 'open')
    assert.equal(requestedUrl.searchParams.get('priority'), 'high')
    assert.equal(requestedUrl.searchParams.get('referral_status'), 'submitted')
  } finally {
    globalThis.fetch = originalFetch
  }
})

test('Support case creation omits customer references and submits only the case contract', async () => {
  const originalFetch = globalThis.fetch
  let requestBody
  globalThis.fetch = async (url, init) => {
    assert.equal(new URL(url).pathname, '/api/v1/support/cases')
    requestBody = JSON.parse(init.body)
    return apiResponse(201, {
      case_id: 'case-1',
      title: 'Account access',
      description: 'A customer reports an access issue.',
      category: 'account_support',
      priority: 'normal',
      status: 'open',
      created_by: 'support',
      assigned_to: 'support',
      customer_reference: null,
      created_at: '2026-12-08T10:00:00+00:00',
      updated_at: '2026-12-08T10:00:00+00:00',
      resolved_at: null,
      notes: [],
      activity: [],
      assignments: [],
      escalations: [],
      referrals: [],
    })
  }
  try {
    const { createSupportCase } = await apiPromise
    const created = await createSupportCase({
      title: 'Account access',
      description: 'A customer reports an access issue.',
      category: 'account_support',
      priority: 'normal',
    })
    assert.equal(created.case_id, 'case-1')
    assert.deepEqual(requestBody, {
      title: 'Account access',
      description: 'A customer reports an access issue.',
      category: 'account_support',
      priority: 'normal',
    })
    assert.equal(Object.hasOwn(requestBody, 'customer_reference'), false)
  } finally {
    globalThis.fetch = originalFetch
  }
})

test('Investigator referral actions use the dedicated Investigator API', async () => {
  const originalFetch = globalThis.fetch
  let requestUrl
  let requestBody
  globalThis.fetch = async (url, init) => {
    requestUrl = new URL(url)
    requestBody = JSON.parse(init.body)
    return apiResponse(200, {
      referral_id: 'referral-1',
      case_id: 'case-1',
      reason: 'Customer requested review',
      category: 'suspicious_activity',
      contextual_summary: 'Customer-described contact.',
      created_by: 'support',
      created_at: '2026-12-08T10:00:00+00:00',
      status: 'rejected',
      assigned_investigator: 'investigator',
      updated_at: '2026-12-08T10:01:00+00:00',
      history: [],
    })
  }
  try {
    const { performInvestigatorReferralAction } = await apiPromise
    const result = await performInvestigatorReferralAction(
      'referral-1',
      'reject',
      'Not enough information',
    )
    assert.equal(result.status, 'rejected')
    assert.equal(requestUrl.pathname, '/api/v1/investigator/referrals/referral-1/reject')
    assert.deepEqual(requestBody, { reason: 'Not enough information' })
  } finally {
    globalThis.fetch = originalFetch
  }
})

test('Investigator referral detail loads workflow history from its protected endpoint', async () => {
  const originalFetch = globalThis.fetch
  let requestUrl
  const history = [{
    event_id: 'event-1',
    actor_id: 'investigator',
    event_type: 'start_review',
    from_status: 'submitted',
    to_status: 'under_review',
    message: null,
    created_at: '2026-12-08T10:01:00+00:00',
  }]
  globalThis.fetch = async (url, init) => {
    requestUrl = new URL(url)
    assert.equal(init.credentials, 'include')
    return apiResponse(200, {
      referral_id: 'referral-1',
      case_id: 'case-1',
      reason: 'Customer requested review',
      category: 'suspicious_activity',
      contextual_summary: 'Synthetic test context.',
      created_by: 'support',
      created_at: '2026-12-08T10:00:00+00:00',
      status: 'under_review',
      assigned_investigator: 'investigator',
      updated_at: '2026-12-08T10:01:00+00:00',
      history,
    })
  }
  try {
    const { getInvestigatorReferral } = await apiPromise
    const result = await getInvestigatorReferral('referral-1')
    assert.equal(requestUrl.pathname, '/api/v1/investigator/referrals/referral-1')
    assert.deepEqual(result.history, history)
  } finally {
    globalThis.fetch = originalFetch
  }
})

test('Support chat accepts only well-formed grounded citations', async () => {
  const originalFetch = globalThis.fetch
  const originalWindow = globalThis.window
  globalThis.fetch = async (url) => {
    assert.equal(new URL(url).pathname, '/api/v1/support/chat')
    return apiResponse(200, {
      request_id: 'support-request-1',
      success: true,
      status: 'grounded',
      output: 'The policy requires identity verification.',
      citations: [{
        document_id: 'policy-1',
        title: 'Identity Policy',
        version: '2',
        section: 'Verification',
        page_number: null,
      }],
    })
  }
  globalThis.window = { dispatchEvent() {} }
  try {
    const { supportChat } = await apiPromise
    const result = await supportChat('What verification is required?')
    assert.equal(result.status, 'grounded')
    assert.equal(result.citations[0].title, 'Identity Policy')
    assert.equal(result.citations[0].page_number, null)
  } finally {
    globalThis.fetch = originalFetch
    if (originalWindow === undefined) delete globalThis.window
    else globalThis.window = originalWindow
  }
})

test('malformed Support citation contracts reject raw server details', async () => {
  const originalFetch = globalThis.fetch
  const originalWindow = globalThis.window
  globalThis.fetch = async () => apiResponse(200, {
    request_id: 'support-request-2',
    success: true,
    status: 'grounded',
    output: 'Potentially untrusted answer text.',
    citations: [{
      document_id: 'policy-2',
      title: 'Internal private title',
      version: '1',
      section: 'Overview',
      page_number: 'not-a-page',
      traceback: 'private server exception detail',
    }],
  })
  globalThis.window = { dispatchEvent() {} }
  try {
    const { supportChat } = await apiPromise
    await assert.rejects(
      supportChat('Show policy source'),
      (error) => {
        assert.equal(error.kind, 'malformed_response')
        assert.doesNotMatch(error.message, /private|traceback/i)
        return true
      },
    )
  } finally {
    globalThis.fetch = originalFetch
    if (originalWindow === undefined) delete globalThis.window
    else globalThis.window = originalWindow
  }
})

test('Support chat accepts a no-evidence response without citations', async () => {
  const originalFetch = globalThis.fetch
  const originalWindow = globalThis.window
  globalThis.fetch = async () => apiResponse(200, {
    request_id: 'support-request-3',
    success: true,
    status: 'no_evidence',
    output: 'I cannot establish an answer from the currently available approved policy documents.',
    citations: [],
  })
  globalThis.window = { dispatchEvent() {} }
  try {
    const { supportChat } = await apiPromise
    const result = await supportChat('What is the policy?')
    assert.equal(result.status, 'no_evidence')
    assert.deepEqual(result.citations, [])
  } finally {
    globalThis.fetch = originalFetch
    if (originalWindow === undefined) delete globalThis.window
    else globalThis.window = originalWindow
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
