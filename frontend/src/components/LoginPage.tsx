import { useEffect, useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import { getAuthConfiguration, type AuthConfiguration } from '../api'
import { useAuth } from '../auth'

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

  return (
    <main className="flex min-h-screen items-center justify-center bg-slate-950 px-4 py-10">
      <section className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-7 shadow-2xl">
        <div className="flex items-center gap-3">
          <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-blue-600 text-lg font-bold text-white">V</div>
          <div>
            <h1 className="text-xl font-bold text-slate-900">Vexux AI</h1>
            <p className="text-sm text-slate-500">{configuration?.demo_enabled ? 'Synthetic demo sign-in' : 'Sign in'}</p>
          </div>
        </div>

        {configuration?.demo_enabled && (
          <>
            <div className="mt-6 rounded-xl border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
              Local proof-of-concept authentication. These are synthetic identities, not company accounts.
            </div>
            <div className="mt-4 rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm text-slate-600">
              <p className="font-semibold text-slate-800">Configured demo accounts</p>
              <ul className="mt-2 list-inside list-disc">
                {configuration.synthetic_identities.map((identity) => <li key={identity}>{identity}</li>)}
              </ul>
              <p className="mt-3 text-xs leading-5">
                Ask the local demo operator for credentials. Passwords are configured on the backend and are not included in this application.
              </p>
              <p className="mt-2 text-xs leading-5">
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
            Username
            <input
              autoComplete="username"
              required
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              className="mt-1.5 w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-100"
            />
          </label>
          <label className="block text-sm font-medium text-slate-700">
            Password
            <input
              autoComplete="current-password"
              type="password"
              required
              value={password}
              onChange={(event) => setPassword(event.target.value)}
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
