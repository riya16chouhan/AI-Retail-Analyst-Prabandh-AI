import React, { useState } from 'react'
import ReactDOM from 'react-dom/client'
import {
  LayoutDashboard,
  Database,
  TrendingUp,
  Tags,
  Users,
  MessageSquare,
  ShieldAlert,
  LogOut,
} from 'lucide-react'
import {
  AuthProvider,
  CurrencyConverterWidget,
  CurrencyProvider,
  ThemeProvider,
  ThemeSwitcher,
  useAuth,
} from './context/AppContext'
import LoginPage from './pages/LoginPage'
import DashboardPage from './pages/DashboardPage'
import StoreDataPage from './pages/StoreDataPage'
import ForecastReplenishPage from './pages/ForecastReplenishPage'
import PricingPage from './pages/PricingPage'
import SegmentationRecommendPage from './pages/SegmentationRecommendPage'
import ConversationalPage from './pages/ConversationalPage'
import OperationsModelsPage from './pages/OperationsModelsPage'
import './styles/app.css'

// Sidebar navigation items with distinct accent colors per module
const NAV_ITEMS = [
  { id: 'dashboard', label: 'Store Overview', icon: LayoutDashboard, color: 'sky' },
  { id: 'store-data', label: 'My Store Data', icon: Database, color: 'emerald' },
  { id: 'forecast', label: 'Forecast & Restock', icon: TrendingUp, color: 'cyan' },
  { id: 'pricing', label: 'Price Suggestions', icon: Tags, color: 'amber' },
  { id: 'segments', label: 'Customers & Bundles', icon: Users, color: 'violet' },
  { id: 'chat', label: 'Store Assistant', icon: MessageSquare, color: 'pink' },
  { id: 'operations', label: 'Store Health & Alerts', icon: ShieldAlert, color: 'rose' },
]

// Main workspace layout gated behind login
function Workspace() {
  const { user, checking, logout } = useAuth()
  const [activeTab, setActiveTab] = useState('dashboard')

  if (checking) {
    return <div className="login-shell"><div className="card">Loading workspace...</div></div>
  }

  if (!user) {
    return <LoginPage />
  }

  // Route active sidebar tab to its corresponding page view
  const renderPage = () => {
    switch (activeTab) {
      case 'store-data':
        return <StoreDataPage />
      case 'forecast':
        return <ForecastReplenishPage />
      case 'pricing':
        return <PricingPage />
      case 'segments':
        return <SegmentationRecommendPage />
      case 'chat':
        return <ConversationalPage />
      case 'operations':
        return <OperationsModelsPage />
      default:
        return <DashboardPage onNavigate={setActiveTab} />
    }
  }

  return (
    <div className="app-shell">
      <aside className="sidebar" aria-label="Main navigation">
        <div className="brand">
          <div className="brand-badge">PA</div>
          <div>
            <h1>Prabandh AI</h1>
          </div>
        </div>

        <nav className="nav-list">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon
            return (
              <button
                key={item.id}
                data-color={item.color}
                className={`nav-btn ${activeTab === item.id ? 'active' : ''}`}
                onClick={() => setActiveTab(item.id)}
              >
                <Icon size={17} />
                <span>{item.label}</span>
              </button>
            )
          })}
        </nav>

        <div style={{ marginBlockStart: 'auto', display: 'flex', flexDirection: 'column', gap: '0.75rem' }}>
          <ThemeSwitcher />
          <CurrencyConverterWidget />
          <div className="user-pill">
            <div>
              <strong>{user.full_name}</strong>
              <span>@{user.username} · {user.business_name}</span>
            </div>
            <button type="button" className="btn" onClick={logout} title="Sign Out" style={{ padding: '0.35rem 0.55rem' }}>
              <LogOut size={14} />
            </button>
          </div>
        </div>
      </aside>

      <main className="main-area">{renderPage()}</main>
    </div>
  )
}

export default function App() {
  return (
    <ThemeProvider>
      <AuthProvider>
        <CurrencyProvider>
          <Workspace />
        </CurrencyProvider>
      </AuthProvider>
    </ThemeProvider>
  )
}

// Mount application into root DOM node
ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
)
