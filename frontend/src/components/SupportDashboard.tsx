import { useEffect, useState } from 'react'
import { Activity, AlertTriangle, BookOpen, BriefcaseBusiness, CircleHelp, Database, LockKeyhole, MessageCircle, RefreshCw, ShieldCheck } from 'lucide-react'
import { Link } from 'react-router-dom'
import { useAuth } from '../auth'
import { getSupportOverview } from '../api'
import type { SupportOverview } from '../types'

function formatDateTime(value: string) {
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? 'Time unavailable'
    : new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(date)
}

function MetricCard({
  icon: Icon,
  label,
  value,
  detail,
}: {
  icon: typeof MessageCircle
  label: string
  value: string
  detail: string
}) {
  return (
    <article className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <div className="flex items-center gap-2 text-slate-500">
        <Icon aria-hidden="true" className="h-4 w-4" />
        <h2 className="text-xs font-semibold uppercase tracking-wide">{label}</h2>
      </div>
      <p className="mt-3 text-xl font-bold text-slate-900">{value}</p>
      <p className="mt-1 text-xs text-slate-500">{detail}</p>
    </article>
  )
}

function statusLabel(value: string) {
  return value.replaceAll('_', ' ')
}

export default function SupportDashboard() {
  const { user } = useAuth()
  const [overview, setOverview] = useState<SupportOverview | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(false)
  const canReadStatus = user?.scopes.includes('fraud:status:read') ?? false

  const load = async () => {
    setLoading(true)
    setError(false)
    try {
      setOverview(await getSupportOverview())
    } catch {
      setError(true)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { void load() }, [])

  return (
    <main className="h-full overflow-y-auto bg-slate-50 px-4 py-5 sm:px-6 lg:px-8">
      <div className="mx-auto max-w-7xl space-y-6">
        <header className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <p className="text-xs font-bold uppercase tracking-[0.16em] text-blue-700">Internal Support</p>
            <h1 className="mt-1 text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">Support workspace</h1>
            <p className="mt-1 text-sm text-slate-500">Policy guidance and employee tools, separated from fraud investigation.</p>
          </div>
          <button
            type="button"
            onClick={() => void load()}
            disabled={loading}
            className="inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-semibold text-slate-700 shadow-sm hover:bg-slate-50 disabled:opacity-50"
          >
            <RefreshCw aria-hidden="true" className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </button>
        </header>

        {error && (
          <section role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">
            <p>Support dashboard data could not be loaded.</p>
            <button type="button" onClick={() => void load()} className="font-semibold underline">Try again</button>
          </section>
        )}

        <section aria-label="Support workspace availability" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-6">
          <MetricCard
            icon={MessageCircle}
            label="Your conversations"
            value={loading ? 'Loading' : overview ? overview.conversation_count.toLocaleString() : 'Unavailable'}
            detail="Owned by your authenticated account"
          />
          <MetricCard
            icon={BriefcaseBusiness}
            label="Your cases"
            value={loading ? 'Loading' : overview ? overview.case_count.toLocaleString() : 'Unavailable'}
            detail={overview ? `${overview.open_case_count.toLocaleString()} open or pending` : 'Support case data unavailable'}
          />
          <MetricCard
            icon={AlertTriangle}
            label="Pending escalation"
            value={loading ? 'Loading' : overview ? overview.pending_escalation_count.toLocaleString() : 'Unavailable'}
            detail={overview ? `${overview.active_referral_count.toLocaleString()} active Investigator referrals` : 'Operations status unavailable'}
          />
          <MetricCard
            icon={LockKeyhole}
            label="Customer lookup"
            value={overview ? statusLabel(overview.customer_lookup_state) : 'Unavailable'}
            detail="Unavailable until the customer-access contract is approved"
          />
          <MetricCard
            icon={BookOpen}
            label="Policy library"
            value={overview ? overview.approved_policy_count.toLocaleString() : 'Unavailable'}
            detail={overview ? statusLabel(overview.policy_library_state) : 'Policy library status unavailable'}
          />
          <MetricCard
            icon={Database}
            label="Knowledge retrieval"
            value={overview ? statusLabel(overview.knowledge_retrieval_state) : 'Unavailable'}
            detail={overview?.knowledge_retrieval_state === 'available' ? 'Approved policy evidence is searchable' : 'No searchable approved policy evidence is available'}
          />
        </section>

        <section aria-label="Support tools" className="grid gap-4 lg:grid-cols-3">
          <article className="rounded-xl border border-blue-200 bg-white p-5 shadow-sm">
            <div className="flex items-center gap-2">
              <MessageCircle aria-hidden="true" className="h-5 w-5 text-blue-700" />
              <h2 className="font-bold text-slate-900">Policy Assistant</h2>
            </div>
            <p className="mt-2 text-sm leading-6 text-slate-600">Ask questions grounded in approved Support documents. Answers include verifiable source references and decline when evidence is insufficient.</p>
            <Link to="/support/assistant" className="mt-4 inline-flex rounded-lg bg-blue-700 px-3 py-2 text-sm font-semibold text-white hover:bg-blue-800">Open assistant</Link>
          </article>

          <article className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
            <div className="flex items-center gap-2">
              <BriefcaseBusiness aria-hidden="true" className="h-5 w-5 text-slate-600" />
              <h2 className="font-bold text-slate-900">Support Cases</h2>
            </div>
            <p className="mt-2 text-sm leading-6 text-slate-600">Track owned cases, internal notes, approved escalations, and controlled referrals to the Investigator team.</p>
            <Link to="/support/cases" className="mt-4 inline-flex rounded-lg border border-slate-300 px-3 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50">Open cases</Link>
          </article>

          <article aria-disabled="true" className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
            <div className="flex items-center gap-2">
              <LockKeyhole aria-hidden="true" className="h-5 w-5 text-amber-700" />
              <h2 className="font-bold text-slate-900">Customer Lookup</h2>
            </div>
            <p className="mt-2 text-sm leading-6 text-slate-600">Restricted profile access is not available. The approved data source, permitted fields, masking, and customer entitlements are still pending.</p>
            <p className="mt-3 text-xs font-semibold uppercase tracking-wide text-amber-800">Pending approval</p>
          </article>

          <article className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
            <div className="flex items-center gap-2">
              <BookOpen aria-hidden="true" className="h-5 w-5 text-slate-500" />
              <h2 className="font-bold text-slate-900">Policy Library</h2>
            </div>
            <p className="mt-2 text-sm leading-6 text-slate-600">Browse the approved Support policy collection and search its available documents.</p>
            <Link to="/support/policies" className="mt-4 inline-flex rounded-lg border border-slate-300 px-3 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50">Open policy library</Link>
          </article>
        </section>

        <section className="grid gap-4 xl:grid-cols-[1.4fr_0.8fr]">
          <article className="rounded-xl border border-slate-200 bg-white shadow-sm">
            <div className="flex items-center gap-2 border-b border-slate-100 px-5 py-4">
              <Activity aria-hidden="true" className="h-4 w-4 text-slate-600" />
              <h2 className="text-sm font-bold text-slate-900">Recent Support activity</h2>
            </div>
            {!overview || overview.recent_activity.length === 0 ? (
              <p className="px-5 py-8 text-center text-sm text-slate-500">
                {loading ? 'Loading your recent Support activity…' : 'No Support activity has been recorded for this account.'}
              </p>
            ) : (
              <ul className="divide-y divide-slate-100">
                {overview.recent_activity.map((activity, index) => (
                  <li key={`${activity.updated_at}-${index}`} className="flex items-start justify-between gap-4 px-5 py-3">
                    <span className="min-w-0 truncate text-sm font-medium text-slate-800">{activity.title}</span>
                    <time className="shrink-0 text-xs text-slate-500" dateTime={activity.updated_at}>{formatDateTime(activity.updated_at)}</time>
                  </li>
                ))}
              </ul>
            )}
            <p className="border-t border-slate-100 px-5 py-3 text-xs text-slate-500">Activity is limited to conversations and cases owned by or assigned to your authenticated account.</p>
          </article>

          <article className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
            <div className="flex items-center gap-2">
              <ShieldCheck aria-hidden="true" className="h-5 w-5 text-slate-600" />
              <h2 className="font-bold text-slate-900">System Status</h2>
            </div>
            <p className="mt-2 text-sm leading-6 text-slate-600">The shared page reports fraud-source availability. Support access is controlled by the existing fraud:status:read scope; business confirmation for this capability is pending.</p>
            {canReadStatus
              ? <Link to="/status" className="mt-4 inline-flex items-center gap-2 text-sm font-semibold text-blue-700 hover:text-blue-900">
                <CircleHelp aria-hidden="true" className="h-4 w-4" />
                Open existing status page
              </Link>
              : <p role="status" className="mt-4 text-sm text-slate-500">This account does not have the status-read scope.</p>}
          </article>
        </section>
      </div>
    </main>
  )
}
