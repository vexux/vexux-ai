import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react'
import {
  getCurrentSession,
  loginDemo,
  logoutDemo,
  clearCsrfToken,
  type AuthenticatedUser,
} from './api'

type AuthStatus = 'loading' | 'authenticated' | 'unauthenticated'

interface AuthState {
  status: AuthStatus
  user: AuthenticatedUser | null
  login: (username: string, password: string) => Promise<AuthenticatedUser>
  logout: () => Promise<void>
}

const AuthContext = createContext<AuthState | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>('loading')
  const [user, setUser] = useState<AuthenticatedUser | null>(null)

  const clearSession = useCallback(() => {
    clearCsrfToken()
    setUser(null)
    setStatus('unauthenticated')
  }, [])

  useEffect(() => {
    let active = true
    void getCurrentSession()
      .then((session) => {
        if (!active) return
        setUser(session.user)
        setStatus('authenticated')
      })
      .catch(() => {
        if (active) clearSession()
      })
    const handleExpired = () => clearSession()
    window.addEventListener('vexux:session-expired', handleExpired)
    return () => {
      active = false
      window.removeEventListener('vexux:session-expired', handleExpired)
    }
  }, [clearSession])

  useEffect(() => {
    if (!user) return
    const remaining = Math.max(0, user.expires_at * 1000 - Date.now())
    const timer = window.setTimeout(clearSession, remaining)
    return () => window.clearTimeout(timer)
  }, [user, clearSession])

  const login = useCallback(async (username: string, password: string) => {
    const session = await loginDemo(username, password)
    setUser(session.user)
    setStatus('authenticated')
    return session.user
  }, [])

  const logout = useCallback(async () => {
    await logoutDemo()
    clearSession()
  }, [clearSession])

  const value = useMemo(
    () => ({ status, user, login, logout }),
    [status, user, login, logout],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth() {
  const context = useContext(AuthContext)
  if (!context) throw new Error('useAuth must be used inside AuthProvider')
  return context
}
