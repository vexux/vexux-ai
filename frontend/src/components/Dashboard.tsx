import { useCallback, useEffect, useState } from 'react'
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  CircleHelp,
  ClipboardList,
  Database,
  Network,
  RefreshCw,
  ShieldAlert,
  TriangleAlert,
} from 'lucide-react'
import { getDashboardOverview } from '../api'
import type { DashboardOverview, DashboardSourceStatus } from '../types'

function formatDate(value: string) {
  const date = new Date(`${value}T00:00:00`)
  return Number.isNaN(date.getTime())
    ? value
    : new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' }).format(date)
}

function formatDateTime(value: string | null) {
  if (!value) return 'Not recorded'
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? value
    : new Intl.DateTimeFormat(undefined, {
      dateStyle: 'medium',
      timeStyle: 'short',
    }).format(date)
}

function MetricCard({
  label,
  value,
  detail,
  tone = 'slate',
}: {
  label: string
  value: number | null
  detail: string
  tone?: 'slate' | 'amber' | 'rose' | 'blue'
}) {
  const tones = {
    slate: 'border-slate-200 bg-white',
    amber: 'border-amber-200 bg-amber-50/50',
    rose: 'border-rose-200 bg-rose-50/50',
    blue: 'border-blue-200 bg-blue-50/50',
  }
  return (
    <article className={`rounded-xl border p-4 shadow-sm ${tones[tone]}`}>
      <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">{label}</p>
      <p className="mt-2 text-3xl font-bold tracking-tight text-slate-900">
        {value === null ? <span className="text-lg text-slate-400">Unavailable</span> : value.toLocaleString()}
      </p>
      <p className="mt-1 text-xs text-slate-500">{detail}</p>
    </article>
  )
}

function SourceCard({ name, source }: { name: string; source: DashboardSourceStatus }) {
  const stateStyles = {
    available: 'border-emerald-200 bg-emerald-50 text-emerald-800',
    degraded: 'border-amber-200 bg-amber-50 text-amber-800',
    unavailable: 'border-rose-200 bg-rose-50 text-rose-800',
    unknown: 'border-slate-200 bg-slate-100 text-slate-700',
  }
  const Icon = source.state === 'available'
    ? CheckCircle2
    : source.state === 'degraded' || source.state === 'unavailable'
      ? TriangleAlert
      : CircleHelp
  return (
    <article className="rounded-xl border border-slate-200 bg-white p-4">
      <div className="flex items-center justify-between gap-3">
        <h3 className="text-sm font-semibold text-slate-800">{name}</h3>
        <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-bold uppercase ${stateStyles[source.state]}`}>
          <Icon aria-hidden="true" className="h-3.5 w-3.5" />
          {source.state}
        </span>
      </div>
      <p className="mt-2 text-xs leading-5 text-slate-500">{source.detail}</p>
    </article>
  )
}

function SeverityDistribution({ overview }: { overview: DashboardOverview }) {
  const distribution = overview.case_severity_distribution
  if (!distribution) {
    return <p className="rounded-lg border border-dashed border-slate-200 p-4 text-sm text-slate-500">Case severity data is unavailable because SQLite could not be queried.</p>
  }
  const total = distribution.high + distribution.medium + distribution.low
  const rows = [
    { label: 'High', value: distribution.high, color: 'bg-rose-500' },
    { label: 'Medium', value: distribution.medium, color: 'bg-amber-500' },
    { label: 'Low', value: distribution.low, color: 'bg-emerald-500' },
  ]
  return (
    <div>
      <div className="space-y-4">
        {rows.map((row) => (
          <div key={row.label}>
            <div className="mb-1.5 flex items-center justify-between text-sm">
              <span className="font-medium text-slate-700">{row.label}</span>
              <span className="tabular-nums text-slate-600">{row.value.toLocaleString()}</span>
            </div>
            <div
              className="h-2.5 overflow-hidden rounded-full bg-slate-100"
              role="progressbar"
              aria-label={`${row.label} severity fraud cases`}
              aria-valuemin={0}
              aria-valuemax={Math.max(total, 1)}
              aria-valuenow={row.value}
            >
              <div
                className={`h-full rounded-full ${row.color}`}
                style={{ width: total > 0 ? `${(row.value / total) * 100}%` : '0%' }}
              />
            </div>
          </div>
        ))}
      </div>
      <p className="mt-5 border-t border-slate-100 pt-3 text-xs leading-5 text-slate-500">
        These are stored fraud-case severity values—not alert severity and not
        deterministic customer risk classifications. Historical investigation
        risk outcomes are not persisted.
      </p>
    </div>
  )
}

function ActivityChart({ points }: { points: DashboardOverview['activity'] }) {
  if (points.length === 0) {
    return <p className="rounded-lg border border-dashed border-slate-200 p-4 text-sm text-slate-500">No timestamped alert or investigation events were recorded.</p>
  }
  const maxCount = Math.max(...points.map((point) => point.alerts + point.investigations), 1)
  return (
    <div>
      <div className="mb-3 flex flex-wrap gap-4 text-xs text-slate-600">
        <span className="inline-flex items-center gap-1.5"><i className="h-2.5 w-2.5 rounded-sm bg-blue-600" />Alerts</span>
        <span className="inline-flex items-center gap-1.5"><i className="h-2.5 w-2.5 rounded-sm bg-teal-500" />Investigation events</span>
      </div>
      <div
        className="flex h-44 items-end gap-2 overflow-x-auto border-b border-l border-slate-200 px-2 pt-2"
        role="img"
        aria-label={`Recorded alerts and investigation events across ${points.length} dates with activity`}
      >
        {points.map((point) => {
          const total = point.alerts + point.investigations
          const height = total > 0 ? Math.max((total / maxCount) * 100, 8) : 0
          const alertHeight = total > 0 ? (point.alerts / total) * 100 : 0
          return (
            <div key={point.date} className="flex h-full min-w-8 flex-1 flex-col items-center justify-end">
              <span className="mb-1 text-[10px] tabular-nums text-slate-500">{total}</span>
              <div
                className="flex w-full max-w-10 flex-col justify-end overflow-hidden rounded-t-sm bg-slate-100"
                style={{ height: `${height}%` }}
                title={`${point.date}: ${point.alerts} alerts, ${point.investigations} investigation events`}
              >
                <div className="bg-teal-500" style={{ height: `${100 - alertHeight}%` }} />
                <div className="bg-blue-600" style={{ height: `${alertHeight}%` }} />
              </div>
            </div>
          )
        })}
      </div>
      <div className="mt-2 flex gap-2 overflow-x-auto">
        {points.map((point) => (
          <span key={point.date} className="min-w-8 flex-1 text-center text-[10px] text-slate-500">
            {formatDate(point.date)}
          </span>
        ))}
      </div>
      <p className="mt-3 text-xs text-slate-500">Only dates with recorded timestamps are shown; no missing dates or trend values are inferred.</p>
    </div>
  )
}

function StatusBadge({ value }: { value: string }) {
  const style = value === 'closed'
    ? 'bg-slate-100 text-slate-700'
    : value === 'monitoring'
      ? 'bg-amber-50 text-amber-800'
      : 'bg-blue-50 text-blue-800'
  return <span className={`rounded-full px-2.5 py-1 text-xs font-semibold capitalize ${style}`}>{value.replaceAll('_', ' ')}</span>
}

export default function Dashboard() {
  const [overview, setOverview] = useState<DashboardOverview | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      setOverview(await getDashboardOverview())
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Dashboard data could not be loaded.')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  if (loading && !overview) {
    return (
      <main className="flex h-full items-center justify-center bg-slate-50 p-6">
        <div role="status" className="rounded-xl border border-slate-200 bg-white px-5 py-4 text-sm text-slate-600 shadow-sm">
          Loading fraud operations overview…
        </div>
      </main>
    )
  }

  if (error && !overview) {
    return (
      <main className="h-full overflow-y-auto bg-slate-50 p-6">
        <section role="alert" className="mx-auto mt-10 max-w-xl rounded-xl border border-rose-200 bg-white p-5 shadow-sm">
          <h1 className="text-lg font-bold text-slate-900">Dashboard unavailable</h1>
          <p className="mt-2 text-sm text-slate-600">{error}</p>
          <button onClick={() => void load()} className="mt-4 inline-flex items-center gap-2 rounded-lg bg-slate-900 px-3 py-2 text-sm font-semibold text-white hover:bg-slate-700">
            <RefreshCw className="h-4 w-4" /> Retry
          </button>
        </section>
      </main>
    )
  }

  if (!overview) return null
  const { metrics } = overview
  return (
    <main className="h-full overflow-y-auto bg-slate-50 px-4 py-5 sm:px-6 lg:px-8">
      <div className="mx-auto max-w-7xl space-y-6">
        <header className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <p className="text-xs font-bold uppercase tracking-[0.16em] text-blue-700">Fraud operations</p>
            <h1 className="mt-1 text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">Dashboard overview</h1>
            <p className="mt-1 text-sm text-slate-500">Current alert workload, stored case severity, and recorded activity.</p>
            <p className="mt-2 inline-flex rounded-full border border-amber-200 bg-amber-50 px-2.5 py-1 text-xs font-bold text-amber-900">Demonstration environment · Synthetic fraud dataset</p>
          </div>
          <button onClick={() => void load()} disabled={loading} className="inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-semibold text-slate-700 shadow-sm hover:bg-slate-50 disabled:opacity-50">
            <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} /> Refresh
          </button>
        </header>

        {error && <div role="alert" className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">Refresh failed: {error}. Showing the last successfully loaded response.</div>}

        <section aria-label="Fraud operations metrics" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
          <MetricCard label="Total fraud alerts" value={metrics.alerts_total} detail="All recorded alerts" />
          <MetricCard label="Open alerts" value={metrics.alerts_open} detail="Alerts currently open" tone="blue" />
          <MetricCard label="High-severity open" value={metrics.high_severity_open_alerts} detail="Requires investigator review" tone="rose" />
          <MetricCard label="Closed investigations" value={metrics.investigations_closed} detail="Stored status: closed" />
          <MetricCard label="In progress" value={metrics.investigations_in_progress} detail="Open or monitoring status" tone="amber" />
        </section>

        <section className="grid gap-4 xl:grid-cols-[0.85fr_1.5fr]">
          <article className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
            <div className="mb-4 flex items-center gap-2">
              <ShieldAlert className="h-4 w-4 text-slate-600" />
              <h2 className="text-sm font-bold text-slate-900">Case severity distribution</h2>
            </div>
            <SeverityDistribution overview={overview} />
          </article>
          <article className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
            <div className="mb-4 flex items-center gap-2">
              <Activity className="h-4 w-4 text-slate-600" />
              <h2 className="text-sm font-bold text-slate-900">Recorded activity</h2>
            </div>
            <ActivityChart points={overview.activity} />
          </article>
        </section>

        <section className="grid gap-4 xl:grid-cols-[1.4fr_0.8fr]">
          <article className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
            <div className="flex items-center justify-between border-b border-slate-100 px-5 py-4">
              <div className="flex items-center gap-2">
                <ClipboardList className="h-4 w-4 text-slate-600" />
                <h2 className="text-sm font-bold text-slate-900">Recent investigations</h2>
              </div>
              <span className="text-xs text-slate-500">Latest 8 by opened timestamp</span>
            </div>
            {overview.recent_investigations.length === 0 ? (
              <p className="px-5 py-8 text-center text-sm text-slate-500">No investigation records are available.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="min-w-full text-left text-sm">
                  <thead className="bg-slate-50 text-xs font-semibold uppercase text-slate-500">
                    <tr>
                      <th scope="col" className="px-5 py-3">Investigation</th>
                      <th scope="col" className="px-5 py-3">Customer</th>
                      <th scope="col" className="px-5 py-3">Case severity</th>
                      <th scope="col" className="px-5 py-3">Status</th>
                      <th scope="col" className="px-5 py-3">Opened</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {overview.recent_investigations.map((item) => (
                      <tr key={item.investigation_id} className="text-slate-700">
                        <td className="whitespace-nowrap px-5 py-3 font-mono text-xs font-semibold">{item.investigation_id}</td>
                        <td className="whitespace-nowrap px-5 py-3"><span className="font-medium">{item.full_name}</span><span className="ml-1.5 text-xs text-slate-400">{item.customer_id}</span></td>
                        <td className="px-5 py-3 capitalize">{item.case_severity}</td>
                        <td className="px-5 py-3"><StatusBadge value={item.status} /></td>
                        <td className="whitespace-nowrap px-5 py-3 text-xs text-slate-500">{formatDateTime(item.opened_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </article>

          <article className="rounded-xl border border-slate-200 bg-white shadow-sm">
            <div className="flex items-center justify-between border-b border-slate-100 px-5 py-4">
              <div className="flex items-center gap-2">
                <AlertTriangle className="h-4 w-4 text-rose-600" />
                <h2 className="text-sm font-bold text-slate-900">Priority attention</h2>
              </div>
              <span className="rounded-full bg-rose-50 px-2.5 py-1 text-xs font-bold text-rose-800">{metrics.high_severity_open_alerts ?? '—'}</span>
            </div>
            {overview.priority_alerts.length === 0 ? (
              <p className="px-5 py-8 text-center text-sm text-slate-500">
                {metrics.high_severity_open_alerts === null ? 'Open high-severity alert data is unavailable.' : 'No open high-severity alerts were returned.'}
              </p>
            ) : (
              <ul className="divide-y divide-slate-100">
                {overview.priority_alerts.map((alert) => (
                  <li key={alert.alert_id} className="px-5 py-3">
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <p className="text-sm font-semibold text-slate-800">{alert.alert_type.replaceAll('_', ' ')}</p>
                        <p className="mt-1 text-xs text-slate-500">{alert.full_name} · {alert.customer_id} · {alert.alert_id}</p>
                      </div>
                      <span className="shrink-0 rounded-full bg-rose-100 px-2 py-1 text-[10px] font-bold uppercase text-rose-800">High · Open</span>
                    </div>
                    <p className="mt-2 text-[11px] text-slate-400">{formatDateTime(alert.created_at)}</p>
                  </li>
                ))}
              </ul>
            )}
            {metrics.high_severity_open_alerts !== null && metrics.high_severity_open_alerts > overview.priority_alerts.length && (
              <p className="border-t border-slate-100 px-5 py-3 text-xs text-slate-500">
                Showing {overview.priority_alerts.length} of {metrics.high_severity_open_alerts} open high-severity alerts.
              </p>
            )}
          </article>
        </section>

        <section>
          <div className="mb-3 flex items-center gap-2">
            <Database className="h-4 w-4 text-slate-600" />
            <h2 className="text-sm font-bold text-slate-900">Data source status</h2>
          </div>
          <div className="grid gap-3 md:grid-cols-3">
            <SourceCard name="SQLite fraud evidence" source={overview.data_sources.sqlite} />
            <SourceCard name="Neo4j graph evidence" source={overview.data_sources.neo4j} />
            <SourceCard name="Investigation service" source={overview.data_sources.investigation_service} />
          </div>
          <p className="mt-2 inline-flex items-center gap-1.5 text-xs text-slate-500"><Network className="h-3.5 w-3.5" /> Source health is reported by the backend, not inferred from the dashboard loading.</p>
        </section>
      </div>
    </main>
  )
}
