import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { BookOpen, Check, FileText, RefreshCw, Search, Trash2, Upload } from 'lucide-react'
import {
  approveSupportPolicyDocument,
  deleteSupportPolicyDocument,
  getSupportPolicyDocument,
  getSupportPolicyDocuments,
  reindexSupportPolicyDocument,
  replaceSupportPolicyDocument,
  searchSupportPolicies,
  uploadSupportPolicyDocument,
} from '../api'
import { useAuth } from '../auth'
import type {
  SupportPolicyDocument,
  SupportPolicyDocumentDetail,
  SupportPolicySearchResult,
} from '../types'

const SAFE_ERROR =
  'The policy library request could not be completed. Please refresh and try again.'

function documentStatus(document: SupportPolicyDocument) {
  return `${document.approval_status.replace(/_/g, ' ')} · ${document.index_status.replace(/_/g, ' ')}`
}

export default function SupportPolicyLibrary() {
  const { user } = useAuth()
  const canManage = user?.scopes.includes('support:policy:manage') ?? false
  const [documents, setDocuments] = useState<SupportPolicyDocument[]>([])
  const [managerMode, setManagerMode] = useState(false)
  const [selectedDocument, setSelectedDocument] = useState<SupportPolicyDocumentDetail | null>(null)
  const [results, setResults] = useState<SupportPolicySearchResult[] | null>(null)
  const [query, setQuery] = useState('')
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [selectedFile, setSelectedFile] = useState<File | null>(null)
  const [title, setTitle] = useState('')
  const [version, setVersion] = useState('')
  const [replacementId, setReplacementId] = useState<string | null>(null)

  const loadDocuments = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const response = await getSupportPolicyDocuments()
      setDocuments(response.documents)
      setManagerMode(response.manager_mode && canManage)
    } catch {
      setError(SAFE_ERROR)
    } finally {
      setLoading(false)
    }
  }, [canManage])

  useEffect(() => { void loadDocuments() }, [loadDocuments])

  const showDocument = async (documentId: string) => {
    setError(null)
    try {
      setSelectedDocument(await getSupportPolicyDocument(documentId))
    } catch {
      setError(SAFE_ERROR)
    }
  }

  const search = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const normalized = query.trim()
    if (!normalized) {
      setResults(null)
      return
    }
    setBusy(true)
    setError(null)
    try {
      setResults(await searchSupportPolicies(normalized))
    } catch {
      setError(SAFE_ERROR)
      setResults(null)
    } finally {
      setBusy(false)
    }
  }

  const saveDocument = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!selectedFile || !canManage || !version.trim()) return
    setBusy(true)
    setError(null)
    try {
      const documentInput = {
        filename: selectedFile.name,
        title: title.trim() || selectedFile.name.replace(/\.(md|txt)$/i, ''),
        version: version.trim(),
        content: await selectedFile.text(),
      }
      const saved = replacementId
        ? await replaceSupportPolicyDocument(replacementId, documentInput)
        : await uploadSupportPolicyDocument(documentInput)
      setSelectedFile(null)
      setReplacementId(null)
      setTitle('')
      setVersion('')
      setSelectedDocument(await getSupportPolicyDocument(saved.document_id))
      await loadDocuments()
    } catch {
      setError(SAFE_ERROR)
    } finally {
      setBusy(false)
    }
  }

  const manageDocument = async (
    document: SupportPolicyDocument,
    action: 'approve' | 'reindex' | 'delete',
  ) => {
    if (!canManage) return
    if (action === 'delete' && !window.confirm(`Remove "${document.title}" from the policy library?`)) {
      return
    }
    setBusy(true)
    setError(null)
    try {
      if (action === 'approve') {
        await approveSupportPolicyDocument(document.document_id)
      } else if (action === 'reindex') {
        await reindexSupportPolicyDocument(document.document_id)
      } else {
        await deleteSupportPolicyDocument(document.document_id)
        if (selectedDocument?.document_id === document.document_id) {
          setSelectedDocument(null)
        }
      }
      await loadDocuments()
      if (action !== 'delete') await showDocument(document.document_id)
    } catch {
      setError(SAFE_ERROR)
      await loadDocuments()
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="h-full overflow-y-auto bg-slate-50 px-4 py-5 sm:px-6 lg:px-8">
      <div className="mx-auto max-w-7xl space-y-6">
        <header className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <p className="text-xs font-bold uppercase tracking-[0.16em] text-blue-700">Internal Support</p>
            <h1 className="mt-1 text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">Policy Library</h1>
            <p className="mt-1 text-sm text-slate-500">Only approved Support documents are searchable and available to the assistant.</p>
          </div>
          <button type="button" onClick={() => void loadDocuments()} disabled={loading || busy} className="inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-semibold text-slate-700 shadow-sm hover:bg-slate-50 disabled:opacity-50">
            <RefreshCw aria-hidden="true" className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} /> Refresh
          </button>
        </header>

        {error && <p role="alert" className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">{error}</p>}

        {canManage && managerMode && (
          <section aria-label="Policy document management" className="rounded-xl border border-blue-200 bg-white p-5 shadow-sm">
            <div className="flex items-center gap-2">
              <Upload aria-hidden="true" className="h-4 w-4 text-blue-700" />
              <h2 className="font-bold text-slate-900">{replacementId ? 'Replace policy document' : 'Add policy document'}</h2>
            </div>
            <p className="mt-1 text-sm text-slate-500">Only Markdown and plain-text files up to 256 KiB are accepted. Uploaded or replaced documents remain pending until explicitly approved.</p>
            <form className="mt-4 grid gap-3 md:grid-cols-4" onSubmit={(event) => void saveDocument(event)}>
              <label className="text-sm font-medium text-slate-700">
                Document file
                <input
                  type="file"
                  accept=".md,.txt,text/markdown,text/plain"
                  required
                  disabled={busy}
                  onChange={(event) => {
                    const file = event.target.files?.[0] ?? null
                    setSelectedFile(file)
                    if (file && !title) setTitle(file.name.replace(/\.(md|txt)$/i, ''))
                  }}
                  className="mt-1 block w-full text-xs"
                />
              </label>
              <label className="text-sm font-medium text-slate-700">
                Display title
                <input value={title} onChange={(event) => setTitle(event.target.value)} maxLength={200} required className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm" />
              </label>
              <label className="text-sm font-medium text-slate-700">
                Version
                <input value={version} onChange={(event) => setVersion(event.target.value)} maxLength={64} required className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm" />
              </label>
              <div className="flex items-end gap-2">
                <button type="submit" disabled={busy || !selectedFile} className="rounded-lg bg-blue-700 px-3 py-2 text-sm font-semibold text-white hover:bg-blue-800 disabled:opacity-50">
                  {busy ? 'Saving…' : replacementId ? 'Replace (pending approval)' : 'Upload (pending approval)'}
                </button>
                {replacementId && <button type="button" onClick={() => setReplacementId(null)} className="rounded-lg border border-slate-300 px-3 py-2 text-sm">Cancel</button>}
              </div>
            </form>
          </section>
        )}

        <section className="grid gap-5 xl:grid-cols-[0.9fr_1.1fr]">
          <div className="space-y-5">
            <form onSubmit={(event) => void search(event)} className="flex gap-2 rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
              <label className="sr-only" htmlFor="support-policy-search">Search approved policies</label>
              <input id="support-policy-search" value={query} onChange={(event) => setQuery(event.target.value)} maxLength={500} placeholder="Search approved policy content" className="min-w-0 flex-1 rounded-lg border border-slate-300 px-3 py-2 text-sm" />
              <button type="submit" disabled={busy || !query.trim()} className="inline-flex items-center gap-2 rounded-lg bg-slate-900 px-3 py-2 text-sm font-semibold text-white disabled:opacity-50"><Search aria-hidden="true" className="h-4 w-4" /> Search</button>
            </form>

            {results && (
              <section aria-label="Policy search results" className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
                <h2 className="mb-3 text-sm font-bold text-slate-900">Search results</h2>
                {results.length === 0
                  ? <p className="text-sm text-slate-500">No approved policy evidence matched that search.</p>
                  : <ul className="space-y-3">
                    {results.map((result) => (
                      <li key={`${result.document_id}:${result.section}`} className="rounded-lg border border-slate-100 p-3">
                        <button type="button" onClick={() => void showDocument(result.document_id)} className="text-left text-sm font-semibold text-blue-700 hover:underline">{result.title} · v{result.version}</button>
                        <p className="mt-1 text-xs text-slate-500">{result.section}{result.page_number !== null ? ` · page ${result.page_number}` : ''}</p>
                        <p className="mt-2 line-clamp-3 whitespace-pre-wrap text-sm text-slate-700">{result.excerpt}</p>
                      </li>
                    ))}
                  </ul>}
              </section>
            )}

            <section aria-label="Policy documents" className="rounded-xl border border-slate-200 bg-white shadow-sm">
              <div className="flex items-center justify-between border-b border-slate-100 px-4 py-3">
                <h2 className="text-sm font-bold text-slate-900">Documents</h2>
                <span className="text-xs text-slate-500">{documents.length}</span>
              </div>
              {loading
                ? <p role="status" className="p-5 text-sm text-slate-500">Loading approved policies…</p>
                : documents.length === 0
                  ? <p className="p-5 text-sm text-slate-500">{managerMode ? 'No documents are registered. Uploaded documents will remain pending until approved.' : 'No approved policy documents are currently available.'}</p>
                  : <ul className="divide-y divide-slate-100">
                    {documents.map((document) => (
                      <li key={document.document_id} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
                        <button type="button" onClick={() => void showDocument(document.document_id)} className="flex min-w-0 items-center gap-3 text-left">
                          <FileText aria-hidden="true" className="h-4 w-4 shrink-0 text-slate-500" />
                          <span className="min-w-0">
                            <span className="block truncate text-sm font-semibold text-slate-800">{document.title}</span>
                            <span className="block text-xs text-slate-500">v{document.version} · {documentStatus(document)}</span>
                          </span>
                        </button>
                        {managerMode && (
                          <div className="flex items-center gap-1">
                            {document.approval_status === 'pending' && <button type="button" disabled={busy} onClick={() => void manageDocument(document, 'approve')} aria-label={`Approve ${document.title}`} title="Approve and index" className="rounded p-2 text-emerald-700 hover:bg-emerald-50"><Check aria-hidden="true" className="h-4 w-4" /></button>}
                            {document.approval_status === 'approved' && document.index_status === 'failed' && <button type="button" disabled={busy} onClick={() => void manageDocument(document, 'reindex')} className="rounded px-2 py-1 text-xs font-semibold text-blue-700 hover:bg-blue-50">Retry index</button>}
                            <button type="button" disabled={busy} onClick={() => { setReplacementId(document.document_id); setSelectedFile(null); setTitle(document.title); setVersion(document.version) }} className="rounded px-2 py-1 text-xs font-semibold text-slate-600 hover:bg-slate-100">Replace</button>
                            <button type="button" disabled={busy} onClick={() => void manageDocument(document, 'delete')} aria-label={`Delete ${document.title}`} title="Delete policy document" className="rounded p-2 text-rose-700 hover:bg-rose-50"><Trash2 aria-hidden="true" className="h-4 w-4" /></button>
                          </div>
                        )}
                      </li>
                    ))}
                  </ul>}
            </section>
          </div>

          <section aria-label="Policy document details" className="min-h-72 rounded-xl border border-slate-200 bg-white shadow-sm">
            <div className="flex items-center gap-2 border-b border-slate-100 px-5 py-4">
              <BookOpen aria-hidden="true" className="h-4 w-4 text-slate-600" />
              <h2 className="text-sm font-bold text-slate-900">Document details</h2>
            </div>
            {selectedDocument
              ? <div className="space-y-4 p-5">
                <div>
                  <h3 className="text-lg font-bold text-slate-900">{selectedDocument.title}</h3>
                  <p className="mt-1 text-xs text-slate-500">{selectedDocument.filename} · version {selectedDocument.version} · {documentStatus(selectedDocument)}</p>
                </div>
                <pre className="max-h-[36rem] overflow-auto whitespace-pre-wrap rounded-lg bg-slate-50 p-4 font-sans text-sm leading-6 text-slate-700">{selectedDocument.content}</pre>
              </div>
              : <p className="p-5 text-sm text-slate-500">Select an approved document or search result to inspect its details.</p>}
          </section>
        </section>
      </div>
    </main>
  )
}
