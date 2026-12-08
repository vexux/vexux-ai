import { useState } from 'react'
import { Send } from 'lucide-react'
import { supportChat } from '../api'
import { useConversations } from '../conversations'

const CORPUS_NOTICE =
  'Support policy responses are not enabled because an approved policy reference corpus has not been configured. No customer information is available through this assistant.'

export default function SupportWorkspace() {
  const {
    activeId,
    activeConversation,
    appendMessage,
    isLoading,
    isReady,
  } = useConversations()
  const [input, setInput] = useState('')
  const [pending, setPending] = useState(false)

  const submit = async () => {
    const query = input.trim()
    if (!query || pending || !isReady) return
    const conversationId = activeId
    setInput('')
    setPending(true)
    try {
      const saved = await appendMessage(conversationId, {
        id: crypto.randomUUID(),
        role: 'user',
        text: query,
      })
      if (!saved) return
      const response = await supportChat(query)
      await appendMessage(conversationId, {
        id: crypto.randomUUID(),
        role: 'assistant',
        text: response.output,
      })
    } catch {
      await appendMessage(conversationId, {
        id: crypto.randomUUID(),
        role: 'assistant',
        text: 'The Support assistant could not process this request. Please try again later.',
      })
    } finally {
      setPending(false)
    }
  }

  return (
    <main className="flex h-full min-h-0 flex-col bg-slate-50">
      <header className="flex h-[72px] shrink-0 items-center border-b border-slate-200 bg-white px-6">
        <div>
          <h1 className="text-lg font-bold text-slate-900">Support Policy Assistant</h1>
          <p className="mt-0.5 text-xs text-slate-500">Separate Support workspace</p>
        </div>
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-4xl space-y-4 px-6 py-6">
          <p role="status" className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
            {CORPUS_NOTICE}
          </p>
          {isLoading && <p role="status" className="text-sm text-slate-500">Loading your Support conversations…</p>}
          {activeConversation.messages.map((message) => (
            <div key={message.id} className={`flex ${message.role === 'user' ? 'justify-end' : 'justify-start'}`}>
              <p className={`max-w-[80%] whitespace-pre-wrap rounded-2xl px-4 py-3 text-sm ${message.role === 'user' ? 'bg-blue-600 text-white' : 'border border-slate-200 bg-white text-slate-700'}`}>
                {message.text}
              </p>
            </div>
          ))}
          {pending && <p role="status" className="text-sm text-slate-500">Checking Support chat availability…</p>}
        </div>
      </div>
      <div className="shrink-0 border-t border-slate-200 bg-white px-6 py-4">
        <form
          className="mx-auto flex max-w-4xl items-end gap-2"
          onSubmit={(event) => {
            event.preventDefault()
            void submit()
          }}
        >
          <textarea
            aria-label="Support question"
            value={input}
            onChange={(event) => setInput(event.target.value)}
            rows={2}
            disabled={isLoading || !isReady || pending}
            placeholder="Enter a general policy or procedure question"
            className="min-h-[44px] flex-1 resize-none rounded-lg border border-slate-300 px-3 py-2 text-sm outline-none focus:border-blue-500 disabled:bg-slate-50"
          />
          <button
            type="submit"
            aria-label="Send Support question"
            disabled={isLoading || !isReady || pending || !input.trim()}
            className="flex h-10 w-10 items-center justify-center rounded-lg bg-blue-600 text-white disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Send className="h-4 w-4" />
          </button>
        </form>
      </div>
    </main>
  )
}
