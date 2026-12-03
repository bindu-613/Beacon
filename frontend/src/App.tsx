import { NavLink, Route, Routes } from 'react-router-dom';

import IncidentDetailPage from './pages/IncidentDetailPage';
import IncidentListPage from './pages/IncidentListPage';
import NewIncidentPage from './pages/NewIncidentPage';

export default function App() {
  return (
    <div className="shell">
      <header className="topbar">
        <NavLink to="/incidents" className="brand">
          <span className="brand-mark" aria-hidden="true" />
          <span>
            Beacon<small>incident tracker</small>
          </span>
        </NavLink>
        <nav className="topnav">
          <NavLink
            to="/incidents"
            end
            className={({ isActive }) => (isActive ? 'nav-link active' : 'nav-link')}
          >
            Incidents
          </NavLink>
          <NavLink
            to="/incidents/new"
            className={({ isActive }) => (isActive ? 'nav-link active' : 'nav-link')}
          >
            Report incident
          </NavLink>
        </nav>
      </header>

      <main className="content">
        <Routes>
          <Route path="/" element={<IncidentListPage />} />
          <Route path="/incidents" element={<IncidentListPage />} />
          <Route path="/incidents/new" element={<NewIncidentPage />} />
          <Route path="/incidents/:incidentId" element={<IncidentDetailPage />} />
          <Route
            path="*"
            element={
              <div className="card">
                <h2>Page not found</h2>
                <p className="muted">That route does not exist.</p>
              </div>
            }
          />
        </Routes>
      </main>
    </div>
  );
}
