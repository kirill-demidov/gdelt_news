import { useState, useEffect } from 'react'
import axios from 'axios'
import './Profiles.css'

const API = 'http://localhost:8000'

export default function Profiles() {
  const [profiles, setProfiles] = useState([])
  const [editing, setEditing] = useState(null)  // null | 'new' | profile object
  const [form, setForm] = useState({ name: '', keywords: [], active: true })
  const [kwInput, setKwInput] = useState('')

  const load = () => axios.get(`${API}/profiles`).then(r => setProfiles(r.data))

  useEffect(() => { load() }, [])

  const openNew = () => {
    setForm({ name: '', keywords: [], active: true })
    setKwInput('')
    setEditing('new')
  }

  const openEdit = (p) => {
    setForm({ ...p })
    setKwInput('')
    setEditing(p)
  }

  const addKeyword = () => {
    const kw = kwInput.trim()
    if (kw && !form.keywords.includes(kw)) {
      setForm(f => ({ ...f, keywords: [...f.keywords, kw] }))
    }
    setKwInput('')
  }

  const removeKeyword = (kw) => {
    setForm(f => ({ ...f, keywords: f.keywords.filter(k => k !== kw) }))
  }

  const save = async () => {
    if (!form.name.trim() || form.keywords.length === 0) return
    if (editing === 'new') {
      await axios.post(`${API}/profiles`, form)
    } else {
      await axios.put(`${API}/profiles/${editing.id}`, form)
    }
    setEditing(null)
    load()
  }

  const remove = async (id) => {
    await axios.delete(`${API}/profiles/${id}`)
    load()
  }

  const toggleActive = async (p) => {
    await axios.put(`${API}/profiles/${p.id}`, { ...p, active: !p.active })
    load()
  }

  return (
    <div>
      <div className="page-header">
        <h1 className="page-title">Поисковые профили</h1>
        <button className="btn btn-primary" onClick={openNew}>+ Новый профиль</button>
      </div>

      <div className="profiles-grid">
        {profiles.map(p => (
          <div className="profile-card card" key={p.id}>
            <div className="profile-card-header">
              <div>
                <div className="profile-name">{p.name}</div>
                <span className={`badge ${p.active ? 'badge-green' : 'badge-gray'}`}>
                  {p.active ? 'Активен' : 'Выкл'}
                </span>
              </div>
              <div className="profile-actions">
                <button className="btn btn-ghost" onClick={() => openEdit(p)}>Изменить</button>
                <button className="btn btn-danger" onClick={() => remove(p.id)}>✕</button>
              </div>
            </div>
            <div className="profile-keywords">
              {p.keywords.map(kw => (
                <span className="tag" key={kw}>{kw}</span>
              ))}
            </div>
            <div className="profile-toggle">
              <label className="toggle">
                <input type="checkbox" checked={p.active} onChange={() => toggleActive(p)} />
                <span className="toggle-slider" />
              </label>
              <span className="toggle-label">{p.active ? 'Мониторинг включён' : 'Мониторинг выключен'}</span>
            </div>
          </div>
        ))}

        {profiles.length === 0 && (
          <div className="empty-state">
            Нет профилей. Создайте первый.
          </div>
        )}
      </div>

      {editing && (
        <div className="modal-backdrop" onClick={() => setEditing(null)}>
          <div className="modal card" onClick={e => e.stopPropagation()}>
            <h2 className="modal-title">{editing === 'new' ? 'Новый профиль' : 'Изменить профиль'}</h2>

            <label className="field-label">Название</label>
            <input
              className="input"
              placeholder="Например: Ben Gvir"
              value={form.name}
              onChange={e => setForm(f => ({ ...f, name: e.target.value }))}
            />

            <label className="field-label" style={{ marginTop: 16 }}>Ключевые слова</label>
            <div className="kw-input-row">
              <input
                className="input"
                placeholder="Введите слово и нажмите Enter"
                value={kwInput}
                onChange={e => setKwInput(e.target.value)}
                onKeyDown={e => e.key === 'Enter' && addKeyword()}
              />
              <button className="btn btn-ghost" onClick={addKeyword}>+</button>
            </div>
            <div className="kw-tags">
              {form.keywords.map(kw => (
                <span className="tag" key={kw}>
                  {kw}
                  <button className="tag-remove" onClick={() => removeKeyword(kw)}>×</button>
                </span>
              ))}
              {form.keywords.length === 0 && (
                <span style={{ color: 'var(--text-muted)', fontSize: 13 }}>Нет ключевых слов</span>
              )}
            </div>

            <div className="modal-footer">
              <button className="btn btn-ghost" onClick={() => setEditing(null)}>Отмена</button>
              <button
                className="btn btn-primary"
                onClick={save}
                disabled={!form.name.trim() || form.keywords.length === 0}
              >
                Сохранить
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
