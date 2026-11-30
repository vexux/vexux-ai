import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import {
  appendConversationMessage,
  createConversation as newConversation,
  MAX_CONVERSATIONS,
  restoreConversationState,
  type Conversation,
  type ConversationMessage,
} from './conversationState'
export type { Conversation, ConversationMessage } from './conversationState'

interface ConversationState {
  conversations: Conversation[]
  activeId: string
  activeConversation: Conversation
  createConversation: () => string
  selectConversation: (id: string) => void
  appendMessage: (id: string, message: ConversationMessage) => void
}

const STORAGE_KEY = 'vexux.conversations.v1'
const ConversationContext = createContext<ConversationState | null>(null)

export function ConversationProvider({ children }: { children: ReactNode }) {
  const restored = useMemo(() => {
    try {
      return restoreConversationState(localStorage.getItem(STORAGE_KEY))
    } catch {
      return restoreConversationState(null)
    }
  }, [])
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
    const conversation = newConversation()
    setConversations((current) => [conversation, ...current].slice(0, MAX_CONVERSATIONS))
    setActiveId(conversation.id)
    return conversation.id
  }, [])

  const selectConversation = useCallback((id: string) => {
    setActiveId((current) => current === id ? current : id)
  }, [])

  const appendMessage = useCallback((id: string, message: ConversationMessage) => {
    setConversations((current) => appendConversationMessage(current, id, message))
  }, [])

  const activeConversation = conversations.find((conversation) => conversation.id === activeId) ?? conversations[0]
  const value = useMemo(() => ({ conversations, activeId, activeConversation, createConversation, selectConversation, appendMessage }), [conversations, activeId, activeConversation, createConversation, selectConversation, appendMessage])
  return <ConversationContext.Provider value={value}>{children}</ConversationContext.Provider>
}

export function useConversations() {
  const context = useContext(ConversationContext)
  if (!context) throw new Error('useConversations must be used inside ConversationProvider')
  return context
}
