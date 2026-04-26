import { useState, useEffect, useCallback } from 'react'
import axios from 'axios'
import './Database.css'

const API = 'http://localhost:8000'
const PAGE_SIZE = 50

export default function Database() {
  const [stats, setStats] = useState(null)
  const [profiles, setProfiles] = useState([])
  const [tab, setTab] = useState('events')  // 'events' | 'gkg'
  const [q, setQ] = useState('')
  const [profileId, setProfileId] = useState('')
  const [rows, setRows] = useState([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(0)
  const [loading, setLoading] = useState(false)

  useEffect(() => {
    axios.get(`${API}/db/stats`).then(r => setStats(r.data))
    axios.get(`${API}/profiles`).then(r => setProfiles(r.data))
    const iv = setInterval(() => axios.get(`${API}/db/stats`).then(r => setStats(r.data)), 30_000)
    return () => clearInterval(iv)
  }, [])

  const search = useCallback(async (pageNum = 0) => {
    setLoading(true)
    try {
      const endpoint = tab === 'gkg' ? '/db/gkg' : '/db/search'
      const r = await axios.get(`${API}${endpoint}`, {
        params: { q, profile_id: profileId || undefined, limit: PAGE_SIZE, offset: pageNum * PAGE_SIZE }
      })
      setRows(r.data.rows)
      setTotal(r.data.total)
      setPage(pageNum)
    } finally {
      setLoading(false)
    }
  }, [q, profileId, tab])

  useEffect(() => { search(0) }, [profileId, tab])

  const tone = (v) => {
    if (v == null) return '—'
    const n = parseFloat(v)
    return <span className={n > 0 ? 'tone-pos' : n < 0 ? 'tone-neg' : ''}>{n > 0 ? '+' : ''}{n.toFixed ? n.toFixed(1) : n}</span>
  }

  const totalPages = Math.ceil(total / PAGE_SIZE)

  return (
    <div>
      <h1 className="page-title">База данных</h1>

      {stats && (
        <div className="stats-row">
          <div className="stat-card card">
            <div className="stat-value">{stats.events?.toLocaleString() ?? '—'}</div>
            <div className="stat-label">событий (Events)</div>
          </div>
          <div className="stat-card card">
            <div className="stat-value">{stats.gkg?.toLocaleString() ?? '—'}</div>
            <div className="stat-label">записей (GKG)</div>
          </div>
          <div className="stat-card card">
            <div className="stat-value">{stats.files ?? '—'}</div>
            <div className="stat-label">файлов загружено</div>
          </div>
          <div className="stat-card card">
            <div className="stat-value">{stats.latest_update?.slice(0, 8) ?? '—'}</div>
            <div className="stat-label">последнее обновление</div>
          </div>
          <div className="stat-card card">
            <div className={`pipeline-dot ${stats.pipeline?.running ? 'running' : 'idle'}`} />
            <div className="stat-label">
              {stats.pipeline?.running ? 'загрузка...' : 'пайплайн активен'}
            </div>
            {stats.pipeline?.error && <div className="stat-error">{stats.pipeline.error}</div>}
          </div>
        </div>
      )}

      <div className="search-bar card">
        <input
          className="input"
          placeholder="Поиск..."
          value={q}
          onChange={e => setQ(e.target.value)}
          onKeyDown={e => e.key === 'Enter' && search(0)}
        />
        <select
          className="input select-profile"
          value={profileId}
          onChange={e => setProfileId(e.target.value)}
        >
          <option value="">Все профили</option>
          {profiles.filter(p => p.active).map(p => (
            <option key={p.id} value={p.id}>{p.name}</option>
          ))}
        </select>
        <button className="btn btn-primary" onClick={() => search(0)} disabled={loading}>
          {loading ? '...' : 'Искать'}
        </button>
      </div>

      <div className="tabs">
        <button className={`tab ${tab === 'events' ? 'tab-active' : ''}`} onClick={() => setTab('events')}>
          Events <span className="tab-hint">акторы, гео, Goldstein</span>
        </button>
        <button className={`tab ${tab === 'gkg' ? 'tab-active' : ''}`} onClick={() => setTab('gkg')}>
          GKG — Персоны <span className="tab-hint">имена на всех языках</span>
        </button>
      </div>

      <div className="results-header">
        <span className="results-count">
          {total > 0 ? `${total.toLocaleString()} записей` : 'Нет результатов'}
        </span>
        {totalPages > 1 && (
          <div className="pagination">
            <button className="btn btn-ghost" disabled={page === 0} onClick={() => search(page - 1)}>←</button>
            <span>{page + 1} / {totalPages}</span>
            <button className="btn btn-ghost" disabled={page >= totalPages - 1} onClick={() => search(page + 1)}>→</button>
          </div>
        )}
      </div>

      <div className="table-wrap card">
        {tab === 'events' ? (
          <table className="events-table">
            <thead>
              <tr>
                <th>Дата</th>
                <th>Актор 1</th>
                <th>Актор 2</th>
                <th>Гео</th>
                <th>Код</th>
                <th>Goldstein</th>
                <th>Тон</th>
                <th>Упом.</th>
                <th>Источник</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={i}>
                  <td className="cell-date">{r.day}</td>
                  <td>{r.actor1 || <span className="muted">—</span>}</td>
                  <td>{r.actor2 || <span className="muted">—</span>}</td>
                  <td>{r.geo || <span className="muted">—</span>}</td>
                  <td><span className="event-code">{r.event_code}</span></td>
                  <td>{tone(r.goldstein)}</td>
                  <td>{tone(r.tone)}</td>
                  <td>{r.mentions}</td>
                  <td>
                    {r.url
                      ? <a href={r.url} target="_blank" rel="noreferrer" className="source-link">
                          {tryHost(r.url)}
                        </a>
                      : <span className="muted">—</span>}
                  </td>
                </tr>
              ))}
              {rows.length === 0 && !loading && (
                <tr><td colSpan={9} className="empty-row">Нет данных. Выберите профиль или введите запрос.</td></tr>
              )}
            </tbody>
          </table>
        ) : (
          <table className="events-table">
            <thead>
              <tr>
                <th>Дата</th>
                <th>Источник</th>
                <th>Персоны</th>
                <th>Темы</th>
                <th>Тон</th>
                <th>Статья</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={i}>
                  <td className="cell-date">{r.date?.slice(0, 8)}</td>
                  <td>{r.source || <span className="muted">—</span>}</td>
                  <td>
                    <div className="person-tags">
                      {(r.persons || []).map(p => (
                        <span className="person-tag" key={p}>{p}</span>
                      ))}
                    </div>
                  </td>
                  <td className="cell-themes">
                    {(r.themes || []).slice(0, 3).join(', ')}
                  </td>
                  <td>{tone(r.tone)}</td>
                  <td>
                    {r.url
                      ? <a href={r.url} target="_blank" rel="noreferrer" className="source-link">
                          {tryHost(r.url)}
                        </a>
                      : <span className="muted">—</span>}
                  </td>
                </tr>
              ))}
              {rows.length === 0 && !loading && (
                <tr><td colSpan={6} className="empty-row">
                  Нет данных. Выберите профиль с ключевыми словами — поиск идёт по полю Persons в GKG.
                </td></tr>
              )}
            </tbody>
          </table>
        )}
      </div>
    </div>
  )
}

function tryHost(url) {
  try { return new URL(url).hostname.replace('www.', '') }
  catch { return url.slice(0, 30) }
}
