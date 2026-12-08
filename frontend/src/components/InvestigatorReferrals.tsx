import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { ArrowDownLeft, RefreshCw, ShieldAlert } from 'lucide-react'
import {
  assignInvestigatorReferral,
  getInvestigatorReferral,
  getInvestigatorReferrals,
  performInvestigatorReferralAction,
} from '../api'
import type { SupportReferral } from '../types'

function pretty(value: string) {
  return value.replaceAll('_', ' ')
}

export default function InvestigatorReferrals() {
  const [referrals, setReferrals] = useState<SupportReferral[]>([])
  const [selectedId, setSelectedId] = useState('')
  const [statusFilter, setStatusFilter] = useState('')
  const [reason, setReason] = useState('')
  const [targetInvestigator, setTargetInvestigator] = useState('')
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [selectedDetail, setSelectedDetail] = useState<SupportReferral | null>(null)
  const selectedFromList = referrals.find((item) => item.referral_id === selectedId)
  const selected = selectedDetail?.referral_id === selectedId
    ? selectedDetail
    : selectedFromList

  const load = async () => {
    setLoading(true)
    setError('')
    try {
      const results = await getInvestigatorReferrals(
        (statusFilter || undefined) as SupportReferral['status'] | undefined,
      )
      setReferrals(results)
      setSelectedId((previous) => results.some((item) => item.referral_id === previous)
        ? previous
        : results[0]?.referral_id ?? '')
    } catch {
      setError('Investigator referrals could not be loaded.')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { void load() }, [statusFilter])

  useEffect(() => {
    if (!selectedId) return
    let active = true
    void getInvestigatorReferral(selectedId)
      .then((detail) => {
        if (active) setSelectedDetail(detail)
      })
      .catch(() => {
        if (active) setError('Investigator referral details could not be loaded.')
      })
    return () => { active = false }
  }, [selectedId])

  const run = async (action: () => Promise<SupportReferral>) => {
    setSaving(true)
    setError('')
    try {
      const updated = await action()
      await load()
      if (updated.referral_id === selectedId) setSelectedDetail(updated)
    } catch {
      setError('The referral action could not be completed. Check your Investigator access and the referral status.')
    } finally {
      setSaving(false)
    }
  }

  const submitReasonAction = (
    event: FormEvent<HTMLFormElement>,
    action: 'reject' | 'request-information',
  ) => {
    event.preventDefault()
    if (!selected) return
    void run(() => performInvestigatorReferralAction(selected.referral_id, action, reason))
    setReason('')
  }

  const canReview = selected?.status === 'submitted'
  const canAccept = selected?.status === 'submitted' || selected?.status === 'under_review'
  const canRequestInfo = canAccept || selected?.status === 'accepted'
  const canComplete = selected?.status === 'accepted'

  return (
    <main className="h-full overflow-y-auto bg-slate-50 px-4 py-6 sm:px-6 lg:px-8">
      <div className="mx-auto max-w-7xl space-y-5">
        <header className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <p className="text-xs font-bold uppercase tracking-[0.16em] text-blue-700">Investigator workflow</p>
            <h1 className="mt-1 text-2xl font-bold tracking-tight text-slate-900">Support referrals</h1>
            <p className="mt-1 text-sm text-slate-500">Review explicitly submitted Support referrals. No investigation is created automatically.</p>
          </div>
          <button type="button" onClick={() => void load()} disabled={loading} className="inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-semibold text-slate-700 disabled:opacity-50"><RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} />Refresh</button>
        </header>

        <div className="grid gap-5 lg:grid-cols-[minmax(240px,0.65fr)_1.35fr]">
          <section aria-label="Referral queue" className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
            <div className="flex items-center justify-between gap-3 border-b border-slate-100 p-4">
              <h2 className="text-sm font-bold text-slate-900">Referral queue</h2>
              <label className="sr-only" htmlFor="investigator-referral-filter">Filter referral status</label>
              <select id="investigator-referral-filter" value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)} className="max-w-40 rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs">
                <option value="">Active queue</option>
                <option value="submitted">Submitted</option>
                <option value="under_review">Under review</option>
                <option value="accepted">Accepted</option>
                <option value="more_information_requested">Information requested</option>
                <option value="rejected">Rejected</option>
                <option value="completed">Completed</option>
              </select>
            </div>
            {loading ? <p className="p-5 text-sm text-slate-500">Loading referrals…</p> : referrals.length === 0 ? <p className="p-5 text-sm text-slate-500">No referrals are available in this queue.</p> : (
              <ul className="divide-y divide-slate-100">
                {referrals.map((item) => <li key={item.referral_id}><button type="button" onClick={() => { setSelectedId(item.referral_id); setReason('') }} aria-current={selectedId === item.referral_id ? 'true' : undefined} className={`w-full px-4 py-3 text-left hover:bg-slate-50 ${selectedId === item.referral_id ? 'bg-blue-50' : ''}`}><span className="block truncate text-sm font-semibold text-slate-800">{item.reason}</span><span className="mt-1 block text-xs capitalize text-slate-500">{pretty(item.status)} · {pretty(item.category)}</span></button></li>)}
              </ul>
            )}
          </section>

          <section aria-label="Referral detail" className="min-w-0">
            {error && <p role="alert" className="mb-4 rounded-lg border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800">{error}</p>}
            {!selected ? (
              <div className="rounded-xl border border-slate-200 bg-white p-10 text-center shadow-sm"><ShieldAlert aria-hidden="true" className="mx-auto h-8 w-8 text-slate-300" /><p className="mt-3 text-sm text-slate-500">Select a referral to review its submitted context.</p></div>
            ) : (
              <article className="space-y-5 rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                <header className="flex flex-wrap items-start justify-between gap-3">
                  <div><p className="text-xs font-bold uppercase tracking-wide text-slate-500">Submitted context only</p><h2 className="mt-1 text-xl font-bold text-slate-900">{selected.reason}</h2><p className="mt-1 text-sm capitalize text-slate-500">{pretty(selected.category)} · Case {selected.case_id}</p></div>
                  <span className="rounded-full bg-slate-100 px-3 py-1 text-xs font-semibold capitalize text-slate-700">{pretty(selected.status)}</span>
                </header>
                <div className="rounded-lg bg-slate-50 p-4"><h3 className="text-xs font-bold uppercase tracking-wide text-slate-500">Contextual summary</h3><p className="mt-2 whitespace-pre-wrap text-sm leading-6 text-slate-700">{selected.contextual_summary}</p></div>
                <div className="grid gap-3 text-xs text-slate-500 sm:grid-cols-2">
                  <p>Submitted by {selected.created_by}</p><p>Submitted {new Date(selected.created_at).toLocaleString()}</p>
                  <p>Assigned Investigator: {selected.assigned_investigator ?? 'Not assigned'}</p><p>Updated {new Date(selected.updated_at).toLocaleString()}</p>
                </div>
                {selected.history?.length ? <div><h3 className="text-sm font-bold text-slate-800">Referral history</h3><ol className="mt-2 space-y-2">{selected.history.map((item) => <li key={item.event_id} className="border-l-2 border-slate-200 pl-3 text-xs text-slate-600"><span className="font-semibold capitalize">{pretty(item.event_type)}</span> by {item.actor_id}{item.message ? `: ${item.message}` : ''}<time className="ml-2 text-slate-400">{new Date(item.created_at).toLocaleString()}</time></li>)}</ol></div> : null}
                <div className="flex flex-wrap gap-2 border-t border-slate-100 pt-4">
                  {canReview && <button type="button" disabled={saving} onClick={() => void run(() => performInvestigatorReferralAction(selected.referral_id, 'review'))} className="rounded-lg border border-slate-300 px-3 py-2 text-sm font-semibold text-slate-700 disabled:opacity-50">Start review</button>}
                  {canAccept && <button type="button" disabled={saving} onClick={() => void run(() => performInvestigatorReferralAction(selected.referral_id, 'accept'))} className="rounded-lg bg-blue-700 px-3 py-2 text-sm font-semibold text-white disabled:opacity-50">Accept referral</button>}
                  {canComplete && <button type="button" disabled={saving} onClick={() => void run(() => performInvestigatorReferralAction(selected.referral_id, 'complete'))} className="rounded-lg border border-emerald-300 px-3 py-2 text-sm font-semibold text-emerald-800 disabled:opacity-50">Complete</button>}
                  {(canAccept || selected.status === 'accepted') && <form onSubmit={(event) => submitReasonAction(event, 'reject')} className="flex gap-2"><input required maxLength={1000} value={reason} onChange={(event) => setReason(event.target.value)} placeholder="Reason for rejection" className="min-w-0 rounded-lg border border-slate-300 px-3 py-2 text-sm" /><button disabled={saving} className="rounded-lg border border-rose-300 px-3 py-2 text-sm font-semibold text-rose-800 disabled:opacity-50">Reject</button></form>}
                </div>
                {canRequestInfo && <form onSubmit={(event) => submitReasonAction(event, 'request-information')} className="flex flex-wrap gap-2"><input required maxLength={1000} value={reason} onChange={(event) => setReason(event.target.value)} placeholder="Information to request from Support" className="min-w-0 flex-1 rounded-lg border border-slate-300 px-3 py-2 text-sm" /><button disabled={saving} className="inline-flex items-center gap-1 rounded-lg border border-amber-300 px-3 py-2 text-sm font-semibold text-amber-900 disabled:opacity-50"><ArrowDownLeft className="h-4 w-4" />Request information</button></form>}
                {selected.status === 'accepted' && <form onSubmit={(event) => { event.preventDefault(); void run(() => assignInvestigatorReferral(selected.referral_id, targetInvestigator)) }} className="flex flex-wrap gap-2"><input required maxLength={128} value={targetInvestigator} onChange={(event) => setTargetInvestigator(event.target.value)} placeholder="Authorized Investigator identity" className="min-w-0 flex-1 rounded-lg border border-slate-300 px-3 py-2 text-sm" /><button disabled={saving} className="rounded-lg border border-slate-300 px-3 py-2 text-sm font-semibold text-slate-700 disabled:opacity-50">Assign accepted referral</button></form>}
                <p className="text-xs text-slate-500">Investigator view contains only the submitted referral fields and its workflow history. Support case notes and unrelated customer data are not included.</p>
              </article>
            )}
          </section>
        </div>
      </div>
    </main>
  )
}
