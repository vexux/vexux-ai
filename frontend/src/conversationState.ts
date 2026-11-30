import type { FraudResponse } from './types'

export interface ConversationMessage {
  id: string
  role: 'user' | 'assistant'
  text?: string
  response?: FraudResponse
}

export interface Conversation {
  id: string
  title: string
  createdAt: string
  updatedAt: string
  messages: ConversationMessage[]
}

export interface ConversationSnapshot {
  conversations: Conversation[]
  activeId: string
}

export const MAX_CONVERSATIONS = 20
const MAX_MESSAGES = 100

function safeTitle(query: string) {
  const title = query.replace(/\s+/g, ' ').trim().slice(0, 48)
  return title || 'New investigation'
}

export function createConversation(
  title = 'New investigation',
  createId: () => string = () => crypto.randomUUID(),
  timestamp = new Date().toISOString(),
): Conversation {
  return {
    id: createId(),
    title,
    createdAt: timestamp,
    updatedAt: timestamp,
    messages: [],
  }
}

export function appendConversationMessage(
  conversations: Conversation[],
  conversationId: string,
  message: ConversationMessage,
): Conversation[] {
  return conversations.map((conversation) => {
    if (conversation.id !== conversationId) return conversation
    if (conversation.messages.some((item) => item.id === message.id)) return conversation
    const messages = [...conversation.messages, message].slice(-MAX_MESSAGES)
    const firstUser = messages.find((item) => item.role === 'user' && item.text)
    const title = conversation.messages.length === 0 && firstUser?.text
      ? safeTitle(firstUser.text)
      : conversation.title
    return {
      ...conversation,
      title,
      updatedAt: new Date().toISOString(),
      messages,
    }
  })
}

function isConversation(value: unknown): value is Conversation {
  if (!value || typeof value !== 'object') return false
  const item = value as Partial<Conversation>
  return typeof item.id === 'string'
    && typeof item.title === 'string'
    && typeof item.createdAt === 'string'
    && typeof item.updatedAt === 'string'
    && Array.isArray(item.messages)
}

export function restoreConversationState(
  serialized: string | null,
  createId: () => string = () => crypto.randomUUID(),
): ConversationSnapshot {
  try {
    if (serialized) {
      const parsed = JSON.parse(serialized) as { conversations?: unknown[]; activeId?: string }
      const conversations = Array.isArray(parsed.conversations)
        ? parsed.conversations.filter(isConversation).slice(0, MAX_CONVERSATIONS)
        : []
      if (conversations.length > 0) {
        const activeId = conversations.some((item) => item.id === parsed.activeId)
          ? parsed.activeId!
          : conversations[0].id
        return { conversations, activeId }
      }
    }
  } catch {
    // Invalid persisted data is replaced with a fresh local conversation.
  }
  const initial = createConversation('New investigation', createId)
  return { conversations: [initial], activeId: initial.id }
}
