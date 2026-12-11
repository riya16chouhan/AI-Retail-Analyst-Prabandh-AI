import React, { useEffect, useState } from 'react'
import { ScatterChart, Scatter, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid, Cell } from 'recharts'
import { Users, ShoppingBag, Sparkles, Layers } from 'lucide-react'
import { api, useCurrency } from '../context/AppContext'

const CLUSTER_COLORS = ['#38bdf8', '#10b981', '#a78bfa', '#f59e0b', '#f43f5e']
const CLUSTER_ACCENTS = ['accent-sky', 'accent-emerald', 'accent-violet', 'accent-amber', 'accent-rose']
const CLUSTER_BADGES = ['badge-sky', 'badge-emerald', 'badge-violet', 'badge-amber', 'badge-rose']

const AXIS_OPTIONS = {
  rfm_rm: {
    label: 'Recency (Days) vs Monetary Spend',
    xKey: 'recency_days',
    yKey: 'monetary',
    xName: 'Recency (Days since last order)',
    yName: 'Total Spend',
  },
  rfm_fm: {
    label: 'Frequency (Orders) vs Monetary Spend',
    xKey: 'frequency',
    yKey: 'monetary',
    xName: 'Frequency (Total orders)',
    yName: 'Total Spend',
  },
  pca: {
    label: '2D PCA Projection (PCA 1 vs PCA 2)',
    xKey: 'pca_x',
    yKey: 'pca_y',
    xName: 'PCA 1 (Combined RFM Scale)',
    yName: 'PCA 2 (Recency vs Frequency)',
  },
}

export default function SegmentationRecommendPage() {
  const { formatMoney, formatCompactMoney } = useCurrency()
  const [seg, setSeg] = useState(null)
  const [axisMode, setAxisMode] = useState('rfm_rm')
  const [rules, setRules] = useState([])
  const [basketProducts, setBasketProducts] = useState([])
  const [selectedCode, setSelectedCode] = useState('')
  const [basketRecs, setBasketRecs] = useState([])

  // Fetch customer RFM clusters, products sold per cluster, and FP-Growth association rules
  useEffect(() => {
    api.get('/segments/overview').then((r) => setSeg(r.data)).catch(() => {})
    api.get('/segments/affinity?min_lift=1.05').then((r) => setRules(r.data)).catch(() => {})
    api.get('/segments/recommend-products').then((r) => {
      setBasketProducts(r.data)
      if (r.data.length) setSelectedCode(r.data[0].stock_code)
    }).catch(() => {})
  }, [])

  // Fetch recommended add-on items whenever the selected SKU changes
  useEffect(() => {
    if (!selectedCode) return
    api.get(`/segments/recommend/${encodeURIComponent(selectedCode)}`).then((r) => setBasketRecs(r.data)).catch(() => {})
  }, [selectedCode])

  const labelColorMap = React.useMemo(() => {
    const map = {}
    seg?.clusters?.forEach((c, idx) => { map[c.segment_label] = CLUSTER_COLORS[idx % CLUSTER_COLORS.length] })
    return map
  }, [seg])

  const activeAxis = AXIS_OPTIONS[axisMode] || AXIS_OPTIONS.rfm_rm

  const renderScatterTooltip = ({ active, payload }) => {
    if (!active || !payload?.length) return null
    const pt = payload[0]?.payload
    if (!pt) return null
    return (
      <div style={{ background: 'var(--chart-tooltip-bg)', border: '1px solid var(--chart-tooltip-border)', color: 'var(--text)', borderRadius: 10, padding: '0.65rem 0.8rem', fontSize: '0.8rem', boxShadow: 'var(--shadow)' }}>
        <div style={{ fontWeight: 700, color: 'var(--text)', marginBottom: 4 }}>
          Cluster #{pt.cluster_id}: {pt.segment_label}
        </div>
        <div>Customer #{pt.external_id}</div>
        <div>Recency: <strong>{pt.recency_days} days</strong> &middot; Orders: <strong>{pt.frequency}</strong></div>
        <div>Total Spend: <strong>{formatMoney(pt.monetary)}</strong></div>
        <div>Products Sold: <strong>{Number(pt.units_bought || 0).toLocaleString()} units</strong></div>
      </div>
    )
  }

  return (
    <>
      <div className="topbar">
        <div>
          <h2>Customers &amp; Product Bundles</h2>
          <p>See customer spending groups (RFM clusters), products sold per cluster, and frequently bought-together items</p>
        </div>
      </div>

      <div className="info-banner">
        <strong>How RFM Clusters work:</strong> Customers are clustered across <strong>Recency</strong> (days since last purchase), <strong>Frequency</strong> (total orders), and <strong>Monetary</strong> (total spend). You can switch the scatter plot axes directly between Recency/Monetary, Frequency/Monetary, or 2D PCA below.
      </div>

      {seg && (
        <div className="kpi-grid">
          {seg.clusters.map((c, idx) => (
            <div className={`card kpi-card ${CLUSTER_ACCENTS[idx % CLUSTER_ACCENTS.length]}`} key={c.cluster_id}>
              <div className="kpi-label">
                <span><Users size={15} style={{ marginRight: 6, verticalAlign: 'middle' }} />Cluster #{c.cluster_id} &middot; {c.segment_label}</span>
                <span className={`badge ${CLUSTER_BADGES[idx % CLUSTER_BADGES.length]}`}>{c.customer_count} users</span>
              </div>
              <div className="kpi-value" style={{ color: CLUSTER_COLORS[idx % CLUSTER_COLORS.length] }}>{formatMoney(c.avg_monetary)}</div>
              <div className="kpi-sub">
                <strong>{Number(c.total_units_sold || 0).toLocaleString()} products sold</strong> &middot; Recency {c.avg_recency_days}d &middot; {c.avg_frequency} orders
              </div>
              {c.top_products?.length > 0 && (
                <div className="kpi-sub" style={{ color: 'var(--text)' }}>
                  Top item: {c.top_products[0].name} ({c.top_products[0].units.toLocaleString()} units)
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      <div className="grid-2">
        <div className="card">
          <div className="card-title" style={{ flexWrap: 'wrap' }}>
            <span>RFM Customer Clusters</span>
            <select value={axisMode} onChange={(e) => setAxisMode(e.target.value)} aria-label="Cluster scatter plot axes" style={{ fontSize: '0.78rem', padding: '0.32rem 0.55rem' }}>
              {Object.entries(AXIS_OPTIONS).map(([key, opt]) => (
                <option key={key} value={key}>{opt.label}</option>
              ))}
            </select>
          </div>
          <div className="pill-row" style={{ marginBottom: '0.6rem' }}>
            {(seg?.clusters || []).map((c, idx) => (
              <span key={c.cluster_id} className="badge" style={{ background: 'var(--bg-elev)', border: `1px solid ${CLUSTER_COLORS[idx % CLUSTER_COLORS.length]}`, color: CLUSTER_COLORS[idx % CLUSTER_COLORS.length] }}>
                Cluster #{c.cluster_id}: {c.segment_label}
              </span>
            ))}
          </div>
          <div style={{ width: '100%', height: 290 }}>
            <ResponsiveContainer>
              <ScatterChart margin={{ top: 10, right: 16, left: 6, bottom: 18 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="var(--chart-grid)" />
                <XAxis
                  type="number"
                  dataKey={activeAxis.xKey}
                  name={activeAxis.xName}
                  stroke="var(--chart-axis)"
                  fontSize={11}
                  label={{ value: activeAxis.xName, position: 'insideBottom', offset: -10, fill: 'var(--chart-axis)', fontSize: 11 }}
                />
                <YAxis
                  type="number"
                  dataKey={activeAxis.yKey}
                  name={activeAxis.yName}
                  stroke="var(--chart-axis)"
                  fontSize={11}
                  width={60}
                  tickFormatter={activeAxis.yKey === 'monetary' ? formatCompactMoney : undefined}
                />
                <Tooltip cursor={{ strokeDasharray: '3 3' }} content={renderScatterTooltip} />
                <Scatter data={seg?.scatter_points || []}>
                  {(seg?.scatter_points || []).map((pt, i) => <Cell key={i} fill={labelColorMap[pt.segment_label] || '#38bdf8'} />)}
                </Scatter>
              </ScatterChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="card">
          <h3 className="card-title"><span><Sparkles size={16} style={{ marginRight: 6, verticalAlign: 'middle' }} />Frequently Bought Together</span></h3>
          <div className="controls-row">
            <select value={selectedCode} onChange={(e) => setSelectedCode(e.target.value)} style={{ width: '100%' }}>
              {basketProducts.length === 0 ? (
                <option value="">No multi-item bundle rules yet</option>
              ) : (
                basketProducts.map((p) => <option key={p.stock_code} value={p.stock_code}>[{p.stock_code}] {p.name}</option>)
              )}
            </select>
          </div>
          <div className="table-wrapper" style={{ maxBlockSize: 250 }}>
            <table>
              <thead><tr><th>Suggested Add-On Item</th><th>Co-Purchase Rate</th><th>Match Likelihood</th><th>Strength (Lift)</th></tr></thead>
              <tbody>
                {basketRecs.map((r) => (
                  <tr key={r.consequent_code}>
                    <th scope="row">[{r.consequent_code}] {r.consequent_name}</th>
                    <td>{(r.support * 100).toFixed(1)}%</td>
                    <td>{(r.confidence * 100).toFixed(0)}%</td>
                    <td><span className="badge badge-emerald">{r.lift}x</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      {seg?.clusters?.length > 0 && (
        <div className="card">
          <h3 className="card-title">
            <span><Layers size={16} style={{ marginRight: 6, verticalAlign: 'middle' }} />Cluster Breakdown &amp; Products Sold</span>
          </h3>
          <div className="table-wrapper">
            <table>
              <thead>
                <tr>
                  <th>Cluster ID</th>
                  <th>Segment Name</th>
                  <th>Customers</th>
                  <th>Products Sold (Units)</th>
                  <th>Avg Spend</th>
                  <th>Avg Orders</th>
                  <th>Avg Recency</th>
                  <th>Top Products Bought in Cluster</th>
                </tr>
              </thead>
              <tbody>
                {seg.clusters.map((c, idx) => (
                  <tr key={c.cluster_id}>
                    <td>
                      <span className="badge" style={{ background: 'var(--bg-elev)', border: `1px solid ${CLUSTER_COLORS[idx % CLUSTER_COLORS.length]}`, color: CLUSTER_COLORS[idx % CLUSTER_COLORS.length] }}>
                        #{c.cluster_id}
                      </span>
                    </td>
                    <th scope="row">{c.segment_label}</th>
                    <td>{c.customer_count.toLocaleString()}</td>
                    <td><strong>{Number(c.total_units_sold || 0).toLocaleString()}</strong></td>
                    <td>{formatMoney(c.avg_monetary)}</td>
                    <td>{c.avg_frequency}</td>
                    <td>{c.avg_recency_days}d</td>
                    <td style={{ fontSize: '0.8rem', color: 'var(--text-muted)' }}>
                      {c.top_products?.length
                        ? c.top_products.map((tp) => `${tp.name} (${tp.units.toLocaleString()})`).join(', ')
                        : '-'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <div className="card">
        <h3 className="card-title"><span><ShoppingBag size={16} style={{ marginRight: 6, verticalAlign: 'middle' }} />Top Product Bundle Pairs</span></h3>
        <div className="table-wrapper" style={{ maxBlockSize: 320 }}>
          <table>
            <thead><tr><th>If Customer Buys</th><th>They Also Buy</th><th>Co-Purchase Rate</th><th>Match Likelihood</th><th>Strength (Lift)</th></tr></thead>
            <tbody>
              {rules.map((r) => (
                <tr key={r.rule_id}>
                  <td>{r.antecedent_name}</td><th scope="row">{r.consequent_name}</th>
                  <td>{(r.support * 100).toFixed(1)}%</td><td>{(r.confidence * 100).toFixed(0)}%</td>
                  <td><span className="badge badge-emerald">{r.lift}x</span></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </>
  )
}
