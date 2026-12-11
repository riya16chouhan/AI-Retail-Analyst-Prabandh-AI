import React, { useEffect, useState } from 'react'
import { Tag, CheckCircle } from 'lucide-react'
import { api, useCurrency } from '../context/AppContext'

export default function PricingPage() {
  const { currency, usdToInr, formatMoney, convertFromUsd } = useCurrency()
  const [pricingList, setPricingList] = useState([])
  const [customPrices, setCustomPrices] = useState({})
  const [applyingId, setApplyingId] = useState(null)
  const [msg, setMsg] = useState('')
  const [err, setErr] = useState('')

  // Load margin recovery, clearance, and high-demand pricing suggestions
  const loadPricing = () => {
    api.get('/pricing/recommendations')
      .then((r) => {
        setPricingList(r.data)
        const initialEdits = {}
        r.data.forEach((p) => {
          initialEdits[p.sku_id] = convertFromUsd(p.suggested_price).toFixed(2)
        })
        setCustomPrices(initialEdits)
      })
      .catch(() => setErr('Could not load pricing recommendations from backend.'))
  }

  useEffect(() => {
    loadPricing()
  }, [currency, usdToInr])

  // Persist either the suggested price or custom edited price for a SKU
  const applyPrice = async (p) => {
    setErr('')
    setMsg('')
    setApplyingId(p.sku_id)
    try {
      const rawInput = customPrices[p.sku_id]
      const expectedDisplay = convertFromUsd(p.suggested_price).toFixed(2)
      let targetUsdPrice = p.suggested_price
      if (rawInput !== undefined && rawInput !== expectedDisplay) {
        const parsed = parseFloat(rawInput)
        if (Number.isNaN(parsed) || parsed <= 0) {
          setErr('Please enter a valid positive price.')
          setApplyingId(null)
          return
        }
        targetUsdPrice = currency === 'INR' ? parsed / usdToInr : parsed
      }

      const res = await api.post(`/pricing/apply/${p.sku_id}`, { new_price: Number(targetUsdPrice.toFixed(2)) })
      setMsg(`Updated price for ${p.name} to ${formatMoney(res.data.current_price)}`)
      loadPricing()
    } catch (e) {
      setErr(e?.response?.data?.detail || 'Failed to update product price.')
    } finally {
      setApplyingId(null)
    }
  }

  return (
    <>
      <div className="topbar">
        <div>
          <h2>Price Suggestions</h2>
          <p>Spot low-margin items, slow sellers, and high-demand SKUs, or enter a custom price directly</p>
        </div>
        {msg && <span className="badge badge-emerald">{msg}</span>}
      </div>

      {err && <div className="error-banner" role="alert">{err}</div>}

      <div className="card">
        <h3 className="card-title">
          <span><Tag size={16} style={{ marginRight: 6, verticalAlign: 'middle' }} />Product Pricing Review</span>
        </h3>
        <div className="table-wrapper" tabIndex={0} role="region" aria-label="Pricing recommendations">
          <table>
            <thead>
              <tr>
                <th>Product</th>
                <th>Cost</th>
                <th>Current</th>
                <th>Margin</th>
                <th>New Price ({currency})</th>
                <th>Left Over Qty</th>
                <th>Advice</th>
                <th>Action</th>
              </tr>
            </thead>
            <tbody>
              {pricingList.length === 0 ? (
                <tr>
                  <td colSpan={8} style={{ color: 'var(--text-muted)' }}>
                    No products found in your store yet. Add products or upload sales in My Store Data.
                  </td>
                </tr>
              ) : (
                pricingList.map((p) => {
                  const inputVal = customPrices[p.sku_id] ?? convertFromUsd(p.suggested_price).toFixed(2)
                  const currDisplay = convertFromUsd(p.current_price).toFixed(2)
                  const isSame = Math.abs(parseFloat(inputVal || '0') - parseFloat(currDisplay)) < 0.01
                  return (
                    <tr key={p.sku_id}>
                      <th scope="row">
                        <div>{p.name}</div>
                        <div style={{ fontSize: '0.74rem', fontWeight: 400, color: 'var(--text-muted)' }}>
                          <code>{p.stock_code}</code> &middot; {p.category}
                        </div>
                      </th>
                      <td>{formatMoney(p.unit_cost)}</td>
                      <td>{formatMoney(p.current_price)}</td>
                      <td>
                        <span className={`badge ${p.current_margin_pct >= 35 ? 'badge-emerald' : p.current_margin_pct >= 15 ? 'badge-sky' : 'badge-rose'}`}>
                          {p.current_margin_pct}%
                        </span>
                      </td>
                      <td>
                        <input
                          type="number"
                          step="0.01"
                          min="0.01"
                          aria-label={`New price for ${p.name}`}
                          value={inputVal}
                          onChange={(e) => setCustomPrices({ ...customPrices, [p.sku_id]: e.target.value })}
                          style={{ width: 88, padding: '0.32rem 0.5rem' }}
                        />
                      </td>
                      <td>
                        <strong style={{ color: p.avg_days_of_supply > 45 ? 'var(--badge-amber-ink)' : 'var(--badge-cyan-ink)' }}>
                          {Number(p.stock_qty ?? 0).toLocaleString()} units
                        </strong>
                        <div style={{ fontSize: '0.74rem', color: 'var(--text-muted)' }}>
                          {p.avg_days_of_supply}d supply
                        </div>
                      </td>
                      <td>
                        <span className={`badge ${p.actionable ? 'badge-amber' : 'badge-sky'}`}>
                          {p.note}
                        </span>
                      </td>
                      <td>
                        <button
                          type="button"
                          className="btn btn-primary"
                          onClick={() => applyPrice(p)}
                          disabled={isSame || applyingId === p.sku_id}
                        >
                          <CheckCircle size={14} /> {applyingId === p.sku_id ? 'Saving...' : isSame ? 'Applied' : 'Apply'}
                        </button>
                      </td>
                    </tr>
                  )
                })
              )}
            </tbody>
          </table>
        </div>
      </div>
    </>
  )
}
