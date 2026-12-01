import { useEffect, useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import { getAuthConfiguration, type AuthConfiguration } from '../api'
import { useAuth } from '../auth'

const demoAccountShortcuts = import.meta.env.DEV
  ? [
      { label: 'Admin', username: 'admin', password: 'admin123', description: 'Global demo access' },
      { label: 'Analyst', username: 'analyst', password: 'analyst123', description: 'C1001 and C1002' },
      { label: 'Support', username: 'support', password: 'support123', description: 'System status only' },
    ]
  : []

function defaultRoute(scopes: string[]) {
  if (scopes.includes('fraud:dashboard:read')) return '/dashboard'
  if (scopes.includes('fraud:investigator')) return '/investigator'
  return '/status'
}

export default function LoginPage() {
  const { login } = useAuth()
  const navigate = useNavigate()
  const [configuration, setConfiguration] = useState<AuthConfiguration | null>(null)
  const [configurationError, setConfigurationError] = useState<string | null>(null)
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [selectedDemoRole, setSelectedDemoRole] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)

  useEffect(() => {
    let active = true
    void getAuthConfiguration()
      .then((value) => { if (active) setConfiguration(value) })
      .catch((reason) => {
        if (active) setConfigurationError(reason instanceof Error ? reason.message : 'Authentication is unavailable.')
      })
    return () => { active = false }
  }, [])

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    setError(null)
    setSubmitting(true)
    try {
      const user = await login(username.trim(), password)
      navigate(defaultRoute(user.scopes), { replace: true })
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Login failed.')
    } finally {
      setSubmitting(false)
    }
  }

  const selectDemoAccount = (account: typeof demoAccountShortcuts[number]) => {
    setUsername(account.username)
    setPassword(account.password)
    setSelectedDemoRole(account.label)
    setError(null)
  }

  return (
    <main className="flex min-h-screen items-center justify-center bg-gradient-to-br from-slate-950 via-slate-900 to-blue-950 px-4 py-10">
      <section className="w-full max-w-md rounded-2xl border border-white/10 bg-white p-6 shadow-2xl sm:p-8">
        <div className="flex items-center gap-3">
          <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-blue-600 text-lg font-bold text-white shadow-sm">V</div>
          <div>
            <h1 className="text-xl font-bold text-slate-900">Vexux AI</h1>
            <p className="text-sm text-slate-500">{configuration?.demo_enabled ? 'Synthetic demo sign-in' : 'Sign in'}</p>
          </div>
        </div>

        {configuration?.demo_enabled && (
          <>
            <div className="mt-6 rounded-xl border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
              Local demonstration only. These synthetic identities are not company accounts.
            </div>
            <div className="mt-4 rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm text-slate-600">
              <div className="flex items-center justify-between gap-3">
                <p className="font-semibold text-slate-800">Demo Accounts</p>
                <span className="rounded-full bg-amber-100 px-2.5 py-1 text-[11px] font-semibold uppercase tracking-wide text-amber-800">Local only</span>
              </div>
              {import.meta.env.DEV && configuration.demo_shortcuts_enabled ? (
                <div className="mt-3 grid grid-cols-3 gap-2">
                  {demoAccountShortcuts.map((account) => (
                    <button
                      key={account.label}
                      type="button"
                      aria-pressed={selectedDemoRole === account.label}
                      onClick={() => selectDemoAccount(account)}
                      className={`rounded-lg border px-2 py-2.5 text-left transition focus:outline-none focus:ring-2 focus:ring-blue-400 ${
                        selectedDemoRole === account.label
                          ? 'border-blue-500 bg-blue-50'
                          : 'border-slate-200 bg-white hover:border-blue-300 hover:bg-blue-50/60'
                      }`}
                    >
                      <span className="block text-xs font-semibold text-slate-800">{account.label}</span>
                      <span className="mt-0.5 block text-[10px] leading-4 text-slate-500">{account.description}</span>
                    </button>
                  ))}
                </div>
              ) : (
                <>
                  <ul className="mt-2 space-y-1 text-xs text-slate-600">
                    {configuration.synthetic_identities.map((identity) => <li key={identity}>{identity}</li>)}
                  </ul>
                  <p className="mt-3 text-xs leading-5">
                    Enter credentials configured by the local demo operator. Passwords are never returned by the authentication API.
                  </p>
                </>
              )}
              <p className="mt-3 text-xs leading-5">
                Admin: global synthetic access. Analyst: C1001 and C1002. Support: system status only.
              </p>
            </div>
          </>
        )}

        {configurationError && <p role="alert" className="mt-4 rounded-lg bg-rose-50 p-3 text-sm text-rose-800">{configurationError}</p>}
        {configuration && !configuration.demo_enabled && (
          <p role="status" className="mt-4 rounded-lg bg-slate-100 p-3 text-sm text-slate-700">
            Demo authentication is disabled on this API. Configure it only for a local development environment.
          </p>
        )}

        <form onSubmit={submit} className="mt-6 space-y-4">
          <label className="block text-sm font-medium text-slate-700">
            Username or email
            <input
              type="text"
              autoComplete="username"
              name="username"
              aria-label="Username or email"
              required
              value={username}
              onChange={(event) => { setUsername(event.target.value); setSelectedDemoRole(null) }}
              placeholder="Enter your username"
              className="mt-1.5 w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-100"
            />
          </label>
          <label className="block text-sm font-medium text-slate-700">
            Password
            <input
              autoComplete="current-password"
              name="password"
              type="password"
              required
              value={password}
              onChange={(event) => { setPassword(event.target.value); setSelectedDemoRole(null) }}
              placeholder="Enter your password"
              className="mt-1.5 w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-100"
            />
          </label>
          {error && <p role="alert" className="text-sm text-rose-700">{error}</p>}
          <button
            type="submit"
            disabled={submitting || configuration?.demo_enabled === false}
            className="w-full rounded-lg bg-blue-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-blue-700 focus:outline-none focus:ring-2 focus:ring-blue-400 focus:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {submitting ? 'Signing in…' : 'Sign in'}
          </button>
        </form>
      </section>
    </main>
  )
}
