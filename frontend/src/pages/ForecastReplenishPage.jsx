import React, { useEffect, useState } from 'react'
import {
  LineChart, Line, BarChart, Bar, Cell, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid, Legend,
} from 'recharts'
import { CheckCircle, Sliders, TrendingUp } from 'lucide-react'
import { api, useCurrency } from '../context/AppContext'

const DRIVER_COLORS = ['#a78bfa', '#38bdf8', '#10b981', '#f59e0b', '#ec4899', '#22d3ee', '#fb7185', '#84cc16']

export default function ForecastReplenishPage() {
  const { formatMoney } = useCurrency()
  const [pairs, setPairs] = useState([])
  const [selectedPair, setSelectedPair] = useState('')
  const [series, setSeries] = useState(null)
  const [alerts, setAlerts] = useState([])
  const [orders, setOrders] = useState([])
  const [serviceZ, setServiceZ] = useState(1.65)
  const [leadDays, setLeadDays] = useState(7)
  const [simResult, setSimResult] = useState(null)
  const [evalMetrics, setEvalMetrics] = useState(null)
  const [msg, setMsg] = useState('')

  // Refresh low-stock reorder alerts and existing purchase orders
  const loadReplenish = () => {
    api.get('/replenishment/alerts').then((r) => setAlerts(r.data)).catch(() => {})
    api.get('/replenishment/orders').then((r) => setOrders(r.data)).catch(() => {})
  }

  // Load model metrics and forecastable store-SKU pairs on mount
  useEffect(() => {
    api.get('/forecast/evaluation').then((res) => setEvalMetrics(res.data.metrics)).catch(() => {})
    api.get('/forecast/pairs').then((res) => {
      setPairs(res.data)
      if (res.data.length > 0) setSelectedPair(`${res.data[0].store_id}:${res.data[0].sku_id}`)
    }).catch(() => {})
    loadReplenish()
  }, [])

  // Load model metrics and forecastable store-SKU pairs on mount
  useEffect(() => {
    if (!selectedPair) return
    const [storeId, skuId] = selectedPair.split(':').map(Number)
    api.get(`/forecast/series?store_id=${storeId}&sku_id=${skuId}`).then((res) => setSeries(res.data)).catch(() => {})
    api.post('/replenishment/simulate', { store_id: storeId, sku_id: skuId, service_level_z: serviceZ, lead_time_days: leadDays })
      .then((res) => setSimResult(res.data)).catch(() => {})
  }, [selectedPair, serviceZ, leadDays])

  const combinedChart = React.useMemo(() => {
    if (!series) return []
    const hist = series.historical.map((h) => ({ date: h.date, actual_qty: h.actual_qty }))
    const fc = series.forecast.map((f) => ({ date: f.date, predicted_qty: f.predicted_qty, upper_bound: f.upper_bound }))
    return [...hist, ...fc]
  }, [series])

  const handleCreatePO = async (item) => {
    try {
      const res = await api.post('/replenishment/create-po', { store_id: item.store_id, sku_id: item.sku_id, qty: item.recommended_order_qty || 25 })
      setMsg(`PO #${res.data.po_id} approved`)
      loadReplenish()
    } catch {
      setMsg('Failed to create PO')
    }
  }

  return (
    <>
      <div className="topbar">
        <div>
          <h2>Demand Forecast &amp; Stock Replenishment</h2>
          <p>14-day SKU demand predictions with safety stock and reorder point calculations</p>
        </div>
        <div className="controls-row" style={{ margin: 0 }}>
          {evalMetrics && (
            <>
              <span className="badge badge-emerald">MAE: {evalMetrics.MAE}</span>
              <span className="badge badge-amber">RMSE: {evalMetrics.RMSE}</span>
              <span className="badge badge-violet">R&sup2;: {evalMetrics.R2}</span>
            </>
          )}
          {msg && <span className="badge badge-emerald">{msg}</span>}
        </div>
      </div>

      <div className="card">
        <div className="controls-row">
          <label htmlFor="pair-select"><strong>Select Store &amp; Product:</strong></label>
          <select id="pair-select" value={selectedPair} onChange={(e) => setSelectedPair(e.target.value)}>
            {pairs.length === 0 ? (
              <option value="">No forecast data yet (upload sales in My Store Data)</option>
            ) : (
              pairs.map((p) => (
                <option key={`${p.store_id}:${p.sku_id}`} value={`${p.store_id}:${p.sku_id}`}>
                  {p.store_name}: [{p.stock_code}] {p.product_name}
                </option>
              ))
            )}
          </select>
        </div>

        <div className="grid-2">
          <div>
            <h3 className="card-title"><span><TrendingUp size={16} style={{ verticalAlign: 'middle', marginRight: 6 }} />Actual vs. 14-Day Forecast</span></h3>
            <div style={{ width: '100%', height: 280 }}>
              <ResponsiveContainer>
                <LineChart data={combinedChart}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--chart-grid)" />
                  <XAxis dataKey="date" stroke="var(--chart-axis)" fontSize={11} />
                  <YAxis stroke="var(--chart-axis)" fontSize={12} />
                  <Tooltip contentStyle={{ background: 'var(--chart-tooltip-bg)', border: '1px solid var(--chart-tooltip-border)', color: 'var(--text)', borderRadius: 10 }} />
                  <Legend />
                  <Line type="monotone" dataKey="actual_qty" name="Actual Units" stroke="#38bdf8" dot={combinedChart.length <= 25 ? { r: 3, fill: '#38bdf8' } : false} strokeWidth={2} />
                  <Line type="monotone" dataKey="predicted_qty" name="AI Forecast" stroke="#10b981" dot={{ r: 2.5, fill: '#10b981' }} strokeDasharray="4 4" strokeWidth={2.5} />
                  <Line type="monotone" dataKey="upper_bound" name="Upper 95%" stroke="#64748b" dot={false} strokeWidth={1} />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </div>

          <div>
            <h3 className="card-title">Top Forecast Drivers</h3>
            <div style={{ width: '100%', height: 280 }}>
              <ResponsiveContainer>
                <BarChart data={series?.feature_importance || []} layout="vertical" margin={{ left: 20, right: 16 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--chart-grid)" />
                  <XAxis type="number" stroke="var(--chart-axis)" fontSize={11} />
                  <YAxis type="category" dataKey="feature" stroke="var(--chart-axis)" fontSize={11} width={135} />
                  <Tooltip contentStyle={{ background: 'var(--chart-tooltip-bg)', border: '1px solid var(--chart-tooltip-border)', color: 'var(--text)', borderRadius: 10 }} />
                  <Bar dataKey="importance" radius={[0, 6, 6, 0]}>
                    {(series?.feature_importance || []).map((entry, idx) => (
                      <Cell key={entry.feature || idx} fill={DRIVER_COLORS[idx % DRIVER_COLORS.length]} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>
        </div>
      </div>

      <div className="card">
        <h3 className="card-title"><span><Sliders size={16} style={{ verticalAlign: 'middle', marginRight: 6 }} />What-If Replenishment &amp; Safety Stock Simulator</span></h3>
        <div className="controls-row">
          <label>Service Level Z ({serviceZ}):
            <input type="range" min="1.28" max="2.58" step="0.05" value={serviceZ} onChange={(e) => setServiceZ(Number(e.target.value))} style={{ marginLeft: 8 }} />
          </label>
          <label>Supplier Lead Time ({leadDays} days):
            <input type="range" min="2" max="21" step="1" value={leadDays} onChange={(e) => setLeadDays(Number(e.target.value))} style={{ marginLeft: 8 }} />
          </label>
        </div>
        {simResult && (
          <div className="kpi-grid">
            <div className="card kpi-card accent-cyan">
              <div className="kpi-label">Avg Daily Sales</div>
              <div className="kpi-value">{simResult.avg_daily_demand}</div>
              <div className="kpi-sub">Expected units sold per day</div>
            </div>
            <div className="card kpi-card accent-violet">
              <div className="kpi-label">Safety Stock Buffer</div>
              <div className="kpi-value">{simResult.safety_stock}</div>
              <div className="kpi-sub">Extra cushion for busy days</div>
            </div>
            <div className="card kpi-card accent-sky">
              <div className="kpi-label">Reorder At (ROP)</div>
              <div className="kpi-value">{simResult.reorder_point}</div>
              <div className="kpi-sub">Place next order when stock hits this level</div>
            </div>
            <div className="card kpi-card accent-emerald">
              <div className="kpi-label">Recommended Order Size</div>
              <div className="kpi-value">{simResult.eoq}</div>
              <div className="kpi-sub">Cost-efficient batch quantity (EOQ)</div>
            </div>
          </div>
        )}
      </div>

      <div className="card">
        <h3 className="card-title">Low Stock Items to Reorder (Stock &le; Reorder Threshold)</h3>
        <div className="table-wrapper" tabIndex={0} role="region" aria-label="Replenishment alerts">
          <table>
            <thead>
              <tr><th>Store</th><th>SKU</th><th>Product</th><th>On Hand</th><th>Reorder At</th><th>Days Left</th><th>Order Qty</th><th>Est. Cost</th><th>Status</th><th>Action</th></tr>
            </thead>
            <tbody>
              {alerts.slice(0, 25).map((a) => (
                <tr key={a.snapshot_id}>
                  <td>{a.store_name}</td>
                  <td><code>{a.stock_code}</code></td>
                  <th>{a.product_name}</th>
                  <td>{a.on_hand_qty}</td>
                  <td>{a.reorder_point}</td>
                  <td>{a.days_of_supply}d</td>
                  <td><strong>{a.recommended_order_qty}</strong></td>
                  <td>{formatMoney(a.estimated_po_cost)}</td>
                  <td><span className={`badge ${a.urgency === 'critical' ? 'badge-rose' : a.urgency === 'reorder' ? 'badge-amber' : 'badge-sky'}`}>{a.urgency}</span></td>
                  <td>
                    <button className="btn btn-primary" onClick={() => handleCreatePO(a)} disabled={a.recommended_order_qty <= 0}>
                      <CheckCircle size={14} /> Approve PO
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {orders.length > 0 && (
        <div className="card">
          <h3 className="card-title">Recent Approved Purchase Orders</h3>
          <div className="table-wrapper">
            <table>
              <thead><tr><th>PO #</th><th>Store</th><th>Product</th><th>Order Qty</th><th>Est. Cost</th><th>Status</th></tr></thead>
              <tbody>
                {orders.map((o) => (
                  <tr key={o.po_id}>
                    <td>#{o.po_id}</td><td>{o.store_name}</td><td>{o.product_name}</td>
                    <td>{o.recommended_qty}</td><td>{formatMoney(o.estimated_cost)}</td>
                    <td><span className="badge badge-emerald">{o.status}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </>
  )
}
