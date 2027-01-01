/**
 * HeaderMenu — responsive header controls.
 *
 * Desktop: two primary buttons stay visible + a ⋯ overflow dropdown
 *          for secondary items (grid, refresh, learn, tour).
 * Mobile:  all controls collapse into a ☰ hamburger that opens a
 *          full-screen overlay menu.
 */
import { useState, useEffect, useRef } from 'react';
import { Zap, Plus, RefreshCw, BookOpen, MoreHorizontal, X, Menu } from 'lucide-react';
import LearnButton, { Panel as LearnPanel } from './LearnPanel.jsx';

const T = {
  bg: '#0e1018', surf: '#161b27', surf2: '#1d2235', border: '#252d3d',
  text: '#e8e6f0', dim: '#8f8da8', blue: '#4299e1', green: '#52b788',
  amber: '#ed8936',
};

// ── custom grid selector (replaces native <select> for consistent font) ───────
export function GridSelect({ gridProvider, setGridProvider, availableGridProviders, fullWidth }) {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);
  const current = availableGridProviders.find(p => p.id === gridProvider);

  useEffect(() => {
    if (!open) return;
    const handler = (e) => { if (ref.current && !ref.current.contains(e.target)) setOpen(false); };
    document.addEventListener('mousedown', handler);
    return () => document.removeEventListener('mousedown', handler);
  }, [open]);

  if (!availableGridProviders.length) return null;

  return (
    <div ref={ref} data-tour="grid-select" style={{ position: 'relative', width: fullWidth ? '100%' : undefined }}>
      <button
        onClick={() => setOpen(v => !v)}
        style={{
          display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6,
          width: fullWidth ? '100%' : undefined,
          background: '#1e2535', border: `1px solid ${T.border}`, borderRadius: 6,
          color: '#e2e8f0', fontSize: 13, padding: '5px 10px', cursor: 'pointer',
          whiteSpace: 'nowrap',
        }}
      >
        <span style={{ color: '#8f8da8', fontSize: 11, marginRight: 2 }}>Energy Grid</span>
        {current?.label ?? '—'}
        <svg width="10" height="10" viewBox="0 0 10 10" fill="none" style={{ flexShrink: 0 }}>
          <path d="M2 3.5L5 6.5L8 3.5" stroke="#8f8da8" strokeWidth="1.5" strokeLinecap="round"/>
        </svg>
      </button>
      {open && (
        <div style={{
          position: 'absolute', top: 'calc(100% + 4px)',
          left: fullWidth ? 0 : undefined, right: fullWidth ? 0 : undefined,
          minWidth: '100%',
          background: T.surf2, border: `1px solid ${T.border}`, borderRadius: 8,
          boxShadow: '0 8px 24px rgba(0,0,0,0.5)', zIndex: 500, overflow: 'hidden',
        }}>
          {availableGridProviders.map(p => (
            <button
              key={p.id}
              onClick={() => { setGridProvider(p.id); setOpen(false); }}
              style={{
                display: 'block', width: '100%', textAlign: 'left',
                background: p.id === gridProvider ? T.surf : 'none',
                border: 'none', color: p.id === gridProvider ? '#e2e8f0' : T.dim,
                fontSize: 13, padding: '9px 14px', cursor: 'pointer',
                borderBottom: `1px solid ${T.border}`,
              }}
            >
              {p.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

// ── desktop ⋯ overflow dropdown ───────────────────────────────────────────────
export function OverflowMenu({ onRefresh, onTour }) {
  const [open, setOpen] = useState(false);
  const [learnOpen, setLearnOpen] = useState(false);
  const ref = useRef(null);

  useEffect(() => {
    if (!open) return;
    const handler = (e) => { if (ref.current && !ref.current.contains(e.target)) setOpen(false); };
    document.addEventListener('mousedown', handler);
    return () => document.removeEventListener('mousedown', handler);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e) => { if (e.key === 'Escape') setOpen(false); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open]);

  const itemStyle = {
    display: 'flex', alignItems: 'center', gap: 8, width: '100%',
    background: 'none', border: 'none', color: T.text, fontSize: 13,
    padding: '9px 14px', cursor: 'pointer', textAlign: 'left',
    borderRadius: 0,
  };

  return (
    <>
      <div ref={ref} style={{ position: 'relative' }}>
        <button
          className="btn-secondary"
          onClick={() => setOpen(v => !v)}
          title="More options"
          style={{ padding: '5px 10px' }}
        >
          <MoreHorizontal size={15}/>
        </button>

        {open && (
          <div style={{
            position: 'absolute', top: 'calc(100% + 6px)', right: 0, zIndex: 400,
            background: T.surf2, border: `1px solid ${T.border}`, borderRadius: 8,
            minWidth: 180, boxShadow: '0 8px 24px rgba(0,0,0,0.5)',
            display: 'flex', flexDirection: 'column', overflow: 'hidden',
          }}>
            <button style={itemStyle} onClick={() => { onRefresh(); setOpen(false); }}>
              <RefreshCw size={13} color={T.dim}/> Refresh data
            </button>
            <button style={{ ...itemStyle, borderTop: `1px solid ${T.border}` }}
              onClick={() => { setOpen(false); setLearnOpen(true); }}>
              <BookOpen size={13} color={T.dim}/> Learn
            </button>
            <button style={{ ...itemStyle, borderTop: `1px solid ${T.border}` }}
              onClick={() => { setOpen(false); setTimeout(onTour, 80); }}>
              <span style={{ fontSize: 13, color: T.dim, width: 13, textAlign: 'center' }}>?</span> Guided tour
            </button>
          </div>
        )}
      </div>

      {/* Learn panel lives outside the dropdown so closing the dropdown can't unmount it */}
      {learnOpen && <LearnPanel onClose={() => setLearnOpen(false)} />}
    </>
  );
}


// ── mobile hamburger ──────────────────────────────────────────────────────────
export function HamburgerMenu({
  liveMode, setLiveMode,
  gridProvider, setGridProvider, availableGridProviders,
  onSimulate, onRefresh, onTour,
}) {
  const [open, setOpen] = useState(false);

  useEffect(() => {
    if (!open) return;
    const onKey = (e) => { if (e.key === 'Escape') setOpen(false); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open]);

  // Prevent body scroll when open
  useEffect(() => {
    document.body.style.overflow = open ? 'hidden' : '';
    return () => { document.body.style.overflow = ''; };
  }, [open]);

  const close = () => setOpen(false);

  const rowStyle = {
    display: 'flex', alignItems: 'center', justifyContent: 'space-between',
    padding: '14px 20px', borderBottom: `1px solid ${T.border}`,
  };
  const labelStyle = { fontSize: 14, color: T.dim };

  return (
    <>
      <button
        className="btn-secondary"
        onClick={() => setOpen(true)}
        aria-label="Open menu"
        style={{ padding: '6px 10px', lineHeight: 0 }}
      >
        <Menu size={18}/>
      </button>

      {open && (
        <>
          {/* backdrop */}
          <div onClick={close} style={{ position: 'fixed', inset: 0, background: 'rgba(0,0,0,0.6)', zIndex: 300 }}/>
          {/* drawer */}
          <div style={{
            position: 'fixed', top: 0, left: 0, right: 0,
            background: T.surf, zIndex: 301,
            borderBottom: `1px solid ${T.border}`,
            boxShadow: '0 8px 32px rgba(0,0,0,0.5)',
          }}>
            {/* drawer header */}
            <div style={{
              display: 'flex', alignItems: 'center', justifyContent: 'space-between',
              padding: '14px 20px', borderBottom: `1px solid ${T.border}`,
              background: T.surf2,
            }}>
              <span style={{ fontWeight: 700, fontSize: 15 }}>Menu</span>
              <button onClick={close} style={{ background: 'none', border: `1px solid ${T.border}`, borderRadius: 6, padding: '6px 8px', cursor: 'pointer', color: T.text, lineHeight: 0 }}>
                <X size={14}/>
              </button>
            </div>

            {/* Live Metrics */}
            <div style={rowStyle}>
              <span style={labelStyle}>Live Metrics</span>
              <button
                data-tour="live-toggle"
                className={liveMode ? 'btn-primary' : 'btn-secondary'}
                onClick={() => { setLiveMode(v => !v); close(); }}
                style={{ fontSize: 13 }}
              >
                <Zap size={13} style={{ verticalAlign: 'middle', marginRight: 4 }}/>
                {liveMode ? 'ON' : 'OFF'}
              </button>
            </div>

            {/* Grid source */}
            {availableGridProviders.length > 0 && (
              <div style={{ ...rowStyle, flexDirection: 'column', alignItems: 'flex-start', gap: 8 }}>
                <span style={labelStyle}>Energy Grid</span>
                <GridSelect
                  gridProvider={gridProvider}
                  setGridProvider={(v) => { setGridProvider(v); }}
                  availableGridProviders={availableGridProviders}
                  fullWidth
                />
              </div>
            )}

            {/* Simulate */}
            <div style={{ padding: '12px 20px', borderBottom: `1px solid ${T.border}` }}>
              <button
                data-tour="add-app"
                className="btn-primary"
                style={{ width: '100%', justifyContent: 'center' }}
                onClick={() => { onSimulate(); close(); }}
              >
                <Plus size={14} style={{ verticalAlign: 'middle', marginRight: 4 }}/>Simulate Your App
              </button>
            </div>

            {/* Refresh */}
            <div style={{ padding: '12px 20px', borderBottom: `1px solid ${T.border}` }}>
              <button
                className="btn-secondary"
                style={{ width: '100%', justifyContent: 'center' }}
                onClick={() => { onRefresh(); close(); }}
              >
                <RefreshCw size={13} style={{ verticalAlign: 'middle', marginRight: 4 }}/>Refresh
              </button>
            </div>

            {/* Learn */}
            <div style={{ padding: '12px 20px', borderBottom: `1px solid ${T.border}` }}>
              <LearnButton fullWidth/>
            </div>

            {/* Tour */}
            <div style={{ padding: '12px 20px' }}>
              <button
                className="btn-secondary"
                style={{ width: '100%', justifyContent: 'center' }}
                onClick={() => { onTour(); close(); }}
              >
                ? Guided Tour
              </button>
            </div>
          </div>
        </>
      )}
    </>
  );
}
