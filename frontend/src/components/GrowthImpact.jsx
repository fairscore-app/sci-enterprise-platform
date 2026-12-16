/**
 * GrowthImpact — Jevon's Paradox visualiser + SCI baseline tracker
 *
 * Phase 1: Shows how total carbon changes as usage scales, even when SCI
 *   improves. Works for all app types; adds AI/streaming-specific callouts.
 *
 * Phase 2: Persists a named SCI snapshot to localStorage so users can track
 *   whether efficiency is genuinely improving over time — and whether that
 *   improvement is enough to offset growth.
 *
 * Props:
 *   app            — SCI result object from the backend
 *   expectedGrowth — number (1 | 2 | 5 | 10 | 100), default 10
 */

import { useState, useEffect } from 'react';
import { TriangleAlert, TrendingDown, BookmarkPlus, BookmarkCheck, Trash2 } from 'lucide-react';
import { T, fmt, fmtLarge } from '../theme.js';

const SCENARIOS = [
  { mult: 2,   label: '2×' },
  { mult: 5,   label: '5×' },
  { mult: 10,  label: '10×' },
  { mult: 100, label: '100×' },
];

const AI_UNITS     = ['inference', 'token', 'ml-inference', 'build'];
const STREAM_UNITS = ['streaming-hour'];

const STORAGE_KEY = (appName) => `fairscore_sci_baseline_${appName}`;

function breakEvenImprovement(mult) {
  return ((1 - 1 / mult) * 100).toFixed(0);
}

function pctChange(current, previous) {
  if (!previous || previous === 0) return null;
  return ((current - previous) / previous) * 100;
}

function formatTs(iso) {
  try {
    return new Date(iso).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
  } catch {
    return iso;
  }
}

export default function GrowthImpact({ app, expectedGrowth = 10 }) {
  const [baseline, setBaseline] = useState(null);
  const [editBaseline, setEditBaseline] = useState(null);
  const [activeMult, setActiveMult] = useState(null);
  const [savedFlash, setSavedFlash] = useState(false);
  const isCustom = !!app?.is_custom;

  // Built-in apps: baseline from config.json via API response
  // Custom apps: baseline from localStorage
  useEffect(() => {
    if (!app?.app_name || !app?.sci) return;
    if (!isCustom) {
      setBaseline(app.baseline || null);
      setEditBaseline(null);
    } else {
      try {
        const raw = localStorage.getItem(STORAGE_KEY(app.app_name));
        const parsed = raw ? JSON.parse(raw) : null;
        setBaseline(parsed);
        setEditBaseline(parsed ? { sci: parsed.sci, carbon_gco2e: parsed.carbon_gco2e, functional_unit_count: parsed.functional_unit_count } : null);
      } catch {
        setBaseline(null);
        setEditBaseline(null);
      }
    }
  }, [app?.app_name, app?.baseline, isCustom]);

  if (!app?.sci || !app?.carbon_gco2e || !app?.functional_unit_count) return null;

  const currentCarbon = app.carbon_gco2e;
  const currentUnits  = app.functional_unit_count;
  const sci           = app.sci;
  const fuLabel       = app.functional_unit || 'unit';
  const highlightMult = Number(expectedGrowth);

  const isAI     = AI_UNITS.some(u => fuLabel.toLowerCase().includes(u));
  const isStream = STREAM_UNITS.some(u => fuLabel.toLowerCase().includes(u));

  const saveBaseline = () => {
    const snap = {
      sci,
      carbon_gco2e:          currentCarbon,
      functional_unit_count: currentUnits,
      timestamp:             new Date().toISOString(),
      app_name:              app.app_name,
    };
    localStorage.setItem(STORAGE_KEY(app.app_name), JSON.stringify(snap));
    setBaseline(snap);
    setEditBaseline({ sci, carbon_gco2e: currentCarbon, functional_unit_count: currentUnits });
  };

  const saveEditedBaseline = () => {
    if (!editBaseline) return;
    const snap = {
      sci:                   Number(editBaseline.sci),
      carbon_gco2e:          Number(editBaseline.carbon_gco2e),
      functional_unit_count: Number(editBaseline.functional_unit_count),
      timestamp:             baseline?.timestamp || new Date().toISOString().slice(0, 10),
      app_name:              app.app_name,
    };
    localStorage.setItem(STORAGE_KEY(app.app_name), JSON.stringify(snap));
    setBaseline(snap);
    setSavedFlash(true);
    setTimeout(() => setSavedFlash(false), 2000);
  };

  const clearBaseline = () => {
    localStorage.removeItem(STORAGE_KEY(app.app_name));
    setBaseline(null);
    setEditBaseline(null);
  };

  // Deltas: custom apps use the editable baseline so changes reflect live
  const displayBaseline = isCustom && editBaseline ? editBaseline : baseline;
  const sciDelta    = displayBaseline ? pctChange(sci, Number(displayBaseline.sci)) : null;
  const carbonDelta = displayBaseline ? pctChange(currentCarbon, Number(displayBaseline.carbon_gco2e)) : null;
  const sciImproved = sciDelta !== null && sciDelta < 0;
  const sciWorse    = sciDelta !== null && sciDelta > 0;

  return (
    <div style={{
      background: T.surf, border: `1px solid ${T.border}`, borderRadius: 12,
      padding: 20, marginBottom: 20,
    }}>
      {/* Header */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 16 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <TrendingDown size={16} style={{ color: T.amber }} />
          <span style={{ fontWeight: 700, fontSize: 15, color: T.text }}>Carbon Growth Sensitivity</span>
        </div>
        <span style={{
          fontSize: 11, fontWeight: 600, padding: '2px 8px', borderRadius: 4,
          background: T.amber + '22', color: T.amber, border: `1px solid ${T.amber}44`,
        }}>Jevon's Paradox</span>
      </div>

      {/* Current metrics */}
      <div style={{
        display: 'flex', gap: 12, marginBottom: 16,
        padding: '12px 14px', background: T.bg, borderRadius: 8,
      }}>
        <div style={{ flex: 1 }}>
          <div style={{ fontSize: 11, color: T.dim, marginBottom: 4 }}>Total carbon now</div>
          <div style={{ fontSize: 22, fontWeight: 700, color: T.text }}>{fmtLarge(currentCarbon)}</div>
          <div style={{ fontSize: 11, color: T.dim }}>gCO₂eq / hr</div>
        </div>
        <div style={{ flex: 1 }}>
          <div style={{ fontSize: 11, color: T.dim, marginBottom: 4 }}>Usage now</div>
          <div style={{ fontSize: 22, fontWeight: 700, color: T.text }}>{fmtLarge(currentUnits)}</div>
          <div style={{ fontSize: 11, color: T.dim }}>{fuLabel} / hr</div>
        </div>
        <div style={{ flex: 1 }}>
          <div style={{ fontSize: 11, color: T.dim, marginBottom: 4 }}>Efficiency (SCI)</div>
          <div style={{ fontSize: 22, fontWeight: 700, color: T.green }}>{sci.toFixed(6)}</div>
          <div style={{ fontSize: 11, color: T.dim }}>gCO₂eq / {fuLabel}</div>
        </div>
      </div>

      {/* ── Baseline tracker ──────────────────────────────────────────────── */}
      {baseline ? (
        <div style={{
          marginBottom: 16, padding: '12px 14px', borderRadius: 8,
          background: T.surf2, border: `1px solid ${sciImproved ? T.green + '55' : sciWorse ? T.red + '55' : T.border}`,
        }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 10 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <BookmarkCheck size={13} style={{ color: sciImproved ? T.green : sciWorse ? T.red : T.dim }} />
              <span style={{ fontSize: 12, fontWeight: 600, color: T.dim }}>
                Baseline set {formatTs(baseline.timestamp)}
              </span>
            </div>
            {isCustom && (
              <button onClick={clearBaseline} style={btnStyle(T.red)} title="Remove baseline">
                <Trash2 size={11} />
              </button>
            )}
          </div>

          {isCustom && editBaseline ? (
            <div>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 10, marginBottom: 10 }}>
                {[
                  { label: 'SCI then', key: 'sci', unit: `gCO₂eq/${fuLabel}` },
                  { label: 'Total carbon then', key: 'carbon_gco2e', unit: 'gCO₂eq/hr' },
                  { label: 'Usage then', key: 'functional_unit_count', unit: `${fuLabel}/hr` },
                ].map(({ label, key, unit }) => {
                  const current = key === 'sci' ? sci : key === 'carbon_gco2e' ? currentCarbon : currentUnits;
                  const delta = pctChange(current, Number(editBaseline[key]));
                  return (
                    <div key={key}>
                      <div style={{ fontSize: 10, color: T.dim, marginBottom: 4 }}>{label}</div>
                      <input
                        type="number"
                        min="0"
                        value={editBaseline[key]}
                        onChange={e => setEditBaseline(prev => ({ ...prev, [key]: e.target.value }))}
                        style={{ background: T.bg, border: `1px solid ${T.border}`, borderRadius: 4, color: T.text, fontSize: 13, fontWeight: 600, padding: '4px 8px', width: '100%', outline: 'none' }}
                      />
                      {delta !== null && (
                        <div style={{ fontSize: 11, color: delta < 0 ? T.green : delta > 0 ? T.red : T.dim, marginTop: 3 }}>
                          {delta < 0 ? '▼' : delta > 0 ? '▲' : '—'} {Math.abs(delta).toFixed(1)}%
                        </div>
                      )}
                      <div style={{ fontSize: 10, color: T.dim }}>{unit}</div>
                    </div>
                  );
                })}
              </div>
              <button onClick={saveEditedBaseline} style={btnStyle(savedFlash ? T.green : T.blue)}>
                {savedFlash ? 'Saved ✓' : 'Save baseline'}
              </button>
            </div>
          ) : (
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 10 }}>
              <BaselineStat
                label="SCI then"
                value={baseline.sci.toFixed(6)}
                delta={sciDelta}
                unit={`gCO₂eq/${fuLabel}`}
                lowerIsBetter
              />
              <BaselineStat
                label="Total carbon then"
                value={fmtLarge(baseline.carbon_gco2e)}
                delta={carbonDelta}
                unit="gCO₂eq/hr"
                lowerIsBetter
              />
              <BaselineStat
                label="Usage then"
                value={fmtLarge(baseline.functional_unit_count)}
                delta={pctChange(currentUnits, Number(baseline.functional_unit_count))}
                unit={`${fuLabel}/hr`}
                lowerIsBetter={false}
              />
            </div>
          )}

          {/* Insight: did efficiency improvement outpace growth? */}
          {sciImproved && carbonDelta !== null && (
            <div style={{ marginTop: 10, fontSize: 11, lineHeight: 1.65, color: T.dim }}>
              {carbonDelta < 0 ? (
                <>
                  <span style={{ color: T.green, fontWeight: 600 }}>
                    Efficiency ahead of growth.{' '}
                  </span>
                  SCI improved {Math.abs(sciDelta).toFixed(1)}% and total carbon dropped{' '}
                  {Math.abs(carbonDelta).toFixed(1)}% — optimisations are outpacing scale.
                </>
              ) : (
                <>
                  <span style={{ color: T.amber, fontWeight: 600 }}>
                    Jevon's Paradox in effect.{' '}
                  </span>
                  SCI improved {Math.abs(sciDelta).toFixed(1)}% but total carbon still grew{' '}
                  {carbonDelta.toFixed(1)}% — growth erased the efficiency gains.
                </>
              )}
            </div>
          )}
          {sciWorse && (
            <div style={{ marginTop: 10, fontSize: 11, lineHeight: 1.65, color: T.dim }}>
              <span style={{ color: T.red, fontWeight: 600 }}>Efficiency regressed. </span>
              SCI worsened {Math.abs(sciDelta).toFixed(1)}% since baseline — investigate
              infra changes, region shifts, or rising grid intensity.
            </div>
          )}
        </div>
      ) : isCustom ? (
        <div style={{
          marginBottom: 16, padding: '10px 14px', borderRadius: 8,
          background: T.bg, border: `1px dashed ${T.border}`,
          display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12,
        }}>
          <div>
            <div style={{ fontSize: 12, fontWeight: 600, color: T.dim, marginBottom: 2 }}>No baseline set</div>
            <div style={{ fontSize: 11, color: T.dim }}>
              Save today's SCI to track efficiency improvements over time.
            </div>
          </div>
          <button onClick={saveBaseline} style={btnStyle(T.green)}>
            <BookmarkPlus size={12} style={{ verticalAlign: 'middle', marginRight: 4 }} />
            Set Baseline
          </button>
        </div>
      ) : null}

      {/* Scenario table */}
      <div style={{ marginBottom: 14 }}>
        <div style={{
          display: 'grid', gridTemplateColumns: '60px 1fr 1fr 1fr',
          gap: 6, fontSize: 11, color: T.dim, fontWeight: 600,
          textTransform: 'uppercase', letterSpacing: 0.5,
          padding: '0 10px', marginBottom: 6,
        }}>
          <span>Growth</span>
          <span>Total carbon/hr</span>
          <span>vs now</span>
          <span>SCI must improve by</span>
        </div>

        {SCENARIOS.map(({ mult, label }) => {
          const newCarbon    = currentCarbon * mult;
          const changePct    = (mult - 1) * 100;
          const breakEven    = breakEvenImprovement(mult);
          const isExpected   = mult === highlightMult;
          const isActive     = mult === (activeMult ?? highlightMult);
          const actualImprovement = sciDelta !== null ? Math.abs(sciDelta) : null;
          const covered = actualImprovement !== null && sciImproved && actualImprovement >= Number(breakEven);

          return (
            <div key={mult}
              onClick={() => setActiveMult(mult)}
              style={{
                display: 'grid', gridTemplateColumns: '60px 1fr 1fr 1fr',
                gap: 6, fontSize: 13, padding: '9px 10px', borderRadius: 7,
                marginBottom: 4, alignItems: 'center', cursor: 'pointer',
                background: isActive ? T.amber + '18' : T.surf2,
                border: `1px solid ${isActive ? T.amber + '55' : 'transparent'}`,
                transition: 'background .15s, border-color .15s',
              }}>
              <span style={{ fontWeight: 700, color: isActive ? T.amber : T.text }}>
                {label}{isExpected && ' ★'}
              </span>
              <span style={{ color: mult >= 10 ? T.red : T.amber, fontWeight: 600 }}>
                {fmtLarge(newCarbon)} gCO₂eq
              </span>
              <span style={{ color: T.dim }}>+{fmt(changePct, 0)}%</span>
              <span style={{ color: covered ? T.green : mult >= 10 ? T.red : T.amber }}>
                {breakEven}% reduction needed
                {covered && <span style={{ marginLeft: 5, fontSize: 10, color: T.green }}>✓ covered</span>}
              </span>
            </div>
          );
        })}
      </div>

      {/* Key insight */}
      <div style={{
        padding: '12px 14px', borderRadius: 8,
        background: T.bg, borderLeft: `3px solid ${T.amber}`,
        fontSize: 12, lineHeight: 1.7, color: T.dim,
      }}>
        <span style={{ color: T.amber, fontWeight: 700 }}>
          <TriangleAlert size={12} style={{ verticalAlign: 'middle', marginRight: 5 }} />
          Jevon's Paradox:{' '}
        </span>
        {(() => {
          const m = activeMult ?? highlightMult;
          return m > 1 ? (
            <>
              At <strong style={{ color: T.text }}>{m}× usage growth</strong>, total carbon
              reaches <strong style={{ color: T.amber }}>{fmtLarge(currentCarbon * m)} gCO₂eq/hr</strong>.
              To keep total carbon flat, SCI must improve by{' '}
              <strong style={{ color: T.red }}>{breakEvenImprovement(m)}%</strong> — from{' '}
              {sci.toFixed(6)} to {(sci / m).toFixed(6)} gCO₂eq/{fuLabel}.{' '}
              Efficiency improvements alone are rarely enough; growth must also be governed.
            </>
          ) : (
            <>Usage is flat — no rebound effect at current scale. Monitor as the app grows.</>
          );
        })()}
      </div>

      {/* AI-specific callout */}
      {isAI && (
        <div style={{
          marginTop: 10, padding: '10px 14px', borderRadius: 8,
          background: T.purple + '15', border: `1px solid ${T.purple}44`,
          fontSize: 12, color: T.dim, lineHeight: 1.65,
        }}>
          <span style={{ color: T.purple, fontWeight: 600 }}>AI workload note: </span>
          AI and ML inference commonly grows 10–1,000× as features are added and workflows automate.
          Each new feature or agent that calls this model is a multiplier on total token usage — not
          an addition. Track total carbon alongside per-inference SCI.
        </div>
      )}

      {/* Streaming-specific callout */}
      {isStream && (
        <div style={{
          marginTop: 10, padding: '10px 14px', borderRadius: 8,
          background: T.blue + '15', border: `1px solid ${T.blue}44`,
          fontSize: 12, color: T.dim, lineHeight: 1.65,
        }}>
          <span style={{ color: T.blue, fontWeight: 600 }}>Streaming note: </span>
          Viral content, algorithm recommendations, and autoplay drive sudden 10–100× spikes in
          streaming hours. CDN efficiency improvements and adaptive bitrate lower SCI per hour —
          but a single trending video can erase months of efficiency gains in total carbon.
        </div>
      )}
    </div>
  );
}

// ── Sub-components ─────────────────────────────────────────────────────────

function BaselineStat({ label, value, delta, unit, lowerIsBetter }) {
  const improved = delta !== null && (lowerIsBetter ? delta < 0 : delta > 0);
  const worsened = delta !== null && (lowerIsBetter ? delta > 0 : delta < 0);
  const color = improved ? T.green : worsened ? T.red : T.dim;
  const arrow = delta === null ? '' : delta < 0 ? '▼' : delta > 0 ? '▲' : '—';

  return (
    <div>
      <div style={{ fontSize: 10, color: T.dim, marginBottom: 2 }}>{label}</div>
      <div style={{ fontSize: 13, fontWeight: 600, color: T.dim }}>{value}</div>
      {delta !== null && (
        <div style={{ fontSize: 11, color, marginTop: 2 }}>
          {arrow} {Math.abs(delta).toFixed(1)}%
        </div>
      )}
      <div style={{ fontSize: 10, color: T.dim }}>{unit}</div>
    </div>
  );
}

function btnStyle(accent) {
  return {
    background: accent + '22',
    border: `1px solid ${accent}55`,
    borderRadius: 5,
    color: accent,
    fontSize: 11,
    fontWeight: 600,
    padding: '4px 10px',
    cursor: 'pointer',
    whiteSpace: 'nowrap',
    display: 'flex',
    alignItems: 'center',
    gap: 4,
  };
}
