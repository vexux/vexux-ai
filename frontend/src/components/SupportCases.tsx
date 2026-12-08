import { useEffect, useState } from 'react'
import { BriefcaseBusiness, Plus, Search } from 'lucide-react'
import { Link } from 'react-router-dom'
import { getSupportCases } from '../api'
import type { SupportCase, SupportCasePriority, SupportCaseStatus, SupportReferral } from '../types'

const statuses: SupportCaseStatus[] = ['open', 'in_progress', 'pending', 'resolved', 'closed']
const priorities: SupportCasePriority[] = ['low', 'normal', 'high', 'urgent']

function label(value: string) {
  return value.replaceAll('_', ' ')
}

export default function SupportCases() {
  const [cases, setCases] = useState<SupportCase[]>([])
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState('')
  const [priority, setPriority] = useState('')
  const [referralStatus, setReferralStatus] = useState<SupportReferral['status'] | ''>('')
  const [escalationStatus, setEscalationStatus] = useState<'' | 'pending' | 'acknowledged' | 'resolved'>('')
  const [assignedTo, setAssignedTo] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(false)

  const load = async () => {
    setLoading(true)
    setError(false)
    try {
      setCases(await getSupportCases({
        query: query.trim() || undefined,
        status: (status || undefined) as SupportCaseStatus | undefined,
        priority: (priority || undefined) as SupportCasePriority | undefined,
        assigned_to: assignedTo.trim() || undefined,
        escalation_status: escalationStatus || undefined,
        referral_status: referralStatus || undefined,
      }))
    } catch {
      setError(true)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { void load() }, [])

  return (
    <main className="h-full overflow-y-auto bg-slate-50 px-4 py-6 sm:px-6 lg:px-8">
      <div className="mx-auto max-w-7xl space-y-6">
        <header className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <p className="text-xs font-bold uppercase tracking-[0.16em] text-blue-700">Internal Support</p>
            <h1 className="mt-1 text-2xl font-bold tracking-tight text-slate-900">Support cases</h1>
            <p className="mt-1 text-sm text-slate-500">Cases visible to you as creator or assignee. Investigator-only evidence is not included.</p>
          </div>
          <Link to="/support/cases/new" className="inline-flex items-center gap-2 rounded-lg bg-blue-700 px-3 py-2 text-sm font-semibold text-white hover:bg-blue-800">
            <Plus aria-hidden="true" className="h-4 w-4" /> New case
          </Link>
        </header>

        <form
          className="grid gap-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm sm:grid-cols-2 lg:grid-cols-3"
          onSubmit={(event) => { event.preventDefault(); void load() }}
        >
          <label className="flex items-center gap-2 rounded-lg border border-slate-300 px-3">
            <Search aria-hidden="true" className="h-4 w-4 text-slate-400" />
            <span className="sr-only">Search cases</span>
            <input aria-label="Search cases" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search title, description, category" className="min-w-0 flex-1 py-2 text-sm outline-none" />
          </label>
          <select aria-label="Filter by case status" value={status} onChange={(event) => setStatus(event.target.value)} className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm">
            <option value="">All case statuses</option>
            {statuses.map((item) => <option key={item} value={item}>{label(item)}</option>)}
          </select>
          <select aria-label="Filter by priority" value={priority} onChange={(event) => setPriority(event.target.value)} className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm">
            <option value="">All priorities</option>
            {priorities.map((item) => <option key={item} value={item}>{label(item)}</option>)}
          </select>
          <label className="sr-only" htmlFor="support-case-assignee-filter">Filter by assignee</label>
          <input id="support-case-assignee-filter" value={assignedTo} onChange={(event) => setAssignedTo(event.target.value)} placeholder="Assignee identity" className="rounded-lg border border-slate-300 px-3 py-2 text-sm" />
          <select aria-label="Filter by escalation status" value={escalationStatus} onChange={(event) => setEscalationStatus(event.target.value as typeof escalationStatus)} className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm">
            <option value="">All escalations</option>
            <option value="pending">Pending</option>
            <option value="acknowledged">Acknowledged</option>
            <option value="resolved">Resolved</option>
          </select>
          <div className="flex gap-2">
            <select aria-label="Filter by referral status" value={referralStatus} onChange={(event) => setReferralStatus(event.target.value as SupportReferral['status'] | '')} className="min-w-0 flex-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm">
              <option value="">All referrals</option>
              <option value="submitted">Submitted</option>
              <option value="under_review">Under review</option>
              <option value="accepted">Accepted</option>
              <option value="rejected">Rejected</option>
              <option value="more_information_requested">Information requested</option>
              <option value="completed">Completed</option>
            </select>
            <button type="submit" className="rounded-lg border border-slate-300 px-3 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50">Apply</button>
          </div>
        </form>

        {error && <p role="alert" className="rounded-lg border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800">Cases could not be loaded. Please try again.</p>}

        <section aria-label="Support case results" className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
          {loading ? (
            <p className="p-8 text-center text-sm text-slate-500">Loading your cases…</p>
          ) : cases.length === 0 ? (
            <div className="p-10 text-center">
              <BriefcaseBusiness aria-hidden="true" className="mx-auto h-8 w-8 text-slate-300" />
              <p className="mt-3 text-sm font-semibold text-slate-700">No cases found</p>
              <p className="mt-1 text-sm text-slate-500">Create a case or adjust your filters.</p>
            </div>
          ) : (
            <ul className="divide-y divide-slate-100">
              {cases.map((item) => (
                <li key={item.case_id}>
                  <Link to={`/support/cases/${encodeURIComponent(item.case_id)}`} className="flex flex-wrap items-center justify-between gap-3 px-4 py-4 hover:bg-slate-50 sm:px-6">
                    <div className="min-w-0">
                      <p className="truncate text-sm font-semibold text-slate-900">{item.title}</p>
                      <p className="mt-1 truncate text-xs text-slate-500">{item.category} · Assigned to {item.assigned_to ?? 'unassigned'}</p>
                    </div>
                    <div className="flex items-center gap-3 text-xs">
                      <span className="rounded-full bg-slate-100 px-2.5 py-1 font-medium capitalize text-slate-700">{label(item.status)}</span>
                      <span className="font-semibold uppercase text-slate-500">{item.priority}</span>
                      <time className="hidden text-slate-500 md:block" dateTime={item.updated_at}>{new Date(item.updated_at).toLocaleDateString()}</time>
                    </div>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </main>
  )
}
