import React, { useEffect, useState } from 'react'
import { Upload, FileSpreadsheet, Sparkles, ShoppingBag, Download, CheckCircle2, RefreshCw } from 'lucide-react'
import { api, useAuth } from '../context/AppContext'

export default function StoreDataPage() {
  const { user } = useAuth()
  const [summary, setSummary] = useState(null)
  const [products, setProducts] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [banner, setBanner] = useState('')

  // CSV / XLSX upload state
  const [selectedFile, setSelectedFile] = useState(null)
  const [uploadStoreId, setUploadStoreId] = useState('')
  const [autoTrain, setAutoTrain] = useState(true)
  const [uploading, setUploading] = useState(false)
  const [uploadResult, setUploadResult] = useState(null)

  // Live POS Sale form state
  const [saleForm, setSaleForm] = useState({
    store_id: '',
    sku_id: '',
    qty: '1',
    unit_price: '',
    customer_external_id: '',
    tx_date: new Date().toISOString().slice(0, 10),
    is_cancelled: false,
  })
  const [recordingSale, setRecordingSale] = useState(false)
  const [training, setTraining] = useState(false)

  // Fetch current store record counts, model metrics, and SKU dropdown options
  const loadData = async () => {
    setError('')
    try {
      const [sumRes, prodRes] = await Promise.all([
        api.get('/store-data/summary'),
        api.get('/overview/products?limit=250'),
      ])
      setSummary(sumRes.data)
      setProducts(prodRes.data)
      if (sumRes.data.stores?.length > 0) {
        const firstStoreId = String(sumRes.data.stores[0].store_id)
        setUploadStoreId((prev) => prev || firstStoreId)
        setSaleForm((f) => ({ ...f, store_id: f.store_id || firstStoreId }))
      }
      if (prodRes.data?.length > 0) {
        const firstSku = prodRes.data[0]
        setSaleForm((f) => ({
          ...f,
          sku_id: f.sku_id || String(firstSku.sku_id),
          unit_price: f.unit_price || String(firstSku.current_price),
        }))
      }
    } catch (err) {
      setError(err?.response?.data?.detail || 'Failed to load store data summary.')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    loadData()
  }, [])

  const handleDownloadTemplate = async () => {
    setError('')
    try {
      const res = await api.get('/store-data/template', { responseType: 'blob' })
      const url = window.URL.createObjectURL(new Blob([res.data], { type: 'text/csv' }))
      const link = document.createElement('a')
      link.href = url
      const slug = (user?.store_type || 'general_store').toLowerCase().replace(/[^a-z0-9]+/g, '_')
      link.setAttribute('download', `${slug}_template.csv`)
      document.body.appendChild(link)
      link.click()
      link.remove()
      window.URL.revokeObjectURL(url)
    } catch {
      setError('Could not download CSV template.')
    }
  }

  // Upload CSV/XLSX sales file via multipart form and refresh store counts
  const handleUpload = async (e) => {
    e.preventDefault()
    if (!selectedFile) {
      setError('Please select a CSV or Excel (.xlsx) file first.')
      return
    }
    setUploading(true)
    setError('')
    setBanner('')
    setUploadResult(null)
    try {
      const formData = new FormData()
      formData.append('file', selectedFile)
      if (uploadStoreId) formData.append('store_id', uploadStoreId)
      formData.append('auto_train', String(autoTrain))

      const res = await api.post('/store-data/upload', formData, {
        timeout: 180000,
      })
      setUploadResult(res.data)
      setBanner(
        `Imported ${res.data.rows_inserted} transactions (${res.data.products_created} new SKUs, ${res.data.customers_created} new customers) into ${res.data.store_name}.`
      )
      setSelectedFile(null)
      await loadData()
    } catch (err) {
      const detail = err?.response?.data?.detail
      if (detail) {
        setError(detail)
      } else if (err?.code === 'ECONNABORTED') {
        setError('Upload timed out while processing. Uncheck auto-retrain or upload in smaller CSV batches.')
      } else if (err?.response?.status >= 500) {
        setError(`Server busy or restarting (HTTP ${err.response.status}). Wait 30s and retry with a smaller CSV batch.`)
      } else {
        setError('Upload failed. Check your spreadsheet columns and try again.')
      }
    } finally {
      setUploading(false)
    }
  }

  const handleSkuChange = (skuId) => {
    const prod = products.find((p) => String(p.sku_id) === String(skuId))
    setSaleForm((f) => ({
      ...f,
      sku_id: skuId,
      unit_price: prod ? String(prod.current_price) : f.unit_price,
    }))
  }

  // Submit single POS sale or return and update on-hand stock
  const handleRecordSale = async (e) => {
    e.preventDefault()
    if (!saleForm.store_id || !saleForm.sku_id) {
      setError('Please add at least one product first (Command Center -> Add Product or Upload CSV).')
      return
    }
    setRecordingSale(true)
    setError('')
    setBanner('')
    try {
      const res = await api.post('/store-data/record-sale', {
        store_id: Number(saleForm.store_id),
        sku_id: Number(saleForm.sku_id),
        qty: Number(saleForm.qty),
        unit_price: saleForm.unit_price ? Number(saleForm.unit_price) : null,
        customer_external_id: saleForm.customer_external_id || null,
        is_cancelled: Boolean(saleForm.is_cancelled),
        tx_date: saleForm.tx_date || null,
      })
      setBanner(
        `${res.data.is_cancelled ? 'Return' : 'Sale'} recorded (${res.data.invoice_no}): ${res.data.qty} x ${res.data.product_name}. Stock now ${res.data.updated_on_hand_qty} units.`
      )
      await loadData()
    } catch (err) {
      setError(err?.response?.data?.detail || 'Could not record transaction.')
    } finally {
      setRecordingSale(false)
    }
  }

  const handleTrainModels = async () => {
    setTraining(true)
    setError('')
    setBanner('')
    try {
      const res = await api.post('/store-data/train-models', {}, { timeout: 120000 })
      setBanner(
        `AI models refreshed for ${res.data.business_name}: Demand (${res.data.results?.demand?.status}), Segmentation (${res.data.results?.segmentation?.status}), Anomaly (${res.data.results?.anomaly?.status}).`
      )
      await loadData()
    } catch (err) {
      setError(err?.response?.data?.detail || 'Model training failed.')
    } finally {
      setTraining(false)
    }
  }

  if (loading && !summary) {
    return <div className="card">Loading your store workspace...</div>
  }

  const counts = summary?.counts || {}
  const readiness = summary?.model_readiness || {}

  return (
    <>
      <div className="topbar">
        <div>
          <h2>My Store Data &amp; Personal AI Training</h2>
          <p>
            Isolated workspace for <strong>{user?.business_name}</strong> ({user?.store_type || 'General Store'}) · Upload CSV/Excel or log daily sales
          </p>
        </div>
        <div className="controls-row" style={{ margin: 0 }}>
          <button type="button" className="btn" onClick={handleDownloadTemplate}>
            <Download size={15} /> Sample CSV ({user?.store_type || 'Store'})
          </button>
          <button type="button" className="btn btn-primary" onClick={handleTrainModels} disabled={training}>
            <Sparkles size={15} /> {training ? 'Training AI Models...' : 'Train / Refresh My AI Models'}
          </button>
        </div>
      </div>

      {error && <div className="error-banner" role="alert">{error}</div>}
      {banner && <div className="info-banner" role="status"><CheckCircle2 size={15} style={{ verticalAlign: 'middle', marginRight: 6 }} />{banner}</div>}

      <div className="kpi-grid">
        <div className="card kpi-card accent-sky">
          <div className="kpi-label">Active SKUs <ShoppingBag size={16} color="var(--accent)" /></div>
          <div className="kpi-value">{(counts.products || 0).toLocaleString()}</div>
          <div className="kpi-sub">Products in {counts.stores || 1} store(s)</div>
        </div>
        <div className="card kpi-card accent-emerald">
          <div className="kpi-label">Sales Lines <FileSpreadsheet size={16} color="var(--emerald)" /></div>
          <div className="kpi-value">{(counts.transactions || 0).toLocaleString()}</div>
          <div className="kpi-sub">{counts.cancelled_transactions || 0} returns / cancellations separated</div>
        </div>
        <div className="card kpi-card accent-violet">
          <div className="kpi-label">Sales History Span <RefreshCw size={16} color="var(--violet)" /></div>
          <div className="kpi-value">{counts.distinct_days || 0} days</div>
          <div className="kpi-sub">Forecast mode: {readiness.demand_mode || 'No Data'}</div>
        </div>
        <div className="card kpi-card accent-amber">
          <div className="kpi-label">Customers Tracked <Sparkles size={16} color="var(--amber)" /></div>
          <div className="kpi-value">{(counts.customers || 0).toLocaleString()}</div>
          <div className="kpi-sub">Segmentation needs &ge; 6 unique customers</div>
        </div>
      </div>

      <div className="grid-2">
        <div className="card">
          <h3 className="card-title">
            <span><Upload size={16} style={{ verticalAlign: 'middle', marginRight: 6 }} />Upload Store Sales Spreadsheet (CSV / XLSX)</span>
          </h3>
          <p style={{ fontSize: '0.84rem', color: 'var(--text-muted)', marginTop: 0 }}>
            Required columns: <code>Date</code>, <code>StockCode</code>, <code>ProductName</code>, <code>Quantity</code>, <code>UnitPrice</code>. Optional: <code>InvoiceNo</code>, <code>Category</code>, <code>CustomerID</code>, <code>Country</code>, <code>CurrentStock</code>. Negative quantities or invoices starting with <code>C</code> are automatically separated as returns.
          </p>
          <form onSubmit={handleUpload} className="auth-form">
            <label>
              Target Store
              <select value={uploadStoreId} onChange={(e) => setUploadStoreId(e.target.value)}>
                {(summary?.stores || []).map((st) => (
                  <option key={st.store_id} value={st.store_id}>{st.name} ({st.store_code})</option>
                ))}
              </select>
            </label>
            <label>
              Select CSV or Excel File
              <input
                type="file"
                accept=".csv,.xlsx,.xls"
                onChange={(e) => setSelectedFile(e.target.files?.[0] || null)}
              />
            </label>
            <label style={{ flexDirection: 'row', alignItems: 'center', gap: '0.5rem' }}>
              <input type="checkbox" checked={autoTrain} onChange={(e) => setAutoTrain(e.target.checked)} />
              Automatically retrain Demand, RFM &amp; Anomaly AI models after upload
            </label>
            <button type="submit" className="btn btn-primary" disabled={uploading}>
              <Upload size={15} /> {uploading ? 'Importing & Cleaning...' : 'Upload & Process Store Data'}
            </button>
          </form>

          {uploadResult && (
            <div style={{ marginTop: '0.85rem', fontSize: '0.82rem', color: 'var(--text-muted)' }}>
              Duplicates dropped: <strong>{uploadResult.duplicates_removed}</strong> · Invalid rows skipped: <strong>{uploadResult.invalid_rows_skipped}</strong> · Returns separated: <strong>{uploadResult.cancelled_or_returns}</strong>
            </div>
          )}
        </div>

        <div className="card">
          <h3 className="card-title">
            <span><ShoppingBag size={16} style={{ verticalAlign: 'middle', marginRight: 6 }} />Record Live POS Sale / Return</span>
          </h3>
          <p style={{ fontSize: '0.84rem', color: 'var(--text-muted)', marginTop: 0 }}>
            Log daily shop transactions directly into MySQL. Stock on hand updates automatically, and you can train your AI models once enough days accumulate.
          </p>
          <form onSubmit={handleRecordSale} className="auth-form">
            <label>
              Product (SKU)
              <select value={saleForm.sku_id} onChange={(e) => handleSkuChange(e.target.value)} required>
                {products.length === 0 ? (
                  <option value="">No products yet (upload a CSV or add one in Command Center)</option>
                ) : (
                  products.map((p) => (
                    <option key={p.sku_id} value={p.sku_id}>[{p.stock_code}] {p.name}</option>
                  ))
                )}
              </select>
            </label>
            <div className="controls-row" style={{ margin: 0 }}>
              <label style={{ flex: 1 }}>
                Quantity
                <input
                  type="number"
                  min="1"
                  required
                  value={saleForm.qty}
                  onChange={(e) => setSaleForm({ ...saleForm, qty: e.target.value })}
                />
              </label>
              <label style={{ flex: 1 }}>
                Unit Price ({user?.default_currency || 'INR'})
                <input
                  type="number"
                  step="0.01"
                  min="0.01"
                  required
                  value={saleForm.unit_price}
                  onChange={(e) => setSaleForm({ ...saleForm, unit_price: e.target.value })}
                />
              </label>
              <label style={{ flex: 1 }}>
                Sale Date
                <input
                  type="date"
                  required
                  value={saleForm.tx_date}
                  onChange={(e) => setSaleForm({ ...saleForm, tx_date: e.target.value })}
                />
              </label>
            </div>
            <label>
              Customer ID / Phone Tag (Optional)
              <input
                type="text"
                placeholder="e.g. CUST-105 or Walk-In"
                value={saleForm.customer_external_id}
                onChange={(e) => setSaleForm({ ...saleForm, customer_external_id: e.target.value })}
              />
            </label>
            <label style={{ flexDirection: 'row', alignItems: 'center', gap: '0.5rem' }}>
              <input
                type="checkbox"
                checked={saleForm.is_cancelled}
                onChange={(e) => setSaleForm({ ...saleForm, is_cancelled: e.target.checked })}
              />
              Mark as Return / Cancelled Bill (restores inventory)
            </label>
            <button type="submit" className="btn btn-primary" disabled={recordingSale || products.length === 0}>
              {recordingSale ? 'Saving...' : 'Record Transaction in MySQL'}
            </button>
          </form>
        </div>
      </div>

      <div className="card">
        <h3 className="card-title">
          <span>Your Store AI Model Status</span>
          <span className="badge badge-sky">
            {summary?.date_range?.min ? `${summary.date_range.min} to ${summary.date_range.max}` : 'Awaiting first dataset'}
          </span>
        </h3>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>ML Module</th>
                <th>Model Active for {user?.business_name}</th>
                <th>Key Metric</th>
                <th>Value</th>
                <th>Last Trained</th>
              </tr>
            </thead>
            <tbody>
              {(summary?.model_metrics || []).length === 0 ? (
                <tr>
                  <td colSpan={5} style={{ color: 'var(--text-muted)' }}>
                    No models trained for this store yet. Upload your sales CSV or log daily sales and click &ldquo;Train / Refresh My AI Models&rdquo;.
                  </td>
                </tr>
              ) : (
                summary.model_metrics.map((m, idx) => (
                  <tr key={idx}>
                    <td>{m.module}</td>
                    <td>{m.model}</td>
                    <td>{m.metric}</td>
                    <td><strong>{m.value}</strong></td>
                    <td>{m.trained_at ? new Date(m.trained_at).toLocaleString() : '-'}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </>
  )
}
