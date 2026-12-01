import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import {
  appendConversationMessage,
  createConversation as newConversation,
  deleteConversation as removeConversation,
  MAX_CONVERSATIONS,
  renameConversation as updateConversationTitle,
  restoreConversationState,
  type Conversation,
  type ConversationMessage,
  type ConversationSnapshot,
} from './conversationState'
export type { Conversation, ConversationMessage } from './conversationState'

interface ConversationState {
  conversations: Conversation[]
  activeId: string
  activeConversation: Conversation
  createConversation: () => string
  selectConversation: (id: string) => void
  renameConversation: (id: string, title: string) => void
  deleteConversation: (id: string) => void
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
  const [snapshot, setSnapshot] = useState<ConversationSnapshot>(restored)
  const { conversations, activeId } = snapshot

  useEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify({ conversations: conversations.slice(0, MAX_CONVERSATIONS), activeId }))
    } catch {
      // Keep in-memory conversations when browser storage is unavailable or full.
    }
  }, [conversations, activeId])

  const createConversation = useCallback(() => {
    const conversation = newConversation()
    setSnapshot((current) => ({
      conversations: [conversation, ...current.conversations].slice(0, MAX_CONVERSATIONS),
      activeId: conversation.id,
    }))
    return conversation.id
  }, [])

  const selectConversation = useCallback((id: string) => {
    setSnapshot((current) => current.conversations.some((item) => item.id === id)
      ? { ...current, activeId: id }
      : current)
  }, [])

  const renameConversation = useCallback((id: string, title: string) => {
    setSnapshot((current) => ({
      ...current,
      conversations: updateConversationTitle(current.conversations, id, title),
    }))
  }, [])

  const deleteConversation = useCallback((id: string) => {
    setSnapshot((current) => removeConversation(current.conversations, current.activeId, id))
  }, [])

  const appendMessage = useCallback((id: string, message: ConversationMessage) => {
    setSnapshot((current) => ({
      ...current,
      conversations: appendConversationMessage(current.conversations, id, message),
    }))
  }, [])

  const activeConversation = conversations.find((conversation) => conversation.id === activeId) ?? conversations[0]
  const value = useMemo(() => ({
    conversations,
    activeId,
    activeConversation,
    createConversation,
    selectConversation,
    renameConversation,
    deleteConversation,
    appendMessage,
  }), [conversations, activeId, activeConversation, createConversation, selectConversation, renameConversation, deleteConversation, appendMessage])
  return <ConversationContext.Provider value={value}>{children}</ConversationContext.Provider>
}

export function useConversations() {
  const context = useContext(ConversationContext)
  if (!context) throw new Error('useConversations must be used inside ConversationProvider')
  return context
}
