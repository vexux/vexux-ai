import { useMemo, useState } from 'react'
import {
  Activity,
  AlertTriangle,
  BadgeCheck,
  CircleHelp,
  Clock3,
  Database,
  FileText,
  Network,
  ShieldAlert,
  ShieldCheck,
} from 'lucide-react'
import type {
  AvailabilityState,
  InvestigationActivity,
  InvestigationNarrative,
  InvestigationReport as Report,
} from '../types'
import {
  customerDisplayName,
  merchantDisplayName,
  relatedEntityDisplayName,
} from '../investigationPresentation'
import EvidencePanel from './EvidencePanel'

type ViewMode = 'concise' | 'detailed' | 'technical'

interface Props {
  report: Report
  trace?: Record<string, unknown>[]
  responseMetadata?: Record<string, unknown>
  sessionId?: string
  userId?: string
}

const riskStyles: Record<string, string> = {
  low: 'border-emerald-200 bg-emerald-50 text-emerald-800',
  medium: 'border-amber-200 bg-amber-50 text-amber-800',
  high: 'border-rose-200 bg-rose-50 text-rose-800',
  unavailable: 'border-slate-300 bg-slate-100 text-slate-700',
}

const signalLabels: Record<string, string> = {
  open_high_severity_alerts: 'Open high-severity alerts',
  elevated_transaction_activity: 'Elevated transaction activity',
  shared_device_relationship: 'Shared-device relationship',
  active_investigation: 'Associated investigation record',
}

const observationLabels: Record<string, string> = {
  recorded_observation: 'Recorded observation',
  deterministic_signal: 'Deterministic signal',
  investigative_hypothesis: 'Investigative hypothesis',
  interpretation: 'Interpretation',
  source_availability: 'Source availability',
  unclassified: 'Unclassified',
}

function value(record: Record<string, unknown>, keys: string[]) {
  for (const key of keys) {
    if (record[key] !== undefined && record[key] !== null && record[key] !== '') {
      return String(record[key])
    }
  }
  return '—'
}

function formatTimestamp(input: unknown) {
  if (typeof input !== 'string' || !input) return '—'
  const date = new Date(input)
  return Number.isNaN(date.getTime()) ? input : new Intl.DateTimeFormat(undefined, {
    dateStyle: 'medium',
    timeStyle: 'short',
  }).format(date)
}

function formatAmount(record: Record<string, unknown>) {
  const amount = Number(record.amount)
  if (!Number.isFinite(amount)) return '—'
  const currency = typeof record.currency === 'string' ? record.currency : 'USD'
  try {
    return new Intl.NumberFormat(undefined, { style: 'currency', currency }).format(amount)
  } catch {
    return `${currency} ${amount.toFixed(2)}`
  }
}

function availabilityLabel(state: AvailabilityState | undefined) {
  const normalized = state ?? 'unknown'
  const styles: Record<string, string> = {
    available: 'border-emerald-200 bg-emerald-50 text-emerald-800',
    unavailable: 'border-rose-200 bg-rose-50 text-rose-800',
    partial: 'border-amber-200 bg-amber-50 text-amber-800',
    not_checked: 'border-slate-200 bg-slate-100 text-slate-700',
    unknown: 'border-slate-200 bg-slate-100 text-slate-600',
  }
  const Icon = normalized === 'available' ? BadgeCheck : normalized === 'unavailable' ? ShieldAlert : CircleHelp
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-semibold ${styles[normalized] ?? styles.unknown}`}>
      <Icon aria-hidden="true" className="h-3.5 w-3.5" />
      {normalized.replaceAll('_', ' ')}
    </span>
  )
}

function EmptyState({ children }: { children: string }) {
  return <p className="rounded-lg border border-dashed border-slate-200 px-3 py-4 text-sm text-slate-500">{children}</p>
}

function RecordTable({
  rows,
  columns,
}: {
  rows: Record<string, unknown>[]
  columns: { key: string; label: string; render?: (row: Record<string, unknown>) => string }[]
}) {
  if (rows.length === 0) return <EmptyState>No records were returned for this category.</EmptyState>
  return (
    <div className="overflow-x-auto rounded-lg border border-slate-200">
      <table className="min-w-full text-left text-xs">
        <thead className="bg-slate-50 text-slate-500">
          <tr>{columns.map((column) => <th key={column.key} scope="col" className="whitespace-nowrap px-3 py-2.5 font-semibold">{column.label}</th>)}</tr>
        </thead>
        <tbody className="divide-y divide-slate-100 bg-white">
          {rows.map((row, index) => (
            <tr key={String(row.transaction_id ?? row.alert_id ?? row.investigation_id ?? index)} className="text-slate-700">
              {columns.map((column) => (
                <td key={column.key} className="whitespace-nowrap px-3 py-2.5">
                  {column.render ? column.render(row) : value(row, [column.key])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function EvidenceTables({ report }: { report: Report }) {
  const relational = report.sqlite ?? report.mysql
  if (!relational) return <EmptyState>SQLite evidence was not included in this response.</EmptyState>
  return (
    <div className="space-y-5">
      <section>
        <h4 className="mb-2 text-sm font-semibold text-slate-800">Transactions <span className="text-xs font-normal text-slate-500">({relational.transactions.length})</span></h4>
        <RecordTable rows={relational.transactions} columns={[
          { key: 'transaction_id', label: 'Transaction' },
          { key: 'amount', label: 'Amount', render: formatAmount },
          { key: 'status', label: 'Status' },
          { key: 'occurred_at', label: 'Occurred', render: (row) => formatTimestamp(row.occurred_at) },
          { key: 'account_id', label: 'Account' },
          { key: 'merchant_id', label: 'Merchant', render: merchantDisplayName },
        ]} />
      </section>
      <section>
        <h4 className="mb-2 text-sm font-semibold text-slate-800">Fraud alerts <span className="text-xs font-normal text-slate-500">({relational.fraud_alerts.length})</span></h4>
        <RecordTable rows={relational.fraud_alerts} columns={[
          { key: 'alert_id', label: 'Alert' },
          { key: 'alert_type', label: 'Type' },
          { key: 'severity', label: 'Severity' },
          { key: 'status', label: 'Status' },
          { key: 'transaction_id', label: 'Transaction' },
        ]} />
      </section>
      <section>
        <h4 className="mb-2 text-sm font-semibold text-slate-800">Investigation records <span className="text-xs font-normal text-slate-500">({relational.investigation_records.length})</span></h4>
        <RecordTable rows={relational.investigation_records} columns={[
          { key: 'investigation_id', label: 'Investigation' },
          { key: 'fraud_case_id', label: 'Fraud case' },
          { key: 'status', label: 'Status' },
        ]} />
      </section>
    </div>
  )
}

function NarrativeCard({
  customerId,
  customerName,
  riskAssessment,
  narrative,
  mode,
  findings,
  signals,
}: {
  customerId: string
  customerName?: string | null
  riskAssessment: string | null
  narrative: InvestigationNarrative
  mode: ViewMode
  findings: string[]
  signals: string[]
}) {
  const riskIcon = narrative.deterministic_assessment ? ShieldCheck : ShieldAlert
  const RiskIcon = riskIcon
  const observations: InvestigationNarrative['key_observations'] = narrative.key_observations.length > 0
    ? narrative.key_observations
    : findings.map((text) => ({ text, classification: 'unclassified' }))
  const conciseObservations = observations.slice(0, 3)
  const displayedObservations = mode === 'concise' ? conciseObservations : observations
  return (
    <>
      <section aria-labelledby="investigation-overview" className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
        <div className="border-b border-slate-100 bg-gradient-to-r from-slate-900 to-slate-800 px-5 py-5 text-white sm:px-6">
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div>
              <p className="flex items-center gap-2 text-xs font-semibold uppercase tracking-[0.14em] text-slate-300"><FileText aria-hidden="true" className="h-4 w-4" /> Investigation overview</p>
              <h2 id="investigation-overview" className="mt-2 text-xl font-bold sm:text-2xl">{customerDisplayName(customerName, customerId)}</h2>
              <p className="mt-1 text-sm text-slate-300">Customer ID: {customerId}</p>
              <p className="mt-1 text-xs text-slate-400">{narrative.headline}</p>
            </div>
            <span className={`inline-flex items-center gap-2 rounded-full border px-3 py-1.5 text-xs font-bold uppercase ${riskStyles[narrative.deterministic_assessment && riskAssessment ? riskAssessment : 'unavailable'] ?? riskStyles.unavailable}`}>
              <RiskIcon aria-hidden="true" className="h-4 w-4" />
              {narrative.deterministic_assessment && riskAssessment ? `${riskAssessment} risk` : 'Assessment unavailable'}
            </span>
          </div>
          <p className="mt-4 max-w-3xl text-sm leading-6 text-slate-200">{narrative.overview}</p>
        </div>
        <div className="grid gap-5 p-5 sm:grid-cols-2 sm:p-6">
          <div>
            <h3 className="text-xs font-bold uppercase tracking-wide text-slate-500">Risk assessment explanation</h3>
            <p className="mt-2 text-sm leading-6 text-slate-700">{narrative.risk_explanation}</p>
            <p className="mt-2 inline-flex items-center gap-1.5 text-xs font-medium text-slate-500">
              {narrative.deterministic_assessment ? <BadgeCheck aria-hidden="true" className="h-3.5 w-3.5 text-emerald-600" /> : <CircleHelp aria-hidden="true" className="h-3.5 w-3.5" />}
              {narrative.deterministic_assessment ? 'Deterministic workflow assessment' : 'No final deterministic classification'}
            </p>
          </div>
          <div>
            <h3 className="text-xs font-bold uppercase tracking-wide text-slate-500">Key findings</h3>
            {conciseObservations.length > 0 ? (
              <ul className="mt-2 space-y-2">
                {displayedObservations.map((observation, index) => (
                  <li key={`${observation.text}-${index}`} className="flex gap-2 text-sm leading-5 text-slate-700">
                    <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-blue-600" />
                    <span>
                      {observation.text}
                      <span className="mt-1 block">
                        <span className="inline-flex rounded-full border border-slate-200 bg-slate-50 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-slate-600">
                          {observationLabels[observation.classification ?? 'unclassified'] ?? observation.classification ?? 'Unclassified'}
                        </span>
                      </span>
                      {observation.evidence_sources?.length ? <span className="mt-1 block text-xs text-slate-500">Supported by: {observation.evidence_sources.join(', ')}</span> : null}
                      {observation.interpretation ? <span className="mt-1 block text-xs text-amber-900"><span className="font-semibold">Interpretation / caveat: </span>{observation.interpretation}</span> : null}
                    </span>
                  </li>
                ))}
              </ul>
            ) : <p className="mt-2 text-sm text-slate-500">No findings were returned by the workflow.</p>}
            {mode === 'concise' && observations.length > conciseObservations.length && <p className="mt-2 text-xs text-slate-500">Showing {conciseObservations.length} of {observations.length} findings.</p>}
            {signals.length > 0 && <div className="mt-3 flex flex-wrap gap-1.5">{signals.map((signal) => <span key={signal} className="rounded-md border border-blue-100 bg-blue-50 px-2 py-1 text-xs text-blue-800">{signalLabels[signal] ?? signal.replaceAll('_', ' ')}</span>)}</div>}
          </div>
        </div>
        {narrative.limitations.length > 0 && (
          <div className="border-t border-amber-100 bg-amber-50/70 px-5 py-4 sm:px-6">
            <h3 className="flex items-center gap-2 text-xs font-bold uppercase tracking-wide text-amber-900"><AlertTriangle aria-hidden="true" className="h-4 w-4" /> Limitations</h3>
            <ul className="mt-2 space-y-1 text-sm text-amber-950">{narrative.limitations.map((limitation) => <li key={limitation}>{limitation}</li>)}</ul>
          </div>
        )}
      </section>

      {mode !== 'concise' && (
        <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6">
          <h3 className="flex items-center gap-2 text-sm font-bold text-slate-900"><Activity aria-hidden="true" className="h-4 w-4 text-blue-600" /> Investigation rationale</h3>
          <p className="mt-1 text-xs text-slate-500">Deterministic summary of recorded observations, not an internal reasoning trace.</p>
          <ol className="mt-4 space-y-3">
            {narrative.rationale.map((item, index) => <li key={`${index}-${item}`} className="flex gap-3 text-sm leading-6 text-slate-700"><span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-slate-100 text-xs font-semibold text-slate-600">{index + 1}</span>{item}</li>)}
          </ol>
          {narrative.recommended_follow_up.length > 0 && (
            <div className="mt-5 rounded-xl border border-blue-100 bg-blue-50/60 p-4">
              <h4 className="text-xs font-bold uppercase tracking-wide text-blue-900">Recommended follow-up</h4>
              <ul className="mt-2 space-y-1 text-sm text-blue-950">{narrative.recommended_follow_up.map((item) => <li key={item}>{item}</li>)}</ul>
            </div>
          )}
        </section>
      )}
    </>
  )
}

function ActivityTimeline({ activity }: { activity: InvestigationActivity[] }) {
  if (activity.length === 0) return <EmptyState>No request-correlated audit events were returned.</EmptyState>
  return (
    <ol className="relative ml-2 border-l border-slate-200">
      {activity.map((event, index) => (
        <li key={`${event.event_type}-${event.timestamp ?? index}-${index}`} className="relative pb-5 pl-5 last:pb-0">
          <span className={`absolute -left-[7px] top-1 h-3 w-3 rounded-full border-2 border-white ${event.status === 'failed' || event.status === 'partial' ? 'bg-rose-500' : event.status === 'completed' ? 'bg-emerald-500' : 'bg-blue-500'}`} />
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-sm font-semibold text-slate-800">{event.stage}</span>
            {event.status && <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-bold uppercase text-slate-600">{event.status}</span>}
          </div>
          <p className="mt-1 text-xs text-slate-500">
            {[event.task_id, event.resource_name, event.action].filter(Boolean).join(' · ') || event.event_type}
          </p>
          {(event.timestamp || event.duration_ms !== undefined) && (
            <p className="mt-1 flex items-center gap-1 text-[11px] text-slate-400">
              <Clock3 aria-hidden="true" className="h-3 w-3" />
              {event.timestamp ? formatTimestamp(event.timestamp) : 'Time not recorded'}
              {event.duration_ms !== undefined ? ` · ${Math.round(event.duration_ms)} ms` : ''}
            </p>
          )}
        </li>
      ))}
    </ol>
  )
}

export default function InvestigationReport({
  report,
  trace = [],
  responseMetadata = {},
  sessionId,
  userId,
}: Props) {
  const [mode, setMode] = useState<ViewMode>('concise')
  const { summary, neo4j } = report
  const relational = report.sqlite ?? report.mysql
  const narrative = useMemo<InvestigationNarrative>(() => report.narrative ?? summary.narrative ?? {
    headline: `${summary.customer_id} investigation ${summary.status ?? 'returned'}`,
    overview: `Investigation status: ${summary.status ?? 'unknown'}.`,
    risk_explanation: summary.risk_assessment
      ? `Risk classification: ${summary.risk_assessment}.`
      : 'No deterministic risk classification is available.',
    key_observations: summary.findings.map((text) => ({ text, classification: 'observed' })),
    rationale: summary.findings.length > 0 ? summary.findings : ['The workflow returned no findings.'],
    recommended_follow_up: [],
    limitations: summary.status === 'partial' ? ['This investigation is partial.'] : [],
    deterministic_assessment: report.deterministic_assessment,
  }, [report, summary])
  const availability = summary.evidence_availability
  const activity = report.activity ?? []
  const evidenceCount = report.evidence?.length ?? 0
  const graph = neo4j ?? { nodes: [], relationships: [] }
  const graphStates = Object.values(availability?.neo4j ?? {})
  const graphAvailability: AvailabilityState = !availability?.neo4j || graphStates.length === 0
    ? 'unknown'
    : graphStates.every((state) => state === 'available')
      ? 'available'
      : graphStates.some((state) => state === 'unavailable')
        ? 'unavailable'
        : graphStates.some((state) => state === 'partial')
          ? 'partial'
          : graphStates.every((state) => state === 'not_checked')
            ? 'not_checked'
            : 'unknown'
  const technicalMode = mode === 'technical'
  const technicalDetails = useMemo(() => JSON.stringify({
    request_id: report.request_id,
    session_id: sessionId,
    user_id: userId,
    response_metadata: responseMetadata,
    trace,
  }, null, 2), [report.request_id, responseMetadata, sessionId, trace, userId])

  return (
    <div className="mt-3 space-y-4">
      <div className="flex flex-col gap-3 rounded-xl border border-slate-200 bg-white p-3 shadow-sm sm:flex-row sm:items-center sm:justify-between">
        <div>
          <p className="text-xs font-bold uppercase tracking-wide text-slate-500">Report display</p>
          <p className="mt-0.5 text-xs text-slate-500">Change presentation without rerunning the investigation.</p>
        </div>
        <div role="group" aria-label="Investigation report display mode" className="inline-flex rounded-lg bg-slate-100 p-1">
          {(['concise', 'detailed', 'technical'] as const).map((view) => (
            <button key={view} type="button" aria-pressed={mode === view} onClick={() => setMode(view)} className={`rounded-md px-3 py-1.5 text-xs font-semibold capitalize transition ${mode === view ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500 hover:text-slate-800'}`}>
              {view}
            </button>
          ))}
        </div>
      </div>

      <NarrativeCard customerId={summary.customer_id} customerName={summary.customer_name} riskAssessment={summary.risk_assessment} narrative={narrative} mode={mode} findings={summary.findings ?? []} signals={summary.contributing_signals ?? []} />

      <section aria-labelledby="source-availability" className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <h3 id="source-availability" className="flex items-center gap-2 text-sm font-bold text-slate-900"><Database aria-hidden="true" className="h-4 w-4 text-blue-600" /> Data sources and availability</h3>
        <div className="mt-3 grid gap-3 sm:grid-cols-2">
          <div className="flex items-center justify-between gap-3 rounded-xl border border-slate-100 p-3">
            <div><p className="text-sm font-semibold text-slate-800">SQLite operational evidence</p><p className="mt-0.5 text-xs text-slate-500">{relational ? Object.values(relational).reduce((count, rows) => count + rows.length, 0) : 0} records returned</p></div>
            {availabilityLabel(availability?.sqlite)}
          </div>
          <div className="rounded-xl border border-slate-100 p-3">
            <div className="flex items-center justify-between gap-3"><div><p className="text-sm font-semibold text-slate-800">Neo4j graph evidence</p><p className="mt-0.5 text-xs text-slate-500">{graph.nodes.length} nodes · {graph.relationships.length} relationships</p></div>{availabilityLabel(graphAvailability)}</div>
            {availability?.neo4j && <div className="mt-2 flex flex-wrap gap-2">{Object.entries(availability.neo4j).map(([resource, state]) => <span key={resource} className="inline-flex items-center gap-1.5 text-xs text-slate-600"><span className="capitalize">{resource.replaceAll('_', ' ')}</span>{availabilityLabel(state)}</span>)}</div>}
          </div>
        </div>
        {summary.resources_consulted?.length > 0 && <p className="mt-3 text-xs text-slate-500">Resources consulted: {summary.resources_consulted.join(', ')}</p>}
      </section>

      {mode !== 'concise' && (
        <>
          <EvidencePanel title="Supporting SQLite records" count={relational ? Object.values(relational).reduce((count, rows) => count + rows.length, 0) : 0} defaultOpen={technicalMode}>
            <EvidenceTables report={report} />
          </EvidencePanel>
          <EvidencePanel title="Neo4j graph evidence" count={graph.relationships.length + graph.nodes.length} defaultOpen={technicalMode}>
            {graph.relationships.length === 0 && graph.nodes.length === 0 ? <EmptyState>No graph evidence was returned.</EmptyState> : (
              <div className="space-y-3">
                {graph.relationships.map((relationship, index) => (
                  <article key={String(relationship.id ?? index)} className="rounded-xl border border-slate-200 bg-slate-50/60 p-3">
                    <div className="flex flex-wrap items-center gap-2 text-sm">
                      <span className="font-semibold text-slate-800">{relatedEntityDisplayName(value(relationship, ['source']), graph.nodes, summary.customer_id, summary.customer_name)}</span>
                      <span className="rounded-md bg-blue-100 px-2 py-1 text-xs font-bold text-blue-800">{value(relationship, ['type'])}</span>
                      <span aria-label={value(relationship, ['direction'])} className="text-blue-600">{relationship.direction === 'incoming' ? '←' : relationship.direction === 'outgoing' ? '→' : '↔'}</span>
                      <span className="font-semibold text-slate-800">{relatedEntityDisplayName(value(relationship, ['target']), graph.nodes, summary.customer_id, summary.customer_name)}</span>
                    </div>
                    {Object.keys((relationship.properties as Record<string, unknown> | undefined) ?? {}).length > 0 && <dl className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-500">{Object.entries((relationship.properties as Record<string, unknown>) ?? {}).map(([key, item]) => <div key={key}><dt className="inline font-medium capitalize">{key.replaceAll('_', ' ')}: </dt><dd className="inline">{typeof item === 'object' ? JSON.stringify(item) : String(item)}</dd></div>)}</dl>}
                  </article>
                ))}
                {graph.nodes.length > 0 && <div><h4 className="mb-2 text-xs font-bold uppercase tracking-wide text-slate-500">Connected nodes</h4><div className="flex flex-wrap gap-2">{graph.nodes.map((node, index) => <span key={`${value(node, ['id'])}-${index}`} className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs text-slate-700"><Network aria-hidden="true" className="mr-1.5 inline h-3.5 w-3.5 text-blue-600" />{relatedEntityDisplayName(value(node, ['id']), graph.nodes, summary.customer_id, summary.customer_name)}{value(node, ['type', 'label']) !== '—' ? ` · ${value(node, ['type', 'label'])}` : ''}</span>)}</div></div>}
              </div>
            )}
          </EvidencePanel>
        </>
      )}

      {mode === 'detailed' && (
        <EvidencePanel title="Supporting evidence provenance" count={evidenceCount}>
          {evidenceCount === 0 ? <EmptyState>No evidence records were attached to the investigation.</EmptyState> : (
            <div className="space-y-2">{report.evidence.map((item, index) => {
              const metadata = (item.metadata as Record<string, unknown> | undefined) ?? {}
              return <article key={`${String(metadata.step_id ?? item.source ?? 'evidence')}-${index}`} className="rounded-lg border border-slate-100 p-3"><div className="flex flex-wrap gap-2 text-xs"><span className="font-semibold text-slate-800">{value(item, ['source'])}</span><span className="text-slate-500">{value(item, ['evidence_type'])}</span>{typeof metadata.step_id === 'string' && <span className="text-slate-500">Step: {metadata.step_id}</span>}</div><p className="mt-2 break-words whitespace-pre-wrap text-xs leading-5 text-slate-600">{value(item, ['content'])}</p></article>
            })}</div>
          )}
        </EvidencePanel>
      )}

      {report.rag_references?.length > 0 && mode !== 'concise' && (
        <EvidencePanel title="Policy references (not customer evidence)" count={report.rag_references.length} defaultOpen={technicalMode}>
          <p className="mb-3 text-xs text-slate-500">General policy/reference material is kept separate and does not prove customer activity.</p>
          <div className="space-y-2">{report.rag_references.map((reference, index) => (
            <div key={`${value(reference, ['source'])}-${index}`} className="rounded-lg border border-slate-100 px-3 py-2 text-sm">
              <div className="font-semibold text-slate-700">{value(reference, ['document_name', 'source'])}</div>
              {value(reference, ['section_title']) !== '—' && <div className="mt-0.5 text-xs text-slate-500">Section: {value(reference, ['section_title'])}</div>}
              <div className="mt-1 text-xs text-slate-400">{value(reference, ['source'])}{reference.score !== undefined ? ` · similarity ${String(reference.score)}` : ''}</div>
            </div>
          ))}</div>
        </EvidencePanel>
      )}

      {mode === 'technical' && (
        <>
          <EvidencePanel title="Agent activity timeline" count={activity.length} defaultOpen>
            <ActivityTimeline activity={activity} />
          </EvidencePanel>
          <EvidencePanel title="Technical execution details" count={trace.length} defaultOpen>
            <dl className="grid gap-3 text-sm sm:grid-cols-2">
              <div><dt className="text-xs text-slate-500">Request ID</dt><dd className="mt-1 break-all font-mono text-xs text-slate-800">{report.request_id}</dd></div>
              <div><dt className="text-xs text-slate-500">Session ID</dt><dd className="mt-1 break-all font-mono text-xs text-slate-800">{sessionId ?? 'Not returned'}</dd></div>
              <div><dt className="text-xs text-slate-500">User ID</dt><dd className="mt-1 break-all font-mono text-xs text-slate-800">{userId ?? 'Not returned'}</dd></div>
              <div><dt className="text-xs text-slate-500">Deterministic assessment</dt><dd className="mt-1 text-xs text-slate-800">{report.deterministic_assessment ? 'Produced' : 'Unavailable'}</dd></div>
            </dl>
            <pre className="mt-4 max-h-96 overflow-auto rounded-lg bg-slate-950 p-3 text-[11px] leading-5 text-slate-200">{technicalDetails}</pre>
          </EvidencePanel>
        </>
      )}

      {mode === 'technical' && activity.length === 0 && <div className="sr-only"><Activity />No request-correlated timeline events.</div>}
      {mode === 'detailed' && !relational && <div className="sr-only"><Database />No relational payload.</div>}
      {mode === 'technical' && <div className="sr-only"><Network />Technical view includes trace and resource status.</div>}
    </div>
  )
}
