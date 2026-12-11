import React, { useEffect, useState } from 'react'
import {
  AreaChart, Area, BarChart, Bar, Cell, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid,
} from 'recharts'
import {
  Download, DollarSign, Package, AlertTriangle, Store as StoreIcon,
  TrendingUp, Lightbulb, Search, RotateCcw, PlusCircle, Clock,
} from 'lucide-react'
import { api, useAuth, useCurrency } from '../context/AppContext'

const CATEGORY_COLORS = ['#38bdf8', '#10b981', '#a78bfa', '#f59e0b', '#ec4899', '#22d3ee', '#fb7185', '#84cc16']

export default function DashboardPage({ onNavigate }) {
  const { user } = useAuth()
  const { currency, formatMoney, formatCompactMoney } = useCurrency()
  const [filtersMeta, setFiltersMeta] = useState({ min_date: '', max_date: '', categories: [], countries: [], products: [] })
  const [stores, setStores] = useState([])
  const [startDate, setStartDate] = useState('')
  const [endDate, setEndDate] = useState('')
  const [selectedSku, setSelectedSku] = useState('')
  const [selectedCategory, setSelectedCategory] = useState('')
  const [selectedCountry, setSelectedCountry] = useState('')

  const [data, setData] = useState(null)
  const [recentSales, setRecentSales] = useState([])
  const [loading, setLoading] = useState(true)
  const [filtersReady, setFiltersReady] = useState(false)
  const [error, setError] = useState('')

  // Add Product to Store state
  const [showAddForm, setShowAddForm] = useState(false)
  const [newProd, setNewProd] = useState({
    stock_code: '',
    name: '',
    unit_cost: '4.50',
    base_price: '9.99',
    store_id: '1',
    initial_stock_qty: '50',
    reorder_point: '20',
    safety_stock: '8',
    supplier_lead_time_days: '7',
  })
  const [addMsg, setAddMsg] = useState('')
  const [addErr, setAddErr] = useState('')

  // Product Search & Details state
  const [prodQuery, setProdQuery] = useState('')
  const [prodSearchRes, setProdSearchRes] = useState({ matches: [], selected: null })

  // Load filter dropdown options, stores, and initial product details
  const loadMeta = () => {
    api.get('/overview/filters')
      .then((res) => {
        setFiltersMeta(res.data)
        setStartDate((prev) => prev || res.data.min_date || '')
        setEndDate((prev) => prev || res.data.max_date || '')
      })
      .catch(() => {})
      .finally(() => setFiltersReady(true))
    api.get('/overview/stores').then((res) => {
      setStores(res.data)
      if (res.data.length > 0) setNewProd((p) => ({ ...p, store_id: String(res.data[0].store_id) }))
    }).catch(() => {})
    api.get('/overview/product-details').then((res) => setProdSearchRes(res.data)).catch(() => {})
  }

  useEffect(() => {
    loadMeta()
  }, [])

  // Refresh KPI summary, trends, and insights whenever filters change
  const fetchKpis = (signal) => {
    setLoading(true)
    setError('')
    const params = new URLSearchParams()
    if (startDate) params.set('start_date', startDate)
    if (endDate) params.set('end_date', endDate)
    if (selectedSku) params.set('sku_id', selectedSku)
    if (selectedCategory) params.set('category', selectedCategory)
    if (selectedCountry) params.set('country', selectedCountry)

    api.get(`/overview/kpis?${params.toString()}`, { signal })
      .then((res) => setData(res.data))
      .catch((err) => {
        if (err?.code === 'ERR_CANCELED') return
        setError(err?.response?.data?.detail || 'Failed to load KPIs from backend.')
      })
      .finally(() => setLoading(false))

    api.get(`/overview/recent-sales?${params.toString()}`, { signal })
      .then((res) => setRecentSales(res.data || []))
      .catch(() => {})
  }

  useEffect(() => {
    if (!filtersReady) return
    const controller = new AbortController()
    fetchKpis(controller.signal)
    return () => controller.abort()
  }, [filtersReady, startDate, endDate, selectedSku, selectedCategory, selectedCountry])

  const resetFilters = () => {
    setStartDate(filtersMeta.min_date || '')
    setEndDate(filtersMeta.max_date || '')
    setSelectedSku('')
    setSelectedCategory('')
    setSelectedCountry('')
  }

  const handleProductSearch = (e) => {
    e.preventDefault()
    api.get(`/overview/product-details?q=${encodeURIComponent(prodQuery)}`)
      .then((res) => setProdSearchRes(res.data))
      .catch(() => {})
  }

  const selectProductDetail = (skuId) => {
    api.get(`/overview/product-details?sku_id=${skuId}`)
      .then((res) => setProdSearchRes(res.data))
      .catch(() => {})
  }

  const handleAddProduct = async (e) => {
    e.preventDefault()
    setAddMsg('')
    setAddErr('')
    try {
      const res = await api.post('/overview/products', {
        stock_code: newProd.stock_code,
        name: newProd.name,
        category: user?.store_type || 'General',
        unit_cost: Number(newProd.unit_cost),
        base_price: Number(newProd.base_price),
        store_id: Number(newProd.store_id),
        initial_stock_qty: Number(newProd.initial_stock_qty),
        reorder_point: Number(newProd.reorder_point),
        safety_stock: Number(newProd.safety_stock),
        supplier_lead_time_days: Number(newProd.supplier_lead_time_days),
      })
      setAddMsg(`Added [${res.data.stock_code}] ${res.data.name} to ${res.data.store_name} (${res.data.initial_stock_qty} units).`)
      setNewProd((p) => ({ ...p, stock_code: '', name: '' }))
      loadMeta()
      fetchKpis()
      selectProductDetail(res.data.sku_id)
    } catch (err) {
      setAddErr(err?.response?.data?.detail || 'Failed to add product to store.')
    }
  }

  if (loading && !data) return <div className="card">Loading retail analytics from MySQL...</div>
  if (!data) {
    return (
      <div className="card">
        <div className="error-banner">{error || 'Unable to load Store Overview data (server may be waking up; retry shortly).'}</div>
        <button type="button" className="btn btn-primary" onClick={() => fetchKpis()}>Retry</button>
      </div>
    )
  }

  const { kpis, monthly_trend, category_breakdown, store_performance, automated_insights, insights_structured } = data
  const selProd = prodSearchRes.selected
  const stIns = insights_structured || {}
  const activeProdFilter = filtersMeta.products.find((p) => String(p.sku_id) === String(selectedSku))
  const chartScopeLabel = [
    user?.business_name || 'Your Store',
    startDate && endDate ? `${startDate} to ${endDate}` : 'All Dates',
    selectedCategory || 'All Categories',
    selectedCountry || 'All Markets',
    activeProdFilter ? `[${activeProdFilter.stock_code}] ${activeProdFilter.name}` : 'All Products',
  ].join(' · ')

  const handleExportPoCsv = async () => {
    try {
      const res = await api.get('/overview/export/replenishment', { responseType: 'blob' })
      const url = window.URL.createObjectURL(new Blob([res.data], { type: 'text/csv' }))
      const link = document.createElement('a')
      link.href = url
      link.setAttribute('download', 'replenishment_orders.csv')
      document.body.appendChild(link)
      link.click()
      link.remove()
      window.URL.revokeObjectURL(url)
    } catch {
      setError('Failed to export replenishment CSV.')
    }
  }

  return (
    <>
      <div className="topbar">
        <div>
          <h2>Store Overview</h2>
          <p>
            Summary for <strong>{user?.business_name || 'Your Store'}</strong> ({user?.store_type || 'Retail'}) &middot; {kpis.store_count} store(s) &middot; {kpis.sku_count} products
          </p>
        </div>
        <div className="controls-row" style={{ margin: 0 }}>
          <button type="button" className="btn" onClick={() => { setShowAddForm((s) => !s); setAddMsg(''); setAddErr('') }}>
            <PlusCircle size={16} /> {showAddForm ? 'Close Form' : 'Add Product'}
          </button>
          <button type="button" className="btn btn-primary" onClick={handleExportPoCsv}>
            <Download size={16} /> Download Restock CSV
          </button>
        </div>
      </div>

      {/* Store onboarding prompt when no sales exist yet */}
      {kpis.total_transactions === 0 && (
        <div className="card" style={{ borderColor: 'var(--accent)', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '1rem', flexWrap: 'wrap' }}>
          <div>
            <strong style={{ fontSize: '0.96rem' }}>Your {user?.store_type || 'Retail'} store has no sales yet</strong>
            <p style={{ margin: '0.3rem 0 0', fontSize: '0.85rem', color: 'var(--text-muted)' }}>
              Upload your store&apos;s CSV/Excel sales history or record your first POS transactions so Demand Forecasting, Customer Segmentation &amp; Alerts train on your own data.
            </p>
          </div>
          {onNavigate && (
            <button type="button" className="btn btn-primary" onClick={() => onNavigate('store-data')}>
              Go to My Store Data
            </button>
          )}
        </div>
      )}

      {showAddForm && (
        <div className="card">
          <h3 className="card-title">
            <span><PlusCircle size={16} style={{ verticalAlign: 'middle', marginRight: 6 }} />Add New Product</span>
            {addMsg && <span className="badge badge-emerald">{addMsg}</span>}
          </h3>
          {addErr && <div className="error-banner">{addErr}</div>}
          <form onSubmit={handleAddProduct} className="controls-row" style={{ margin: 0 }}>
            <select value={newProd.store_id} onChange={(e) => setNewProd({ ...newProd, store_id: e.target.value })} required aria-label="Target Store">
              {stores.map((st) => <option key={st.store_id} value={st.store_id}>{st.name}</option>)}
            </select>
            <input type="text" required placeholder="SKU Code (e.g. SKU901)" value={newProd.stock_code} onChange={(e) => setNewProd({ ...newProd, stock_code: e.target.value })} style={{ width: 150 }} />
            <input type="text" required placeholder="Product Name" value={newProd.name} onChange={(e) => setNewProd({ ...newProd, name: e.target.value })} style={{ flex: 1, minWidth: 200 }} />
            <label>Cost ({currency}): <input type="number" step="0.01" min="0.1" required value={newProd.unit_cost} onChange={(e) => setNewProd({ ...newProd, unit_cost: e.target.value })} style={{ width: 85 }} /></label>
            <label>Price ({currency}): <input type="number" step="0.01" min="0.1" required value={newProd.base_price} onChange={(e) => setNewProd({ ...newProd, base_price: e.target.value })} style={{ width: 85 }} /></label>
            <label>Stock Qty: <input type="number" min="0" required value={newProd.initial_stock_qty} onChange={(e) => setNewProd({ ...newProd, initial_stock_qty: e.target.value })} style={{ width: 85 }} /></label>
            <label>Reorder At: <input type="number" min="0" required value={newProd.reorder_point} onChange={(e) => setNewProd({ ...newProd, reorder_point: e.target.value })} style={{ width: 80 }} /></label>
            <button type="submit" className="btn btn-primary">Save Product</button>
          </form>
        </div>
      )}

      {/* Interactive Filters */}
      <div className="card">
        <div className="controls-row" style={{ margin: 0, gap: '0.55rem' }}>
          <strong style={{ fontSize: '0.84rem', color: 'var(--text-muted)' }}>Filter Sales:</strong>
          <label>From: <input type="date" value={startDate} onChange={(e) => setStartDate(e.target.value)} style={{ padding: '0.42rem 0.55rem' }} /></label>
          <label>To: <input type="date" value={endDate} onChange={(e) => setEndDate(e.target.value)} style={{ padding: '0.42rem 0.55rem' }} /></label>
          <select value={selectedCategory} onChange={(e) => setSelectedCategory(e.target.value)} aria-label="Filter by category" style={{ maxWidth: 165 }}>
            <option value="">All Categories</option>
            {filtersMeta.categories.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
          <select value={selectedCountry} onChange={(e) => setSelectedCountry(e.target.value)} aria-label="Filter by market" style={{ maxWidth: 150 }}>
            <option value="">All Markets</option>
            {filtersMeta.countries.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
          <select value={selectedSku} onChange={(e) => setSelectedSku(e.target.value)} aria-label="Filter by product" style={{ maxWidth: 190 }}>
            <option value="">All Products</option>
            {filtersMeta.products.map((p) => (
              <option key={p.sku_id} value={p.sku_id}>[{p.stock_code}] {p.name}</option>
            ))}
          </select>
          <button type="button" className="btn" onClick={resetFilters}><RotateCcw size={14} /> Reset</button>
        </div>
      </div>

      <div className="kpi-grid">
        <div className="card kpi-card accent-sky">
          <div className="kpi-label">Total Sales Revenue <DollarSign size={16} color="#38bdf8" /></div>
          <div className="kpi-value">{formatMoney(kpis.total_revenue)}</div>
          <div className="kpi-sub">{kpis.total_units.toLocaleString()} items sold across {kpis.total_transactions.toLocaleString()} orders</div>
        </div>
        <div
          className="card kpi-card accent-amber clickable"
          role="button"
          tabIndex={0}
          onClick={() => onNavigate && onNavigate('forecast')}
          onKeyDown={(e) => { if (e.key === 'Enter' && onNavigate) onNavigate('forecast') }}
        >
          <div className="kpi-label">Low Stock Products <Package size={16} color="var(--amber)" /></div>
          <div className="kpi-value">{kpis.stockout_risk_count}</div>
          <div className="kpi-sub">Items at or below reorder threshold</div>
          <div className="kpi-action">Review restock list &rarr;</div>
        </div>
        <div
          className="card kpi-card accent-violet clickable"
          role="button"
          tabIndex={0}
          onClick={() => onNavigate && onNavigate('pricing')}
          onKeyDown={(e) => { if (e.key === 'Enter' && onNavigate) onNavigate('pricing') }}
        >
          <div className="kpi-label">Slow-Moving Stock <TrendingUp size={16} color="var(--violet)" /></div>
          <div className="kpi-value">{formatMoney(kpis.dead_stock_value)}</div>
          <div className="kpi-sub">Inventory sitting 45+ days without selling out</div>
          <div className="kpi-action">See markdown options &rarr;</div>
        </div>
        <div
          className="card kpi-card accent-rose clickable"
          role="button"
          tabIndex={0}
          onClick={() => onNavigate && onNavigate('operations')}
          onKeyDown={(e) => { if (e.key === 'Enter' && onNavigate) onNavigate('operations') }}
        >
          <div className="kpi-label">Active Store Alerts <AlertTriangle size={16} color="var(--rose)" /></div>
          <div className="kpi-value">{kpis.open_alerts_count}</div>
          <div className="kpi-sub">Unusual return spikes or stock discrepancies</div>
          <div className="kpi-action">Inspect alerts &rarr;</div>
        </div>
      </div>

      {/* Key business insights computed from filtered sales and stock coverage */}
      {automated_insights && (
        <div className="card">
          <h3 className="card-title">
            <span><Lightbulb size={16} color="#f59e0b" style={{ verticalAlign: 'middle', marginRight: 6 }} />Business Insights</span>
            <span style={{ fontSize: '0.78rem', fontWeight: 400, color: 'var(--text-muted)' }}>Quick highlights from your filtered store data</span>
          </h3>
          <div className="grid-2" style={{ gap: '0.85rem' }}>
            <div className="card insight-card emerald">
              <strong style={{ color: 'var(--emerald)', fontSize: '0.88rem', display: 'block', marginBottom: '0.55rem' }}>
                Top-Earning Products
              </strong>
              {stIns.max_revenue?.length ? (
                <ul className="insights-list">
                  {stIns.max_revenue.map((item) => (
                    <li className="insight-row" key={item.stock_code}>
                      <span className="insight-name" title={item.name}>{item.name}</span>
                      <span className="insight-meta">
                        <strong style={{ color: 'var(--emerald)' }}>{formatMoney(item.revenue, 0)}</strong> &middot; {item.units.toLocaleString()} sold
                      </span>
                    </li>
                  ))}
                </ul>
              ) : (
                <p style={{ margin: 0, fontSize: '0.84rem', color: 'var(--text-muted)' }}>{automated_insights.max_revenue}</p>
              )}
            </div>

            <div className="card insight-card amber">
              <strong style={{ color: 'var(--amber)', fontSize: '0.88rem', display: 'block', marginBottom: '0.55rem' }}>
                Products Slowing Down
              </strong>
              {stIns.declining_sales?.length ? (
                <ul className="insights-list">
                  {stIns.declining_sales.map((d) => (
                    <li className="insight-row" key={d.stock_code}>
                      <span className="insight-name" title={d.name}>{d.name}</span>
                      <span className="insight-meta">
                        <span className="badge badge-amber">-{d.drop_pct}%</span> ({d.h1_qty} &rarr; {d.h2_qty})
                      </span>
                    </li>
                  ))}
                </ul>
              ) : (
                <p style={{ margin: 0, fontSize: '0.84rem', color: 'var(--text-muted)' }}>{automated_insights.declining_sales}</p>
              )}
            </div>

            <div className="card insight-card sky">
              <strong style={{ color: 'var(--accent)', fontSize: '0.88rem', display: 'block', marginBottom: '0.55rem' }}>
                Most Valuable Customers
              </strong>
              {stIns.valuable_customers?.length ? (
                <ul className="insights-list">
                  {stIns.valuable_customers.map((c) => (
                    <li className="insight-row" key={c.external_id}>
                      <span className="insight-name">Customer #{c.external_id} <span style={{ color: 'var(--text-muted)', fontSize: '0.76rem' }}>({c.segment})</span></span>
                      <span className="insight-meta">
                        <strong style={{ color: 'var(--accent)' }}>{formatMoney(c.monetary, 0)}</strong> &middot; {c.frequency} orders
                      </span>
                    </li>
                  ))}
                </ul>
              ) : (
                <p style={{ margin: 0, fontSize: '0.84rem', color: 'var(--text-muted)' }}>{automated_insights.valuable_customers}</p>
              )}
            </div>

            <div className="card insight-card rose">
              <strong style={{ color: 'var(--rose)', fontSize: '0.88rem', display: 'block', marginBottom: '0.55rem' }}>
                Items Needing Stock Attention
              </strong>
              {stIns.needs_attention?.length ? (
                <ul className="insights-list">
                  {stIns.needs_attention.map((a) => (
                    <li className="insight-row" key={a.stock_code}>
                      <span className="insight-name" title={a.name}>{a.name}</span>
                      <span className="insight-meta">
                        <span className="badge badge-rose">{a.min_dos} days left</span>
                      </span>
                    </li>
                  ))}
                </ul>
              ) : (
                <p style={{ margin: 0, fontSize: '0.84rem', color: 'var(--text-muted)' }}>{automated_insights.needs_attention}</p>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Product Search and Details */}
      <div className="card">
        <h3 className="card-title">
          <span><Search size={16} style={{ verticalAlign: 'middle', marginRight: 6 }} />Product Lookup &amp; Sales Details</span>
        </h3>
        <form onSubmit={handleProductSearch} className="controls-row">
          <input
            type="text"
            placeholder="Search by product name, SKU code, or ID..."
            value={prodQuery}
            onChange={(e) => setProdQuery(e.target.value)}
            style={{ flex: 1, minWidth: 240 }}
          />
          <button type="submit" className="btn btn-primary">Find Product</button>
        </form>

        {prodSearchRes.matches?.length > 0 && (
          <div className="pill-row" style={{ marginBottom: '0.85rem' }}>
            {prodSearchRes.matches.slice(0, 8).map((m) => (
              <button
                key={m.sku_id}
                type="button"
                className={`pill-btn ${selProd?.sku_id === m.sku_id ? 'btn-primary' : ''}`}
                onClick={() => selectProductDetail(m.sku_id)}
              >
                #{m.sku_id} [{m.stock_code}] {m.name}
              </button>
            ))}
          </div>
        )}

        {selProd && (
          <div className="kpi-grid">
            <div className="card kpi-card accent-cyan">
              <div className="kpi-label">Selected Product</div>
              <div style={{ fontWeight: 700, fontSize: '0.98rem' }}>[{selProd.stock_code}] {selProd.name}</div>
              <div className="kpi-sub">ID #{selProd.sku_id} · {selProd.category} · Price {formatMoney(selProd.current_price)}</div>
            </div>
            <div className="card kpi-card accent-sky">
              <div className="kpi-label">Purchase Frequency</div>
              <div className="kpi-value">{selProd.purchase_frequency.toLocaleString()} orders</div>
              <div className="kpi-sub">Avg 1 order every {selProd.avg_days_between_orders} days</div>
            </div>
            <div className="card kpi-card accent-violet">
              <div className="kpi-label">Total Quantity Sold</div>
              <div className="kpi-value">{selProd.total_qty_sold.toLocaleString()}</div>
              <div className="kpi-sub">{selProd.cancelled_qty.toLocaleString()} returned &middot; {selProd.avg_days_of_supply} days of stock left</div>
            </div>
            <div className="card kpi-card accent-emerald">
              <div className="kpi-label">Revenue Generated</div>
              <div className="kpi-value">{formatMoney(selProd.revenue_generated)}</div>
              <div className="kpi-sub">
                {selProd.also_bought?.length > 0
                  ? `Often bought with: ${selProd.also_bought[0].name}`
                  : 'Verified transaction revenue'}
              </div>
            </div>
          </div>
        )}
      </div>

      <div className="grid-2">
        <div className="card">
          <h3 className="card-title" style={{ marginBottom: '0.25rem' }}>
            <span>Monthly Sales Trend</span>
            <span className="badge badge-sky">{monthly_trend.length} months</span>
          </h3>
          <p style={{ margin: '0 0 0.75rem', fontSize: '0.76rem', color: 'var(--text-muted)' }}>
            Working on: <strong>{chartScopeLabel}</strong>
          </p>
          {monthly_trend.length === 0 ? (
            <p style={{ color: 'var(--text-muted)', fontSize: '0.86rem' }}>No monthly sales to plot yet.</p>
          ) : (
            <div style={{ width: '100%', height: 280 }}>
              <ResponsiveContainer>
                <AreaChart data={monthly_trend} margin={{ top: 10, right: 12, left: 0, bottom: 0 }}>
                  <defs>
                    <linearGradient id="monthlyTrendFill" x1="0" y1="0" x2="1" y2="1">
                      <stop offset="0%" stopColor="#38bdf8" stopOpacity={0.48} />
                      <stop offset="55%" stopColor="#8b5cf6" stopOpacity={0.28} />
                      <stop offset="100%" stopColor="#10b981" stopOpacity={0.08} />
                    </linearGradient>
                    <linearGradient id="monthlyTrendStroke" x1="0" y1="0" x2="1" y2="0">
                      <stop offset="0%" stopColor="#22d3ee" />
                      <stop offset="50%" stopColor="#a78bfa" />
                      <stop offset="100%" stopColor="#10b981" />
                    </linearGradient>
                  </defs>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--chart-grid)" />
                  <XAxis dataKey="month" stroke="var(--chart-axis)" fontSize={12} />
                  <YAxis stroke="var(--chart-axis)" fontSize={11} width={64} tickFormatter={formatCompactMoney} />
                  <Tooltip
                    formatter={(val, _name, item) => [
                      `${formatMoney(val)} (${Number(item?.payload?.units || 0).toLocaleString()} units)`,
                      'Monthly Sales',
                    ]}
                    contentStyle={{ background: 'var(--chart-tooltip-bg)', border: '1px solid var(--chart-tooltip-border)', color: 'var(--text)', borderRadius: 10 }}
                  />
                  <Area
                    type="monotone"
                    dataKey="revenue"
                    stroke="url(#monthlyTrendStroke)"
                    fill="url(#monthlyTrendFill)"
                    strokeWidth={2.5}
                    dot={{ r: 3.5, fill: '#06b6d4', stroke: 'var(--dot-ring)', strokeWidth: 1.5 }}
                    activeDot={{ r: 6.5, fill: '#ec4899', stroke: 'var(--text)', strokeWidth: 2 }}
                  />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>

        <div className="card">
          <h3 className="card-title">Sales by Category</h3>
          {category_breakdown.length === 0 ? (
            <p style={{ color: 'var(--text-muted)', fontSize: '0.86rem' }}>No category sales to plot yet.</p>
          ) : (
            <div style={{ width: '100%', height: 280 }}>
              <ResponsiveContainer>
                <BarChart data={category_breakdown} layout="vertical" margin={{ left: 20, right: 16 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--chart-grid)" />
                  <XAxis type="number" stroke="var(--chart-axis)" fontSize={11} tickFormatter={formatCompactMoney} />
                  <YAxis type="category" dataKey="category" stroke="var(--chart-axis)" fontSize={11} width={135} />
                  <Tooltip
                    formatter={(val) => [formatMoney(val), 'Sales']}
                    contentStyle={{ background: 'var(--chart-tooltip-bg)', border: '1px solid var(--chart-tooltip-border)', color: 'var(--text)', borderRadius: 10 }}
                  />
                  <Bar dataKey="revenue" radius={[0, 6, 6, 0]}>
                    {category_breakdown.map((entry, idx) => (
                      <Cell key={entry.category} fill={CATEGORY_COLORS[idx % CATEGORY_COLORS.length]} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>
      </div>

      <div className="card">
        <h3 className="card-title">
          <span><Clock size={16} style={{ verticalAlign: 'middle', marginRight: 6 }} />Recently Sold Products</span>
          <span className="badge badge-sky">Latest {recentSales.length} items</span>
        </h3>
        {recentSales.length === 0 ? (
          <p style={{ color: 'var(--text-muted)', fontSize: '0.86rem', margin: 0 }}>
            No sales transactions match the current filter. Upload a CSV or record a sale in My Store Data.
          </p>
        ) : (
          <div className="table-wrapper" tabIndex={0} role="region" aria-label="Recently sold products table">
            <table>
              <thead>
                <tr>
                  <th>Date</th>
                  <th>Invoice</th>
                  <th>Product</th>
                  <th>Store</th>
                  <th>Customer</th>
                  <th>Qty</th>
                  <th>Total ({currency})</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {recentSales.map((tx) => (
                  <tr key={tx.tx_id}>
                    <td>{tx.tx_date}</td>
                    <td><code>{tx.invoice_no}</code></td>
                    <th scope="row">
                      <div>{tx.product_name}</div>
                      <div style={{ fontSize: '0.74rem', fontWeight: 400, color: 'var(--text-muted)' }}>
                        <code>{tx.stock_code}</code> &middot; {tx.category}
                      </div>
                    </th>
                    <td>{tx.store_name}</td>
                    <td>{tx.customer_code}</td>
                    <td><strong>{tx.qty.toLocaleString()}</strong></td>
                    <td>{formatMoney(Math.abs(tx.total_amount))}</td>
                    <td>
                      <span className={`badge ${tx.is_cancelled ? 'badge-rose' : 'badge-emerald'}`}>
                        {tx.is_cancelled ? 'Returned' : 'Sold'}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="card">
        <h3 className="card-title">
          <span><StoreIcon size={16} style={{ verticalAlign: 'middle', marginRight: 6 }} />Store Performance</span>
        </h3>
        <div className="table-wrapper" tabIndex={0} role="region" aria-label="Store performance table">
          <table>
            <thead>
              <tr>
                <th>Code</th>
                <th>Store Name</th>
                <th>Region</th>
                <th>Tier</th>
                <th>Sales ({currency})</th>
                <th>Return Rate</th>
              </tr>
            </thead>
            <tbody>
              {store_performance.map((s) => (
                <tr key={s.store_id}>
                  <td><code>{s.store_code}</code></td>
                  <th scope="row">{s.name}</th>
                  <td>{s.region}</td>
                  <td><span className="badge badge-sky">Tier {s.tier}</span></td>
                  <td>{formatMoney(s.revenue)}</td>
                  <td>
                    <span className={`badge ${s.void_rate_pct > 2.5 ? 'badge-rose' : 'badge-emerald'}`}>
                      {Number(s.void_rate_pct || 0).toFixed(2)}%
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </>
  )
}
