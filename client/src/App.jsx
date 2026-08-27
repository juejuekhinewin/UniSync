import { useEffect, useMemo, useRef, useState } from 'react'
import { createEmptyCard, fsrs, Rating } from 'ts-fsrs'
import dagre from '@dagrejs/dagre'
import { Background, Controls, Handle, MiniMap, Position, ReactFlow } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { api, downloadFile, getSession, mediaUrl, resumableUpload, saveSession } from './api.js'
import { cn, formatDate, formatDuration, formatTime } from './lib.js'

const scheduler = fsrs({ enable_fuzz: true })

const Icon = ({ name, size = 18 }) => {
  const paths = {
    home: <><path d="m3 11 9-8 9 8"/><path d="M5 10v10h14V10M9 20v-6h6v6"/></>,
    book: <><path d="M4 4h11a3 3 0 0 1 3 3v13H7a3 3 0 0 1-3-3Z"/><path d="M7 4v13a3 3 0 0 0 3 3"/></>,
    cards: <><rect x="5" y="3" width="14" height="18" rx="2"/><path d="M9 8h6M9 12h4"/><path d="M2 7v11a2 2 0 0 0 2 2"/></>,
    progress: <><path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/><path d="m3 8 6-5 6 7 6-6"/></>,
    map: <><circle cx="5" cy="12" r="2"/><circle cx="12" cy="5" r="2"/><circle cx="19" cy="9" r="2"/><circle cx="15" cy="18" r="2"/><path d="m6.5 10.5 4-4M13.8 6.2l3.4 1.7M18 10.7l-2.2 5.5M13.2 17l-6.4-4"/></>,
    meeting: <><circle cx="8" cy="8" r="3"/><circle cx="17" cy="9" r="2"/><path d="M2 20c0-4 2-6 6-6s6 2 6 6M14 15c4 0 6 2 6 5"/></>,
    plus: <path d="M12 5v14M5 12h14"/>,
    youtube: <><rect x="2" y="5" width="20" height="14" rx="4"/><path d="m10 9 5 3-5 3Z"/></>,
    upload: <><path d="M12 16V3m0 0L7 8m5-5 5 5"/><path d="M4 15v5h16v-5"/></>,
    mic: <><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3M9 21h6"/></>,
    pause: <><path d="M9 6v12M15 6v12"/></>,
    stop: <rect x="7" y="7" width="10" height="10" rx="1"/>,
    trash: <><path d="M4 7h16M9 7V4h6v3M7 7l1 14h8l1-14M10 11v6M14 11v6"/></>,
    edit: <><path d="M4 20h4L19 9l-4-4L4 16Z"/><path d="m13.5 6.5 4 4"/></>,
    play: <path d="m8 5 11 7-11 7Z"/>,
    clock: <><circle cx="12" cy="12" r="9"/><path d="M12 7v6l4 2"/></>,
    chevron: <path d="m9 18 6-6-6-6"/>,
    back: <><path d="m15 18-6-6 6-6"/><path d="M9 12h11"/></>,
    search: <><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></>,
    spark: <path d="m12 2 1.7 5.3L19 9l-5.3 1.7L12 16l-1.7-5.3L5 9l5.3-1.7ZM19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8Z"/>,
    check: <path d="m5 12 4 4L19 6"/>,
    alert: <><path d="M12 3 2.5 20h19Z"/><path d="M12 9v4m0 3v.01"/></>,
    transcript: <><path d="M5 4h14v16H5z"/><path d="M8 8h8M8 12h8M8 16h5"/></>,
    quiz: <><circle cx="12" cy="12" r="9"/><path d="M9.7 9a2.4 2.4 0 1 1 3.7 2c-1 .6-1.4 1-1.4 2M12 17h.01"/></>,
    chat: <><path d="M4 5h16v11H9l-5 4Z"/><path d="M8 9h8M8 12h5"/></>,
    more: <><circle cx="5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/></>,
    logout: <><path d="M10 4H4v16h6M14 8l4 4-4 4M8 12h10"/></>,
  }
  return <svg className="icon" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{paths[name]}</svg>
}

export default function App() {
  const [session, setSession] = useState(getSession)
  const [notice, setNotice] = useState(null)

  function signedIn(next) { saveSession(next); setSession(next) }
  function signOut() { saveSession(null); setSession(null) }
  function toast(message, type = 'info') {
    setNotice({ message, type }); window.setTimeout(() => setNotice(null), 4200)
  }

  return <>
    {session ? <Workspace session={session} onSignOut={signOut} toast={toast} />
      : <Welcome onSession={signedIn} toast={toast} />}
    {notice && <div className={cn('toast', notice.type)} role="status">{notice.message}</div>}
  </>
}

function Welcome({ onSession, toast }) {
  const resetToken = new URLSearchParams(location.search).get('reset') || ''
  const [mode, setMode] = useState(resetToken ? 'reset-confirm' : 'login')
  const [busy, setBusy] = useState(false)
  const [form, setForm] = useState({ name: '', email: '', password: '' })

  async function submit(event) {
    event.preventDefault(); setBusy(true)
    try {
      if (mode === 'reset-request') {
        const result = await api('/auth/password-reset', { method:'POST', body:JSON.stringify({ email:form.email }) })
        toast(result.message); setMode('login'); return
      }
      if (mode === 'reset-confirm') {
        const result = await api('/auth/password-reset/confirm', { method:'POST', body:JSON.stringify({ token:resetToken, password:form.password }) })
        toast(result.message); history.replaceState({}, '', location.pathname); setMode('login'); return
      }
      const session = await api(`/auth/${mode}`, { method: 'POST', body: JSON.stringify(form) })
      onSession(session)
    } catch (error) { toast(error.message, 'error') }
    finally { setBusy(false) }
  }
  return <main className="welcome-page">
    <div className="mesh" />
    <nav className="marketing-nav shell">
      <Logo />
      <div className="marketing-links"><a href="#how">How it works</a><a href="#modules">Modules</a></div>
      <button className="text-button" onClick={() => setMode('login')}>Sign in</button>
    </nav>
    <section className="hero shell">
      <div className="hero-copy">
        <span className="eyebrow"><Icon name="spark" size={14}/> Your recordings, finally useful</span>
        <h1>Turn every lecture into knowledge that stays.</h1>
        <p>UniSync turns lectures into timestamped notes, flashcards, and quizzes. Meetings become clear summaries and next steps—in English or Myanmar.</p>
        <div className="trust-row"><span><Icon name="check"/> Timestamped notes</span><span><Icon name="check"/> Offline study</span><span><Icon name="check"/> Self-hosted</span></div>
      </div>
      <form className="auth-card" onSubmit={submit}>
        <div><span className="pill-tag">{mode === 'login' ? 'WELCOME BACK' : mode === 'register' ? 'GET STARTED' : 'ACCOUNT RECOVERY'}</span><h2>{mode === 'login' ? 'Continue learning' : mode === 'register' ? 'Create your library' : mode === 'reset-request' ? 'Reset your password' : 'Choose a new password'}</h2><p>{mode === 'login' ? 'Your study material is waiting.' : mode === 'register' ? 'Start with a lecture link or recording.' : 'Use a secure password with at least eight characters.'}</p></div>
        {mode === 'register' && <label>Name <input value={form.name} onChange={e => setForm({ ...form, name: e.target.value })} placeholder="Your name" autoComplete="name" /></label>}
        {mode !== 'reset-confirm' && <label>Email <input type="email" value={form.email} onChange={e => setForm({ ...form, email: e.target.value })} placeholder="you@example.com" autoComplete="email" required /></label>}
        {mode !== 'reset-request' && <label>Password <input type="password" value={form.password} onChange={e => setForm({ ...form, password: e.target.value })} placeholder="At least 8 characters" autoComplete={mode === 'login' ? 'current-password' : 'new-password'} required minLength="8" /></label>}
        <button className="button primary wide" disabled={busy}>{busy ? 'One moment…' : mode === 'login' ? 'Sign in' : mode === 'register' ? 'Create account' : mode === 'reset-request' ? 'Send reset link' : 'Update password'}</button>
        {mode === 'login' && <button type="button" className="switch-auth" onClick={() => setMode('reset-request')}>Forgot your password?</button>}
        <button type="button" className="switch-auth" onClick={() => setMode(mode === 'login' ? 'register' : 'login')}>{mode === 'login' ? 'New here? Create an account' : 'Back to sign in'}</button>
      </form>
    </section>
    <section id="how" className="feature-band shell">
      <div><span className="step-number">01</span><Icon name="upload"/><h3>Add the source</h3><p>Paste a lecture link or upload audio and video.</p></div>
      <div><span className="step-number">02</span><Icon name="spark"/><h3>UniSync structures it</h3><p>Get a clean transcript and honest, useful artifacts.</p></div>
      <div><span className="step-number">03</span><Icon name="cards"/><h3>Learn with context</h3><p>Study, then jump back to the exact moment anytime.</p></div>
    </section>
  </main>
}

function Workspace({ session, onSignOut, toast }) {
  const [view, setView] = useState(() => {
    const source = Number(new URLSearchParams(location.search).get('source'))
    return source ? { name: 'source', id: source } : { name: 'library' }
  })
  const [sources, setSources] = useState([])
  const [user, setUser] = useState(session.user)
  const [loading, setLoading] = useState(true)
  const [mobileNav, setMobileNav] = useState(false)
  const [online, setOnline] = useState(navigator.onLine)
  const [installPrompt, setInstallPrompt] = useState(null)

  async function load() {
    try {
      const [sourceData, me] = await Promise.all([api('/sources'), api('/me')])
      setSources(sourceData.sources); setUser(me)
    } catch (error) { toast(error.message, 'error') }
    finally { setLoading(false) }
  }
  useEffect(() => { load() }, [])
  useEffect(() => {
    const updateOnline = () => setOnline(navigator.onLine)
    const captureInstall = event => { event.preventDefault(); setInstallPrompt(event) }
    window.addEventListener('online', updateOnline); window.addEventListener('offline', updateOnline)
    window.addEventListener('beforeinstallprompt', captureInstall)
    return () => { window.removeEventListener('online', updateOnline); window.removeEventListener('offline', updateOnline); window.removeEventListener('beforeinstallprompt', captureInstall) }
  }, [])

  function navigate(name, id, ts, tab, returnTo) { setView({ name, id, ts, tab, returnTo }); setMobileNav(false) }
  async function changeLocale(locale) {
    try { setUser(await api('/me', { method: 'PATCH', body: JSON.stringify({ locale }) })) }
    catch (error) { toast(error.message, 'error') }
  }

  return <div className="app-shell">
    <header className="app-header">
      <button className="logo-button" onClick={() => navigate('library')}><Logo /></button>
      <nav className={cn('app-nav', mobileNav && 'open')}>
        <NavButton active={view.name === 'library'} icon="book" onClick={() => navigate('library')}>Library</NavButton>
        <NavButton active={view.name === 'collections'} icon="quiz" onClick={() => navigate('collections')}>Study sets</NavButton>
        <NavButton active={view.name === 'progress'} icon="progress" onClick={() => navigate('progress')}>Progress</NavButton>
        <NavButton active={view.name === 'plans'} icon="clock" onClick={() => navigate('plans')}>Study plan</NavButton>
        <NavButton active={view.name === 'search'} icon="search" onClick={() => navigate('search')}>Search</NavButton>
        <NavButton active={view.name === 'review'} icon="cards" onClick={() => navigate('review')}>Review</NavButton>
        <NavButton active={view.name === 'meetings'} icon="meeting" onClick={() => navigate('meetings')}>Meetings</NavButton>
        <button className="mobile-sign-out" onClick={onSignOut}><Icon name="logout"/>Log out</button>
      </nav>
      <div className="header-actions">
        {!online && <span className="offline-chip">Offline</span>}
        {installPrompt && sources.filter(source => source.state === 'ready').length >= 2 && <button className="install-button" onClick={async () => { await installPrompt.prompt(); setInstallPrompt(null) }}>Install app</button>}
        {sources.some(source => source.state === 'ready') && <PushButton toast={toast}/>} 
        <div className="usage-chip"><span>{Math.round(user.minutes_remaining)}</span> min left</div>
        <div className="avatar" title={user.name}>{user.name?.slice(0, 1).toUpperCase()}</div>
        <button className="icon-button" onClick={onSignOut} title="Sign out"><Icon name="logout"/></button>
        <button className="mobile-menu" aria-label="Open navigation" onClick={() => setMobileNav(!mobileNav)}><Icon name="more"/></button>
      </div>
    </header>
    <main className="workspace">
      {view.name === 'source' && <SourceView id={view.id} initialMs={view.ts} initialTab={view.tab} locale={user.locale} onLocaleChange={changeLocale} onBack={() => { navigate(view.returnTo || 'library'); load() }} backLabel={view.returnTo === 'collections' ? 'Back to study sets' : view.returnTo === 'plans' ? 'Back to study plan' : 'Back to library'} onSource={sourceId => navigate('source', sourceId)} onCollections={() => navigate('collections')} toast={toast} />}
      {view.name === 'collections' && <CollectionsView toast={toast} onStudy={(id, tab) => navigate('source', id, undefined, tab, 'collections')} />}
      {view.name === 'progress' && <ProgressView toast={toast} onSource={id => navigate('source', id)} />}
      {view.name === 'plans' && <StudyPlans sources={sources.filter(source => source.kind === 'lecture' && source.state === 'ready')} toast={toast} onSource={(id, tab) => navigate('source', id, undefined, tab, 'plans')} onReview={() => navigate('review')} />}
      {view.name === 'search' && <SearchView toast={toast} onSource={(id, ts) => navigate('source', id, ts)} />}
      {view.name === 'review' && <ReviewView locale={user.locale} toast={toast} onSource={id => navigate('source', id)} onCollections={() => navigate('collections')} />}
      {view.name === 'meetings' && <Library user={user} sources={sources.filter(s => s.kind === 'meeting')} loading={loading} title="Meeting notes" subtitle="Decisions, actions, and open questions—all tied to the recording." onOpen={id => navigate('source', id)} onCreated={id => navigate('source', id)} toast={toast} defaultKind="meeting" reload={load} />}
      {view.name === 'library' && <Library user={user} sources={sources} loading={loading} onOpen={id => navigate('source', id)} onCreated={id => navigate('source', id)} toast={toast} reload={load} />}
    </main>
  </div>
}

function Logo() { return <span className="logo"><span className="logo-mark">U<span /></span><span>UniSync</span></span> }
function NavButton({ active, icon, children, onClick }) { return <button className={active ? 'active' : ''} onClick={onClick}><Icon name={icon}/>{children}</button> }

function PushButton({ toast }) {
  const [enabled, setEnabled] = useState(Notification.permission === 'granted')
  async function enable() {
    try {
      const config = await api('/push/config')
      if (!config.configured) { toast('Web Push needs VAPID keys configured on the server.'); return }
      if (await Notification.requestPermission() !== 'granted') { toast('Notifications were not enabled.'); return }
      const registration = await navigator.serviceWorker.ready
      const subscription = await registration.pushManager.subscribe({ userVisibleOnly:true, applicationServerKey:urlBase64(config.public_key) })
      await api('/push/subscriptions', { method:'POST', body:JSON.stringify(subscription) })
      setEnabled(true); toast('Ready and review notifications are enabled.')
    } catch (error) { toast(error.message, 'error') }
  }
  if (!('Notification' in window) || !('serviceWorker' in navigator)) return null
  return <button className="icon-button" title={enabled ? 'Notifications enabled' : 'Enable notifications'} onClick={enable}><Icon name={enabled ? 'check' : 'alert'}/></button>
}

function urlBase64(value) {
  const padding = '='.repeat((4 - value.length % 4) % 4)
  const binary = atob((value + padding).replace(/-/g, '+').replace(/_/g, '/'))
  return Uint8Array.from(binary, char => char.charCodeAt(0))
}

function Library({ user, sources, loading, onOpen, onCreated, toast, reload, title, subtitle, defaultKind = 'lecture' }) {
  const [filter, setFilter] = useState('all')
  const [query, setQuery] = useState('')
  const shown = useMemo(() => sources.filter(source =>
    (filter === 'all' || source.kind === filter) && source.title.toLowerCase().includes(query.toLowerCase())
  ), [sources, filter, query])

  return <>
    <section className="page-heading">
      <div><span className="eyebrow subtle">UNIFIED KNOWLEDGE LIBRARY</span><h1>{title || `Good ${greeting()}, ${user.name?.split(' ')[0] || 'there'}.`}</h1><p>{subtitle || 'What would you like to learn from today?'}</p></div>
      <UsageRing used={user.minutes_used} total={user.minutes_quota}/>
    </section>
    <Capture kind={defaultKind} user={user} onCreated={onCreated} toast={toast}/>
    <section className="library-section">
      <div className="section-toolbar">
        <div><h2>{title ? 'All meetings' : 'Your sources'}</h2><p>{sources.length} recordings in your library</p></div>
        <div className="toolbar-actions">
          <label className="search-box"><Icon name="search"/><input aria-label="Search library" placeholder="Search" value={query} onChange={e => setQuery(e.target.value)}/></label>
          {!title && <div className="segmented"><button className={filter === 'all' ? 'active' : ''} onClick={() => setFilter('all')}>All</button><button className={filter === 'lecture' ? 'active' : ''} onClick={() => setFilter('lecture')}>Learn</button><button className={filter === 'meeting' ? 'active' : ''} onClick={() => setFilter('meeting')}>Meetings</button></div>}
        </div>
      </div>
      {loading ? <div className="source-grid">{[1,2,3].map(x => <div className="source-card skeleton" key={x}/>)}</div>
        : shown.length ? <div className="source-grid">{shown.map(source => <SourceCard key={source.id} source={source} onClick={() => onOpen(source.id)}/>)}</div>
        : <div className="empty-state"><Icon name="book" size={28}/><h3>No sources here yet</h3><p>{title ? 'Upload or record a meeting above. UniSync will build the meeting notes.' : 'Add a lecture link or recording above. UniSync will build the study material.'}</p></div>}
    </section>
  </>
}

function Capture({ onCreated, toast, kind, user }) {
  const [mode, setMode] = useState(() => kind === 'lecture' ? 'youtube' : 'upload')
  const [url, setUrl] = useState('')
  const [busy, setBusy] = useState(false)
  const [uploadPct, setUploadPct] = useState(0)
  const fileRef = useRef()

  useEffect(() => { setMode(kind === 'lecture' ? 'youtube' : 'upload') }, [kind])
  useEffect(() => {
    const receive = event => { setMode('upload'); upload(event.detail) }
    window.addEventListener('unisyn-file', receive)
    return () => window.removeEventListener('unisyn-file', receive)
  })

  async function submitUrl(event) {
    event.preventDefault(); if (!url.trim() || kind !== 'lecture') return
    setBusy(true)
    try {
      const result = await api('/sources/youtube', {
        method: 'POST', body: JSON.stringify({ url, kind: 'lecture' }),
      })
      onCreated(result.source_id)
    } catch (error) { toast(error.message, 'error') }
    finally { setBusy(false) }
  }

  async function upload(file, title = '') {
    if (!file) return
    const duration = await browserDuration(file)
    if (duration && duration / 60 > user.minutes_remaining && !window.confirm(`This recording is about ${Math.ceil(duration / 60)} minutes, but you have ${Math.round(user.minutes_remaining)} transcription minutes left. Continue only if captions or deduplication may apply.`)) return
    setBusy(true)
    setUploadPct(0)
    try {
      let result
      if (file.size >= 8 * 1024 * 1024) {
        result = await resumableUpload(file, { kind, title }, setUploadPct)
      } else {
        const body = new FormData(); body.append('file', file); body.append('kind', kind)
        if (title) body.append('title', title)
        result = await api('/sources/upload', { method: 'POST', body })
      }
      onCreated(result.source_id)
    }
    catch (error) { toast(error.message, 'error') }
    finally { setBusy(false); setUploadPct(0); if (fileRef.current) fileRef.current.value = '' }
  }

  return <section className="capture-card">
    <div className="capture-tabs">{kind === 'lecture' && <button className={mode === 'youtube' ? 'active' : ''} onClick={() => setMode('youtube')}><Icon name="youtube"/> YouTube lecture</button>}<button className={mode === 'upload' ? 'active' : ''} onClick={() => setMode('upload')}><Icon name="upload"/> {kind === 'meeting' ? 'Upload Meeting Recording' : 'Upload Lecture Recording'}</button>{kind === 'meeting' && <button className={mode === 'record' ? 'active' : ''} onClick={() => setMode('record')}><Icon name="mic"/> Record live</button>}</div>
    {mode === 'youtube' && kind === 'lecture' ? <form className="capture-form" onSubmit={submitUrl}>
      <div className="main-input"><Icon name="youtube"/><input type="url" required aria-label="YouTube lecture URL" value={url} onChange={event => setUrl(event.target.value)} placeholder="Paste a YouTube lecture link…"/><button className="button primary" disabled={busy}>{busy ? 'Adding…' : 'Add lecture'} <Icon name="chevron"/></button></div>
    </form> : mode === 'upload' ? <>
      <div className="upload-zone" onClick={() => !busy && fileRef.current?.click()} onDragOver={e => e.preventDefault()} onDrop={e => { e.preventDefault(); upload(e.dataTransfer.files[0]) }}>
        <input ref={fileRef} type="file" accept="audio/*,video/*" hidden onChange={e => upload(e.target.files[0])}/><span className="upload-icon"><Icon name="upload" size={24}/></span><div><strong>{busy ? 'Preparing your recording…' : 'Choose a file or drop it here'}</strong><p>Audio or video · large files upload in resumable chunks</p></div>
      </div>
      {busy && uploadPct > 0 && <div className="upload-progress"><span style={{ width:`${uploadPct}%` }}/><small>{uploadPct}% · safe to resume if the connection drops</small></div>}
    </> : <LiveRecorder onUpload={upload} busy={busy} toast={toast}/>} 
    {mode === 'record' && <div className="capture-note"><Icon name="spark" size={15}/><span>Your recording stays in this browser until you select <strong>Process meeting</strong>.</span></div>}
  </section>
}

function LiveRecorder({ onUpload, busy, toast }) {
  const [state, setState] = useState('idle')
  const [elapsed, setElapsed] = useState(0)
  const [preview, setPreview] = useState(null)
  const [title, setTitle] = useState(() => `Meeting · ${new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }).format(new Date())}`)
  const recorderRef = useRef(null)
  const streamRef = useRef(null)
  const chunksRef = useRef([])
  const canvasRef = useRef(null)
  const audioContextRef = useRef(null)
  const animationRef = useRef(null)
  const startedAtRef = useRef(0)
  const pausedAtRef = useRef(0)
  const pausedTotalRef = useRef(0)

  useEffect(() => {
    if (!['recording', 'paused'].includes(state)) return
    const tick = () => {
      const end = state === 'paused' ? pausedAtRef.current : Date.now()
      setElapsed(Math.max(0, end - startedAtRef.current - pausedTotalRef.current))
    }
    tick(); const timer = window.setInterval(tick, 250)
    return () => window.clearInterval(timer)
  }, [state])

  useEffect(() => () => {
    if (preview?.url) URL.revokeObjectURL(preview.url)
    if (recorderRef.current?.state && recorderRef.current.state !== 'inactive') recorderRef.current.stop()
    releaseStream()
  }, [preview?.url])

  function releaseStream() {
    if (animationRef.current) cancelAnimationFrame(animationRef.current)
    animationRef.current = null
    streamRef.current?.getTracks().forEach(track => track.stop())
    streamRef.current = null
    audioContextRef.current?.close().catch(() => {})
    audioContextRef.current = null
  }

  function recordingMime() {
    const candidates = ['audio/webm;codecs=opus', 'audio/mp4;codecs=mp4a.40.2', 'audio/ogg;codecs=opus', 'audio/webm']
    return candidates.find(type => window.MediaRecorder?.isTypeSupported(type)) || ''
  }

  async function start() {
    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
      toast('Live recording is not supported in this browser. Upload a recording instead.', 'error')
      return
    }
    discard()
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
        video: false,
      })
      streamRef.current = stream
      chunksRef.current = []
      const mimeType = recordingMime()
      const recorder = new MediaRecorder(stream, mimeType ? { mimeType, audioBitsPerSecond: 96000 } : undefined)
      recorderRef.current = recorder
      recorder.ondataavailable = event => { if (event.data.size) chunksRef.current.push(event.data) }
      recorder.onstop = () => {
        const blob = new Blob(chunksRef.current, { type: recorder.mimeType || 'audio/webm' })
        const url = URL.createObjectURL(blob)
        const extension = blob.type.includes('mp4') ? 'm4a' : blob.type.includes('ogg') ? 'ogg' : 'webm'
        const file = new File([blob], `meeting-${Date.now()}.${extension}`, { type: blob.type })
        const endedAt = pausedAtRef.current || Date.now()
        const durationMs = Math.max(0, endedAt - startedAtRef.current - pausedTotalRef.current)
        setPreview({ blob, file, url, durationMs })
        setState('preview')
        releaseStream()
      }
      startedAtRef.current = Date.now(); pausedAtRef.current = 0; pausedTotalRef.current = 0
      setElapsed(0); setState('recording')
      drawMeter(stream)
      recorder.start(1000)
    } catch (error) {
      releaseStream()
      const message = error?.name === 'NotAllowedError'
        ? 'Microphone access was blocked. Allow microphone access, then try again.'
        : 'The microphone could not be started. Check that another app is not using it.'
      toast(message, 'error')
    }
  }

  function drawMeter(stream) {
    const AudioContext = window.AudioContext || window.webkitAudioContext
    if (!AudioContext) return
    const context = new AudioContext()
    const analyser = context.createAnalyser(); analyser.fftSize = 128; analyser.smoothingTimeConstant = .78
    context.createMediaStreamSource(stream).connect(analyser)
    audioContextRef.current = context
    const values = new Uint8Array(analyser.frequencyBinCount)
    const frame = () => {
      const canvas = canvasRef.current
      if (!canvas) return
      const width = Math.max(1, canvas.clientWidth), height = Math.max(1, canvas.clientHeight), ratio = window.devicePixelRatio || 1
      if (canvas.width !== width * ratio || canvas.height !== height * ratio) { canvas.width = width * ratio; canvas.height = height * ratio }
      const ctx = canvas.getContext('2d'); ctx.setTransform(ratio, 0, 0, ratio, 0, 0); ctx.clearRect(0, 0, width, height)
      analyser.getByteFrequencyData(values)
      const bars = 36, gap = 4, barWidth = Math.max(2, (width - gap * (bars - 1)) / bars)
      for (let i = 0; i < bars; i++) {
        const value = values[Math.floor(i / bars * values.length)] / 255
        const barHeight = Math.max(4, value * height * .9)
        ctx.fillStyle = i < bars * .72 ? '#665efd' : '#ea2261'
        ctx.beginPath(); ctx.roundRect(i * (barWidth + gap), (height - barHeight) / 2, barWidth, barHeight, barWidth / 2); ctx.fill()
      }
      animationRef.current = requestAnimationFrame(frame)
    }
    frame()
  }

  function pauseOrResume() {
    const recorder = recorderRef.current
    if (!recorder) return
    if (recorder.state === 'recording') {
      recorder.pause(); pausedAtRef.current = Date.now(); setState('paused')
    } else if (recorder.state === 'paused') {
      pausedTotalRef.current += Date.now() - pausedAtRef.current; pausedAtRef.current = 0
      recorder.resume(); setState('recording')
    }
  }

  function stop() {
    const recorder = recorderRef.current
    if (recorder?.state && recorder.state !== 'inactive') recorder.stop()
  }

  function discard() {
    if (preview?.url) URL.revokeObjectURL(preview.url)
    setPreview(null); setElapsed(0); setState('idle'); chunksRef.current = []
  }

  return <div className="live-recorder">
    {state === 'idle' && <div className="record-intro"><span className="record-orb"><Icon name="mic" size={25}/></span><div><h3>Record this meeting</h3><p>Use your microphone to capture the room. You can listen before anything is uploaded.</p></div><button className="button primary" onClick={start}><span className="record-dot"/> Start recording</button></div>}
    {['recording', 'paused'].includes(state) && <div className="record-active">
      <div className="record-status"><span className={cn('record-dot', state === 'paused' && 'paused')}/><strong>{state === 'paused' ? 'Paused' : 'Recording live'}</strong><time>{formatTime(elapsed)}</time></div>
      <canvas ref={canvasRef} className="audio-meter" aria-label="Live microphone level"/>
      <div className="record-controls"><button className="button secondary" onClick={pauseOrResume}><Icon name={state === 'paused' ? 'play' : 'pause'}/>{state === 'paused' ? 'Resume' : 'Pause'}</button><button className="button stop-button" onClick={stop}><Icon name="stop"/> Stop and preview</button></div>
      <p className="record-help">Keep this tab open while recording. UniSync is not uploading yet.</p>
    </div>}
    {state === 'preview' && preview && <div className="record-preview">
      <div className="preview-heading"><span className="preview-check"><Icon name="check"/></span><div><h3>Recording ready</h3><p>{formatTime(preview.durationMs)} · {(preview.blob.size / 1024 / 1024).toFixed(1)} MB · Listen before processing</p></div></div>
      <label>Meeting title<input value={title} maxLength="500" onChange={event => setTitle(event.target.value)}/></label>
      <audio controls src={preview.url}/>
      <div className="preview-actions"><button className="button ghost-danger" onClick={discard}><Icon name="trash"/> Discard</button><button className="button primary" disabled={busy || !title.trim()} onClick={() => onUpload(preview.file, title.trim())}>{busy ? 'Uploading…' : 'Process meeting'} <Icon name="chevron"/></button></div>
    </div>}
  </div>
}

function SourceCard({ source, onClick }) {
  const progress = !['ready', 'error'].includes(source.state)
  return <button className="source-card" onClick={onClick}>
    <div className={cn('source-visual', source.kind)} style={source.thumbnail ? { backgroundImage: `linear-gradient(180deg,transparent,rgba(13,37,61,.78)),url(${source.thumbnail})` } : {}}>
      <span className="source-type">{source.kind === 'meeting' ? <><Icon name="meeting"/> Meeting</> : <><Icon name="book"/> Lecture</>}</span>
      <span className="duration">{formatDuration(source.duration_s)}</span>
      {!source.thumbnail && <div className="visual-glyph">{source.kind === 'meeting' ? 'MEET' : 'LEARN'}</div>}
    </div>
    <div className="source-body"><div className="source-title"><h3>{source.title}</h3><Icon name="chevron"/></div><p>{source.summary || (progress ? `Currently ${source.stage}…` : source.error)}</p><div className="source-meta"><span>{formatDate(source.created_at)}</span><i/><span>{source.kind === 'meeting' ? `${source.action_count} actions` : `${source.card_count} cards`}</span><i/><span className={cn('state', source.state)}>{source.state}</span></div>{progress && <div className="progress"><span style={{ width: `${source.pct}%` }}/></div>}</div>
  </button>
}

function UsageRing({ used, total }) {
  const pct = Math.min(100, Math.round(used / total * 100))
  return <div className="usage-ring"><div style={{ '--progress': `${pct * 3.6}deg` }}><span>{Math.round(total - used)}</span><small>minutes left</small></div><p><strong>{pct}%</strong> used this month</p></div>
}

function DeleteSourceButton({ source, onDeleted, toast }) {
  const [deleting, setDeleting] = useState(false)
  async function remove() {
    const confirmed = window.confirm(`Permanently delete “${source.title}”?\n\nThis removes the recording, transcript, summary, and all generated content. This cannot be undone.`)
    if (!confirmed) return
    setDeleting(true)
    try {
      await api(`/sources/${source.id}`, { method: 'DELETE' })
      toast('Source and all its content deleted.')
      onDeleted()
    } catch (error) {
      toast(error.message, 'error')
      setDeleting(false)
    }
  }
  return <button type="button" className="delete-source" disabled={deleting} onClick={remove}><Icon name="trash"/>{deleting ? 'Deleting…' : 'Delete source'}</button>
}

function isMyanmarLanguage(lang) {
  return ['my', 'mya', 'bur', 'mm'].includes((lang || '').toLowerCase().replace('_', '-').split('-')[0])
}

let youtubeApiPromise

function loadYouTubeApi() {
  if (window.YT?.Player) return Promise.resolve(window.YT)
  if (youtubeApiPromise) return youtubeApiPromise

  youtubeApiPromise = new Promise((resolve, reject) => {
    const previousReady = window.onYouTubeIframeAPIReady
    window.onYouTubeIframeAPIReady = () => {
      try { previousReady?.() }
      finally {
        if (window.YT?.Player) resolve(window.YT)
        else reject(new Error('YouTube player API did not initialize.'))
      }
    }

    let script = document.querySelector('script[src="https://www.youtube.com/iframe_api"]')
    if (!script) {
      script = document.createElement('script')
      script.src = 'https://www.youtube.com/iframe_api'
      script.async = true
      document.head.appendChild(script)
    }
    script.addEventListener('error', () => {
      youtubeApiPromise = undefined
      reject(new Error('YouTube player could not be loaded.'))
    }, { once: true })
  })
  return youtubeApiPromise
}

function YouTubePlayer({ videoId, onPlayerChange, onTime, onError }) {
  const mountRef = useRef(null)
  const callbacksRef = useRef({ onPlayerChange, onTime, onError })
  const [status, setStatus] = useState('loading')
  callbacksRef.current = { onPlayerChange, onTime, onError }

  useEffect(() => {
    let cancelled = false
    let player
    let positionTimer
    setStatus('loading')

    loadYouTubeApi().then(YT => {
      if (cancelled || !mountRef.current) return
      player = new YT.Player(mountRef.current, {
        width: '100%',
        height: '100%',
        videoId,
        playerVars: {
          playsinline: 1,
          rel: 0,
          origin: window.location.origin,
        },
        events: {
          onReady: event => {
            if (cancelled) return
            setStatus('ready')
            callbacksRef.current.onPlayerChange(event.target)
            positionTimer = window.setInterval(() => {
              const seconds = event.target.getCurrentTime?.()
              if (Number.isFinite(seconds)) callbacksRef.current.onTime(seconds * 1000)
            }, 1000)
          },
          onError: event => {
            if (cancelled) return
            setStatus('error')
            callbacksRef.current.onError(event.data)
          },
        },
      })
    }).catch(() => {
      if (cancelled) return
      setStatus('error')
      callbacksRef.current.onError(null)
    })

    return () => {
      cancelled = true
      window.clearInterval(positionTimer)
      callbacksRef.current.onPlayerChange(null)
      player?.destroy?.()
    }
  }, [videoId])

  return <div className="youtube-player-frame">
    <div ref={mountRef}/>
    {status === 'loading' && <div className="youtube-player-status"><span className="youtube-loader"/>Loading YouTube player…</div>}
    {status === 'error' && <div className="youtube-player-status error"><Icon name="alert" size={26}/><strong>This video cannot play here</strong><span>The owner may have disabled embedding, or YouTube may require you to watch it directly.</span><a className="button secondary compact" href={`https://www.youtube.com/watch?v=${videoId}`} target="_blank" rel="noreferrer">Open on YouTube</a></div>}
  </div>
}

function SourceView({ id, initialMs, initialTab, locale, onLocaleChange, onBack, backLabel = 'Back to library', onSource, onCollections, toast }) {
  const [source, setSource] = useState(null)
  const [tab, setTab] = useState(initialTab || 'overview')
  const [activeMs, setActiveMs] = useState(0)
  const [bilingual, setBilingual] = useState(false)
  const [translating, setTranslating] = useState(false)
  const [speed, setSpeed] = useState(1)
  const [chatOpen, setChatOpen] = useState(false)
  const mediaRef = useRef()
  const youtubePlayerRef = useRef(null)
  const pendingSeekMs = useRef(null)
  const autoTranslationTried = useRef(false)
  async function load(includeTranslation = bilingual) {
    try {
      const next = includeTranslation
        ? await api(`/sources/${id}/translate?lang=my`, { method: 'POST' })
        : await api(`/sources/${id}`)
      setSource(next)
    }
    catch (error) { toast(error.message, 'error') }
  }
  useEffect(() => { setBilingual(false); setChatOpen(false); setTab(initialTab === 'chat' ? 'overview' : initialTab || 'overview'); autoTranslationTried.current = false; load(false) }, [id, initialTab])
  useEffect(() => {
    if (source?.state === 'ready' && initialMs != null) {
      setActiveMs(initialMs)
      pendingSeekMs.current = initialMs
      if (youtubePlayerRef.current) youtubePlayerRef.current.seekTo(Math.max(0, initialMs / 1000 - 3), true)
      else if (mediaRef.current) mediaRef.current.currentTime = Math.max(0, initialMs / 1000 - 3)
    }
  }, [source?.id, source?.state, initialMs])
  useEffect(() => {
    function keys(event) {
      if (/INPUT|TEXTAREA|SELECT/.test(event.target.tagName)) return
      const youtube = youtubePlayerRef.current
      const media = mediaRef.current
      if (!youtube && !media) return
      if (event.code === 'Space') {
        event.preventDefault()
        if (youtube) youtube.getPlayerState?.() === 1 ? youtube.pauseVideo() : youtube.playVideo()
        else media.paused ? media.play() : media.pause()
      }
      if (event.key === 'ArrowLeft') {
        if (youtube) youtube.seekTo(Math.max(0, youtube.getCurrentTime() - 10), true)
        else media.currentTime = Math.max(0, media.currentTime - 10)
      }
      if (event.key === 'ArrowRight') {
        if (youtube) youtube.seekTo(youtube.getCurrentTime() + 10, true)
        else media.currentTime += 10
      }
      if (event.key === 'ArrowUp') { event.preventDefault(); setSpeed(value => Math.min(2, value + .25)) }
      if (event.key === 'ArrowDown') { event.preventDefault(); setSpeed(value => Math.max(.5, value - .25)) }
    }
    window.addEventListener('keydown', keys); return () => window.removeEventListener('keydown', keys)
  }, [source?.id])
  useEffect(() => {
    if (mediaRef.current) mediaRef.current.playbackRate = speed
    youtubePlayerRef.current?.setPlaybackRate?.(speed)
  }, [speed, source?.id])
  useEffect(() => {
    if (!source || ['ready', 'error'].includes(source.state)) return
    const timer = setInterval(load, 2200); return () => clearInterval(timer)
  }, [source?.state, id])
  useEffect(() => {
    if (!source || source.state !== 'ready' || locale !== 'my' || bilingual || translating || isMyanmarLanguage(source.lang) || autoTranslationTried.current) return
    autoTranslationTried.current = true
    enableBilingual()
  }, [source?.id, source?.state, source?.lang, locale, bilingual, translating])
  function jump(ms) {
    setActiveMs(ms)
    pendingSeekMs.current = ms
    if (youtubePlayerRef.current) {
      youtubePlayerRef.current.seekTo(Math.max(0, ms / 1000 - 3), true)
      youtubePlayerRef.current.playVideo()
    }
    else if (mediaRef.current) { mediaRef.current.currentTime = Math.max(0, ms / 1000 - 3); mediaRef.current.play().catch(() => {}) }
    else if (source?.youtube_video_id) toast('The YouTube player is still loading. Your timestamp will open when it is ready.')
    else toast(`Timestamp ${formatTime(ms)} — playback is unavailable because this demo source has no stored media.`)
  }
  function trackMedia(event) {
    const ms = event.currentTarget.currentTime * 1000
    setActiveMs(ms); localStorage.setItem(`unisyn.position.${id}`, String(ms))
  }
  function restoreMedia(event) {
    const saved = Number(localStorage.getItem(`unisyn.position.${id}`) || 0)
    const target = initialMs != null ? initialMs : saved
    if (target > 0 && target / 1000 < event.currentTarget.duration - 2) event.currentTarget.currentTime = Math.max(0, target / 1000 - (initialMs != null ? 3 : 0))
    event.currentTarget.playbackRate = speed
  }
  function trackYouTube(ms) {
    setActiveMs(ms)
    localStorage.setItem(`unisyn.position.${id}`, String(ms))
  }
  function setYouTubePlayer(player) {
    youtubePlayerRef.current = player
    if (!player) return
    const saved = Number(localStorage.getItem(`unisyn.position.${id}`) || 0)
    const requested = pendingSeekMs.current ?? (initialMs != null ? initialMs : saved)
    if (requested > 0) player.seekTo(Math.max(0, requested / 1000 - (initialMs != null || pendingSeekMs.current != null ? 3 : 0)), true)
    player.setPlaybackRate?.(speed)
    pendingSeekMs.current = null
  }
  async function enableBilingual() {
    setTranslating(true)
    try {
      const translated = await api(`/sources/${id}/translate?lang=my`, { method: 'POST' })
      setSource(translated)
      setBilingual(true)
      if (locale !== 'my') await onLocaleChange('my')
    } catch (error) { toast(error.message, 'error') }
    finally { setTranslating(false) }
  }
  async function toggleBilingual() {
    if (bilingual) {
      setBilingual(false)
      await onLocaleChange('en')
      return
    }
    await enableBilingual()
  }
  if (!source) return <div className="detail-loading"><span/><span/><span/></div>
  if (source.state !== 'ready') return <Processing source={source} onBack={onBack} onRetry={load} toast={toast}/>
  const tabs = source.kind === 'meeting'
    ? [['overview','Overview'],['transcript','Transcript'],['actions','Actions & decisions']]
    : [['overview','Overview'],['mindmap','Mind map'],['transcript','Transcript'],['cards','Flashcards'],['quiz','Quiz']]

  return <>
    <div className="detail-topbar"><button className="back-link" onClick={onBack}><Icon name="back"/> {backLabel}</button><div className="detail-actions"><ExportTools source={source} toast={toast}/>{!isMyanmarLanguage(source.lang) && <button className="source-language-toggle" disabled={translating} onClick={toggleBilingual}><span className={!bilingual ? 'active' : ''}>Original</span><span className={bilingual ? 'active' : ''}>{translating ? 'Translating…' : 'Both languages'}</span></button>}<DeleteSourceButton source={source} onDeleted={onBack} toast={toast}/></div></div>
    <section className="source-header">
      <div className="source-header-copy"><span className="eyebrow subtle">{source.kind.toUpperCase()} · {formatDuration(source.duration_s)}</span><h1>{source.title}</h1><p>{source.summary}</p></div>
      <div className="source-stats"><div><span>{source.kind === 'meeting' ? source.speaker_count : source.section_count}</span><small>{source.kind === 'meeting' ? 'speakers' : 'sections'}</small></div><div><span>{source.kind === 'meeting' ? source.action_count : source.card_count}</span><small>{source.kind === 'meeting' ? 'actions' : 'cards'}</small></div><div><span>{source.lang?.toUpperCase() || '—'}</span><small>language</small></div></div>
    </section>
    {source.kind === 'lecture' && source.youtube_video_id
      ? <div className="media-shell youtube-media-shell"><YouTubePlayer videoId={source.youtube_video_id} onPlayerChange={setYouTubePlayer} onTime={trackYouTube} onError={() => toast('YouTube could not play this video inside UniSync.', 'error')}/><label>Speed <select value={speed} onChange={event => setSpeed(Number(event.target.value))}>{[.5,.75,1,1.25,1.5,1.75,2].map(value => <option value={value} key={value}>{value}×</option>)}</select></label></div>
      : source.media_url && <div className="media-shell">{source.media_kind === 'video'
      ? <video ref={mediaRef} className="media-player video-player" controls playsInline src={mediaUrl(source.media_url)} onLoadedMetadata={restoreMedia} onTimeUpdate={trackMedia}/>
      : <audio ref={mediaRef} className="media-player" controls src={mediaUrl(source.media_url)} onLoadedMetadata={restoreMedia} onTimeUpdate={trackMedia}/>}<label>Speed <select value={speed} onChange={event => setSpeed(Number(event.target.value))}>{[.5,.75,1,1.25,1.5,1.75,2].map(value => <option value={value} key={value}>{value}×</option>)}</select></label></div>} 
    <div className="detail-tabs">{tabs.map(([key,label]) => <button key={key} className={tab === key ? 'active' : ''} onClick={() => setTab(key)}>{label}{key === 'cards' && <span>{source.cards.length}</span>}</button>)}</div>
    <section className="detail-panel">
      {tab === 'overview' && <><Overview source={source} bilingual={bilingual} jump={jump} onChanged={() => load(bilingual)} toast={toast}/>{source.kind === 'lecture' && <RelatedLectures key={`related-${source.id}`} source={source} onSource={onSource}/>}</>}
      {tab === 'mindmap' && <MindMap source={source} nodes={source.mindnodes || []} bilingual={bilingual} jump={jump} onChanged={() => load(bilingual)} toast={toast}/>} 
      {tab === 'transcript' && <Transcript source={source} activeMs={activeMs} jump={jump} onChanged={load} toast={toast}/>} 
      {tab === 'cards' && <ReviewDeck key={`cards-${source.id}`} cards={source.cards} source={source} bilingual={bilingual} jump={jump} toast={toast} onCollections={onCollections}/>}
      {tab === 'quiz' && <Quiz key={`quiz-${source.id}`} items={source.quiz} bilingual={bilingual} jump={jump} toast={toast} onCollections={onCollections}/>}
      {tab === 'actions' && <MeetingArtifacts source={source} bilingual={bilingual} jump={jump} onChanged={() => load(bilingual)} toast={toast}/>} 
    </section>
    <FloatingSourceChat key={`floating-chat-${source.id}`} source={source} jump={jump} toast={toast} open={chatOpen} onOpen={() => setChatOpen(true)} onClose={() => setChatOpen(false)}/>
  </>
}

function Processing({ source, onBack, onRetry, toast }) {
  const stages = ['queued','downloading','transcoding','transcribing','generating','embedding','ready']
  const current = stages.indexOf(source.state)
  const youtubeBlocked = ['age_gated', 'blocked_by_youtube', 'youtube_cookies_expired'].includes(source.error_code)
  async function retry() { try { await api(`/sources/${source.id}/retry`, { method: 'POST' }); onRetry() } catch (e) { toast(e.message, 'error') } }
  return <div className="processing-page"><div className="detail-topbar"><button className="back-link" onClick={onBack}><Icon name="back"/> Back to library</button><DeleteSourceButton source={source} onDeleted={onBack} toast={toast}/></div><div className="processing-card"><div className={cn('processing-orb', source.state === 'error' && 'error')}><Icon name={source.state === 'error' ? 'alert' : 'spark'} size={32}/></div><span className="eyebrow subtle">{source.kind.toUpperCase()}</span><h1>{source.state === 'error' ? 'This source needs attention' : 'Building your knowledge set'}</h1><p>{source.state === 'error' ? source.error : source.title}</p>{youtubeBlocked && <div className="youtube-help"><strong>How to continue</strong><span>Configure a fresh signed-in YouTube cookie file and select Try again, or return to the library and upload the recording.</span></div>}{source.state !== 'error' && <><div className="big-progress"><span style={{ width: `${source.pct}%` }}/></div><div className="stage-list">{stages.slice(0, -1).map((stage, i) => <span className={cn(i < current && 'done', i === current && 'active')} key={stage}>{i < current ? <Icon name="check"/> : <i/>}{stage}</span>)}</div><small>You can close this page. The worker keeps going.</small></>}{source.state === 'error' && <div className="error-actions">{youtubeBlocked && <button className="button secondary" onClick={onBack}><Icon name="upload"/> Upload instead</button>}{source.retryable && <button className="button primary" onClick={retry}>Try again</button>}</div>}</div></div>
}

function Overview({ source, bilingual, jump, onChanged, toast }) {
  const content = source.kind === 'meeting' ? <><AgendaCarryForward source={source} toast={toast} onChanged={onChanged}/><MeetingOverview source={source} bilingual={bilingual} jump={jump}/></>
    : <div className="outline"><div className="panel-heading"><span><Icon name="book"/></span><div><h2>Structured outline</h2><p>Every section links back to the lecture.</p></div></div>{source.sections.map((section, i) => <details key={section.id} open={i === 0}><summary><button className="time-button" onClick={e => { e.preventDefault(); jump(section.start_ms) }}><Icon name="play" size={13}/>{formatTime(section.start_ms)}</button><span>{section.title}{bilingual && section.title_my && <small className="myanmar-copy">{section.title_my}</small>}</span><Icon name="chevron"/></summary><div className="section-content"><p>{section.summary}</p>{bilingual && section.summary_my && <p className="myanmar-block">{section.summary_my}</p>}{section.terms.length > 0 && <div className="term-list">{section.terms.map(term => <div key={term.term}><strong>{term.term}{bilingual && term.term_my && <small className="myanmar-copy">{term.term_my}</small>}</strong><span>{term.definition}{bilingual && term.definition_my && <small className="myanmar-copy">{term.definition_my}</small>}</span></div>)}</div>}</div></details>)}</div>
  return <><SummaryEditor source={source} bilingual={bilingual} onChanged={onChanged} toast={toast}/>{content}</>
}

function MeetingOverview({ source, bilingual, jump }) { return <div className="meeting-overview"><div className="decision-panel"><div className="panel-heading"><span><Icon name="check"/></span><div><h2>Decisions</h2><p>What the team settled.</p></div></div>{source.decisions?.map(item => <ArtifactRow key={item.id} item={item} bilingual={bilingual} jump={jump}/>)}</div><div className="decision-panel"><div className="panel-heading"><span><Icon name="quiz"/></span><div><h2>Open questions</h2><p>Carry these into the next meeting.</p></div></div>{source.questions?.map(item => <ArtifactRow key={item.id} item={item} bilingual={bilingual} jump={jump}/>)}</div><div className="speaker-bars"><h2>Speaking time</h2>{source.speakers.map(s => <div key={s.id}><span>{s.display_name}</span><div><i style={{ width: `${s.talk_ms / Math.max(...source.speakers.map(x=>x.talk_ms)) * 100}%` }}/></div><small>{formatTime(s.talk_ms)}</small></div>)}</div></div> }

function RelatedLectures({ source, onSource }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  useEffect(() => {
    let ignore = false
    setData(null); setError('')
    api(`/sources/${source.id}/related`).then(result => {
      if (!ignore) setData(result)
    }).catch(requestError => {
      if (!ignore) setError(requestError.message)
    })
    return () => { ignore = true }
  }, [source.id])
  const youtubeMessage = data?.youtube_status === 'not_configured'
    ? 'Configure YOUTUBE_API_KEY to show recommendations here.'
    : data?.youtube_status === 'unavailable'
      ? 'YouTube recommendations are temporarily unavailable.'
      : 'No additional YouTube lectures matched this topic yet.'
  return <section className="related-lectures">
    <div className="related-heading"><div><span className="pill-tag">RELATED LECTURES</span><h2>Keep learning this topic</h2><p>Recommendations use only the lecture's extracted main topics.</p>{data?.main_topics?.length > 0 && <div className="related-topic-chips">{data.main_topics.map(topic => <span key={topic}>{topic}</span>)}</div>}</div>{data?.youtube_search_url && <a href={data.youtube_search_url} target="_blank" rel="noreferrer">Search YouTube <Icon name="chevron"/></a>}</div>
    {error ? <div className="related-error"><Icon name="alert"/><span>{error}</span></div> : !data ? <div className="related-loading">{[1,2,3,4].map(item => <span key={item}/>)}</div> : <div className="related-columns">
      <section><div className="related-source-title"><span><Icon name="book"/>In your project</span><small>{data.project.length} found</small></div>{data.project.length ? <div className="related-list">{data.project.map(item => <button className="related-card project" key={item.id} onClick={() => onSource(item.id)}><RelatedThumbnail item={item} icon="book"/><span><strong>{item.title}</strong><small>{item.reason}</small><em>{formatDuration(item.duration_s)} · Open in UniSync</em></span><Icon name="chevron"/></button>)}</div> : <div className="related-empty"><Icon name="book"/><strong>No related project lectures yet</strong><span>Add another lecture on this topic and it will appear here.</span></div>}</section>
      <section><div className="related-source-title"><span><Icon name="youtube"/>From YouTube</span><small>{data.youtube.length} found</small></div>{data.youtube.length ? <div className="related-list">{data.youtube.map(item => <a className="related-card youtube" key={item.video_id} href={item.url} target="_blank" rel="noreferrer"><RelatedThumbnail item={item} icon="youtube"/><span><strong>{item.title}</strong><small>{item.channel || 'YouTube'}</small><em>{item.published_at ? formatDate(item.published_at) : 'Watch on YouTube'}</em></span><Icon name="chevron"/></a>)}</div> : <div className="related-empty"><Icon name="youtube"/><strong>No YouTube recommendations shown</strong><span>{youtubeMessage}</span>{data.youtube_search_url && <a href={data.youtube_search_url} target="_blank" rel="noreferrer">Search this topic on YouTube</a>}</div>}</section>
    </div>}
  </section>
}

function RelatedThumbnail({ item, icon }) {
  return <span className="related-thumb" style={item.thumbnail ? { backgroundImage:`url(${item.thumbnail})` } : undefined}>{!item.thumbnail && <Icon name={icon}/>}</span>
}

function AgendaCarryForward({ source, toast, onChanged }) {
  const [questions, setQuestions] = useState([])
  useEffect(() => { api(`/sources/${source.id}/agenda`).then(data => setQuestions(data.questions)).catch(() => {}) }, [source.id])
  async function carry(item) {
    try { await api(`/sources/${source.id}/artifacts/questions`, { method:'POST', body:JSON.stringify({ text:item.text }) }); setQuestions(values => values.filter(value => value.id !== item.id)); onChanged() }
    catch (error) { toast(error.message, 'error') }
  }
  if (!questions.length) return null
  return <section className="agenda-carry"><div><span className="pill-tag">FROM THE LAST MEETING</span><strong>Carry unresolved questions forward?</strong></div>{questions.map(item => <button key={item.id} onClick={() => carry(item)}><Icon name="plus"/>{item.text}</button>)}</section>
}

const mindMapNodeTypes = { mind: MindMapNode }
const MIND_NODE_WIDTH = 230

function MindMapNode({ data }) {
  return <div className={cn('mind-node', `depth-${Math.min(data.depth, 3)}`, data.highlighted && 'highlighted')}>
    {data.depth > 0 && <Handle type="target" position={Position.Left}/>} 
    <button className="mind-node-content" onClick={() => data.onJump?.()}>
      <span className="mind-node-kicker">{data.depth === 0 ? 'LECTURE' : data.depth === 1 ? 'TOPIC' : 'CONCEPT'}</span>
      <strong>{data.label}</strong>
      {data.note && <small>{data.note}</small>}
      {data.tsMs != null && <span className="mind-node-time"><Icon name="play" size={11}/>{formatTime(data.tsMs)}</span>}
    </button>
    {data.hasChildren && <button className="mind-node-toggle" aria-label={data.collapsed ? `Expand ${data.label}` : `Collapse ${data.label}`} onClick={event => { event.stopPropagation(); data.onToggle?.() }}>{data.collapsed ? '+' : '−'}</button>}
    {data.hasChildren && <Handle type="source" position={data.compact ? Position.Left : Position.Right}/>} 
  </div>
}

function MindMap({ source, nodes: items, bilingual, jump, onChanged, toast }) {
  const [query, setQuery] = useState('')
  const [selected, setSelected] = useState(null)
  const [compactLayout, setCompactLayout] = useState(() => window.matchMedia('(max-width: 720px)').matches)
  const [collapsed, setCollapsed] = useState(() => new Set(items.filter(item => item.depth === 1).map(item => item.id)))
  useEffect(() => {
    const media = window.matchMedia('(max-width: 720px)')
    const update = () => setCompactLayout(media.matches)
    media.addEventListener('change', update)
    return () => media.removeEventListener('change', update)
  }, [])
  useEffect(() => {
    setCollapsed(new Set(items.filter(item => item.depth === 1).map(item => item.id)))
  }, [items.map(item => item.id).join(',')])

  const children = useMemo(() => {
    const result = new Map()
    items.forEach(item => {
      const key = item.parent_id ?? null
      if (!result.has(key)) result.set(key, [])
      result.get(key).push(item)
    })
    result.forEach(group => group.sort((a, b) => a.order - b.order || a.id - b.id))
    return result
  }, [items])

  const { flowNodes, flowEdges, matches } = useMemo(() => {
    const normalizedQuery = query.trim().toLocaleLowerCase()
    const matching = new Set(items.filter(item => `${item.label} ${item.note || ''}`.toLocaleLowerCase().includes(normalizedQuery)).map(item => item.id))
    const byId = new Map(items.map(item => [item.id, item]))
    const reveal = new Set()
    if (normalizedQuery) {
      matching.forEach(id => {
        let current = byId.get(id)
        while (current) {
          reveal.add(current.id)
          current = current.parent_id ? byId.get(current.parent_id) : null
        }
      })
    }
    const visible = []
    function visit(item) {
      if (normalizedQuery && !reveal.has(item.id)) return
      visible.push(item)
      if (!normalizedQuery && collapsed.has(item.id)) return
      ;(children.get(item.id) || []).forEach(visit)
    }
    ;(children.get(null) || []).forEach(visit)

    const graph = new dagre.graphlib.Graph().setDefaultEdgeLabel(() => ({}))
    graph.setGraph({ rankdir: compactLayout ? 'TB' : 'LR', ranksep: compactLayout ? 58 : 95, nodesep: compactLayout ? 24 : 34, marginx: 28, marginy: 28 })
    visible.forEach(item => {
      const note = bilingual ? item.note_my || item.note : item.note
      graph.setNode(String(item.id), { width: MIND_NODE_WIDTH, height: note ? 116 : 86 })
    })
    visible.forEach(item => {
      if (item.parent_id && visible.some(parent => parent.id === item.parent_id)) {
        graph.setEdge(String(item.parent_id), String(item.id))
      }
    })
    dagre.layout(graph)

    const laidOutNodes = visible.map((item, index) => {
      const point = graph.node(String(item.id))
      const hasChildren = (children.get(item.id) || []).length > 0
      const note = bilingual ? item.note_my || item.note : item.note
      return {
        id: String(item.id),
        type: 'mind',
        position: compactLayout
          ? { x: Math.min(item.depth, 4) * 22, y: index * 128 }
          : { x: point.x - MIND_NODE_WIDTH / 2, y: point.y - (note ? 116 : 86) / 2 },
        data: {
          label: bilingual ? item.label_my || item.label : item.label,
          note,
          depth: item.depth,
          tsMs: item.ts_ms,
          hasChildren,
          collapsed: collapsed.has(item.id),
          highlighted: normalizedQuery && matching.has(item.id),
          compact: compactLayout,
          onJump: item.ts_ms == null ? null : () => jump(item.ts_ms),
          onToggle: () => setCollapsed(current => {
            const next = new Set(current)
            if (next.has(item.id)) next.delete(item.id); else next.add(item.id)
            return next
          }),
        },
        draggable: false,
      }
    })
    const visibleIds = new Set(visible.map(item => item.id))
    const laidOutEdges = visible.filter(item => item.parent_id && visibleIds.has(item.parent_id)).map(item => ({
      id: `mind-${item.parent_id}-${item.id}`,
      source: String(item.parent_id),
      target: String(item.id),
      type: 'smoothstep',
      style: { stroke: item.depth === 1 ? '#6654e8' : '#aab5c5', strokeWidth: item.depth === 1 ? 2.2 : 1.4 },
    }))
    return { flowNodes: laidOutNodes, flowEdges: laidOutEdges, matches: matching.size }
  }, [items, children, collapsed, query, bilingual, jump, compactLayout])

  async function addNode() {
    const label = window.prompt(selected ? 'New child label' : 'New root label')?.trim()
    if (!label) return
    const parent = items.find(item => item.id === selected)
    try {
      await api(`/sources/${source.id}/artifacts/mindnodes`, { method:'POST', body:JSON.stringify({
        label, parent_id:selected || null, depth:parent ? Math.min(4, parent.depth + 1) : 0,
        order:(children.get(selected || null) || []).length,
      }) })
      onChanged()
    } catch (error) { toast(error.message, 'error') }
  }
  async function renameNode() {
    const node = items.find(item => item.id === selected); if (!node) return
    const label = window.prompt('Rename this node', node.label)?.trim(); if (!label) return
    try { await api(`/artifacts/mindnodes/${node.id}`, { method:'PATCH', body:JSON.stringify({ label }) }); onChanged() }
    catch (error) { toast(error.message, 'error') }
  }
  async function deleteNode() {
    const node = items.find(item => item.id === selected); if (!node || !window.confirm(`Delete “${node.label}” and its child branches?`)) return
    try { await api(`/artifacts/mindnodes/${node.id}`, { method:'DELETE' }); setSelected(null); onChanged() }
    catch (error) { toast(error.message, 'error') }
  }

  if (!items.length) return <div className="empty-state"><Icon name="map" size={28}/><h3>No mind map yet</h3><p>Newly processed lectures generate a structured mind map automatically.</p></div>
  return <div className="mindmap-panel">
    <div className="mindmap-toolbar">
      <div><span className="pill-tag">LECTURE MAP</span><h2>Explore how the ideas connect</h2><p>Select a node to return to that moment in the lecture.</p></div>
      <div className="mindmap-actions">
        <label className="search-box"><Icon name="search"/><input aria-label="Search mind map" value={query} onChange={event => setQuery(event.target.value)} placeholder="Find a concept"/></label>
        <button className="button secondary compact" onClick={() => setCollapsed(new Set())}>Expand all</button>
        <button className="button secondary compact" onClick={() => setCollapsed(new Set(items.filter(item => item.depth === 1).map(item => item.id)))}>Focus</button>
        <button className="button secondary compact" onClick={addNode}><Icon name="plus"/>{selected ? 'Add child' : 'Add node'}</button>
        {selected && <button className="button secondary compact" onClick={renameNode}><Icon name="edit"/>Rename</button>}
        {selected && <button className="button ghost-danger compact" onClick={deleteNode}><Icon name="trash"/></button>}
      </div>
    </div>
    {query && <div className="mindmap-results">{matches} matching {matches === 1 ? 'node' : 'nodes'}</div>}
    <div className="mindmap-canvas">
      <ReactFlow key={compactLayout ? 'compact' : 'wide'} nodes={flowNodes.map(node => ({ ...node, selected:node.id === String(selected) }))} edges={flowEdges} nodeTypes={mindMapNodeTypes} onNodeClick={(_, node) => setSelected(Number(node.id))} onPaneClick={() => setSelected(null)} fitView fitViewOptions={{ padding: 0.22, minZoom: 0.45, maxZoom: 1 }} minZoom={0.25} maxZoom={1.5} nodesConnectable={false} nodesDraggable={false} elementsSelectable onlyRenderVisibleElements>
        <MiniMap pannable zoomable nodeColor={node => node.data.depth === 0 ? '#533afd' : node.data.depth === 1 ? '#1c1e54' : '#b9c4d3'} maskColor="rgba(246,249,252,.72)"/>
        <Controls position="bottom-right" showInteractive={false}/>
        <Background color="#dce3ec" gap={22} size={1}/>
      </ReactFlow>
    </div>
  </div>
}

function Transcript({ source, activeMs, jump, onChanged, toast }) {
  const [editing, setEditing] = useState(null)
  async function save(segment, text) { try { await api(`/segments/${segment.id}`, { method:'PATCH', body: JSON.stringify({ text }) }); setEditing(null); onChanged() } catch(e) { toast(e.message,'error') } }
  async function merge(segment) { try { await api(`/segments/${segment.id}/merge-next`, { method:'POST' }); onChanged() } catch(e) { toast(e.message,'error') } }
  async function regenerate() { if (!window.confirm('Regenerate artifacts from the corrected transcript? Matching card review history and your manual cards are preserved.')) return; try { await api(`/sources/${source.id}/regenerate`, { method:'POST' }); onChanged() } catch(e) { toast(e.message,'error') } }
  return <div className="transcript">{source.speakers.length > 1 && <SpeakerEditor source={source} onChanged={onChanged} toast={toast}/>}<div className="transcript-toolbar"><div><h2>Transcript</h2><p>Click a timestamp to play. Edit a line when the wording is wrong.</p></div><div className="transcript-actions"><span>{source.segments.length} segments</span><button className="button secondary compact" onClick={regenerate}><Icon name="spark"/>Regenerate</button></div></div>{source.segments.map((segment, index) => <div className={cn('transcript-line', activeMs >= segment.start_ms && activeMs <= segment.end_ms && 'active')} key={segment.id}><button onClick={() => jump(segment.start_ms)}>{formatTime(segment.start_ms)}</button><strong>{segment.speaker}</strong>{editing?.id === segment.id ? <form onSubmit={e => { e.preventDefault(); save(segment, editing.text) }}><textarea autoFocus value={editing.text} onChange={e => setEditing({ ...editing, text:e.target.value })}/><div><button type="button" onClick={() => setEditing(null)}>Cancel</button><button className="save">Save correction</button></div></form> : <p onDoubleClick={() => setEditing({ id:segment.id, text:segment.text })}>{segment.text}<span className="segment-tools"><button className="edit-link" onClick={() => setEditing({ id:segment.id, text:segment.text })}>Edit</button>{index < source.segments.length - 1 && <button className="edit-link" onClick={() => merge(segment)}>Merge next</button>}</span></p>}</div>)}</div>
}

function SpeakerEditor({ source, onChanged, toast }) {
  const [speakers, setSpeakers] = useState(() => source.speakers.map(item => ({ ...item })))
  const [saving, setSaving] = useState(false)
  async function save() {
    setSaving(true)
    try {
      await api(`/sources/${source.id}/speakers`, { method:'PATCH', body:JSON.stringify({ speakers }) })
      toast('Speaker names updated.'); onChanged()
    } catch (error) { toast(error.message, 'error') }
    finally { setSaving(false) }
  }
  return <section className="speaker-editor"><div><span className="pill-tag">SPEAKERS</span><h3>Name the voices</h3><p>Names flow into the transcript, action owners, and meeting analytics.</p></div><div className="speaker-fields">{speakers.map((speaker, index) => <label key={speaker.id}><span>{speaker.display_name} · {formatTime(speaker.talk_ms)}</span><input value={speaker.name || ''} placeholder={`Speaker ${index + 1}`} onChange={event => setSpeakers(speakers.map(item => item.id === speaker.id ? { ...item, name:event.target.value } : item))}/><small><input type="checkbox" checked={speaker.is_self} onChange={event => setSpeakers(speakers.map(item => item.id === speaker.id ? { ...item, is_self:event.target.checked } : item))}/> This is me</small></label>)}</div><button className="button primary compact" disabled={saving} onClick={save}>{saving ? 'Saving…' : 'Save speaker names'}</button></section>
}

function ExportTools({ source, toast }) {
  const [downloading, setDownloading] = useState(false)
  const options = source.kind === 'lecture'
    ? [['pdf','Detailed study notes PDF'],['markdown','Study notes Markdown']]
    : [['pdf','Detailed meeting minutes PDF']]
  async function download(value) {
    if (!value || downloading) return
    setDownloading(true)
    try {
      const extension = value === 'markdown' ? 'md' : value
      const filename = await downloadFile(`/sources/${source.id}/export/${value}`, `unisyn-${source.kind}.${extension}`)
      toast(`${filename} downloaded.`)
    } catch (error) { toast(error.message, 'error') }
    finally { setDownloading(false) }
  }
  return <label className="export-select"><Icon name="upload"/><select aria-label="Export source" defaultValue="" disabled={downloading} onChange={event => { const value = event.target.value; event.target.value = ''; download(value) }}><option value="" disabled>{downloading ? 'Preparing…' : 'Export'}</option>{options.map(([value, label]) => <option value={value} key={value}>{label}</option>)}</select></label>
}

function FloatingSourceChat({ source, jump, toast, open, onOpen, onClose }) {
  const [messages, setMessages] = useState([]), [question, setQuestion] = useState(''), [busy, setBusy] = useState(false)
  const inputRef = useRef(null), endRef = useRef(null)
  useEffect(() => { api(`/sources/${source.id}/chat`).then(data => setMessages(data.messages)).catch(error => toast(error.message, 'error')) }, [source.id])
  useEffect(() => {
    if (!open) return
    inputRef.current?.focus()
    endRef.current?.scrollIntoView({ block:'nearest' })
    const closeOnEscape = event => event.key === 'Escape' && onClose()
    window.addEventListener('keydown', closeOnEscape)
    return () => window.removeEventListener('keydown', closeOnEscape)
  }, [open, messages.length, busy])
  async function ask(event) {
    event.preventDefault(); if (!question.trim() || busy) return
    const text = question.trim(); setQuestion(''); setMessages(items => [...items, { role:'user', text }]); setBusy(true)
    try {
      const result = await api(`/sources/${source.id}/chat`, { method:'POST', body:JSON.stringify({ question:text }) })
      setMessages(items => [...items, { role:'assistant', text:result.answer, citations:result.citations }])
    } catch (error) { toast(error.message, 'error') }
    finally { setBusy(false) }
  }
  const meeting = source.kind === 'meeting'
  const suggestions = meeting
    ? ['What was decided?', 'What are the action items?', 'What remains open?']
    : ['Explain the main idea', 'What should I remember?', 'Give me an example']
  return <aside className={cn('floating-chat-shell', open && 'open')}>
    {open && <section className="floating-chat-panel" role="dialog" aria-modal="false" aria-labelledby={`floating-chat-title-${source.id}`}>
      <header className="floating-chat-header"><span className="floating-chat-avatar"><Icon name="spark"/></span><div><span>{meeting ? 'TRANSCRIPT ASSISTANT' : 'LECTURE ASSISTANT'}</span><h2 id={`floating-chat-title-${source.id}`}>{meeting ? 'Ask this meeting' : 'Ask about this topic'}</h2></div><button aria-label="Close chat" onClick={onClose}>×</button></header>
      <div className="floating-chat-scope"><Icon name="check"/><span>{meeting ? 'Answers only from the meeting transcript' : 'Answers stay within this lecture topic'}</span></div>
      <div className="chat-thread" aria-live="polite">{messages.length ? messages.map((message, index) => <article className={message.role} key={message.id || index}><strong>{message.role === 'user' ? 'You' : 'UniSync'}</strong><p>{message.text}</p>{message.citations?.length > 0 && <div className="chat-citations">{message.citations.map(citation => <button key={citation.segment_id} onClick={() => jump(citation.ts_ms)}><Icon name="play"/>{formatTime(citation.ts_ms)} · {citation.text}</button>)}</div>}</article>) : <div className="floating-chat-empty"><span className="floating-chat-empty-icon"><Icon name="chat" size={24}/></span><h3>{meeting ? 'Ask about this recording' : 'Learn without leaving the source'}</h3><p>{meeting ? 'I will only answer from what was actually said.' : 'Ask a related question while keeping the lecture in view.'}</p><div>{suggestions.map(value => <button key={value} onClick={() => { setQuestion(value); inputRef.current?.focus() }}>{value}</button>)}</div></div>}{busy && <article className="assistant typing" aria-label="UniSync is thinking"><strong>UniSync</strong><p><i/><i/><i/></p></article>}<span ref={endRef}/></div>
      <form className="chat-form" onSubmit={ask}><label><Icon name="chat"/><input ref={inputRef} aria-label={meeting ? 'Ask about this meeting' : 'Ask about this lecture'} value={question} onChange={event => setQuestion(event.target.value)} placeholder={meeting ? 'Ask what happened…' : 'Ask a related question…'}/></label><button className="chat-send" aria-label="Send question" disabled={busy || !question.trim()}><Icon name="chevron"/></button></form>
    </section>}
    {!open && <button className="floating-chat-launcher" aria-label={`Ask UniSync about this ${meeting ? 'meeting' : 'lecture'}`} aria-haspopup="dialog" aria-expanded={false} onClick={onOpen}><span><Icon name="chat"/></span><span><strong>Ask UniSync</strong><small>{meeting ? 'About this meeting' : 'About this lecture'}</small></span></button>}
  </aside>
}

function ReviewDeck({ cards, source, bilingual = false, jump, toast, onSource, onCollections }) {
  const [index, setIndex] = useState(0)
  const [revealed, setRevealed] = useState(false)
  const [finished, setFinished] = useState(0)
  const [showCongratulations, setShowCongratulations] = useState(false)
  const card = cards[index % Math.max(1, cards.length)]
  useEffect(() => { setIndex(0); setRevealed(false); setFinished(0); setShowCongratulations(false) }, [cards.length])
  if (!cards.length) return <div className="empty-state"><Icon name="cards"/><h3>No cards yet</h3></div>
  async function rate(rating) {
    const key = `unisyn.fsrs.${card.id}`
    let state = createEmptyCard()
    try {
      const saved = JSON.parse(localStorage.getItem(key))
      if (saved) state = { ...saved, due: new Date(saved.due), last_review: saved.last_review ? new Date(saved.last_review) : undefined }
    } catch { /* start fresh */ }
    const now = new Date(); const result = scheduler.next(state, now, rating)
    localStorage.setItem(key, JSON.stringify(result.card))
    api('/reviews/batch', { method:'POST', body: JSON.stringify({ reviews:[{ card_id:card.id, rating, reviewed_at:now.toISOString(), client_id:crypto.randomUUID(), card:result.card, log:result.log }] }) }).catch(e => toast(e.message,'error'))
    const completedCount = finished + 1
    setFinished(completedCount); setRevealed(false)
    if (completedCount >= cards.length) setShowCongratulations(true)
    else setIndex(index + 1)
  }
  function restart() { setIndex(0); setRevealed(false); setFinished(0); setShowCongratulations(false) }
  const translated = revealed ? card.back_my : card.front_my
  return <><div className="review-area"><div className="review-top"><div><span className="eyebrow subtle">{source?.title || card.source_title}</span><h2>Focused review</h2></div><span>{Math.min(finished, cards.length)} reviewed · {Math.min(index + 1, cards.length)} of {cards.length}</span></div><div className={cn('flashcard', revealed && 'revealed')} onClick={() => setRevealed(true)}><span className="card-label">{revealed ? 'ANSWER' : 'QUESTION'}</span><div className="bilingual-card-copy"><h3>{revealed ? card.back : card.front}</h3>{bilingual && translated && <p className="myanmar-block">{translated}</p>}</div>{!revealed && <p>Think of the answer, then reveal it.</p>}{revealed && <button className="time-button" onClick={e => { e.stopPropagation(); source ? jump(card.ts_ms) : onSource?.(card.source_id) }}><Icon name="play"/>{formatTime(card.ts_ms)} · See the source</button>}<span className="reveal-hint">{revealed ? 'How well did you remember?' : 'Click to reveal'}</span></div>{revealed && <div className="ratings"><button onClick={() => rate(Rating.Again)}><span>Again</span><small>&lt; 1 min</small></button><button onClick={() => rate(Rating.Hard)}><span>Hard</span><small>Needs work</small></button><button onClick={() => rate(Rating.Good)} className="recommended"><span>Good</span><small>Remembered</small></button><button onClick={() => rate(Rating.Easy)}><span>Easy</span><small>Confident</small></button></div>}</div>{showCongratulations && <CompletionModal kind="flashcards" count={cards.length} onClose={() => setShowCongratulations(false)} onRestart={restart} onCollections={onCollections}/>}</>
}

function ReviewView({ locale, toast, onSource, onCollections }) { const [cards,setCards]=useState(null); useEffect(()=>{api('/reviews/due?limit=30').then(x=>setCards(x.cards)).catch(e=>toast(e.message,'error'))},[]); return <><section className="page-heading"><div><span className="eyebrow subtle">SPACED REPETITION</span><h1>Today’s review</h1><p>A small, focused session keeps knowledge available when you need it.</p></div></section>{cards ? <ReviewDeck key={cards.map(card=>card.id).join('-')} cards={cards} bilingual={locale==='my'&&cards.some(card=>card.front_my||card.back_my)} toast={toast} onSource={onSource} onCollections={onCollections}/> : <div className="detail-loading"><span/><span/></div>}</> }

function CompletionModal({ kind, count, correct, onClose, onRestart, onCollections }) {
  const quiz = kind === 'quiz'
  return <div className="completion-overlay" role="presentation" onMouseDown={event => event.target === event.currentTarget && onClose()}><section className="completion-modal" role="dialog" aria-modal="true" aria-labelledby="completion-title"><div className="celebration-mark"><Icon name="spark" size={30}/><i/><i/><i/></div><span className="pill-tag">SET COMPLETE</span><h2 id="completion-title">Congratulations!</h2><p>{quiz ? `You answered all ${count} quiz questions${correct == null ? '.' : ` and got ${correct} correct.`}` : `You reviewed all ${count} flashcards in this set.`}</p><div className="completion-actions"><button className="button secondary" onClick={onRestart}>Study again</button>{onCollections && <button className="button primary" onClick={onCollections}>View all study sets</button>}</div><button className="completion-close" aria-label="Close congratulations" onClick={onClose}>×</button></section></div>
}

function CollectionsView({ toast, onStudy }) {
  const [data, setData] = useState(null)
  useEffect(() => { api('/learning/collections').then(setData).catch(error => toast(error.message, 'error')) }, [])
  if (!data) return <div className="detail-loading"><span/><span/><span/></div>
  return <><section className="page-heading collection-heading"><div><span className="eyebrow subtle">YOUR COMPLETE STUDY LIBRARY</span><h1>Flashcards & quizzes</h1><p>Every learning set is organized by the lecture it came from.</p></div><div className="collection-totals"><span><strong>{data.card_count}</strong> flashcards</span><span><strong>{data.quiz_count}</strong> quiz questions</span></div></section>{data.lectures.length ? <div className="lecture-collections">{data.lectures.map((lecture, lectureIndex) => <details className="lecture-collection" open={lectureIndex===0} key={lecture.id}><summary><div className="collection-source-mark"><Icon name={lecture.origin.startsWith('youtube')?'youtube':'book'}/></div><div><h2>{lecture.title}</h2><p>{lecture.card_count} flashcards · {lecture.quiz_count} quiz questions</p></div><div className="collection-progress"><strong>{lecture.completion_pct}%</strong><span>practised</span></div><Icon name="chevron"/></summary><div className="collection-actions"><button className="button secondary compact" onClick={()=>onStudy(lecture.id,'cards')}><Icon name="cards"/>Study flashcards</button><button className="button primary compact" onClick={()=>onStudy(lecture.id,'quiz')}><Icon name="quiz"/>Take quiz</button></div><div className="collection-columns"><section><div className="collection-list-heading"><span><Icon name="cards"/>Flashcards</span><small>{lecture.cards.filter(item=>item.reviewed).length}/{lecture.card_count} reviewed</small></div><div className="collection-items">{lecture.cards.map((card,index)=><details className="collection-item" key={card.id}><summary><b>{index+1}</b><span>{card.front}</span>{card.reviewed&&<em><Icon name="check"/>Done</em>}<Icon name="chevron"/></summary><div><strong>Answer</strong><p>{card.back}</p><small>Difficulty {card.difficulty} · {formatTime(card.ts_ms)}</small></div></details>)}</div></section><section><div className="collection-list-heading"><span><Icon name="quiz"/>Quiz questions</span><small>{lecture.quiz.filter(item=>item.attempted).length}/{lecture.quiz_count} answered</small></div><div className="collection-items">{lecture.quiz.map((item,index)=><details className="collection-item" key={item.id}><summary><b>{index+1}</b><span>{item.stem}</span>{item.attempted&&<em className={item.correct?'correct':''}><Icon name="check"/>{item.correct?'Correct':'Tried'}</em>}<Icon name="chevron"/></summary><div><strong>Answer</strong><p>{item.answer}</p>{item.explanation&&<p className="collection-explanation">{item.explanation}</p>}<small>{item.bloom} · {formatTime(item.ts_ms)}</small></div></details>)}</div></section></div></details>)}</div> : <div className="empty-state"><Icon name="cards" size={28}/><h3>No study sets yet</h3><p>Add a lecture and let UniSync generate its flashcards and quiz.</p></div>}</>
}

function SearchView({ toast, onSource }) {
  const [query, setQuery] = useState(''), [kind, setKind] = useState(''), [results, setResults] = useState(null), [busy, setBusy] = useState(false)
  async function search(event) {
    event.preventDefault(); if (query.trim().length < 2) return
    setBusy(true)
    try { setResults((await api(`/search?q=${encodeURIComponent(query)}${kind ? `&kind=${kind}` : ''}`)).results) }
    catch (error) { toast(error.message, 'error') }
    finally { setBusy(false) }
  }
  return <><section className="page-heading"><div><span className="eyebrow subtle">EVERY SOURCE, ONE SEARCH</span><h1>Find the exact moment</h1><p>Search transcripts, summaries, cards, actions, and decisions in English or Myanmar.</p></div></section><form className="global-search" onSubmit={search}><label className="search-box"><Icon name="search"/><input autoFocus value={query} onChange={event => setQuery(event.target.value)} placeholder="Search your knowledge library…"/></label><select value={kind} onChange={event => setKind(event.target.value)}><option value="">All sources</option><option value="lecture">Lectures</option><option value="meeting">Meetings</option></select><button className="button primary" disabled={busy || query.trim().length < 2}>{busy ? 'Searching…' : 'Search'}</button></form>{results && <section className="search-results"><div className="progress-section-title"><div><span className="pill-tag">{results.length} RESULTS</span><h2>{results.length ? `Matches for “${query}”` : 'No matching content'}</h2></div></div>{results.map(result => <button key={`${result.type}-${result.id}`} onClick={() => onSource(result.source_id, result.ts_ms)}><span className="search-result-type">{result.type}</span><div><strong>{result.source_title}</strong><p>{result.snippet}</p></div><small>{formatTime(result.ts_ms)}</small><Icon name="chevron"/></button>)}</section>}</>
}

function localDateValue(daysFromToday = 0) {
  const value = new Date()
  value.setDate(value.getDate() + daysFromToday)
  const offset = value.getTimezoneOffset() * 60_000
  return new Date(value.getTime() - offset).toISOString().slice(0, 10)
}

function newStudyPlanForm() {
  return { name:'Upcoming exam', exam_date:localDateValue(7), source_ids:[] }
}

function StudyPlans({ sources, toast, onSource, onReview }) {
  const [plans, setPlans] = useState(null), [creating, setCreating] = useState(false)
  const [saving, setSaving] = useState(false), [deleting, setDeleting] = useState(null)
  const [expanded, setExpanded] = useState(null)
  const [session, setSession] = useState(null)
  const [form, setForm] = useState(newStudyPlanForm)
  async function load() {
    try {
      const result = await api('/study-plans')
      setPlans(result.plans)
      setExpanded(value => value ?? result.plans[0]?.id ?? null)
    }
    catch (error) { setPlans([]); toast(error.message, 'error') }
  }
  useEffect(() => { load() }, [])
  async function create(event) {
    event.preventDefault()
    setSaving(true)
    try {
      const plan = await api('/study-plans', { method:'POST', body:JSON.stringify(form) })
      setExpanded(plan.id)
      setCreating(false); setForm(newStudyPlanForm()); await load(); toast('Your study plan is ready.')
    }
    catch (error) { toast(error.message, 'error') }
    finally { setSaving(false) }
  }
  async function remove(plan) {
    if (!window.confirm(`Delete “${plan.name}”?`)) return
    setDeleting(plan.id)
    try { await api(`/study-plans/${plan.id}`, { method:'DELETE' }); await load(); toast('Study plan deleted.') }
    catch (error) { toast(error.message, 'error') }
    finally { setDeleting(null) }
  }
  function toggleAll() {
    setForm(value => ({ ...value, source_ids:value.source_ids.length === sources.length ? [] : sources.map(source => source.id) }))
  }
  function openSession(plan, day, startKind) {
    if (!day || !day.total_count) return
    setSession({ planId:plan.id, date:day.date, startKind })
  }
  const sessionPlan = plans?.find(plan => plan.id === session?.planId)
  const sessionDay = sessionPlan?.schedule.find(day => day.date === session?.date)
  return <>
    <section className="page-heading plan-heading"><div><span className="eyebrow subtle">ADAPTIVE EXAM PREP</span><h1>Your study plan</h1><p>Reviews come first, practice targets your weakest lecture, and the workload adapts as you complete it.</p></div><button className="button primary" onClick={() => setCreating(!creating)}><Icon name="plus"/>{creating ? 'Cancel' : 'New plan'}</button></section>
    {creating && <form className="plan-form" onSubmit={create}><label>Plan name<input required maxLength="240" value={form.name} onChange={event => setForm({ ...form, name:event.target.value })}/></label><label>Exam date<input type="date" required min={localDateValue()} value={form.exam_date} onChange={event => setForm({ ...form, exam_date:event.target.value })}/></label><fieldset><legend><span>Lectures in scope</span>{sources.length > 0 && <button type="button" onClick={toggleAll}>{form.source_ids.length === sources.length ? 'Clear all' : 'Select all'}</button>}</legend>{sources.length ? sources.map(source => <label key={source.id}><input type="checkbox" checked={form.source_ids.includes(source.id)} onChange={event => setForm({ ...form, source_ids:event.target.checked ? [...form.source_ids, source.id] : form.source_ids.filter(id => id !== source.id) })}/><span>{source.title}</span></label>) : <p className="plan-form-empty">Add and finish processing a lecture before building a plan.</p>}</fieldset><button className="button primary" disabled={saving || !form.name.trim() || !form.exam_date || !form.source_ids.length}>{saving ? 'Building…' : 'Build plan'}</button></form>}
    {plans === null ? <div className="detail-loading"><span/><span/></div> : plans.length ? <div className="plan-grid">{plans.map(plan => <article key={plan.id} className={cn('study-plan-card', plan.cram_mode && 'cram')}>
      <div className="plan-top"><div><span className="pill-tag">{plan.cram_mode ? 'CRAM MODE' : plan.days_remaining === 0 ? 'EXAM TODAY' : `${plan.days_remaining} DAYS LEFT`}</span><span className="plan-phase">{plan.phase}</span></div><button className="icon-button" aria-label={`Delete ${plan.name}`} title="Delete plan" disabled={deleting === plan.id} onClick={() => remove(plan)}><Icon name="trash"/></button></div>
      <div className="plan-title"><div><h2>{plan.name}</h2><p>{formatDate(plan.exam_date)} · {plan.source_count} {plan.source_count === 1 ? 'lecture' : 'lectures'}</p></div><div className="plan-time"><strong>{plan.estimated_minutes}</strong><span>minutes today</span></div></div>
      {plan.source_count === 0 ? <p className="plan-warning">The lectures in this plan are no longer available. Delete it and build a new plan.</p> : <>
        <div className="plan-strategy"><Icon name="spark"/><div><strong>{plan.phase}</strong><p>{plan.strategy}</p></div></div>
        <div className="plan-metrics"><span><strong>{plan.completion_pct}%</strong>coverage</span><span><strong>{plan.projected_coverage_pct}%</strong>projected</span><span><strong>{plan.quiz_accuracy_pct == null ? '—' : `${plan.quiz_accuracy_pct}%`}</strong>quiz accuracy</span><span><strong>{plan.weak_quiz_count}</strong>weak questions</span></div>
        <section className="plan-agenda"><div className="plan-section-title"><div><span className="pill-tag">TODAY</span><h3>Practice and review</h3></div><small>{plan.break_minutes ? `Includes a ${plan.break_minutes}-minute break` : 'Focused session'}</small></div>
          {plan.today_tasks.length ? <div className="agenda-list">{plan.today_tasks.map((task, index) => <div className="agenda-task" key={task.id}><span className="agenda-number">{index + 1}</span><span className={cn('agenda-icon', task.kind)}><Icon name={task.icon}/></span><div><strong>{task.title}</strong><p>{task.description}</p><small>{task.count} {task.unit} · {task.minutes} min</small></div><button className="button secondary compact" onClick={() => openSession(plan, plan.schedule.find(day => day.date === task.session_date), task.start_kind)}>Practice here<Icon name="chevron"/></button></div>)}</div> : <div className="plan-rest"><Icon name="check"/><div><strong>Today’s learning work is complete</strong><p>Open today below to see what you learned, or return when the next review is due.</p></div></div>}
        </section>
        <div className="plan-coverage"><div><strong>{plan.completed_items} of {plan.total_items} items practised</strong><span>{plan.practice_items_remaining} practice items remain</span></div><ProgressTrack value={plan.completion_pct}/></div>
        <section className="plan-lectures"><div className="plan-section-title"><div><span className="pill-tag">PRIORITY ORDER</span><h3>Lecture readiness</h3></div></div><div className="plan-sources">{plan.sources.map(source => <button key={source.id} onClick={() => onSource(source.id)}><span><strong>{source.title}</strong><small>{source.remaining_cards} cards · {source.remaining_quiz} new questions{source.weak_quiz ? ` · ${source.weak_quiz} weak` : ''}</small></span><b>{source.completion_pct}%</b><Icon name="chevron"/></button>)}</div></section>
        <section className="plan-calendar"><button className="plan-calendar-toggle" onClick={() => setExpanded(expanded === plan.id ? null : plan.id)}><span><span className="pill-tag">DAILY SESSIONS</span><strong>{Math.min(plan.schedule.length, plan.schedule_days_total)}-day schedule</strong></span><span>{expanded === plan.id ? 'Hide' : 'Show'} <Icon name="chevron"/></span></button>{expanded === plan.id && <div className="schedule-days">{plan.schedule.map(day => <button key={day.date} className={cn(day.status, day.status === 'complete' && 'recovery')} onClick={() => openSession(plan, day)} disabled={!day.total_count}><span><strong>{day.label}</strong><small>{formatDate(day.date)}</small></span><b>{day.status === 'complete' ? 'Completed' : day.total_count ? `${day.completed_count}/${day.total_count}` : 'Rest'}</b><div><em>{day.reviews} reviews</em><em>{day.new_cards} cards</em><em>{day.quiz} quiz</em></div><p>{day.source_titles.length ? day.source_titles.join(' · ') : 'No assignment — spaced recovery day'}</p><ProgressTrack value={day.completion_pct}/></button>)}</div>}{expanded === plan.id && plan.schedule_days_total > plan.schedule.length && <p className="schedule-note">Showing the current 14-day window. Past sessions stay saved, and difficult items are added to the next session.</p>}</section>
        {plan.cram_mode && <p className="plan-warning">Time is tight. Reviews are capped and new material is prioritized so the plan stays achievable.</p>}
      </>}
    </article>)}</div> : <div className="empty-state"><Icon name="clock"/><h3>No exam plan yet</h3><p>Select your lecture sources and an exam date. UniSync will build daily practice, spaced reviews, and a realistic workload.</p></div>}
    {sessionPlan && sessionDay && <DailyStudySession key={`${sessionPlan.id}-${sessionDay.date}-${session.startKind || 'all'}`} plan={sessionPlan} day={sessionDay} startKind={session.startKind} toast={toast} onClose={async () => { setSession(null); await load() }}/>}
  </>
}

function DailyStudySession({ plan, day, startKind, toast, onClose }) {
  const [steps] = useState(() => {
    const cards = day.cards.filter(card => !card.completed).map(card => ({ type:'card', kind:card.assignment_type === 'review' ? 'review' : 'cards', item:card }))
    const quiz = day.quiz_items.filter(item => !item.completed).map(item => ({ type:'quiz', kind:'quiz', item }))
    const values = [...cards, ...quiz]
    if (!startKind) return values
    return values.sort((left, right) => Number(right.kind === startKind) - Number(left.kind === startKind))
  })
  const [index, setIndex] = useState(0), [revealed, setRevealed] = useState(false)
  const [choice, setChoice] = useState(''), [feedback, setFeedback] = useState(null)
  const [busy, setBusy] = useState(false), [complete, setComplete] = useState(steps.length === 0)
  const [sessionCompleted, setSessionCompleted] = useState(0), [quizScore, setQuizScore] = useState({ correct:0, answered:0 })
  const step = steps[index]
  const progress = Math.round((day.completed_count + sessionCompleted) / Math.max(1, day.total_count) * 100)

  async function remember(itemType, itemId, extra = {}) {
    await api(`/study-plans/${plan.id}/sessions/${day.date}/progress`, {
      method:'POST', body:JSON.stringify({ item_type:itemType, item_id:itemId, ...extra }),
    })
  }
  function advance() {
    const completed = sessionCompleted + 1
    setSessionCompleted(completed)
    if (index >= steps.length - 1) { setComplete(true); return }
    setIndex(value => value + 1); setRevealed(false); setChoice(''); setFeedback(null)
  }
  async function rateCard(rating) {
    if (busy || !step) return
    setBusy(true)
    try {
      const card = step.item, key = `unisyn.fsrs.${card.id}`
      let state = createEmptyCard()
      try {
        const saved = JSON.parse(localStorage.getItem(key)) || card.fsrs
        if (saved) state = { ...saved, due:new Date(saved.due), last_review:saved.last_review ? new Date(saved.last_review) : undefined }
      } catch { /* begin a fresh schedule */ }
      const now = new Date(), result = scheduler.next(state, now, rating)
      localStorage.setItem(key, JSON.stringify(result.card))
      await api('/reviews/batch', { method:'POST', body:JSON.stringify({ reviews:[{
        card_id:card.id, rating, reviewed_at:now.toISOString(), client_id:crypto.randomUUID(),
        card:result.card, log:result.log,
      }] }) })
      await remember('card', card.id, { rating })
      advance()
    } catch (error) { toast(error.message, 'error') }
    finally { setBusy(false) }
  }
  async function answerQuiz() {
    if (!choice || busy || feedback || !step) return
    setBusy(true)
    try {
      const result = await api(`/quiz/${step.item.id}/attempts`, { method:'POST', body:JSON.stringify({ response:choice }) })
      await remember('quiz', step.item.id)
      setQuizScore(value => ({ correct:value.correct + Number(result.correct), answered:value.answered + 1 }))
      setFeedback({ correct:result.correct, answer:result.answer })
    } catch (error) { toast(error.message, 'error') }
    finally { setBusy(false) }
  }
  function nextQuiz() { advance() }

  const existingRecap = [...day.recap.cards, ...day.recap.quiz]
  if (complete) return <div className="study-session-overlay" role="presentation"><section className="study-session-modal session-complete" role="dialog" aria-modal="true" aria-labelledby="daily-session-title"><button className="completion-close" aria-label="Close daily session" onClick={onClose}>×</button><div className="celebration-mark"><Icon name="spark" size={30}/><i/><i/><i/></div><span className="pill-tag">{day.status === 'complete' && !sessionCompleted ? 'SESSION SAVED' : 'DAILY GOAL COMPLETE'}</span><h2 id="daily-session-title">{day.label}: remembered.</h2><p>Great work. UniSync saved this session to {formatDate(day.date)} and will carry difficult items into the next study day.</p><div className="session-result-grid"><span><strong>{day.completed_count + sessionCompleted}/{day.total_count}</strong>items completed</span><span><strong>{quizScore.answered ? `${quizScore.correct}/${quizScore.answered}` : 'Saved'}</strong>{quizScore.answered ? 'quiz score' : 'progress'}</span></div>{existingRecap.length > 0 && <details className="session-recap" open={!sessionCompleted}><summary>What you learned before</summary><ul>{existingRecap.slice(0, 8).map((value, recapIndex) => <li key={`${value}-${recapIndex}`}>{value}</li>)}</ul></details>}<button className="button primary" onClick={onClose}>Back to study plan</button></section></div>
  if (!step) return null
  const isCard = step.type === 'card', item = step.item
  return <div className="study-session-overlay" role="presentation"><section className="study-session-modal" role="dialog" aria-modal="true" aria-labelledby="daily-session-title"><button className="completion-close" aria-label="Close daily session" onClick={onClose}>×</button><header className="session-header"><div><span className="pill-tag">{day.label.toUpperCase()} · {step.kind === 'review' ? 'SPACED REVIEW' : step.kind === 'cards' ? 'FLASHCARD' : 'QUIZ PRACTICE'}</span><h2 id="daily-session-title">{plan.name}</h2><p>{formatDate(day.date)} · {item.source_title}</p></div><strong>{Math.min(day.total_count, day.completed_count + sessionCompleted + 1)} of {day.total_count}</strong></header><ProgressTrack value={progress}/>
    {isCard ? <><button className={cn('session-flashcard', revealed && 'revealed')} onClick={() => setRevealed(true)}><span>{revealed ? 'ANSWER' : 'QUESTION'}</span><h3>{revealed ? item.back : item.front}</h3><p>{revealed ? 'How well did you remember this?' : 'Answer aloud, then reveal the card.'}</p></button>{revealed && <div className="session-ratings"><button disabled={busy} onClick={() => rateCard(Rating.Again)}><strong>Again</strong><span>Repeat tomorrow</span></button><button disabled={busy} onClick={() => rateCard(Rating.Hard)}><strong>Hard</strong><span>Needs another review</span></button><button disabled={busy} className="recommended" onClick={() => rateCard(Rating.Good)}><strong>Good</strong><span>Remembered</span></button><button disabled={busy} onClick={() => rateCard(Rating.Easy)}><strong>Easy</strong><span>Confident</span></button></div>}</> : <><div className="session-quiz"><span className="pill-tag">ASSIGNED QUESTION</span><h3>{item.stem}</h3><div className="options">{item.options.map(option => <button key={option} disabled={!!feedback} className={cn(choice === option && 'selected', feedback && option === feedback.answer && 'correct', feedback && choice === option && !feedback.correct && 'wrong')} onClick={() => setChoice(option)}><i/><span>{option}</span></button>)}</div>{feedback && <div className={cn('answer-feedback', feedback.correct ? 'correct' : 'learn')}><strong>{feedback.correct ? 'Correct — nicely remembered.' : 'Review this before tomorrow.'}</strong><p>{item.explanation}</p>{!feedback.correct && <p><b>Answer:</b> {feedback.answer}</p>}</div>}</div><div className="session-footer"><span>{quizScore.correct} correct in this session</span>{feedback ? <button className="button primary" onClick={nextQuiz}>{index >= steps.length - 1 ? 'Finish session' : 'Next assigned item'}</button> : <button className="button primary" disabled={!choice || busy} onClick={answerQuiz}>{busy ? 'Saving…' : 'Check answer'}</button>}</div></>}
  </section></div>
}

function ProgressView({ toast, onSource }) {
  const [progress, setProgress] = useState(null)
  const [showAllTopics, setShowAllTopics] = useState(false)
  useEffect(() => { api('/learning/progress').then(setProgress).catch(error => toast(error.message, 'error')) }, [])
  if (!progress) return <div className="detail-loading"><span/><span/><span/></div>
  const { overview, topics, sources } = progress
  const visibleTopics = showAllTopics ? topics : topics.slice(0, 6)
  return <>
    <section className="page-heading progress-heading">
      <div><span className="eyebrow subtle">LEARNING ANALYTICS</span><h1>Your learning progress</h1><p>Coverage shows what you practised. Mastery counts correct quiz answers and successful card reviews.</p></div>
      <div className="mastery-orb" style={{ '--mastery': `${overview.mastery_pct}%` }}><strong>{overview.mastery_pct}%</strong><span>mastery</span></div>
    </section>
    {!sources.length ? <div className="empty-state"><Icon name="progress" size={28}/><h3>No lecture progress yet</h3><p>Complete a lecture, review a card, or answer a quiz to start tracking progress.</p></div> : <>
      <section className="progress-metrics">
        <ProgressMetric value={`${overview.completion_pct}%`} label="Coverage" detail={`${overview.unit_completed} of ${overview.unit_total} learning items practised`} />
        <ProgressMetric value={`${overview.mastery_pct}%`} label="Mastery" detail={`${overview.unit_mastered} items currently strong`} />
        <ProgressMetric value={overview.streak_days} label="Day streak" detail={`${overview.review_count} card reviews logged`} />
        <ProgressMetric value={overview.topic_count} label="Topics" detail={`Across ${overview.source_count} lecture sources`} />
      </section>
      <section className="progress-section concept-progress-section">
        <div className="progress-section-title"><div><span className="pill-tag">BY TOPIC</span><h2>Concept mastery</h2><p>A quick view of the concepts you have practised.</p></div>{topics.length > 0 && <span className="concept-count">{topics.length} {topics.length === 1 ? 'concept' : 'concepts'}</span>}</div>
        {topics.length ? <>
          <div className="topic-progress-list">{visibleTopics.map(topic => <article className="topic-progress-row" key={topic.id}>
            <div className="topic-progress-copy"><h3>{topic.name}</h3>{topic.name_my && <p className="myanmar-copy">{topic.name_my}</p>}<span>{topic.unit_total ? `${topic.unit_completed}/${topic.unit_total} related items practised` : 'No matching practice evidence yet'}</span></div>
            <div className="topic-progress-bar">{topic.unit_total ? <ProgressTrack value={topic.mastery_pct}/> : <div className="progress-track unavailable" aria-label="No practice evidence"/>}</div>
            <div className="topic-progress-score"><strong>{topic.unit_total ? `${topic.mastery_pct}%` : '—'}</strong><span className={cn('topic-progress-state', topic.unit_total && masteryClass(topic.mastery_pct))}>{topic.unit_total ? masteryLabel(topic.mastery_pct) : `${topic.source_count} ${topic.source_count === 1 ? 'source' : 'sources'}`}</span></div>
          </article>)}</div>
          {topics.length > 6 && <button className="topic-progress-toggle" onClick={() => setShowAllTopics(value => !value)}>{showAllTopics ? 'Show fewer concepts' : `Show all ${topics.length} concepts`}</button>}
        </> : <div className="progress-callout"><Icon name="map"/><div><strong>Topics will appear with newly processed lectures</strong><span>Your source-level progress is already available below.</span></div></div>}
      </section>
      <section className="progress-section">
        <div className="progress-section-title"><div><span className="pill-tag">BY SOURCE</span><h2>Lecture and video progress</h2><p>See exactly where to continue in each source.</p></div></div>
        <div className="source-progress-list">{sources.map(source => <button className="source-progress-row" key={source.id} onClick={() => onSource(source.id)}>
          <div className="source-progress-thumb" style={source.thumbnail ? { backgroundImage:`url(${source.thumbnail})` } : undefined}><Icon name={source.origin.startsWith('youtube') ? 'youtube' : 'book'} size={22}/></div>
          <div className="source-progress-copy"><div><strong>{source.title}</strong><span>{source.topics.length ? source.topics.join(' · ') : 'Lecture source'}</span></div><ProgressTrack value={source.completion_pct}/><small>{source.unit_completed} of {source.unit_total} items practised</small></div>
          <div className="source-progress-score"><strong>{source.mastery_pct}%</strong><span>mastery</span><small>{source.quiz_attempted ? `${source.quiz_accuracy_pct}% quiz accuracy` : 'Quiz not started'}</small></div>
          <Icon name="chevron"/>
        </button>)}</div>
      </section>
    </>}
  </>
}

function ProgressMetric({ value, label, detail }) { return <article><strong>{value}</strong><span>{label}</span><small>{detail}</small></article> }
function ProgressTrack({ value }) { return <div className="progress-track" aria-label={`${value}% progress`}><span style={{ width:`${value}%` }}/></div> }
function masteryClass(value) { return value >= 75 ? 'strong' : value >= 35 ? 'growing' : 'new' }
function masteryLabel(value) { return value >= 75 ? 'Strong' : value >= 35 ? 'Growing' : 'Getting started' }

function Quiz({ items, bilingual, jump, toast, onCollections }) {
  const [mode,setMode]=useState('practice'), [index,setIndex]=useState(0), [answer,setAnswer]=useState(''), [checked,setChecked]=useState(false), [saving,setSaving]=useState(false), [sessionAnswers,setSessionAnswers]=useState([]), [finished,setFinished]=useState(false), [showCongratulations,setShowCongratulations]=useState(false)
  const pool = mode === 'weak' ? (items.filter(item => item.bloom !== 'recall').length ? items.filter(item => item.bloom !== 'recall') : items) : items
  if (!items.length) return <div className="empty-state"><Icon name="quiz"/><h3>No quiz questions yet</h3></div>
  const item=pool[index % pool.length], correct=answer.trim().toLowerCase()===item.answer.trim().toLowerCase()
  function next(){setIndex((index+1)%pool.length);setAnswer('');setChecked(false)}
  function changeMode(value){setMode(value);setIndex(0);setAnswer('');setChecked(false);setSessionAnswers([]);setFinished(false);setShowCongratulations(false)}
  function finish(){setFinished(true);setShowCongratulations(true)}
  async function check(){
    if (!answer || saving) return
    setSaving(true)
    try {
      const result = await api(`/quiz/${item.id}/attempts`, { method:'POST', body:JSON.stringify({ response:answer }) })
      const answers = [...sessionAnswers, { id:item.id, correct:result.correct }]
      setSessionAnswers(answers)
      if (mode === 'test') {
        if (index >= pool.length - 1) finish(); else next()
      } else setChecked(true)
    }
    catch (error) { toast(error.message, 'error') }
    finally { setSaving(false) }
  }
  const correctCount=sessionAnswers.filter(row=>row.correct).length
  return <><div className="quiz-area"><div className="quiz-modes"><button className={mode==='practice'?'active':''} onClick={()=>changeMode('practice')}>Practice</button><button className={mode==='test'?'active':''} onClick={()=>changeMode('test')}>Test</button><button className={mode==='weak'?'active':''} onClick={()=>changeMode('weak')}>Weak areas</button></div>{finished ? <div className="quiz-card quiz-finished"><span className="pill-tag">QUIZ COMPLETE</span><h2>{correctCount} of {sessionAnswers.length} correct</h2><p>Review the explanations in Practice mode, where every answer links back to the lecture.</p><button className="button primary" onClick={()=>changeMode('practice')}>Review answers</button></div> : <><div className="quiz-progress"><span>Question {index+1} of {pool.length}</span><div><i style={{width:`${(index+1)/pool.length*100}%`}}/></div><small>{item.bloom}</small></div><div className="quiz-card"><span className="pill-tag">4-OPTION MCQ</span><h2>{item.stem}{bilingual && item.stem_my && <small className="myanmar-copy">{item.stem_my}</small>}</h2><div className="options">{item.options.map((option, optionIndex)=><button className={cn(answer===option&&'selected',checked&&option===item.answer&&'correct',checked&&answer===option&&option!==item.answer&&'wrong')} onClick={()=>!checked&&setAnswer(option)} key={option}><i/><span>{option}{bilingual && item.options_my?.[optionIndex] && <small className="myanmar-copy">{item.options_my[optionIndex]}</small>}</span></button>)}</div>{!checked?<button className="button primary" disabled={!answer||saving} onClick={check}>{saving?'Saving…':mode==='test'?(index===pool.length-1?'Finish quiz':'Save & next'):'Check answer'}</button>:<div className={cn('answer-feedback',correct?'correct':'learn')}><strong>{correct?'That’s right.':'Review the answer'}</strong><p>{item.explanation}{bilingual && item.explanation_my && <span className="myanmar-copy">{item.explanation_my}</span>}</p>{!correct&&<p><b>Answer:</b> {item.answer}{bilingual && item.answer_my && <span className="myanmar-copy">{item.answer_my}</span>}</p>}<div><button className="time-button" onClick={()=>jump(item.ts_ms)}><Icon name="play"/>Watch this part</button><button className="button primary" onClick={index>=pool.length-1?finish:next}>{index>=pool.length-1?'Finish quiz':'Next question'}</button></div></div>}</div></>}</div>{showCongratulations&&<CompletionModal kind="quiz" count={pool.length} correct={correctCount} onClose={()=>setShowCongratulations(false)} onRestart={()=>changeMode(mode)} onCollections={onCollections}/>}</>
}

function MeetingArtifacts({ source, bilingual, jump, onChanged, toast }) {
  async function toggle(item){try{await api(`/actions/${item.id}`,{method:'PATCH',body:JSON.stringify({status:item.status==='done'?'open':'done'})});onChanged()}catch(e){toast(e.message,'error')}}
  async function patch(item, data){try{await api(`/artifacts/actions/${item.id}`,{method:'PATCH',body:JSON.stringify(data)});onChanged()}catch(e){toast(e.message,'error')}}
  async function edit(item){const text=window.prompt('Edit action item',item.text)?.trim();if(text)patch(item,{text})}
  const review=source.actions?.filter(x=>x.confidence<.7&&x.status!=='dismissed'), confirmed=source.actions?.filter(x=>x.confidence>=.7&&x.status!=='dismissed')
  return <div className="actions-layout"><div><div className="transcript-toolbar"><div><h2>Action items</h2><p>Confirmed work, owners, and due dates.</p></div></div>{confirmed.map(item=><div className={cn('action-row',item.status==='done'&&'done')} key={item.id}><button className="action-check" aria-label={item.status==='done'?`Mark ${item.text} as open`:`Mark ${item.text} as done`} onClick={()=>toggle(item)}>{item.status==='done'&&<Icon name="check"/>}</button><div><p>{item.text}{bilingual && item.text_my && <span className="myanmar-copy">{item.text_my}</span>}</p><span>{item.owner||'Unassigned'} {item.due_date&&`· due ${item.due_date}`} · <button className="inline-action" onClick={()=>edit(item)}>edit</button></span></div><button className="time-button" onClick={()=>jump(item.ts_ms)}>{formatTime(item.ts_ms)}</button></div>)}{review.length>0&&<><h3 className="review-label"><Icon name="alert"/> Review these</h3>{review.map(item=><div className="action-row needs-review" key={item.id}><span className="confidence">{Math.round(item.confidence*100)}%</span><div><p>{item.text}{bilingual && item.text_my && <span className="myanmar-copy">{item.text_my}</span>}</p><span>Owner: {item.owner||'unclear'} · <button className="inline-action" onClick={()=>patch(item,{confirmed:true,confidence:1})}>confirm</button> · <button className="inline-action" onClick={()=>patch(item,{status:'dismissed'})}>dismiss</button></span></div><button className="time-button" onClick={()=>jump(item.ts_ms)}>{formatTime(item.ts_ms)}</button></div>)}</>}</div><aside className="commitments"><h2>Commitments</h2><p>Things people said they would do.</p>{source.commitments?.map(item=><div key={item.id}><strong>{item.text}{bilingual && item.text_my && <span className="myanmar-copy">{item.text_my}</span>}</strong><span>{item.owner||'Unassigned'} · {item.soft_deadline||'No date'}</span></div>)}</aside></div>
}

function ArtifactRow({ item, bilingual, jump }) { return <div className="artifact-row"><span><Icon name="check"/></span><p>{item.text}{bilingual && item.text_my && <span className="myanmar-copy">{item.text_my}</span>}</p><button className="time-button" onClick={()=>jump(item.ts_ms)}>{formatTime(item.ts_ms)}</button></div> }

function SummaryEditor({ source, bilingual, onChanged, toast }) {
  const [editing, setEditing] = useState(false)
  const [text, setText] = useState(source.summary || '')
  const [busy, setBusy] = useState(false)
  useEffect(() => setText(source.summary || ''), [source.summary])
  async function save() {
    setBusy(true)
    try { await api(`/sources/${source.id}/summary`, { method:'PUT', body:JSON.stringify({ summary:text }) }); setEditing(false); onChanged() }
    catch (e) { toast(e.message, 'error') }
    finally { setBusy(false) }
  }
  async function remove() {
    if (!window.confirm('Delete this summary?')) return
    try { await api(`/sources/${source.id}/summary`, { method:'DELETE' }); setEditing(false); onChanged() }
    catch (e) { toast(e.message, 'error') }
  }
  return <section className="summary-editor">
    <div className="summary-title"><div><span className="pill-tag">SUMMARY</span><h2>{source.kind === 'meeting' ? 'Meeting summary' : 'Lecture summary'}</h2></div><button className="button secondary compact" onClick={() => setEditing(!editing)}><Icon name="edit"/>{editing ? 'Cancel' : 'Edit'}</button></div>
    {editing ? <><textarea value={text} onChange={e=>setText(e.target.value)} placeholder="Write a clear summary…"/><div className="editor-actions"><button className="button ghost-danger" disabled={!source.summary} onClick={remove}><Icon name="trash"/> Delete</button><button className="button primary" disabled={busy || !text.trim()} onClick={save}>{busy ? 'Saving…' : 'Save summary'}</button></div></> : <div className="summary-copy"><p>{source.summary || 'No summary yet. Select Edit to add one.'}</p>{bilingual && source.summary_my && <p className="myanmar-block">{source.summary_my}</p>}</div>}
  </section>
}

function greeting() { const h=new Date().getHours(); return h<12?'morning':h<18?'afternoon':'evening' }

function browserDuration(file) {
  return new Promise(resolve => {
    const element = document.createElement(file.type.startsWith('video/') ? 'video' : 'audio')
    const url = URL.createObjectURL(file)
    const done = value => { URL.revokeObjectURL(url); resolve(Number.isFinite(value) ? value : 0) }
    element.preload = 'metadata'; element.onloadedmetadata = () => done(element.duration)
    element.onerror = () => done(0); element.src = url
  })
}
