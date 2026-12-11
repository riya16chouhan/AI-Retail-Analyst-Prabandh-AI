import React, { useEffect, useState } from 'react'
import {
  LineChart, Line, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid, Legend,
} from 'recharts'
import { ShieldAlert, Cpu } from 'lucide-react'
import { api, useCurrency } from '../context/AppContext'

const MODULE_LABELS = {
  demand_forecasting: 'Demand Forecasting',
  segmentation_affinity: 'Customer Groups & Bundles',
  loss_prevention: 'Loss & Anomaly Alerts',
}

function formatMetricDetails(details) {
  if (!details || typeof details !== 'object') return '-'
  const parts = []
  if (details.MAE !== undefined) parts.push(`MAE: ${details.MAE}`)
  if (details.RMSE !== undefined) parts.push(`RMSE: ${details.RMSE}`)
  if (details.selected_features !== undefined) parts.push(`${details.selected_features} features used`)
  if (details.clusters !== undefined) parts.push(`${details.clusters} customer groups`)
  if (details.affinity_rules !== undefined) parts.push(`${details.affinity_rules} bundle rules`)
  if (details.pos_void_alerts !== undefined) parts.push(`${details.pos_void_alerts} POS alerts, ${details.shrinkage_alerts ?? 0} stock alerts`)
  if (details.note) parts.push(details.note)
  return parts.length ? parts.join(' · ') : '-'
}

export default function OperationsModelsPage() {
  const { currency, formatMoney } = useCurrency()
  const [health, setHealth] = useState([])
  const [alerts, setAlerts] = useState([])
  const [metrics, setMetrics] = useState([])
  const [evalData, setEvalData] = useState(null)
  const [filterType, setFilterType] = useState('')

  // Load store health scores, anomaly alerts, and holdout model metrics
  const loadData = () => {
    api.get('/operations/store-health').then((r) => setHealth(r.data)).catch(() => {})
    api.get(`/operations/alerts${filterType ? `?alert_type=${filterType}` : ''}`).then((r) => setAlerts(r.data)).catch(() => {})
    api.get('/overview/models').then((r) => setMetrics(r.data)).catch(() => {})
    api.get('/forecast/evaluation').then((r) => setEvalData(r.data)).catch(() => {})
  }

  useEffect(() => {
    loadData()
  }, [filterType])

  // Mark a void-rate or shrinkage alert as resolved
  const resolveAlert = async (alertId) => {
    await api.patch(`/operations/alerts/${alertId}`, { status: 'resolved' })
    loadData()
  }

  return (
    <>
      <div className="topbar">
        <div>
          <h2>Store Health, Alerts &amp; Model Accuracy</h2>
          <p>Monitor return spikes, stock count gaps, and how accurately your store forecast models perform</p>
        </div>
      </div>

      {/* ML Model Performance Evaluation */}
      {evalData && (
        <div className="card">
          <h3 className="card-title">
            <span><Cpu size={16} style={{ marginRight: 6, verticalAlign: 'middle' }} />Forecast Accuracy: {evalData.model_name}</span>
            <span className="badge badge-sky">{evalData.scope}</span>
          </h3>
          <div className="kpi-grid" style={{ marginBottom: '1rem' }}>
            <div className="card kpi-card accent-emerald">
              <div className="kpi-label">Average Daily Error (MAE)</div>
              <div className="kpi-value">{evalData.metrics?.MAE ?? '-'}</div>
              <div className="kpi-sub">Typical unit gap per day (lower is better)</div>
            </div>
            <div className="card kpi-card accent-amber">
              <div className="kpi-label">Peak Error Score (RMSE)</div>
              <div className="kpi-value">{evalData.metrics?.RMSE ?? '-'}</div>
              <div className="kpi-sub">Highlights larger daily spikes (lower is better)</div>
            </div>
            <div className="card kpi-card accent-violet">
              <div className="kpi-label">Prediction Fit (R&sup2;)</div>
              <div className="kpi-value">{evalData.metrics?.R2 ?? '-'}</div>
              <div className="kpi-sub">How closely forecasts follow real sales (max 1.0)</div>
            </div>
            <div className="card kpi-card accent-sky">
              <div className="kpi-label">Test Records Checked</div>
              <div className="kpi-value">{evalData.metrics?.test_samples?.toLocaleString() ?? '-'}</div>
              <div className="kpi-sub">Evaluated strictly on unseen future dates</div>
            </div>
          </div>

          <h4 style={{ margin: '0 0 0.6rem', fontSize: '0.92rem', color: 'var(--text-muted)' }}>
            {evalData.is_cold_start
              ? 'Actual vs. MovingAvg Baseline Daily Sales'
              : 'Actual vs. Predicted Daily Holdout Sales'}
          </h4>
          {(evalData.actual_vs_predicted || []).length === 0 ? (
            <p style={{ margin: 0, color: 'var(--text-muted)', fontSize: '0.86rem' }}>
              No sales data uploaded yet to plot forecast accuracy. Upload CSV/XLSX data in My Store Data first.
            </p>
          ) : (
            <div style={{ width: '100%', height: 260 }}>
              <ResponsiveContainer>
                <LineChart data={evalData.actual_vs_predicted || []}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--chart-grid)" />
                  <XAxis dataKey="date" stroke="var(--chart-axis)" fontSize={11} />
                  <YAxis stroke="var(--chart-axis)" fontSize={12} />
                  <Tooltip contentStyle={{ background: 'var(--chart-tooltip-bg)', border: '1px solid var(--chart-tooltip-border)', color: 'var(--text)', borderRadius: 10 }} />
                  <Legend />
                  <Line
                    type="monotone"
                    dataKey="actual_qty"
                    name="Actual Sales"
                    stroke="#38bdf8"
                    strokeWidth={2.2}
                    dot={evalData.is_cold_start ? { r: 3.5, fill: '#38bdf8' } : false}
                    connectNulls={false}
                  />
                  <Line
                    type="monotone"
                    dataKey="predicted_qty"
                    name={evalData.is_cold_start ? 'MovingAvg Predicted' : 'ML Predicted'}
                    stroke="#10b981"
                    strokeWidth={2.2}
                    dot={evalData.is_cold_start ? { r: 3.5, fill: '#10b981' } : false}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>
      )}

      <div className="card">
        <h3 className="card-title"><span><Cpu size={16} style={{ marginRight: 6, verticalAlign: 'middle' }} />All Trained ML Models Summary</span></h3>
        <div className="table-wrapper">
          <table>
            <thead><tr><th>Module</th><th>Model</th><th>Primary Metric</th><th>Score</th><th>Details</th></tr></thead>
            <tbody>
              {metrics.map((m) => (
                <tr key={m.id}>
                  <td><strong>{MODULE_LABELS[m.module_name] || m.module_name}</strong></td>
                  <td>{m.model_name}</td>
                  <td>{m.metric_name}</td>
                  <td><span className="badge badge-emerald">{m.metric_value}</span></td>
                  <td style={{ color: 'var(--text-muted)', fontSize: '0.82rem' }}>{formatMetricDetails(m.details)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card">
        <h3 className="card-title"><span><ShieldAlert size={16} style={{ marginRight: 6, verticalAlign: 'middle' }} />Store Operational Health Scorecard</span></h3>
        <div className="table-wrapper">
          <table>
            <thead>
              <tr><th>Store</th><th>Tier</th><th>Void Rate</th><th>Shrink Units</th><th>Shrink Loss ({currency})</th><th>Open Alerts</th><th>Health Score</th></tr>
            </thead>
            <tbody>
              {health.map((s) => (
                <tr key={s.store_id}>
                  <th>{s.store_name}</th><td>{s.tier}</td><td>{s.void_rate_pct}%</td><td>{s.shrink_units}</td>
                  <td>{formatMoney(s.shrink_loss_value)}</td><td>{s.open_alerts}</td>
                  <td><span className={`badge ${s.health_score >= 85 ? 'badge-emerald' : s.health_score >= 70 ? 'badge-amber' : 'badge-rose'}`}>{s.health_score}/100</span></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card">
        <div className="card-title">
          <span>Store Anomaly &amp; Shrinkage Alerts</span>
          <select value={filterType} onChange={(e) => setFilterType(e.target.value)}>
            <option value="">All Alert Types</option>
            <option value="void_spike">Void Spikes</option>
            <option value="pos_anomaly">POS Anomalies</option>
            <option value="shrinkage">Inventory Shrinkage</option>
          </select>
        </div>
        <div className="table-wrapper">
          <table>
            <thead><tr><th>Date</th><th>Store</th><th>Type</th><th>Severity</th><th>Description</th><th>Status</th><th>Action</th></tr></thead>
            <tbody>
              {alerts.map((a) => (
                <tr key={a.alert_id}>
                  <td>{a.alert_date}</td><th>{a.store_name}</th><td><code>{a.alert_type}</code></td>
                  <td><span className={`badge ${a.severity === 'high' ? 'badge-rose' : 'badge-amber'}`}>{a.severity}</span></td>
                  <td>{a.description}</td>
                  <td><span className={`badge ${a.status === 'resolved' ? 'badge-emerald' : 'badge-sky'}`}>{a.status}</span></td>
                  <td>
                    {a.status !== 'resolved' && (
                      <button className="btn btn-primary" onClick={() => resolveAlert(a.alert_id)}>Resolve</button>
                    )}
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
