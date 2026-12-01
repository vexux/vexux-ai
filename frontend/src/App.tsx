import { ConversationProvider, useConversations } from './conversations'
import { Navigate, Route, Routes, useNavigate } from 'react-router-dom'
import ChatWorkspace from './components/ChatWorkspace'
import Dashboard from './components/Dashboard'
import Sidebar from './components/Sidebar'
import SystemStatusPage from './components/SystemStatus'

function AppShell() {
  const navigate = useNavigate()
  const conversations = useConversations()
  const deleteConversation = (id: string) => {
    const conversation = conversations.conversations.find((item) => item.id === id)
    if (!conversation || !window.confirm(`Delete "${conversation.title}"? This cannot be undone.`)) return
    const deletingActive = conversations.activeId === id
    conversations.deleteConversation(id)
    if (deletingActive) navigate('/investigator')
  }

  return (
    <div className="flex h-screen bg-slate-50">
      <Sidebar
        conversations={conversations.conversations}
        activeId={conversations.activeId}
        onSelectConversation={(id) => { conversations.selectConversation(id); navigate('/investigator') }}
        onNewConversation={() => { conversations.createConversation(); navigate('/investigator') }}
        onRenameConversation={conversations.renameConversation}
        onDeleteConversation={deleteConversation}
      />
      <div className="min-w-0 flex-1">
        <Routes>
          <Route path="/" element={<Navigate to="/dashboard" replace />} />
          <Route path="/dashboard" element={<Dashboard />} />
          <Route path="/investigator" element={<ChatWorkspace />} />
          <Route path="/status" element={<SystemStatusPage />} />
          <Route path="*" element={<Navigate to="/dashboard" replace />} />
        </Routes>
      </div>
    </div>
  )
}

export default function App() {
  return (
    <ConversationProvider>
      <AppShell />
    </ConversationProvider>
  )
}
