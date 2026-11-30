import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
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

interface ConversationState {
  conversations: Conversation[]
  activeId: string
  activeConversation: Conversation
  createConversation: () => string
  selectConversation: (id: string) => void
  updateMessages: (id: string, messages: ConversationMessage[]) => void
}

const STORAGE_KEY = 'vexux.conversations.v1'
const MAX_CONVERSATIONS = 20
const MAX_MESSAGES = 100

function safeTitle(query: string) {
  const title = query.replace(/\s+/g, ' ').trim().slice(0, 48)
  return title || 'New investigation'
}

function makeConversation(title = 'New investigation'): Conversation {
  const now = new Date().toISOString()
  return { id: crypto.randomUUID(), title, createdAt: now, updatedAt: now, messages: [] }
}

function isConversation(value: unknown): value is Conversation {
  if (!value || typeof value !== 'object') return false
  const item = value as Partial<Conversation>
  return typeof item.id === 'string' && typeof item.title === 'string' && typeof item.createdAt === 'string' && typeof item.updatedAt === 'string' && Array.isArray(item.messages)
}

function restoreConversations(): { conversations: Conversation[]; activeId: string } {
  try {
    const stored = localStorage.getItem(STORAGE_KEY)
    if (stored) {
      const parsed = JSON.parse(stored) as { conversations?: unknown[]; activeId?: string }
      const conversations = Array.isArray(parsed.conversations) ? parsed.conversations.filter(isConversation).slice(0, MAX_CONVERSATIONS) : []
      if (conversations.length > 0) {
        const activeId = conversations.some((item) => item.id === parsed.activeId) ? parsed.activeId! : conversations[0].id
        return { conversations, activeId }
      }
    }
  } catch {
    // Invalid or unavailable browser storage is ignored and replaced safely.
  }
  const initial = makeConversation()
  return { conversations: [initial], activeId: initial.id }
}

const ConversationContext = createContext<ConversationState | null>(null)

export function ConversationProvider({ children }: { children: ReactNode }) {
  const restored = useMemo(() => restoreConversations(), [])
  const [conversations, setConversations] = useState<Conversation[]>(restored.conversations)
  const [activeId, setActiveId] = useState(restored.activeId)

  useEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify({ conversations: conversations.slice(0, MAX_CONVERSATIONS), activeId }))
    } catch {
      // Keep in-memory conversations when browser storage is unavailable or full.
    }
  }, [conversations, activeId])

  const createConversation = useCallback(() => {
    const conversation = makeConversation()
    setConversations((current) => [conversation, ...current].slice(0, MAX_CONVERSATIONS))
    setActiveId(conversation.id)
    return conversation.id
  }, [])

  const selectConversation = useCallback((id: string) => {
    setActiveId((current) => current === id ? current : id)
  }, [])

  const updateMessages = useCallback((id: string, messages: ConversationMessage[]) => {
    setConversations((current) => current.map((conversation) => {
      if (conversation.id !== id) return conversation
      const firstUser = messages.find((message) => message.role === 'user' && message.text)
      const nextMessages = messages.slice(-MAX_MESSAGES)
      const nextTitle = conversation.messages.length === 0 && firstUser?.text ? safeTitle(firstUser.text) : conversation.title
      if (conversation.title === nextTitle && JSON.stringify(conversation.messages) === JSON.stringify(nextMessages)) return conversation
      return {
        ...conversation,
        title: nextTitle,
        updatedAt: new Date().toISOString(),
        messages: nextMessages,
      }
    }))
  }, [])

  const activeConversation = conversations.find((conversation) => conversation.id === activeId) ?? conversations[0]
  const value = useMemo(() => ({ conversations, activeId, activeConversation, createConversation, selectConversation, updateMessages }), [conversations, activeId, activeConversation])
  return <ConversationContext.Provider value={value}>{children}</ConversationContext.Provider>
}

export function useConversations() {
  const context = useContext(ConversationContext)
  if (!context) throw new Error('useConversations must be used inside ConversationProvider')
  return context
}
