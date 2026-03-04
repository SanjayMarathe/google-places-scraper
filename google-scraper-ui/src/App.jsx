import { useState, useEffect, useRef, useCallback } from 'react'

const API_URL = import.meta.env.VITE_API_URL ?? 'http://localhost:8000'

const CSV_COLUMNS = [
  'name', 'formatted_address', 'international_phone_number',
  'website', 'place_id', 'rating', 'user_ratings_total',
]

function buildCSV(data) {
  const escape = (val) => {
    if (val == null) return ''
    const str = String(val)
    return str.includes(',') || str.includes('"') || str.includes('\n')
      ? `"${str.replace(/"/g, '""')}"`
      : str
  }
  const header = CSV_COLUMNS.join(',')
  const rows = data.map((row) => CSV_COLUMNS.map((col) => escape(row[col])).join(','))
  return [header, ...rows].join('\n')
}

async function downloadJobCSV(jobId) {
  const res = await fetch(`${API_URL}/jobs/${jobId}/results`)
  if (!res.ok) throw new Error(`Server error: ${res.status}`)
  const data = await res.json()
  const csv = buildCSV(data)
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = 'places.csv'
  link.click()
  URL.revokeObjectURL(url)
}

const STATUS_BADGE = {
  queued:  'bg-yellow-100 text-yellow-800',
  running: 'bg-blue-100 text-blue-800',
  done:    'bg-green-100 text-green-800',
  error:   'bg-red-100 text-red-800',
}

export default function App() {
  const [location, setLocation] = useState('Los Angeles, CA')
  const [maxResults, setMaxResults] = useState(60)

  // Job tracking — server owns the data
  const [jobId, setJobId] = useState(() => localStorage.getItem('jobId') || null)
  const [jobStatus, setJobStatus] = useState(null)  // queued | running | done | error
  const [jobs, setJobs] = useState([])

  // Live UI state
  const [loading, setLoading] = useState(false)
  const [statusMsg, setStatusMsg] = useState('')
  const [progress, setProgress] = useState({ current: 0, total: 0 })
  const [error, setError] = useState(null)

  const esRef = useRef(null)

  const fetchJobs = useCallback(async () => {
    try {
      const res = await fetch(`${API_URL}/jobs`)
      if (res.ok) setJobs(await res.json())
    } catch { /* server might be offline */ }
  }, [])

  const connectToJob = useCallback((id) => {
    if (esRef.current) {
      esRef.current.close()
      esRef.current = null
    }

    setLoading(true)
    setError(null)
    setStatusMsg('Connecting to job stream…')

    const es = new EventSource(`${API_URL}/jobs/${id}/stream`)
    esRef.current = es

    es.addEventListener('progress', (e) => {
      const d = JSON.parse(e.data)
      setProgress({ current: d.current, total: d.total })
      setStatusMsg(d.message)
      setError(null)
    })

    es.addEventListener('done', (e) => {
      const d = JSON.parse(e.data)
      setStatusMsg(`Done — ${d.total} places fetched.`)
      setJobStatus('done')
      setLoading(false)
      es.close()
      esRef.current = null
      fetchJobs()
    })

    es.addEventListener('job_error', (e) => {
      const d = JSON.parse(e.data)
      setError(d.message)
      setJobStatus('error')
      setLoading(false)
      es.close()
      esRef.current = null
      fetchJobs()
    })

    es.onerror = () => {
      // Only fires if connection dropped before job finished (done/job_error close es first)
      setError('Lost connection to server. Use "Watch" below to reconnect.')
      setLoading(false)
      es.close()
      esRef.current = null
    }
  }, [fetchJobs])

  // Keep jobs list fresh
  useEffect(() => {
    const id = setInterval(fetchJobs, 5000)
    return () => clearInterval(id)
  }, [fetchJobs])

  // On mount: restore saved job or just refresh job list
  useEffect(() => {
    fetchJobs()

    const savedId = localStorage.getItem('jobId')
    if (!savedId) return

    fetch(`${API_URL}/jobs/${savedId}`)
      .then((r) => {
        if (!r.ok) {
          // Job gone (server reset etc.) — clear storage
          localStorage.removeItem('jobId')
          setJobId(null)
          return
        }
        return r.json()
      })
      .then((job) => {
        if (!job) return
        setJobStatus(job.status)
        setProgress({ current: job.fetched, total: job.total })
        if (job.status === 'done') {
          setStatusMsg(`Done — ${job.fetched} places fetched.`)
        } else if (job.status === 'error') {
          setError(job.error_msg || 'Job failed.')
        } else {
          // queued or running — connect to live stream
          connectToJob(savedId)
        }
      })
      .catch(() => {})

    return () => esRef.current?.close()
  }, []) // intentionally run once on mount only

  async function handleScrape(e) {
    e.preventDefault()
    setError(null)
    setProgress({ current: 0, total: 0 })
    setStatusMsg('')
    setJobStatus('queued')

    try {
      const res = await fetch(`${API_URL}/jobs`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ location, max_results: Number(maxResults) }),
      })
      if (!res.ok) {
        const detail = await res.json().catch(() => ({}))
        throw new Error(detail?.detail || `Server error: ${res.status}`)
      }
      const { job_id } = await res.json()
      setJobId(job_id)
      localStorage.setItem('jobId', job_id)
      connectToJob(job_id)
      fetchJobs()
    } catch (err) {
      setError(err.message || 'Failed to start job.')
      setLoading(false)
      setJobStatus(null)
    }
  }

  function disconnect() {
    if (esRef.current) { esRef.current.close(); esRef.current = null }
    localStorage.removeItem('jobId')
    setJobId(null)
    setJobStatus(null)
    setLoading(false)
    setStatusMsg('')
    setProgress({ current: 0, total: 0 })
    setError(null)
  }

  const progressPct = progress.total > 0 ? Math.round((progress.current / progress.total) * 100) : 0

  return (
    <div className="min-h-screen bg-gray-50 py-10 px-4">
      <div className="max-w-5xl mx-auto">
        <h1 className="text-2xl font-bold text-gray-800 mb-6">Google Places Scraper</h1>

        {/* Form */}
        <form onSubmit={handleScrape} className="bg-white rounded-xl shadow p-6 mb-4">
          <div className="flex flex-col sm:flex-row gap-4">
            <div className="flex-1">
              <label className="block text-sm font-medium text-gray-700 mb-1">Location</label>
              <input
                type="text"
                value={location}
                onChange={(e) => setLocation(e.target.value)}
                className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500"
                placeholder="e.g. Los Angeles, CA"
                required
              />
            </div>
            <div className="w-full sm:w-40">
              <label className="block text-sm font-medium text-gray-700 mb-1">Max Results</label>
              <input
                type="number"
                value={maxResults}
                onChange={(e) => setMaxResults(e.target.value)}
                min={1}
                max={20000}
                className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500"
                required
              />
            </div>
            <div className="flex items-end gap-2">
              <button
                type="submit"
                disabled={loading}
                className="bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-white font-medium px-6 py-2 rounded-lg text-sm transition-colors"
              >
                {loading ? 'Running…' : 'Scrape'}
              </button>
              {(loading || jobId) && (
                <button
                  type="button"
                  onClick={disconnect}
                  className="bg-gray-200 hover:bg-gray-300 text-gray-700 font-medium px-4 py-2 rounded-lg text-sm transition-colors"
                >
                  New Job
                </button>
              )}
            </div>
          </div>
        </form>

        {/* Status panel */}
        {(loading || statusMsg) && !error && (
          <div className="bg-white rounded-xl shadow px-6 py-4 mb-4">
            <div className="flex items-center gap-3 mb-3">
              {loading && (
                <svg className="animate-spin h-4 w-4 text-blue-500 shrink-0" viewBox="0 0 24 24" fill="none">
                  <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                  <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8v8H4z" />
                </svg>
              )}
              <span className="text-sm text-gray-700">{statusMsg}</span>
            </div>

            {progress.total > 0 && (
              <div>
                <div className="flex justify-between text-xs text-gray-500 mb-1">
                  <span>{progress.current.toLocaleString()} / {progress.total.toLocaleString()} details</span>
                  <span>{progressPct}%</span>
                </div>
                <div className="w-full bg-gray-100 rounded-full h-2">
                  <div
                    className="bg-blue-500 h-2 rounded-full transition-all duration-300"
                    style={{ width: `${progressPct}%` }}
                  />
                </div>
              </div>
            )}

            {jobStatus === 'done' && jobId && (
              <button
                onClick={() => downloadJobCSV(jobId).catch((err) => setError(err.message))}
                className="mt-3 bg-green-600 hover:bg-green-700 text-white text-sm font-medium px-4 py-1.5 rounded-lg transition-colors"
              >
                Download CSV
              </button>
            )}
          </div>
        )}

        {/* Error */}
        {error && (
          <div className="bg-red-50 border border-red-200 text-red-700 rounded-lg px-4 py-3 text-sm mb-4">
            {error}
          </div>
        )}

        {/* Jobs list */}
        {jobs.length > 0 && (
          <div className="bg-white rounded-xl shadow overflow-hidden">
            <div className="px-6 py-4 border-b border-gray-100">
              <span className="text-sm font-medium text-gray-700">Past Jobs</span>
            </div>
            <div className="divide-y divide-gray-100">
              {jobs.map((job) => (
                <div key={job.id} className="px-6 py-4 flex items-center justify-between gap-4">
                  <div className="min-w-0">
                    <p className="text-sm font-medium text-gray-800 truncate">{job.location}</p>
                    <p className="text-xs text-gray-500 mt-0.5">
                      {job.fetched.toLocaleString()}{job.total ? `/${job.total.toLocaleString()}` : ''} results
                      {' · '}{job.created_at?.slice(0, 19).replace('T', ' ')} UTC
                    </p>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    <span className={`text-xs font-medium px-2 py-0.5 rounded-full ${STATUS_BADGE[job.status] ?? 'bg-gray-100 text-gray-700'}`}>
                      {job.status}
                    </span>
                    {job.status === 'done' && (
                      <button
                        onClick={() => downloadJobCSV(job.id).catch((err) => setError(err.message))}
                        className="bg-green-600 hover:bg-green-700 text-white text-xs font-medium px-3 py-1.5 rounded-lg transition-colors"
                      >
                        CSV
                      </button>
                    )}
                    {(job.status === 'running' || job.status === 'queued') && (
                      <button
                        onClick={() => {
                          setJobId(job.id)
                          localStorage.setItem('jobId', job.id)
                          setError(null)
                          setProgress({ current: job.fetched, total: job.total })
                          setJobStatus(job.status)
                          connectToJob(job.id)
                        }}
                        className="bg-blue-600 hover:bg-blue-700 text-white text-xs font-medium px-3 py-1.5 rounded-lg transition-colors"
                      >
                        Watch
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
