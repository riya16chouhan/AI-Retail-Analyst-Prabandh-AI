import React, { createContext, useContext, useEffect, useState } from 'react'
import axios from 'axios'
import { ArrowLeftRight, Sun, Moon, Monitor } from 'lucide-react'

const THEME_STORAGE_KEY = 'color-scheme'

function readStoredThemePreference() {
  try {
    const val = localStorage.getItem(THEME_STORAGE_KEY)
    return val === 'light' || val === 'dark' ? val : 'system'
  } catch {
    return 'system'
  }
}

function getSystemScheme() {
  if (typeof window === 'undefined' || !window.matchMedia) return 'dark'
  return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
}

function syncMetaColorScheme(preference) {
  const meta = document.querySelector('meta[name="color-scheme"]')
  if (meta) {
    meta.content = preference === 'light' || preference === 'dark' ? preference : 'light dark'
  }
}

const ThemeContext = createContext(null)

// Manages light / dark / system color-scheme preference via <meta name="color-scheme">
export function ThemeProvider({ children }) {
  const [themePreference, setThemePreference] = useState(readStoredThemePreference)
  const [systemTheme, setSystemTheme] = useState(getSystemScheme)

  useEffect(() => {
    syncMetaColorScheme(themePreference)
  }, [themePreference])

  useEffect(() => {
    if (!window.matchMedia) return undefined
    const mq = window.matchMedia('(prefers-color-scheme: dark)')
    const onSystemChange = (e) => setSystemTheme(e.matches ? 'dark' : 'light')
    mq.addEventListener('change', onSystemChange)

    const onStorageChange = (e) => {
      if (e.key === THEME_STORAGE_KEY) {
        setThemePreference(readStoredThemePreference())
      }
    }
    window.addEventListener('storage', onStorageChange)
    return () => {
      mq.removeEventListener('change', onSystemChange)
      window.removeEventListener('storage', onStorageChange)
    }
  }, [])

  const setTheme = (next) => {
    const normalized = next === 'light' || next === 'dark' ? next : 'system'
    try {
      if (normalized === 'system') {
        localStorage.removeItem(THEME_STORAGE_KEY)
      } else {
        localStorage.setItem(THEME_STORAGE_KEY, normalized)
      }
    } catch {
      // Ignore storage failures so theme switching still updates the current page
    }
    syncMetaColorScheme(normalized)
    setThemePreference(normalized)
  }

  const resolvedTheme = themePreference === 'system' ? systemTheme : themePreference

  return (
    <ThemeContext.Provider value={{ themePreference, resolvedTheme, systemTheme, setTheme }}>
      {children}
    </ThemeContext.Provider>
  )
}

export function useTheme() {
  return useContext(ThemeContext)
}

// Theme selector letting users choose Light, Dark, or System preference
export function ThemeSwitcher({ compact = false }) {
  const { themePreference, systemTheme, setTheme } = useTheme()
  const sysLabel = systemTheme === 'dark' ? 'Dark' : 'Light'

  const options = [
    { id: 'light', label: 'Light', icon: Sun, title: 'Use light theme' },
    { id: 'dark', label: 'Dark', icon: Moon, title: 'Use dark theme' },
    { id: 'system', label: compact ? 'Auto' : `Auto (${sysLabel})`, icon: Monitor, title: `Follow system preference (currently ${sysLabel})` },
  ]

  if (compact) {
    return (
      <div className="theme-switch theme-switch-compact" role="group" aria-label="Color theme">
        {options.map((opt) => {
          const Icon = opt.icon
          const active = themePreference === opt.id
          return (
            <button
              key={opt.id}
              type="button"
              className={`pill-btn ${active ? 'btn-primary' : ''}`}
              aria-pressed={active}
              title={opt.title}
              onClick={() => setTheme(opt.id)}
            >
              <Icon size={13} />
              <span>{opt.label}</span>
            </button>
          )
        })}
      </div>
    )
  }

  return (
    <div className="sidebar-widget">
      <strong style={{ color: 'var(--text)', fontSize: '0.78rem' }}>Theme Mode</strong>
      <div className="theme-switch" role="group" aria-label="Color theme">
        {options.map((opt) => {
          const Icon = opt.icon
          const active = themePreference === opt.id
          return (
            <button
              key={opt.id}
              type="button"
              className={`pill-btn ${active ? 'btn-primary' : ''}`}
              aria-pressed={active}
              title={opt.title}
              onClick={() => setTheme(opt.id)}
            >
              <Icon size={13} />
              <span>{opt.label}</span>
            </button>
          )
        })}
      </div>
    </div>
  )
}

// Shared Axios API client proxied to FastAPI (/api)
export const api = axios.create({
  baseURL: '/api',
  timeout: 60000,
})

// Auth session context holding current retailer account
const AuthContext = createContext(null)

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null)
  const [checking, setChecking] = useState(true)

  // Restore saved token from localStorage on initial page load
  useEffect(() => {
    const token = localStorage.getItem('prabandh_token')
    if (!token) {
      setChecking(false)
      return
    }
    api.defaults.headers.common.Authorization = `Bearer ${token}`
    api
      .get('/auth/me')
      .then((res) => setUser(res.data))
      .catch(() => {
        localStorage.removeItem('prabandh_token')
        delete api.defaults.headers.common.Authorization
        setUser(null)
      })
      .finally(() => setChecking(false))
  }, [])

  // Store issued session token and apply Bearer header globally
  const loginWithToken = (token, userObj) => {
    localStorage.setItem('prabandh_token', token)
    api.defaults.headers.common.Authorization = `Bearer ${token}`
    setUser(userObj)
  }

  // Clear local session credentials on sign out
  const logout = () => {
    localStorage.removeItem('prabandh_token')
    delete api.defaults.headers.common.Authorization
    setUser(null)
  }

  return (
    <AuthContext.Provider value={{ user, checking, loginWithToken, logout }}>
      {children}
    </AuthContext.Provider>
  )
}

export function useAuth() {
  return useContext(AuthContext)
}

// Currency preference context and sidebar INR/USD converter widget
const CurrencyContext = createContext(null)

export function CurrencyProvider({ children }) {
  const auth = useAuth()
  const userDefault = auth?.user?.default_currency
  const [currency, setCurrency] = useState('USD') // 'USD' | 'INR'
  const [usdToInr, setUsdToInr] = useState(84.5)

  // Sync UI currency automatically with the user's store registration currency
  useEffect(() => {
    if (userDefault === 'INR' || userDefault === 'USD') {
      setCurrency(userDefault)
    }
  }, [userDefault])

  const convertFromUsd = (usdVal) => {
    const num = Number(usdVal || 0)
    return currency === 'INR' ? num * usdToInr : num
  }

  const formatMoney = (usdVal, decimals = 2) => {
    const val = convertFromUsd(usdVal)
    if (currency === 'INR') {
      return `₹${val.toLocaleString('en-IN', {
        minimumFractionDigits: decimals,
        maximumFractionDigits: decimals,
      })}`
    }
    return `$${val.toLocaleString('en-US', {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
    })}`
  }

  const formatCompactMoney = (usdVal) => {
    const val = convertFromUsd(usdVal)
    const sym = currency === 'INR' ? '₹' : '$'
    if (currency === 'INR') {
      if (Math.abs(val) >= 1e7) return `${sym}${(val / 1e7).toFixed(1)}Cr`
      if (Math.abs(val) >= 1e5) return `${sym}${(val / 1e5).toFixed(1)}L`
      if (Math.abs(val) >= 1e3) return `${sym}${(val / 1e3).toFixed(0)}k`
      return `${sym}${Math.round(val)}`
    }
    if (Math.abs(val) >= 1e6) return `${sym}${(val / 1e6).toFixed(1)}M`
    if (Math.abs(val) >= 1e3) return `${sym}${(val / 1e3).toFixed(0)}k`
    return `${sym}${Math.round(val)}`
  }

  return (
    <CurrencyContext.Provider
      value={{ currency, setCurrency, usdToInr, setUsdToInr, formatMoney, formatCompactMoney, convertFromUsd }}
    >
      {children}
    </CurrencyContext.Provider>
  )
}

export function useCurrency() {
  return useContext(CurrencyContext)
}

// Compact sidebar widget for switching display currency and testing INR <-> USD conversion
export function CurrencyConverterWidget() {
  const { currency, setCurrency, usdToInr, setUsdToInr } = useCurrency()
  const [amount, setAmount] = useState('1000')
  const [direction, setDirection] = useState('INR_TO_USD')
  const [result, setResult] = useState(null)

  useEffect(() => {
    const val = parseFloat(amount)
    if (Number.isNaN(val) || val < 0) {
      setResult(null)
      return
    }
    const from_currency = direction === 'INR_TO_USD' ? 'INR' : 'USD'
    const to_currency = direction === 'INR_TO_USD' ? 'USD' : 'INR'
    api
      .get(
        `/overview/currency/convert?amount=${val}&from_currency=${from_currency}&to_currency=${to_currency}&usd_to_inr_rate=${usdToInr}`,
      )
      .then((res) => setResult(res.data.converted_amount))
      .catch(() => {
        const local = direction === 'INR_TO_USD' ? val / usdToInr : val * usdToInr
        setResult(Math.round(local * 100) / 100)
      })
  }, [amount, direction, usdToInr])

  const swap = () => {
    setDirection((d) => (d === 'INR_TO_USD' ? 'USD_TO_INR' : 'INR_TO_USD'))
  }

  return (
    <div className="sidebar-widget" style={{ fontSize: '0.8rem' }}>
      <strong style={{ color: 'var(--text)', fontSize: '0.78rem' }}>Display Currency &amp; Converter</strong>
      <div className="currency-switch">
        <button
          type="button"
          className={`pill-btn ${currency === 'USD' ? 'btn-primary' : ''}`}
          onClick={() => setCurrency('USD')}
        >
          $ USD
        </button>
        <button
          type="button"
          className={`pill-btn ${currency === 'INR' ? 'btn-primary' : ''}`}
          onClick={() => setCurrency('INR')}
        >
          ₹ INR
        </button>
      </div>

      <div style={{ display: 'flex', gap: '0.4rem', alignItems: 'center' }}>
        <input
          type="number"
          min="0"
          step="any"
          aria-label="Amount to convert"
          value={amount}
          onChange={(e) => setAmount(e.target.value)}
          style={{ width: '100%', padding: '0.35rem 0.5rem', fontSize: '0.8rem' }}
        />
        <button
          type="button"
          className="btn"
          onClick={swap}
          title="Swap INR/USD"
          style={{ padding: '0.35rem 0.5rem', flexShrink: 0 }}
        >
          <ArrowLeftRight size={13} />
        </button>
      </div>

      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', color: 'var(--text-muted)' }}>
        <span>{direction === 'INR_TO_USD' ? '₹ INR → $ USD' : '$ USD → ₹ INR'}</span>
        <strong style={{ color: 'var(--emerald)', fontSize: '0.88rem' }}>
          {result !== null
            ? direction === 'INR_TO_USD'
              ? `$${result.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
              : `₹${result.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
            : '-'}
        </strong>
      </div>

      <label style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', color: 'var(--text-muted)', fontSize: '0.72rem' }}>
        <span>1 USD = ₹</span>
        <input
          type="number"
          min="1"
          step="0.1"
          value={usdToInr}
          onChange={(e) => setUsdToInr(Math.max(1, Number(e.target.value) || 84.5))}
          style={{ width: 64, padding: '0.18rem 0.35rem', fontSize: '0.74rem' }}
        />
      </label>
    </div>
  )
}
