import { useState } from 'react'
import { Navigate, Outlet, Route, Routes, useNavigate } from 'react-router-dom'
import { AuthProvider, useAuth } from './auth'
import { ConversationProvider, useConversations } from './conversations'
import ChatWorkspace from './components/ChatWorkspace'
import Dashboard from './components/Dashboard'
import LoginPage from './components/LoginPage'
import Sidebar from './components/Sidebar'
import SystemStatusPage from './components/SystemStatus'

function defaultRoute(scopes: string[]) {
  if (scopes.includes('fraud:dashboard:read')) return '/dashboard'
  if (scopes.includes('fraud:investigator')) return '/investigator'
  return '/status'
}

function AppShell() {
  const navigate = useNavigate()
  const { user, logout } = useAuth()
  const conversations = useConversations()
  const [logoutError, setLogoutError] = useState<string | null>(null)
  if (!user) return <Navigate to="/login" replace />

  const canInvestigate = user.scopes.includes('fraud:investigator')
  const canReadDashboard = user.scopes.includes('fraud:dashboard:read')
  const deleteConversation = (id: string) => {
    const conversation = conversations.conversations.find((item) => item.id === id)
    if (!conversation || !window.confirm(`Delete "${conversation.title}"? This cannot be undone.`)) return
    const deletingActive = conversations.activeId === id
    void conversations.deleteConversation(id)
    if (deletingActive) navigate('/investigator')
  }
  const handleLogout = async () => {
    setLogoutError(null)
    try {
      await logout()
      navigate('/login', { replace: true })
    } catch (reason) {
      setLogoutError(reason instanceof Error ? reason.message : 'Logout failed.')
    }
  }
  return (
    <div className="flex h-screen bg-slate-50">
      <Sidebar
        conversations={conversations.conversations}
        activeId={conversations.activeId}
        onSelectConversation={(id) => { conversations.selectConversation(id); navigate('/investigator') }}
        onNewConversation={() => {
          void conversations.createConversation().then((id) => {
            if (id) navigate('/investigator')
          })
        }}
        onRenameConversation={conversations.renameConversation}
        onDeleteConversation={deleteConversation}
        currentUser={user}
        onLogout={() => { void handleLogout() }}
        canInvestigate={canInvestigate}
        canReadDashboard={canReadDashboard}
        conversationsLoading={conversations.isLoading}
      />
      <div className="min-w-0 flex-1">
        {logoutError && <p role="alert" className="absolute right-4 top-4 z-50 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-800">{logoutError}</p>}
        {conversations.error && (
          <div role="alert" className="absolute right-4 top-16 z-50 flex max-w-lg items-start gap-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-800 shadow-sm">
            <span>{conversations.error}</span>
            <button type="button" aria-label="Dismiss conversation error" onClick={conversations.clearError} className="font-semibold hover:text-rose-950">×</button>
          </div>
        )}
        <Outlet />
      </div>
    </div>
  )
}

function AuthenticatedApplication() {
  const { status, user } = useAuth()
  if (status === 'loading') {
    return <main className="flex min-h-screen items-center justify-center bg-slate-50 text-sm text-slate-500">Checking demo session…</main>
  }
  if (!user) return <Navigate to="/login" replace />
  return (
    <ConversationProvider key={user.username.trim().toLowerCase()}>
      <Routes>
        <Route element={<AppShell />}>
          <Route path="/" element={<Navigate to={defaultRoute(user.scopes)} replace />} />
          <Route path="/dashboard" element={user.scopes.includes('fraud:dashboard:read') ? <Dashboard /> : <Navigate to={defaultRoute(user.scopes)} replace />} />
          <Route path="/investigator" element={user.scopes.includes('fraud:investigator') ? <ChatWorkspace /> : <Navigate to={defaultRoute(user.scopes)} replace />} />
          <Route path="/status" element={user.scopes.includes('fraud:status:read') ? <SystemStatusPage /> : <Navigate to={defaultRoute(user.scopes)} replace />} />
          <Route path="*" element={<Navigate to={defaultRoute(user.scopes)} replace />} />
        </Route>
      </Routes>
    </ConversationProvider>
  )
}

function ApplicationRoutes() {
  const { status, user } = useAuth()
  return (
    <Routes>
      <Route
        path="/login"
        element={status === 'loading'
          ? <main className="flex min-h-screen items-center justify-center bg-slate-50 text-sm text-slate-500">Checking demo session…</main>
          : user
            ? <Navigate to={defaultRoute(user.scopes)} replace />
            : <LoginPage />}
      />
      <Route
        path="*"
        element={status === 'loading'
          ? <main className="flex min-h-screen items-center justify-center bg-slate-50 text-sm text-slate-500">Checking demo session…</main>
          : user
            ? <AuthenticatedApplication />
            : <Navigate to="/login" replace />}
      />
    </Routes>
  )
}

export default function App() {
  return (
    <AuthProvider>
      <ApplicationRoutes />
    </AuthProvider>
  )
}
