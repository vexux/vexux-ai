import { Activity, Bot, LayoutDashboard, Plus } from 'lucide-react'
import { NavLink } from 'react-router-dom'
import type { Conversation } from '../conversations'

interface Props {
  onNewConversation: () => void
  onSelectConversation: (id: string) => void
  conversations: Conversation[]
  activeId: string
}

export default function Sidebar({ onNewConversation, onSelectConversation, conversations, activeId }: Props) {
  return (
    <aside className="flex h-full w-16 shrink-0 flex-col bg-slate-950 px-2 py-4 text-slate-200 sm:w-[224px] sm:px-3">
      <div className="flex items-center justify-center gap-2 px-1 pb-5 sm:justify-start sm:px-2">
        <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-blue-600 text-sm font-bold text-white">V</div>
        <div className="hidden sm:block"><div className="text-sm font-bold text-white">Vexux AI</div><div className="text-[11px] text-slate-400">Fraud Intelligence</div></div>
      </div>
      <nav className="space-y-1">
        <NavLink aria-label="Dashboard" title="Dashboard" to="/dashboard" className={({ isActive }) => `flex items-center justify-center gap-3 rounded-lg px-2 py-2.5 text-sm sm:justify-start sm:px-3 ${isActive ? 'bg-slate-800 text-white' : 'text-slate-300 hover:bg-slate-900'}`}><LayoutDashboard className="h-4 w-4 shrink-0" /><span className="hidden sm:inline">Dashboard</span></NavLink>
        <NavLink aria-label="AI Investigator" title="AI Investigator" to="/investigator" className={({ isActive }) => `flex items-center justify-center gap-3 rounded-lg px-2 py-2.5 text-sm sm:justify-start sm:px-3 ${isActive ? 'bg-slate-800 text-white' : 'text-slate-300 hover:bg-slate-900'}`}><Bot className="h-4 w-4 shrink-0" /><span className="hidden sm:inline">AI Investigator</span></NavLink>
        <NavLink aria-label="System Status" title="System Status" to="/status" className={({ isActive }) => `flex items-center justify-center gap-3 rounded-lg px-2 py-2.5 text-sm sm:justify-start sm:px-3 ${isActive ? 'bg-slate-800 text-white' : 'text-slate-300 hover:bg-slate-900'}`}><Activity className="h-4 w-4 shrink-0" /><span className="hidden sm:inline">System Status</span></NavLink>
      </nav>
      <button aria-label="New investigation conversation" title="New investigation conversation" onClick={onNewConversation} className="mt-5 flex items-center justify-center gap-2 rounded-lg border border-slate-700 px-2 py-2 text-sm text-slate-200 hover:bg-slate-900 sm:px-3"><Plus className="h-4 w-4 shrink-0" /><span className="hidden sm:inline">New conversation</span></button>
      <div className="mt-4 min-h-0 flex-1 overflow-y-auto">
        <p className="hidden px-3 pb-2 text-[10px] font-bold uppercase tracking-wide text-slate-500 sm:block">Conversations</p>
        <div className="space-y-1">
          {conversations.map((conversation) => (
            <button
              key={conversation.id}
              type="button"
              title={conversation.title}
              onClick={() => onSelectConversation(conversation.id)}
              className={`flex w-full items-center rounded-lg px-2 py-2 text-left text-xs sm:px-3 ${conversation.id === activeId ? 'bg-slate-800 text-white' : 'text-slate-400 hover:bg-slate-900 hover:text-slate-200'}`}
            >
              <span className="hidden truncate sm:block">{conversation.title}</span>
              <span className="mx-auto h-2 w-2 rounded-full bg-slate-600 sm:hidden" />
            </button>
          ))}
        </div>
      </div>
      <div className="mt-2 hidden px-2 text-[11px] text-slate-500 sm:block">Investigator workspace</div>
    </aside>
  )
}
