import { useEffect, useRef, useState } from 'react'
import { LoaderCircle, Send, Wifi, WifiOff } from 'lucide-react'
import { ApiRequestError, checkHealth, investigate } from '../api'
import type { FraudResponse } from '../types'
import { useConversations } from '../conversations'
import { useAuth } from '../auth'
import {
  canRenderRagReferences,
  canRenderInvestigation,
  getResponsePresentation,
  getResponseMessage,
  shouldRenderRagSection,
} from '../errorPresentation'
import InvestigationReport from './InvestigationReport'

function finalRequestOutcome(response: FraudResponse) {
  const event = [...response.trace].reverse().find((item) =>
    item.event_type === 'request_completed' &&
    item.request_id === response.request_id &&
    typeof item.status === 'string'
  )
  return typeof event?.status === 'string' ? event.status : undefined
}

const starters = [
  'Investigate a customer',
  'Find suspicious transaction patterns',
  'Examine shared-device relationships',
  'Explain a customer risk assessment'
]

export default function ChatWorkspace() {
  const { activeId, activeConversation, appendMessage, isLoading, isReady } = useConversations()
  const { user } = useAuth()
  const supportMode = user?.role === 'support'
  const [input, setInput] = useState('')
  const [pendingConversations, setPendingConversations] = useState<Set<string>>(() => new Set())
  const [connected, setConnected] = useState<boolean | null>(null)
  const endRef = useRef<HTMLDivElement>(null)
  const messages = activeConversation.messages
  const executing = pendingConversations.has(activeId)

  useEffect(() => { void checkHealth().then(setConnected); const timer = window.setInterval(() => void checkHealth().then(setConnected), 15000); return () => window.clearInterval(timer) }, [])
  useEffect(() => { setInput('') }, [activeId])
  useEffect(() => { endRef.current?.scrollIntoView({ behavior: 'smooth' }) }, [messages, executing])

  const submit = async (text?: string) => {
    const query = (text ?? input).trim()
    if (!query || executing) return
    const requestConversationId = activeId
    setInput('')
    setPendingConversations((current) => new Set(current).add(requestConversationId))
    try {
      const savedUserMessage = await appendMessage(requestConversationId, {
        id: crypto.randomUUID(),
        role: 'user',
        text: query,
      })
      if (!savedUserMessage) return
      const response = await investigate(query, requestConversationId)
      await appendMessage(requestConversationId, {
        id: crypto.randomUUID(),
        role: 'assistant',
        text: response.success ? undefined : getResponseMessage(response),
        response,
      })
    } catch (error) {
      const errorMessage = error instanceof ApiRequestError && error.kind === 'network_error'
        ? 'The service could not be reached. Please check the connection and try again.'
        : 'The application encountered an unexpected problem. Please try again.'
      await appendMessage(requestConversationId, {
        id: crypto.randomUUID(),
        role: 'assistant',
        text: errorMessage,
      })
    } finally {
      setPendingConversations((current) => {
        const next = new Set(current)
        next.delete(requestConversationId)
        return next
      })
    }
  }


  return (
    <main className="flex h-full min-h-0 flex-col bg-slate-50">
      <header className="flex h-[72px] shrink-0 items-center justify-between border-b border-slate-200 bg-white px-6">
        <div><h1 className="text-lg font-bold text-slate-900">{supportMode ? 'Policy Assistant' : 'AI Investigator'}</h1><p className="mt-0.5 text-xs text-slate-500">{supportMode ? 'General guidance from approved policy reference material' : 'Evidence-led fraud investigation workspace'}</p></div>
        <div className={`flex items-center gap-2 rounded-full border px-3 py-1.5 text-xs font-semibold ${connected ? 'border-teal-200 bg-teal-50 text-teal-700' : connected === false ? 'border-red-200 bg-red-50 text-red-700' : 'border-slate-200 bg-slate-50 text-slate-500'}`}>{connected ? <Wifi className="h-3.5 w-3.5" /> : <WifiOff className="h-3.5 w-3.5" />}{connected ? 'Backend connected' : connected === false ? 'Backend offline' : 'Checking'}</div>
      </header>

      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-4xl px-6 py-6">
          {isLoading && <p role="status" className="mb-4 text-sm text-slate-500">Loading your conversations…</p>}
          {messages.length === 0 && (
            <div className="mx-auto mt-12 max-w-2xl text-center">
              <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-xl bg-blue-600 text-xl font-bold text-white">V</div>
              <h2 className="mt-4 text-xl font-bold text-slate-900">{supportMode ? 'Ask about investigation policies' : 'Start a fraud investigation'}</h2>
              <p className="mt-2 text-sm text-slate-500">{supportMode ? 'Get general guidance from approved policy documents. Customer-specific information is not available to Support.' : 'Use a customer ID to retrieve authoritative customer, transaction, alert, graph, and reference evidence.'}</p>
              {!supportMode && <div className="mt-6 grid gap-2 sm:grid-cols-2">{starters.map((prompt) => <button key={prompt} onClick={() => setInput(prompt === 'Investigate a customer' ? 'Investigate customer ' : prompt)} className="rounded-xl border border-slate-200 bg-white px-4 py-3 text-left text-sm text-slate-700 shadow-sm hover:border-blue-300 hover:bg-blue-50">{prompt}</button>)}</div>}
            </div>
          )}
          <div className="space-y-5">
            {messages.map((message) => {
              const presentation = message.response?.success === false
                ? getResponsePresentation(message.response)
                : undefined
              const presentationClass = presentation?.variant === 'error'
                ? 'border-rose-200 bg-rose-50 text-rose-800'
                : presentation?.variant === 'warning'
                  ? 'border-amber-200 bg-amber-50 text-amber-900'
                  : presentation?.variant === 'info'
                    ? 'border-blue-200 bg-blue-50 text-blue-900'
                    : presentation?.variant === 'neutral'
                      ? 'border-slate-200 bg-slate-100 text-slate-700'
                      : 'border-slate-200 bg-white text-slate-700'
              return (
              <div key={message.id} className={`flex ${message.role === 'user' ? 'justify-end' : 'justify-start'}`}>
                {message.role === 'user' ? (
                  <div className="max-w-[80%] rounded-2xl rounded-br-md bg-blue-600 px-4 py-3 text-sm text-white shadow-sm">{message.text}</div>
                ) : (
                  <div className="w-full max-w-[920px]">
                    <div className="mb-2 flex items-center gap-2 text-xs font-semibold text-slate-500"><span className="flex h-6 w-6 items-center justify-center rounded-md bg-slate-900 text-[10px] text-white">V</span>{supportMode ? 'Vexux Policy Assistant' : 'Vexux Investigator'}</div>
                    {message.text && <div role={presentation?.role ?? 'status'} aria-live={presentation?.role === 'alert' ? 'assertive' : 'polite'} className={`rounded-2xl border px-4 py-3 text-sm shadow-sm ${presentationClass}`}>{presentation && <p className="mb-1 font-semibold">{presentation.heading}</p>}{message.text}{message.response?.request_id && message.response.request_id !== 'unavailable' && <p className="mt-2 text-xs">Request ID: {message.response.request_id}</p>}</div>}
                    {message.response && !message.response.investigation && finalRequestOutcome(message.response) && !['unsupported_query', 'clarification_required', 'missing_customer', 'authorization'].includes(message.response.failure?.category ?? (typeof message.response.metadata.failure_category === 'string' ? message.response.metadata.failure_category : '')) && (
                      <p role="status" className="mt-2 text-xs font-medium text-slate-500">
                        Request outcome: <span className="font-bold uppercase">{finalRequestOutcome(message.response)}</span>
                      </p>
                    )}
                    {message.response?.aggregate_investigation && canRenderInvestigation(message.response) && (
                      <section className="mt-3 space-y-3 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
                        <h2 className="text-lg font-bold text-slate-900">{message.response.aggregate_investigation.narrative.headline}</h2>
                        <p className="text-sm text-slate-600">{message.response.aggregate_investigation.narrative.overview}</p>
                        <div className="grid gap-2 sm:grid-cols-3">
                          {message.response.aggregate_investigation.requested_entities.map((entity) => (
                            <div key={entity} className="rounded-lg border border-slate-200 px-3 py-2 text-sm"><span className="font-semibold text-slate-800">{entity}</span><span className="ml-2 text-xs text-slate-500">{message.response?.aggregate_investigation?.resolved_entities.includes(entity) ? 'resolved' : 'unresolved'}</span></div>
                          ))}
                        </div>
                        {message.response.aggregate_investigation.narrative.key_observations.map((observation, index) => (
                          <p key={index} className="text-sm text-slate-700">• {observation.text}</p>
                        ))}
                        {message.response.aggregate_investigation.narrative.recommended_follow_up.map((item, index) => (
                          <p key={index} className="rounded-lg border border-blue-100 bg-blue-50 px-3 py-2 text-sm text-blue-950">Recommended follow-up: {item}</p>
                        ))}
                        {message.response.aggregate_investigation.entity_results.map((report) => (
                          <InvestigationReport key={report.summary.customer_id} report={report} trace={message.response?.trace} sessionId={message.response?.session_id} userId={message.response?.user_id} />
                        ))}
                      </section>
                    )}
                    {message.response?.investigation && canRenderInvestigation(message.response) && (
                      <InvestigationReport
                        report={message.response.investigation}
                        trace={message.response.trace}
                        responseMetadata={message.response.metadata}
                        sessionId={message.response.session_id}
                        userId={message.response.user_id}
                      />
                    )}
                    {message.response?.success && typeof message.response.output === 'string' && <div className="mt-3 rounded-2xl border border-slate-200 bg-white px-4 py-3 text-sm text-slate-700 shadow-sm">{message.response.output}</div>}
                    {message.response?.rag_retrieval && shouldRenderRagSection(message.response) && canRenderInvestigation(message.response) && (
                      <section className="mt-3 rounded-xl border border-slate-200 bg-white p-4">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <h3 className="text-xs font-bold uppercase text-slate-500">{message.response.success ? 'Knowledge Retrieved · RAG Evidence' : 'Retrieved References · No Answer Generated'}</h3>
                          <span className="rounded-full bg-slate-100 px-2 py-1 text-xs font-semibold text-slate-600">{message.response.rag_retrieval.status.replaceAll('_', ' ')}</span>
                        </div>
                        {!message.response.success && canRenderRagReferences(message.response) && message.response.rag_retrieval.status === 'retrieved' && <p className="mt-2 text-sm text-amber-800">These references were retrieved as context, but final answer generation failed. They are not a generated answer.</p>}
                        {message.response.rag_retrieval.status === 'error' && <p className="mt-2 text-sm text-rose-700">Policy reference retrieval failed. Please try again.</p>}
                        {message.response.rag_retrieval.status === 'no_results' && <p className="mt-2 text-sm text-slate-500">No sufficiently relevant policy context was returned.</p>}
                        {message.response.rag_retrieval.status === 'not_requested' && <p className="mt-2 text-sm text-slate-500">Policy RAG was not requested for this question.</p>}
                        {canRenderRagReferences(message.response) && message.response.rag_retrieval.references.map((reference, index) => (
                          <details key={`${reference.source ?? 'source'}-${index}`} className="mt-2 rounded-lg border border-slate-100 px-3 py-2">
                            <summary className="cursor-pointer text-sm font-semibold text-slate-700">{reference.document_name || reference.source || 'Reference'}{reference.section_title ? ` — ${reference.section_title}` : ''}{typeof reference.score === 'number' ? ` · score ${reference.score.toFixed(3)}` : ''}</summary>
                            {reference.excerpt ? <p className="mt-2 whitespace-pre-wrap text-xs leading-5 text-slate-600">{reference.excerpt}</p> : <p className="mt-2 text-xs text-slate-500">No excerpt metadata was returned.</p>}
                          </details>
                        ))}
                        {typeof message.response.rag_retrieval.filtered_count === 'number' && message.response.rag_retrieval.filtered_count > 0 && <p className="mt-2 text-xs text-slate-500">{message.response.rag_retrieval.filtered_count} candidate result(s) removed by relevance filtering.</p>}
                      </section>
                    )}
                  </div>
                )}
              </div>
              )
            })}
            {executing && <div className="flex items-center gap-2 text-sm text-slate-500"><LoaderCircle className="h-4 w-4 animate-spin" />Running investigation workflow...</div>}
            <div ref={endRef} />
          </div>
        </div>
      </div>

      <div className="shrink-0 border-t border-slate-200 bg-white px-6 py-4">
        <div className="mx-auto max-w-4xl">
          <div className="flex items-end gap-2 rounded-xl border border-slate-300 bg-white p-2 shadow-sm focus-within:border-blue-500 focus-within:ring-2 focus-within:ring-blue-100">
            <textarea value={input} onChange={(event) => setInput(event.target.value)} onKeyDown={(event) => { if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); void submit() } }} rows={2} disabled={isLoading || !isReady} placeholder={supportMode ? 'Ask about approved investigation policies…' : 'Ask to investigate a customer or follow up…'} className="max-h-32 min-h-[44px] flex-1 resize-none border-0 px-2 py-2 text-sm outline-none disabled:bg-slate-50" />
            <button onClick={() => void submit()} disabled={isLoading || !isReady || !input.trim() || executing} className="mb-0.5 flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-blue-600 text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:bg-slate-300"><Send className="h-4 w-4" /></button>
          </div>
          <div className="mt-2 text-[11px] text-slate-400">Enter to send · Shift+Enter for a new line · Session memory is in-process only</div>
        </div>
      </div>
    </main>
  )
}
