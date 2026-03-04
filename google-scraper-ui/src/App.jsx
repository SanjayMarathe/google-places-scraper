import { useState } from 'react'

const API_URL = import.meta.env.VITE_API_URL ?? 'http://localhost:8000'

const CSV_COLUMNS = [
  'name', 'formatted_address', 'international_phone_number',
  'website', 'place_id', 'rating', 'user_ratings_total',
]

function downloadCSV(data) {
  const escape = (val) => {
    if (val == null) return ''
    const str = String(val)
    return str.includes(',') || str.includes('"') || str.includes('\n')
      ? `"${str.replace(/"/g, '""')}"`
      : str
  }
  const header = CSV_COLUMNS.join(',')
  const rows = data.map((row) => CSV_COLUMNS.map((col) => escape(row[col])).join(','))
  const csv = [header, ...rows].join('\n')
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = 'places.csv'
  link.click()
  URL.revokeObjectURL(url)
}

export default function App() {
  const [location, setLocation] = useState('Los Angeles, CA')
  const [maxResults, setMaxResults] = useState(60)
  const [results, setResults] = useState([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const [statusMsg, setStatusMsg] = useState('')
  const [progress, setProgress] = useState({ current: 0, total: 0 })

  async function handleScrape(e) {
    e.preventDefault()
    setLoading(true)
    setError(null)
    setResults([])
    setStatusMsg('Connecting...')
    setProgress({ current: 0, total: 0 })

    try {
      const res = await fetch(`${API_URL}/scrape`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ location, max_results: Number(maxResults) }),
      })

      if (!res.ok) {
        const detail = await res.json().catch(() => ({}))
        throw new Error(detail?.detail || `Server error: ${res.status}`)
      }

      const reader = res.body.getReader()
      const decoder = new TextDecoder()
      let buffer = ''

      while (true) {
        const { done, value } = await reader.read()
        if (done) break

        buffer += decoder.decode(value, { stream: true })
        const lines = buffer.split('\n')
        buffer = lines.pop() // keep any incomplete line

        for (const line of lines) {
          if (!line.startsWith('data: ')) continue
          let msg
          try { msg = JSON.parse(line.slice(6)) } catch { continue }

          if (msg.type === 'status') {
            setStatusMsg(msg.message)
          } else if (msg.type === 'progress') {
            setStatusMsg(msg.message)
            setProgress({ current: msg.current, total: msg.total })
          } else if (msg.type === 'place') {
            setResults((prev) => [...prev, msg.data])
          } else if (msg.type === 'done') {
            setStatusMsg(`Done — ${msg.total} places fetched.`)
            setLoading(false)
          } else if (msg.type === 'error') {
            throw new Error(msg.message)
          }
        }
      }
    } catch (err) {
      setError(err.message || 'Failed to connect to scraper server.')
      setLoading(false)
    }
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
            <div className="flex items-end">
              <button
                type="submit"
                disabled={loading}
                className="bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-white font-medium px-6 py-2 rounded-lg text-sm transition-colors"
              >
                {loading ? 'Scraping...' : 'Scrape'}
              </button>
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

            {results.length > 0 && (
              <p className="text-xs text-gray-400 mt-2">
                {results.length.toLocaleString()} result{results.length !== 1 ? 's' : ''} so far
              </p>
            )}
          </div>
        )}

        {/* Error */}
        {error && (
          <div className="bg-red-50 border border-red-200 text-red-700 rounded-lg px-4 py-3 text-sm mb-4">
            {error}
          </div>
        )}

        {/* Results table */}
        {results.length > 0 && (
          <div className="bg-white rounded-xl shadow overflow-hidden">
            <div className="flex items-center justify-between px-6 py-4 border-b border-gray-100">
              <span className="text-sm font-medium text-gray-700">
                <span className="text-blue-600 font-bold">{results.length.toLocaleString()}</span> results
                {loading && <span className="text-gray-400 font-normal"> (streaming...)</span>}
              </span>
              <button
                onClick={() => downloadCSV(results)}
                className="bg-green-600 hover:bg-green-700 text-white text-sm font-medium px-4 py-1.5 rounded-lg transition-colors"
              >
                Download CSV
              </button>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-sm text-left">
                <thead className="bg-gray-50 text-gray-600 text-xs uppercase">
                  <tr>
                    <th className="px-4 py-3">Name</th>
                    <th className="px-4 py-3">Address</th>
                    <th className="px-4 py-3">Phone</th>
                    <th className="px-4 py-3">Website</th>
                    <th className="px-4 py-3">Rating</th>
                    <th className="px-4 py-3">Reviews</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100">
                  {results.map((row, i) => (
                    <tr key={row.place_id || i} className="hover:bg-gray-50">
                      <td className="px-4 py-3 font-medium text-gray-800 whitespace-nowrap">{row.name || '—'}</td>
                      <td className="px-4 py-3 text-gray-600 max-w-xs truncate">{row.formatted_address || '—'}</td>
                      <td className="px-4 py-3 text-gray-600 whitespace-nowrap">{row.international_phone_number || '—'}</td>
                      <td className="px-4 py-3 max-w-xs truncate">
                        {row.website
                          ? <a href={row.website} target="_blank" rel="noopener noreferrer" className="text-blue-500 hover:underline">{row.website}</a>
                          : '—'}
                      </td>
                      <td className="px-4 py-3 text-gray-600 whitespace-nowrap">{row.rating != null ? `${row.rating} ★` : '—'}</td>
                      <td className="px-4 py-3 text-gray-600 whitespace-nowrap">{row.user_ratings_total != null ? row.user_ratings_total.toLocaleString() : '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
