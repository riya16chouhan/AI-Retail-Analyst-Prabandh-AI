import React, { useEffect, useState } from 'react'
import { Send, Bot } from 'lucide-react'
import { api, useAuth } from '../context/AppContext'

export default function ConversationalPage() {
  const { user } = useAuth()
  const [mode, setMode] = useState('auto')
  const [input, setInput] = useState('')
  const [loading, setLoading] = useState(false)
  const [messages, setMessages] = useState([
    {
      sender: 'bot',
      mode: 'assistant',
      text: `Loading personalized store assistant prompts for ${user?.business_name || 'your store'}...`,
      data: null,
      suggestions: [],
    },
  ])

  // Load dynamic store-specific welcome text & suggested queries from the user's catalog
  useEffect(() => {
    api.get('/chat/suggestions')
      .then((res) => {
        setMessages((prev) => {
          if (prev.length === 1 && prev[0].mode === 'assistant') {
            return [
              {
                sender: 'bot',
                mode: 'assistant',
                text: res.data.welcome_message,
                data: null,
                suggestions: res.data.suggested_queries || [],
              },
            ]
          }
          return prev
        })
      })
      .catch(() => {
        setMessages((prev) => {
          if (prev.length === 1 && prev[0].mode === 'assistant') {
            return [
              {
                sender: 'bot',
                mode: 'assistant',
                text: `Ask me about ${user?.business_name || 'your store'} sales, stockout risks, pricing, customers, or search products in your catalog.`,
                data: null,
                suggestions: [
                  'Top selling products by revenue',
                  'Which products need restock?',
                  'Which products need markdown?',
                  'Show recent sales',
                ],
              },
            ]
          }
          return prev
        })
      })
  }, [user?.business_name])

  // Send prompt to /api/chat and append structured table results if returned
  const sendMessage = async (textOverride) => {
    const query = (textOverride ?? input).trim()
    if (!query || loading) return
    setInput('')
    setMessages((prev) => [...prev, { sender: 'user', text: query }])
    setLoading(true)
    try {
      const res = await api.post('/chat', { message: query, mode })
      setMessages((prev) => [
        ...prev,
        { sender: 'bot', mode: res.data.mode, intent: res.data.intent, text: res.data.reply, data: res.data.data, suggestions: res.data.suggested_queries || [] },
      ])
    } catch {
      setMessages((prev) => [...prev, { sender: 'bot', mode: 'error', text: 'Could not reach FastAPI /api/chat endpoint.' }])
    } finally {
      setLoading(false)
    }
  }

  return (
    <>
      <div className="topbar">
        <div>
          <h2>Store Assistant</h2>
          <p>Query store stock, alerts, and revenue or search products directly from MySQL</p>
        </div>
        <div className="controls-row" style={{ margin: 0 }}>
          <label htmlFor="chat-mode">Mode:</label>
          <select id="chat-mode" value={mode} onChange={(e) => setMode(e.target.value)}>
            <option value="auto">Auto-Detect</option>
            <option value="analyst">Retail Analyst</option>
            <option value="shopper">Conversational Shopper</option>
          </select>
        </div>
      </div>

      <div className="card" style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
        <div className="chat-box">
          {messages.map((m, idx) => (
            <div key={idx} className={`chat-msg ${m.sender === 'user' ? 'user' : 'bot'}`}>
              {m.sender === 'bot' && (
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 6 }}>
                  <Bot size={15} color="#38bdf8" />
                  <span className="badge badge-sky">{m.mode}</span>
                  {m.intent && <span className="badge badge-violet">{m.intent}</span>}
                </div>
              )}
              <div>{m.text}</div>
              {Array.isArray(m.data) && m.data.length > 0 && (
                <div className="table-wrapper" style={{ marginTop: 10, maxBlockSize: 220 }}>
                  <table>
                    <thead><tr>{Object.keys(m.data[0]).map((k) => <th key={k}>{k}</th>)}</tr></thead>
                    <tbody>
                      {m.data.map((row, rIdx) => (
                        <tr key={rIdx}>{Object.values(row).map((val, cIdx) => <td key={cIdx}>{String(val)}</td>)}</tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              {m.suggestions?.length > 0 && (
                <div className="pill-row" style={{ marginTop: 10 }}>
                  {m.suggestions.map((s) => <button key={s} className="pill-btn" onClick={() => sendMessage(s)}>{s}</button>)}
                </div>
              )}
            </div>
          ))}
        </div>
        <form onSubmit={(e) => { e.preventDefault(); sendMessage() }} style={{ display: 'flex', gap: '0.75rem' }}>
          <input type="text" placeholder="Ask about stockouts, shrinkage, markdowns, or shop for products..." value={input} onChange={(e) => setInput(e.target.value)} style={{ flex: 1 }} />
          <button type="submit" className="btn btn-primary" disabled={loading}><Send size={15} /> {loading ? 'Sending...' : 'Send'}</button>
        </form>
      </div>
    </>
  )
}
