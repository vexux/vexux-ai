import { useState } from 'react'
import { Navigate, Route, Routes, useNavigate } from 'react-router-dom'
import ChatWorkspace from './components/ChatWorkspace'
import Dashboard from './components/Dashboard'
import Sidebar from './components/Sidebar'
import SystemStatusPage from './components/SystemStatus'

export default function App() {
  const [conversationKey, setConversationKey] = useState(0)
  const navigate = useNavigate()
  return (
    <div className="flex h-screen bg-slate-50">
      <Sidebar onNewConversation={() => {
        setConversationKey((key) => key + 1)
        navigate('/investigator')
      }} />
      <div className="min-w-0 flex-1">
        <Routes>
          <Route path="/" element={<Navigate to="/dashboard" replace />} />
          <Route path="/dashboard" element={<Dashboard />} />
          <Route path="/investigator" element={<ChatWorkspace key={conversationKey} />} />
          <Route path="/status" element={<SystemStatusPage />} />
          <Route path="*" element={<Navigate to="/dashboard" replace />} />
        </Routes>
      </div>
    </div>
  )
}
