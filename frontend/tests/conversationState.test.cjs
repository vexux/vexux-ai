const assert = require('node:assert/strict')
const test = require('node:test')

const statePromise = import('../src/conversationState.ts')

test('switching conversations and late responses preserve the request conversation', async () => {
  const { appendConversationMessage, createConversation } = await statePromise
  const first = createConversation('First', () => 'conversation-a', '2026-01-01T00:00:00Z')
  const second = createConversation('Second', () => 'conversation-b', '2026-01-01T00:00:00Z')
  let conversations = [first, second]
  let activeId = first.id

  conversations = appendConversationMessage(conversations, first.id, {
    id: 'a-user',
    role: 'user',
    text: 'Investigate C1001',
  })
  activeId = second.id
  conversations = appendConversationMessage(conversations, second.id, {
    id: 'b-user',
    role: 'user',
    text: 'Investigate C1002',
  })

  conversations = appendConversationMessage(conversations, first.id, {
    id: 'a-response',
    role: 'assistant',
    text: 'C1001 result',
  })

  assert.equal(activeId, second.id)
  assert.deepEqual(conversations[0].messages.map((message) => message.id), ['a-user', 'a-response'])
  assert.deepEqual(conversations[1].messages.map((message) => message.id), ['b-user'])
})

test('creating a conversation does not capture an earlier pending response', async () => {
  const { appendConversationMessage, createConversation } = await statePromise
  const first = createConversation('First', () => 'conversation-a', '2026-01-01T00:00:00Z')
  let conversations = appendConversationMessage([first], first.id, {
    id: 'a-user',
    role: 'user',
    text: 'Investigate C1001',
  })
  const second = createConversation('New investigation', () => 'conversation-new', '2026-01-02T00:00:00Z')
  conversations = [second, ...conversations]
  conversations = appendConversationMessage(conversations, first.id, {
    id: 'a-response',
    role: 'assistant',
    text: 'Late response for A',
  })

  assert.deepEqual(conversations[0].messages, [])
  assert.deepEqual(conversations[1].messages.map((message) => message.id), ['a-user', 'a-response'])
})

test('refresh restoration retains independent conversation histories', async () => {
  const { appendConversationMessage, createConversation, restoreConversationState } = await statePromise
  const first = createConversation('First', () => 'conversation-a', '2026-01-01T00:00:00Z')
  const second = createConversation('Second', () => 'conversation-b', '2026-01-02T00:00:00Z')
  let conversations = appendConversationMessage([first, second], first.id, {
    id: 'a-user',
    role: 'user',
    text: 'Investigate C1001',
  })
  conversations = appendConversationMessage(conversations, second.id, {
    id: 'b-user',
    role: 'user',
    text: 'Investigate C1002',
  })
  const restored = restoreConversationState(JSON.stringify({
    conversations,
    activeId: second.id,
  }), () => 'fallback')

  assert.equal(restored.activeId, second.id)
  assert.deepEqual(restored.conversations.map((conversation) => conversation.messages[0].id), ['a-user', 'b-user'])
})

test('renaming trims and persists a manually assigned title', async () => {
  const { createConversation, renameConversation, restoreConversationState } = await statePromise
  const conversation = createConversation('New investigation', () => 'conversation-a', '2026-01-01T00:00:00Z')
  const renamed = renameConversation([conversation], conversation.id, '  Account review   notes  ', '2026-01-02T00:00:00Z')
  const restored = restoreConversationState(JSON.stringify({
    conversations: renamed,
    activeId: conversation.id,
  }))

  assert.equal(renamed[0].title, 'Account review notes')
  assert.equal(renamed[0].titleManuallySet, true)
  assert.equal(renamed[0].updatedAt, '2026-01-02T00:00:00Z')
  assert.equal(restored.conversations[0].title, 'Account review notes')
  assert.equal(restored.conversations[0].titleManuallySet, true)
})

test('empty conversation titles are rejected without changing state', async () => {
  const { createConversation, renameConversation } = await statePromise
  const conversation = createConversation('Keep this title', () => 'conversation-a')
  const conversations = [conversation]

  assert.equal(renameConversation(conversations, conversation.id, ' \t\n '), conversations)
  assert.equal(conversation.title, 'Keep this title')
})

test('automatic message titles do not overwrite a manual title', async () => {
  const { appendConversationMessage, createConversation, renameConversation } = await statePromise
  const conversation = createConversation('New investigation', () => 'conversation-a')
  const renamed = renameConversation([conversation], conversation.id, 'Manual title')
  const withMessage = appendConversationMessage(renamed, conversation.id, {
    id: 'a-user',
    role: 'user',
    text: 'Investigate C1001',
  })

  assert.equal(withMessage[0].title, 'Manual title')
  assert.equal(withMessage[0].titleManuallySet, true)
})

test('legacy saved conversations restore with automatic title behavior enabled', async () => {
  const { appendConversationMessage, restoreConversationState } = await statePromise
  const legacyConversation = {
    id: 'legacy',
    title: 'Legacy title',
    createdAt: '2026-01-01T00:00:00Z',
    updatedAt: '2026-01-01T00:00:00Z',
    messages: [],
  }
  const restored = restoreConversationState(JSON.stringify({
    conversations: [legacyConversation],
    activeId: 'legacy',
  }))
  const withMessage = appendConversationMessage(restored.conversations, 'legacy', {
    id: 'legacy-user',
    role: 'user',
    text: 'Investigate C1001',
  })

  assert.equal(restored.conversations[0].titleManuallySet, false)
  assert.equal(withMessage[0].title, 'Investigate C1001')
})

test('Support policy citations survive conversation persistence and restore', async () => {
  const { appendConversationMessage, createConversation, restoreConversationState } = await statePromise
  const conversation = createConversation('Policy question', () => 'support-conversation')
  const citations = [{
    document_id: 'approved-policy',
    title: 'Approved policy',
    version: '2',
    section: 'Verification',
    page_number: null,
  }]
  const withAnswer = appendConversationMessage([conversation], conversation.id, {
    id: 'support-answer',
    role: 'assistant',
    text: 'Use the approved verification procedure.',
    citations,
  })
  const restored = restoreConversationState(JSON.stringify({
    conversations: withAnswer,
    activeId: conversation.id,
  }))

  assert.deepEqual(restored.conversations[0].messages[0].citations, citations)
})

test('deleting an inactive conversation keeps the active conversation', async () => {
  const { createConversation, deleteConversation } = await statePromise
  const first = createConversation('First', () => 'conversation-a')
  const second = createConversation('Second', () => 'conversation-b')
  const result = deleteConversation([first, second], second.id, first.id)

  assert.equal(result.activeId, second.id)
  assert.deepEqual(result.conversations.map((conversation) => conversation.id), [second.id])
})

test('deleting the active conversation selects another available conversation', async () => {
  const { createConversation, deleteConversation } = await statePromise
  const first = createConversation('First', () => 'conversation-a')
  const second = createConversation('Second', () => 'conversation-b')
  const result = deleteConversation([first, second], first.id, first.id)

  assert.equal(result.activeId, second.id)
  assert.deepEqual(result.conversations.map((conversation) => conversation.id), [second.id])
})

test('deleting the final conversation creates a fresh empty conversation', async () => {
  const { createConversation, deleteConversation } = await statePromise
  const original = createConversation('Only conversation', () => 'conversation-a')
  const result = deleteConversation([original], original.id, original.id, () => 'fresh-conversation', '2026-01-03T00:00:00Z')

  assert.equal(result.activeId, 'fresh-conversation')
  assert.equal(result.conversations.length, 1)
  assert.equal(result.conversations[0].title, 'New investigation')
  assert.deepEqual(result.conversations[0].messages, [])
  assert.equal(result.conversations[0].createdAt, '2026-01-03T00:00:00Z')
})

test('deleted conversations do not return after restoration or late responses', async () => {
  const { appendConversationMessage, createConversation, deleteConversation, restoreConversationState } = await statePromise
  const original = createConversation('Pending request', () => 'conversation-a')
  const withRequest = appendConversationMessage([original], original.id, {
    id: 'a-user',
    role: 'user',
    text: 'Investigate C1001',
  })
  const deleted = deleteConversation(withRequest, original.id, original.id, () => 'fresh-conversation')
  const afterLateResponse = appendConversationMessage(deleted.conversations, original.id, {
    id: 'a-response',
    role: 'assistant',
    text: 'Late result',
  })
  const restored = restoreConversationState(JSON.stringify({
    conversations: afterLateResponse,
    activeId: deleted.activeId,
  }))

  assert.deepEqual(afterLateResponse.map((conversation) => conversation.id), ['fresh-conversation'])
  assert.equal(restored.conversations.some((conversation) => conversation.id === original.id), false)
  assert.deepEqual(restored.conversations[0].messages, [])
})

test('late responses remain attached to their surviving conversation after switching', async () => {
  const { appendConversationMessage, createConversation, deleteConversation } = await statePromise
  const pending = createConversation('Pending', () => 'conversation-a')
  const surviving = createConversation('Surviving', () => 'conversation-b')
  let state = appendConversationMessage([pending, surviving], pending.id, {
    id: 'a-user',
    role: 'user',
    text: 'Investigate C1001',
  })
  state = deleteConversation(state, pending.id, pending.id).conversations
  const activeId = surviving.id
  state = appendConversationMessage(state, surviving.id, {
    id: 'b-user',
    role: 'user',
    text: 'Investigate C1002',
  })
  state = appendConversationMessage(state, pending.id, {
    id: 'a-response',
    role: 'assistant',
    text: 'Late deleted result',
  })
  state = appendConversationMessage(state, surviving.id, {
    id: 'b-response',
    role: 'assistant',
    text: 'C1002 result',
  })

  assert.equal(activeId, surviving.id)
  assert.deepEqual(state.map((conversation) => conversation.id), [surviving.id])
  assert.deepEqual(state[0].messages.map((message) => message.id), ['b-user', 'b-response'])
})
