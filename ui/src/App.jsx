import { BrowserRouter, Routes, Route, NavLink } from 'react-router-dom'
import Profiles from './pages/Profiles'
import Database from './pages/Database'
import './App.css'

export default function App() {
  return (
    <BrowserRouter>
      <div className="layout">
        <nav className="sidebar">
          <div className="logo">GDELT<span>Monitor</span></div>
          <NavLink to="/" end className={({ isActive }) => isActive ? 'nav-item active' : 'nav-item'}>
            <span className="nav-icon">⚙</span> Профили
          </NavLink>
          <NavLink to="/db" className={({ isActive }) => isActive ? 'nav-item active' : 'nav-item'}>
            <span className="nav-icon">◎</span> База данных
          </NavLink>
        </nav>
        <main className="content">
          <Routes>
            <Route path="/" element={<Profiles />} />
            <Route path="/db" element={<Database />} />
          </Routes>
        </main>
      </div>
    </BrowserRouter>
  )
}
