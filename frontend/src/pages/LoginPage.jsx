import React, { useState } from 'react'
import { Lock, LogIn, UserPlus } from 'lucide-react'
import { api, ThemeSwitcher, useAuth } from '../context/AppContext'

// Supported retail templates shown during new account setup
const STORE_TYPES = [
  'General Store',
  'Chocolate / Bakery Shop',
  'Medical / Pharmacy',
  'Grocery & Supermarket',
  'Fashion & Apparel',
  'Electronics',
  'Giftware / Retail',
]

export default function LoginPage() {
  const { loginWithToken } = useAuth()
  const [mode, setMode] = useState('login')
  const [identifier, setIdentifier] = useState('')
  const [password, setPassword] = useState('')
  const [fullName, setFullName] = useState('')
  const [username, setUsername] = useState('')
  const [email, setEmail] = useState('')
  const [businessName, setBusinessName] = useState('')
  const [storeType, setStoreType] = useState('General Store')
  const [defaultCurrency, setDefaultCurrency] = useState('INR')
  const [country, setCountry] = useState('India')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  // Authenticate existing user or register a new isolated store workspace
  const handleSubmit = async (e) => {
    e.preventDefault()
    setError('')
    setLoading(true)
    try {
      if (mode === 'login') {
        const res = await api.post('/auth/login', { identifier, password })
        loginWithToken(res.data.access_token, res.data.user)
      } else {
        const res = await api.post('/auth/register', {
          full_name: fullName,
          username,
          email,
          password,
          business_name: businessName || 'My Retail Store',
          store_type: storeType,
          default_currency: defaultCurrency,
          country: country || 'India',
        })
        loginWithToken(res.data.access_token, res.data.user)
      }
    } catch (err) {
      setError(err?.response?.data?.detail || 'Authentication failed. Check your credentials and try again.')
    } finally {
      setLoading(false)
    }
  }

  const fillDemo = () => {
    setMode('login')
    setIdentifier('retailer')
    setPassword('Retail@123')
    setError('')
  }

  return (
    <div className="login-shell">
      <div className="card login-card">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: '0.75rem', flexWrap: 'wrap', marginBottom: '1rem' }}>
          <div className="brand" style={{ paddingInline: 0 }}>
            <div className="brand-badge">PA</div>
            <div>
              <h1>Prabandh AI</h1>
              <span>Sign in to Retail Analytics Workspace</span>
            </div>
          </div>
          <ThemeSwitcher compact />
        </div>

        <div className="controls-row" style={{ marginBottom: '1rem' }}>
          <button
            type="button"
            className={`btn ${mode === 'login' ? 'btn-primary' : ''}`}
            onClick={() => { setMode('login'); setError('') }}
          >
            <LogIn size={15} /> Sign In
          </button>
          <button
            type="button"
            className={`btn ${mode === 'register' ? 'btn-primary' : ''}`}
            onClick={() => { setMode('register'); setError('') }}
          >
            <UserPlus size={15} /> Create Account
          </button>
          <button type="button" className="btn" onClick={fillDemo} style={{ marginInlineStart: 'auto' }}>
            Demo Fill
          </button>
        </div>

        {error && <div className="error-banner" role="alert">{error}</div>}

        <form onSubmit={handleSubmit} className="auth-form">
          {mode === 'register' ? (
            <>
              <label>
                Full Name
                <input type="text" required value={fullName} onChange={(e) => setFullName(e.target.value)} placeholder="e.g. Riya Chouhan" />
              </label>
              <label>
                Username
                <input type="text" required minLength={3} value={username} onChange={(e) => setUsername(e.target.value)} placeholder="e.g. sweetcocoa" />
              </label>
              <label>
                Email
                <input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@example.com" />
              </label>
              <label>
                Business / Store Name
                <input type="text" required value={businessName} onChange={(e) => setBusinessName(e.target.value)} placeholder="e.g. Cocoa Bliss Chocolates" />
              </label>
              <div className="controls-row" style={{ margin: 0 }}>
                <label style={{ flex: 1 }}>
                  Store Category
                  <select value={storeType} onChange={(e) => setStoreType(e.target.value)}>
                    {STORE_TYPES.map((t) => <option key={t} value={t}>{t}</option>)}
                  </select>
                </label>
                <label style={{ width: 110 }}>
                  Currency
                  <select value={defaultCurrency} onChange={(e) => setDefaultCurrency(e.target.value)}>
                    <option value="INR">INR (₹)</option>
                    <option value="USD">USD ($)</option>
                  </select>
                </label>
              </div>
              <label>
                Country / Market
                <input type="text" value={country} onChange={(e) => setCountry(e.target.value)} placeholder="India" />
              </label>
            </>
          ) : (
            <label>
              Username or Email
              <input
                type="text"
                required
                value={identifier}
                onChange={(e) => setIdentifier(e.target.value)}
                placeholder="retailer or retailer@prabandhai.com"
              />
            </label>
          )}

          <label>
            Password
            <input
              type="password"
              required
              minLength={6}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Minimum 6 characters"
            />
          </label>

          <button type="submit" className="btn btn-primary" disabled={loading} style={{ justifyContent: 'center', marginTop: '0.4rem' }}>
            <Lock size={15} /> {loading ? 'Authenticating...' : mode === 'login' ? 'Sign In' : 'Create My Store Workspace'}
          </button>
        </form>

        <p style={{ marginTop: '1rem', fontSize: '0.78rem', color: 'var(--text-muted)' }}>
          Each account gets an isolated MySQL store workspace + personal ML models. Demo: <code>retailer</code> / <code>Retail@123</code>
        </p>
      </div>
    </div>
  )
}
