import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import {
  appendConversationRecordMessage,
  createConversationRecord,
  deleteConversationRecord,
  getConversations,
  renameConversationRecord,
} from './api'
import { createConversation as makeConversation, type Conversation, type ConversationMessage } from './conversationState'
export type { Conversation, ConversationMessage } from './conversationState'

interface ConversationState {
  conversations: Conversation[]
  activeId: string
  activeConversation: Conversation
  isLoading: boolean
  isReady: boolean
  error: string | null
  clearError: () => void
  createConversation: () => Promise<string | null>
  selectConversation: (id: string) => void
  renameConversation: (id: string, title: string) => Promise<void>
  deleteConversation: (id: string) => Promise<void>
  appendMessage: (id: string, message: ConversationMessage) => Promise<boolean>
}

const ConversationContext = createContext<ConversationState | null>(null)
const EMPTY_CONVERSATION = makeConversation()

export function ConversationProvider({ children }: { children: ReactNode }) {
  const [conversations, setConversations] = useState<Conversation[]>([])
  const [activeId, setActiveId] = useState('')
  const [isLoading, setIsLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let active = true
    void getConversations()
      .then((items) => {
        if (!active) return
        setConversations(items)
        setActiveId(items[0]?.id ?? '')
      })
      .catch((reason: unknown) => {
        if (active) setError(reason instanceof Error ? reason.message : 'Conversation lookup failed.')
      })
      .finally(() => {
        if (active) setIsLoading(false)
      })
    return () => { active = false }
  }, [])

  const clearError = useCallback(() => setError(null), [])

  const createConversation = useCallback(async () => {
    const conversation = makeConversation()
    try {
      const saved = await createConversationRecord(conversation)
      setConversations((current) => [saved, ...current].slice(0, 20))
      setActiveId(saved.id)
      setError(null)
      return saved.id
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Conversation creation failed.')
      return null
    }
  }, [])

  const selectConversation = useCallback((id: string) => {
    setActiveId((current) => conversations.some((item) => item.id === id) ? id : current)
  }, [conversations])

  const renameConversation = useCallback(async (id: string, title: string) => {
    try {
      const saved = await renameConversationRecord(id, title)
      setConversations((current) => current.map((item) => item.id === id ? saved : item))
      setError(null)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Conversation rename failed.')
    }
  }, [])

  const deleteConversation = useCallback(async (id: string) => {
    const deletingActive = activeId === id
    try {
      await deleteConversationRecord(id)
      const remaining = await getConversations()
      setConversations(remaining)
      if (deletingActive) setActiveId(remaining[0]?.id ?? '')
      setError(null)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Conversation deletion failed.')
    }
  }, [activeId])

  const appendMessage = useCallback(async (id: string, message: ConversationMessage) => {
    try {
      const saved = await appendConversationRecordMessage(id, message)
      setConversations((current) => current.map((item) => item.id === id ? saved : item))
      setError(null)
      return true
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Conversation message save failed.')
      return false
    }
  }, [])

  const activeConversation = conversations.find((conversation) => conversation.id === activeId)
    ?? conversations[0]
    ?? EMPTY_CONVERSATION
  const value = useMemo(() => ({
    conversations,
    activeId,
    activeConversation,
    isLoading,
    isReady: Boolean(activeId),
    error,
    clearError,
    createConversation,
    selectConversation,
    renameConversation,
    deleteConversation,
    appendMessage,
  }), [
    conversations,
    activeId,
    activeConversation,
    isLoading,
    error,
    clearError,
    createConversation,
    selectConversation,
    renameConversation,
    deleteConversation,
    appendMessage,
  ])
  return <ConversationContext.Provider value={value}>{children}</ConversationContext.Provider>
}

export function useConversations() {
  const context = useContext(ConversationContext)
  if (!context) throw new Error('useConversations must be used inside ConversationProvider')
  return context
}
