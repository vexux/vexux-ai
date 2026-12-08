import { Activity, BookOpen, Bot, BriefcaseBusiness, Check, Ellipsis, Inbox, LayoutDashboard, LogOut, MessageCircle, Pencil, Plus, Trash2, X } from 'lucide-react'
import { useState } from 'react'
import { NavLink } from 'react-router-dom'
import type { AuthenticatedUser } from '../api'
import type { Conversation } from '../conversations'

interface Props {
  onNewConversation: () => void
  onSelectConversation: (id: string) => void
  onRenameConversation: (id: string, title: string) => void
  onDeleteConversation: (id: string) => void
  conversations: Conversation[]
  activeId: string
  currentUser: AuthenticatedUser
  onLogout: () => void
  canInvestigate: boolean
  canReadDashboard: boolean
  canReadStatus: boolean
  canUseConversations: boolean
  isSupport: boolean
  workspacePath: string
  conversationsLoading: boolean
}

export default function Sidebar({
  onNewConversation,
  onSelectConversation,
  onRenameConversation,
  onDeleteConversation,
  conversations,
  activeId,
  currentUser,
  onLogout,
  canInvestigate,
  canReadDashboard,
  canReadStatus,
  canUseConversations,
  isSupport,
  workspacePath,
  conversationsLoading,
}: Props) {
  const [menuConversationId, setMenuConversationId] = useState<string | null>(null)
  const [editingConversationId, setEditingConversationId] = useState<string | null>(null)
  const [titleDraft, setTitleDraft] = useState('')
  const [titleError, setTitleError] = useState(false)

  const beginRename = (conversation: Conversation) => {
    setTitleDraft(conversation.title)
    setTitleError(false)
    setEditingConversationId(conversation.id)
    setMenuConversationId(null)
  }

  const saveRename = (event: React.FormEvent<HTMLFormElement>, conversationId: string) => {
    event.preventDefault()
    const title = titleDraft.trim()
    if (!title) {
      setTitleError(true)
      return
    }
    onRenameConversation(conversationId, title)
    setEditingConversationId(null)
    setTitleError(false)
  }

  return (
    <aside className="flex h-full w-16 shrink-0 flex-col bg-slate-950 px-2 py-4 text-slate-200 sm:w-[224px] sm:px-3">
      <div className="flex items-center justify-center gap-2 px-1 pb-5 sm:justify-start sm:px-2">
        <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-blue-600 text-sm font-bold text-white">V</div>
        <div className="hidden sm:block"><div className="text-sm font-bold text-white">Vexux AI</div><div className="text-[11px] text-slate-400">Fraud Intelligence</div></div>
      </div>
      <nav className="space-y-1">
        {canReadDashboard && <NavLink aria-label="Dashboard" title="Dashboard" to="/dashboard" className={({ isActive }) => `flex items-center justify-center gap-3 rounded-lg px-2 py-2.5 text-sm sm:justify-start sm:px-3 ${isActive ? 'bg-slate-800 text-white' : 'text-slate-300 hover:bg-slate-900'}`}><LayoutDashboard className="h-4 w-4 shrink-0" /><span className="hidden sm:inline">Dashboard</span></NavLink>}
        {canInvestigate && <NavLink aria-label="AI Investigator" title="AI Investigator" to="/investigator" className={({ isActive }) => `flex items-center justify-center gap-3 rounded-lg px-2 py-2.5 text-sm sm:justify-start sm:px-3 ${isActive ? 'bg-slate-800 text-white' : 'text-slate-300 hover:bg-slate-900'}`}><Bot className="h-4 w-4 shrink-0" /><span className="hidden sm:inline">AI Investigator</span></NavLink>}
        {canInvestigate && <NavLink aria-label="Support referrals" title="Support referrals" to="/investigator/referrals" className={({ isActive }) => `flex items-center justify-center gap-3 rounded-lg px-2 py-2.5 text-sm sm:justify-start sm:px-3 ${isActive ? 'bg-slate-800 text-white' : 'text-slate-300 hover:bg-slate-900'}`}><Inbox className="h-4 w-4 shrink-0" /><span className="hidden sm:inline">Support referrals</span></NavLink>}
        {isSupport && <NavLink aria-label="Support Dashboard" title="Support Dashboard" to="/support" end className={({ isActive }) => `flex items-center justify-center gap-3 rounded-lg px-2 py-2.5 text-sm sm:justify-start sm:px-3 ${isActive ? 'bg-slate-800 text-white' : 'text-slate-300 hover:bg-slate-900'}`}><LayoutDashboard className="h-4 w-4 shrink-0" /><span className="hidden sm:inline">Support Dashboard</span></NavLink>}
        {isSupport && <NavLink aria-label="Support Cases" title="Support Cases" to="/support/cases" end className={({ isActive }) => `flex items-center justify-center gap-3 rounded-lg px-2 py-2.5 text-sm sm:justify-start sm:px-3 ${isActive ? 'bg-slate-800 text-white' : 'text-slate-300 hover:bg-slate-900'}`}><BriefcaseBusiness className="h-4 w-4 shrink-0" /><span className="hidden sm:inline">Support Cases</span></NavLink>}
        {isSupport && <NavLink aria-label="Policy Library" title="Policy Library" to="/support/policies" className={({ isActive }) => `flex items-center justify-center gap-3 rounded-lg px-2 py-2.5 text-sm sm:justify-start sm:px-3 ${isActive ? 'bg-slate-800 text-white' : 'text-slate-300 hover:bg-slate-900'}`}><BookOpen className="h-4 w-4 shrink-0" /><span className="hidden sm:inline">Policy Library</span></NavLink>}
        {isSupport && <NavLink aria-label="Policy Assistant" title="Policy Assistant" to={workspacePath} className={({ isActive }) => `flex items-center justify-center gap-3 rounded-lg px-2 py-2.5 text-sm sm:justify-start sm:px-3 ${isActive ? 'bg-slate-800 text-white' : 'text-slate-300 hover:bg-slate-900'}`}><MessageCircle className="h-4 w-4 shrink-0" /><span className="hidden sm:inline">Policy Assistant</span></NavLink>}
        {canReadStatus && <NavLink aria-label="System Status" title="System Status" to="/status" className={({ isActive }) => `flex items-center justify-center gap-3 rounded-lg px-2 py-2.5 text-sm sm:justify-start sm:px-3 ${isActive ? 'bg-slate-800 text-white' : 'text-slate-300 hover:bg-slate-900'}`}><Activity className="h-4 w-4 shrink-0" /><span className="hidden sm:inline">System Status</span></NavLink>}
      </nav>
      {canUseConversations && (
        <>
          <button aria-label={isSupport ? 'New support conversation' : 'New investigation conversation'} title={isSupport ? 'New support conversation' : 'New investigation conversation'} onClick={onNewConversation} disabled={conversationsLoading} className="mt-5 flex items-center justify-center gap-2 rounded-lg border border-slate-700 px-2 py-2 text-sm text-slate-200 hover:bg-slate-900 disabled:cursor-not-allowed disabled:opacity-50 sm:px-3"><Plus className="h-4 w-4 shrink-0" /><span className="hidden sm:inline">New conversation</span></button>
          <div className="mt-4 min-h-0 flex-1 overflow-y-auto">
            <p className="hidden px-3 pb-2 text-[10px] font-bold uppercase tracking-wide text-slate-500 sm:block">{isSupport ? 'Support conversations' : 'Conversations'}</p>
            <div className="space-y-1">
              {conversations.map((conversation) => {
                const editing = editingConversationId === conversation.id
                const menuOpen = menuConversationId === conversation.id
                const displayTitle = isSupport
                  && conversation.title === 'New investigation'
                  && conversation.messages.length === 0
                  ? 'New support conversation'
                  : conversation.title
                return (
                  <div key={conversation.id} className="group relative">
                    {editing ? (
                      <form onSubmit={(event) => saveRename(event, conversation.id)} className="space-y-1">
                        <div className="flex items-center gap-1">
                          <input
                            autoFocus
                            aria-label={`New title for ${displayTitle}`}
                            aria-invalid={titleError}
                            value={titleDraft}
                            onChange={(event) => { setTitleDraft(event.target.value); setTitleError(false) }}
                            onKeyDown={(event) => {
                              if (event.key === 'Escape') {
                                setEditingConversationId(null)
                                setTitleError(false)
                              }
                            }}
                            className="min-w-0 flex-1 rounded-md border border-slate-600 bg-slate-900 px-2 py-2 text-xs text-white outline-none focus:border-blue-400 focus:ring-1 focus:ring-blue-400"
                          />
                          <button type="submit" aria-label="Save conversation title" title="Save title" className="rounded p-1.5 text-emerald-300 hover:bg-slate-800 focus:outline-none focus:ring-2 focus:ring-blue-400"><Check className="h-4 w-4" /></button>
                          <button type="button" aria-label="Cancel renaming conversation" title="Cancel" onClick={() => { setEditingConversationId(null); setTitleError(false) }} className="rounded p-1.5 text-slate-400 hover:bg-slate-800 focus:outline-none focus:ring-2 focus:ring-blue-400"><X className="h-4 w-4" /></button>
                        </div>
                        {titleError && <p role="alert" className="px-1 text-[11px] text-rose-300">Title cannot be empty.</p>}
                      </form>
                    ) : (
                      <div className="flex items-center">
                        <button
                          type="button"
                          title={displayTitle}
                          aria-current={conversation.id === activeId ? 'page' : undefined}
                          onClick={() => onSelectConversation(conversation.id)}
                          className={`flex min-w-0 flex-1 items-center rounded-lg px-2 py-2 text-left text-xs focus:outline-none focus:ring-2 focus:ring-blue-400 sm:px-3 ${conversation.id === activeId ? 'bg-slate-800 text-white' : 'text-slate-400 hover:bg-slate-900 hover:text-slate-200'}`}
                        >
                          <span className="hidden truncate sm:block">{displayTitle}</span>
                          <span className={`mx-auto h-2 w-2 rounded-full sm:hidden ${conversation.id === activeId ? 'bg-blue-400' : 'bg-slate-600'}`} />
                        </button>
                        <button
                          type="button"
                          aria-label={`Actions for ${displayTitle}`}
                          aria-expanded={menuOpen}
                          aria-controls={`conversation-menu-${conversation.id}`}
                          title={`Actions for ${displayTitle}`}
                          onClick={() => setMenuConversationId(menuOpen ? null : conversation.id)}
                          className="rounded p-1.5 text-slate-400 opacity-100 hover:bg-slate-800 hover:text-white focus:outline-none focus:ring-2 focus:ring-blue-400 sm:opacity-0 sm:group-hover:opacity-100 sm:group-focus-within:opacity-100"
                        >
                          <Ellipsis className="h-4 w-4" />
                        </button>
                        <div
                          id={`conversation-menu-${conversation.id}`}
                          role="group"
                          aria-label={`Conversation actions for ${displayTitle}`}
                          hidden={!menuOpen}
                          onKeyDown={(event) => {
                            if (event.key === 'Escape') setMenuConversationId(null)
                          }}
                          className="absolute right-0 top-full z-20 mt-1 w-40 rounded-lg border border-slate-700 bg-slate-900 p-1 shadow-xl"
                        >
                          <button
                            type="button"
                            onClick={() => beginRename({ ...conversation, title: displayTitle })}
                            className="flex w-full items-center gap-2 rounded px-2 py-2 text-left text-xs text-slate-200 hover:bg-slate-800 focus:bg-slate-800 focus:outline-none"
                          >
                            <Pencil className="h-3.5 w-3.5" /> Rename
                          </button>
                          <button
                            type="button"
                            onClick={() => { setMenuConversationId(null); onDeleteConversation(conversation.id) }}
                            className="flex w-full items-center gap-2 rounded px-2 py-2 text-left text-xs text-rose-300 hover:bg-slate-800 focus:bg-slate-800 focus:outline-none"
                          >
                            <Trash2 className="h-3.5 w-3.5" /> Delete
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          </div>
          <div className="mt-2 hidden px-2 text-[11px] text-slate-500 sm:block">{isSupport ? 'Support workspace' : 'Investigator workspace'}</div>
        </>
      )}
      <div className="mt-auto border-t border-slate-800 pt-3">
        <div className="hidden min-w-0 px-2 sm:block">
          <p className="truncate text-xs font-semibold text-white">{currentUser.display_name}</p>
          <p className="mt-0.5 truncate text-[11px] capitalize text-slate-400">{currentUser.role} · {currentUser.security_role}</p>
        </div>
        <button
          type="button"
          onClick={onLogout}
          aria-label="Sign out"
          title={`Sign out ${currentUser.display_name} (${currentUser.role})`}
          className="mt-2 flex w-full items-center justify-center gap-2 rounded-lg px-2 py-2 text-xs font-medium text-slate-300 hover:bg-slate-900 hover:text-white focus:outline-none focus:ring-2 focus:ring-blue-400 sm:justify-start sm:px-3"
        >
          <LogOut className="h-4 w-4 shrink-0" />
          <span className="sm:hidden" aria-hidden="true">{currentUser.display_name.slice(0, 1)}</span>
          <span className="hidden sm:inline">Sign out</span>
        </button>
      </div>
    </aside>
  )
}
