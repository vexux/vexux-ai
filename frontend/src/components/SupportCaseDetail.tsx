import { useEffect, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { ArrowLeft, BriefcaseBusiness, Send } from 'lucide-react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import {
  addSupportCaseNote,
  assignSupportCase,
  createSupportCase,
  createSupportEscalation,
  createSupportReferral,
  getSupportCase,
  getSupportCaseReferrals,
  getSupportEscalationRecipients,
  getSupportReferralCategories,
  respondToSupportReferral,
  transitionSupportEscalation,
  updateSupportCase,
} from '../api'
import { useAuth } from '../auth'
import type { SupportCaseDetail as CaseDetailType, SupportCasePriority, SupportCaseStatus, SupportReferral } from '../types'

const priorities: SupportCasePriority[] = ['low', 'normal', 'high', 'urgent']
const statuses: SupportCaseStatus[] = ['open', 'in_progress', 'pending', 'resolved', 'closed']

function pretty(value: string) {
  return value.replaceAll('_', ' ')
}

function Panel({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <h2 className="text-sm font-bold text-slate-900">{title}</h2>
      {children}
    </section>
  )
}

export default function SupportCaseDetail() {
  const { caseId } = useParams()
  const navigate = useNavigate()
  const { user } = useAuth()
  const isNew = caseId === 'new'
  const [detail, setDetail] = useState<CaseDetailType | null>(null)
  const [referrals, setReferrals] = useState<SupportReferral[]>([])
  const [categories, setCategories] = useState<string[]>([])
  const [recipients, setRecipients] = useState<string[]>([])
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')
  const [category, setCategory] = useState('')
  const [priority, setPriority] = useState<SupportCasePriority>('normal')
  const [assignee, setAssignee] = useState('')
  const [note, setNote] = useState('')
  const [escalationReason, setEscalationReason] = useState('')
  const [escalationRecipient, setEscalationRecipient] = useState('')
  const [referralReason, setReferralReason] = useState('')
  const [referralSummary, setReferralSummary] = useState('')
  const [referralCategory, setReferralCategory] = useState('')
  const [responseDrafts, setResponseDrafts] = useState<Record<string, string>>({})
  const [loading, setLoading] = useState(!isNew)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  const load = async () => {
    if (!caseId || isNew) return
    setLoading(true)
    setError('')
    try {
      const [caseRecord, caseReferrals, allowedCategories, allowedRecipients] = await Promise.all([
        getSupportCase(caseId),
        getSupportCaseReferrals(caseId),
        getSupportReferralCategories(),
        getSupportEscalationRecipients(),
      ])
      setDetail(caseRecord)
      setReferrals(caseReferrals)
      setCategories(allowedCategories)
      setRecipients(allowedRecipients)
      setAssignee(caseRecord.assigned_to ?? '')
      setEscalationRecipient(allowedRecipients[0] ?? '')
      setReferralCategory(allowedCategories[0] ?? '')
    } catch {
      setError('Case information could not be loaded.')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { void load() }, [caseId])

  const runAction = async <T,>(action: () => Promise<T>, success?: (result: T) => void) => {
    setSaving(true)
    setError('')
    try {
      const result = await action()
      success?.(result)
      await load()
    } catch {
      setError('The requested case action could not be completed. Check your access and the current workflow status.')
    } finally {
      setSaving(false)
    }
  }

  const submitCase = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    await runAction(
      () => createSupportCase({ title, description, category, priority }),
      (result) => {
        navigate(`/support/cases/${encodeURIComponent(result.case_id)}`, { replace: true })
      },
    )
  }

  if (loading) return <main className="p-8 text-sm text-slate-500">Loading case…</main>
  if (isNew) {
    return (
      <main className="h-full overflow-y-auto bg-slate-50 px-4 py-6 sm:px-6 lg:px-8">
        <div className="mx-auto max-w-3xl space-y-5">
          <Link to="/support/cases" className="inline-flex items-center gap-2 text-sm font-semibold text-slate-600 hover:text-slate-900"><ArrowLeft className="h-4 w-4" /> Back to cases</Link>
          <header><p className="text-xs font-bold uppercase tracking-[0.16em] text-blue-700">Internal Support</p><h1 className="mt-1 text-2xl font-bold text-slate-900">Create a case</h1></header>
          <form onSubmit={(event) => void submitCase(event)} className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
            <label className="block text-sm font-medium text-slate-700">Title<input required maxLength={160} value={title} onChange={(event) => setTitle(event.target.value)} className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2" /></label>
            <label className="block text-sm font-medium text-slate-700">Support description<textarea required maxLength={4000} value={description} onChange={(event) => setDescription(event.target.value)} rows={5} className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2" /></label>
            <label className="block text-sm font-medium text-slate-700">Category<input required maxLength={64} value={category} onChange={(event) => setCategory(event.target.value)} className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2" /></label>
            <label className="block text-sm font-medium text-slate-700">Priority<select value={priority} onChange={(event) => setPriority(event.target.value as SupportCasePriority)} className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2">{priorities.map((item) => <option key={item} value={item}>{pretty(item)}</option>)}</select></label>
            <p className="text-xs text-slate-500">Do not include payment credentials, transaction history, fraud evidence, risk scores, or investigation notes.</p>
            {error && <p role="alert" className="text-sm text-rose-700">{error}</p>}
            <button disabled={saving} className="rounded-lg bg-blue-700 px-4 py-2 text-sm font-semibold text-white hover:bg-blue-800 disabled:opacity-50">{saving ? 'Creating…' : 'Create case'}</button>
          </form>
        </div>
      </main>
    )
  }

  if (!detail) {
    return (
      <main className="p-8">
        <p role="alert" className="text-sm text-rose-700">{error || 'Case not found or unavailable.'}</p>
        <Link to="/support/cases" className="mt-3 inline-block text-sm font-semibold text-blue-700">Back to cases</Link>
      </main>
    )
  }

  return (
    <main className="h-full overflow-y-auto bg-slate-50 px-4 py-6 sm:px-6 lg:px-8">
      <div className="mx-auto max-w-6xl space-y-5">
        <Link to="/support/cases" className="inline-flex items-center gap-2 text-sm font-semibold text-slate-600 hover:text-slate-900"><ArrowLeft className="h-4 w-4" /> Back to cases</Link>
        <header className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex items-start gap-3">
            <BriefcaseBusiness aria-hidden="true" className="mt-1 h-6 w-6 text-blue-700" />
            <div><p className="text-xs font-bold uppercase tracking-[0.16em] text-blue-700">Support case</p><h1 className="mt-1 text-2xl font-bold text-slate-900">{detail.title}</h1><p className="mt-1 text-sm text-slate-500">{detail.category} · Created by {detail.created_by}</p></div>
          </div>
          <span className="rounded-full bg-slate-200 px-3 py-1 text-xs font-semibold capitalize text-slate-700">{pretty(detail.status)}</span>
        </header>

        {error && <p role="alert" className="rounded-lg border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800">{error}</p>}

        <div className="grid gap-5 lg:grid-cols-[1.4fr_0.8fr]">
          <div className="space-y-5">
            <Panel title="Case details">
              <p className="mt-3 whitespace-pre-wrap text-sm leading-6 text-slate-700">{detail.description}</p>
              <div className="mt-4 grid gap-3 sm:grid-cols-2">
                <label className="text-xs font-semibold uppercase tracking-wide text-slate-500">Status<select aria-label="Case status" value={detail.status} disabled={saving} onChange={(event) => void runAction(() => updateSupportCase(detail.case_id, { status: event.target.value as SupportCaseStatus }))} className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-normal normal-case text-slate-800">{statuses.map((item) => <option key={item} value={item}>{pretty(item)}</option>)}</select></label>
                <label className="text-xs font-semibold uppercase tracking-wide text-slate-500">Priority<select aria-label="Case priority" value={detail.priority} disabled={saving} onChange={(event) => void runAction(() => updateSupportCase(detail.case_id, { priority: event.target.value as SupportCasePriority }))} className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-normal normal-case text-slate-800">{priorities.map((item) => <option key={item} value={item}>{pretty(item)}</option>)}</select></label>
              </div>
              <form className="mt-4 flex flex-wrap gap-2" onSubmit={(event) => { event.preventDefault(); void runAction(() => assignSupportCase(detail.case_id, assignee)) }}>
                <label className="sr-only" htmlFor="support-case-assignee">Assignee identity</label>
                <input id="support-case-assignee" required maxLength={128} value={assignee} onChange={(event) => setAssignee(event.target.value)} placeholder="Authorized employee identity" className="min-w-0 flex-1 rounded-lg border border-slate-300 px-3 py-2 text-sm" />
                <button disabled={saving} className="rounded-lg border border-slate-300 px-3 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50">Assign case</button>
              </form>
            </Panel>

            <Panel title="Internal Support notes">
              <ul className="mt-3 space-y-3">
                {detail.notes.map((item) => <li key={item.note_id} className="rounded-lg bg-slate-50 p-3"><p className="whitespace-pre-wrap text-sm text-slate-700">{item.content}</p><p className="mt-2 text-xs text-slate-500">{item.author_id} · {new Date(item.created_at).toLocaleString()}</p></li>)}
                {detail.notes.length === 0 && <li className="text-sm text-slate-500">No internal notes yet.</li>}
              </ul>
              <form className="mt-4 space-y-2" onSubmit={(event) => { event.preventDefault(); void runAction(() => addSupportCaseNote(detail.case_id, note), () => setNote('')) }}>
                <label htmlFor="support-case-note" className="sr-only">Add internal note</label>
                <textarea id="support-case-note" required maxLength={4000} value={note} onChange={(event) => setNote(event.target.value)} rows={3} placeholder="Add an internal note visible only to authorized Support case participants" className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm" />
                <button disabled={saving} className="rounded-lg bg-slate-800 px-3 py-2 text-sm font-semibold text-white disabled:opacity-50">Add internal note</button>
              </form>
            </Panel>

            <Panel title="Case activity">
              {detail.activity.length ? <ol className="mt-3 space-y-2">{[...detail.activity].reverse().map((item) => <li key={item.activity_id} className="flex justify-between gap-3 border-b border-slate-100 py-2 text-sm"><span className="text-slate-700">{pretty(item.event_type)} <span className="text-slate-400">by {item.actor_id}</span></span><time className="shrink-0 text-xs text-slate-500">{new Date(item.created_at).toLocaleString()}</time></li>)}</ol> : <p className="mt-3 text-sm text-slate-500">No activity recorded.</p>}
            </Panel>
          </div>

          <div className="space-y-5">
            <Panel title="Escalations">
              <ul className="mt-3 space-y-2">{detail.escalations.map((item) => {
                const canManage = user?.username.trim().toLowerCase() === item.recipient_id.toLowerCase()
                  || user?.scopes.includes(`support:escalation:manage:${item.recipient_id}`) === true
                return <li key={item.escalation_id} className="rounded-lg bg-slate-50 p-3 text-sm"><div className="flex justify-between gap-2"><span className="font-medium text-slate-800">{item.recipient_id}</span><span className="capitalize text-slate-500">{item.status}</span></div>{canManage && item.status === 'pending' && <button disabled={saving} type="button" onClick={() => void runAction(() => transitionSupportEscalation(item.escalation_id, 'acknowledge'))} className="mt-2 text-xs font-semibold text-blue-700">Acknowledge</button>}{canManage && item.status === 'acknowledged' && <button disabled={saving} type="button" onClick={() => void runAction(() => transitionSupportEscalation(item.escalation_id, 'resolve'))} className="mt-2 text-xs font-semibold text-blue-700">Resolve</button>}</li>
              })}</ul>
              {recipients.length ? (
                <form className="mt-4 space-y-2 border-t border-slate-100 pt-4" onSubmit={(event) => { event.preventDefault(); void runAction(() => createSupportEscalation(detail.case_id, escalationReason, escalationRecipient), () => setEscalationReason('')) }}>
                  <label className="block text-xs font-semibold text-slate-600">Approved recipient<select required value={escalationRecipient} onChange={(event) => setEscalationRecipient(event.target.value)} className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-normal">{recipients.map((item) => <option key={item} value={item}>{item}</option>)}</select></label>
                  <label className="block text-xs font-semibold text-slate-600">Reason<textarea required maxLength={1000} value={escalationReason} onChange={(event) => setEscalationReason(event.target.value)} rows={2} className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm font-normal" /></label>
                  <button disabled={saving} className="rounded-lg border border-slate-300 px-3 py-2 text-xs font-semibold text-slate-700 disabled:opacity-50">Create escalation</button>
                </form>
              ) : <p className="mt-3 text-xs text-slate-500">No approved escalation recipients are configured.</p>}
            </Panel>

            <Panel title="Investigator referral">
              {referrals.map((item) => <div key={item.referral_id} className="mt-3 rounded-lg border border-slate-200 p-3">
                <p className="text-sm font-semibold capitalize text-slate-800">{pretty(item.status)}</p>
                <p className="mt-1 text-xs text-slate-500">{item.category} · {item.assigned_investigator ? `Assigned: ${item.assigned_investigator}` : 'Awaiting Investigator review'}</p>
                {item.latest_information_request && <div className="mt-3 rounded-md bg-amber-50 p-2 text-xs text-amber-900"><strong>Information requested:</strong> {item.latest_information_request}</div>}
                {item.status === 'more_information_requested' && <form className="mt-3 space-y-2" onSubmit={(event) => { event.preventDefault(); void runAction(() => respondToSupportReferral(item.referral_id, responseDrafts[item.referral_id] ?? ''), () => setResponseDrafts((drafts) => ({ ...drafts, [item.referral_id]: '' }))) }}><label className="sr-only" htmlFor={`referral-response-${item.referral_id}`}>Respond to Investigator</label><textarea id={`referral-response-${item.referral_id}`} required maxLength={2000} value={responseDrafts[item.referral_id] ?? ''} onChange={(event) => setResponseDrafts((drafts) => ({ ...drafts, [item.referral_id]: event.target.value }))} rows={2} className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm" placeholder="Provide the requested information" /><button disabled={saving} className="inline-flex items-center gap-1 text-xs font-semibold text-blue-700"><Send className="h-3 w-3" /> Send response</button></form>}
              </div>)}
              {referrals.length === 0 && <p className="mt-3 text-sm text-slate-500">No referrals have been created for this case.</p>}
              {categories.length ? <form className="mt-4 space-y-2 border-t border-slate-100 pt-4" onSubmit={(event) => { event.preventDefault(); void runAction(() => createSupportReferral(detail.case_id, { reason: referralReason, category: referralCategory, contextual_summary: referralSummary }), () => { setReferralReason(''); setReferralSummary('') }) }}>
                <p className="text-xs leading-5 text-slate-500">Referral shares only the reason, approved category, and contextual summary below. Internal notes are excluded.</p>
                <label className="block text-xs font-semibold text-slate-600">Approved category<select required value={referralCategory} onChange={(event) => setReferralCategory(event.target.value)} className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-normal">{categories.map((item) => <option key={item} value={item}>{pretty(item)}</option>)}</select></label>
                <label className="block text-xs font-semibold text-slate-600">Referral reason<input required maxLength={500} value={referralReason} onChange={(event) => setReferralReason(event.target.value)} className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm font-normal" /></label>
                <label className="block text-xs font-semibold text-slate-600">Contextual summary<textarea required maxLength={2000} value={referralSummary} onChange={(event) => setReferralSummary(event.target.value)} rows={3} className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm font-normal" /></label>
                <button disabled={saving} className="rounded-lg bg-blue-700 px-3 py-2 text-xs font-semibold text-white disabled:opacity-50">Submit to Investigators</button>
              </form> : <p className="mt-3 text-xs text-slate-500">Fraud-referral categories are unavailable until approved categories are configured.</p>}
            </Panel>
          </div>
        </div>
        <p className="text-xs text-slate-500">Support case records do not provide customer-profile lookup or access to transaction, balance, risk, alert, graph, or investigation data.</p>
      </div>
    </main>
  )
}
