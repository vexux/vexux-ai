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
