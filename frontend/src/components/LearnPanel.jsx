import { X, ChevronDown, ChevronRight, BookOpen } from 'lucide-react';
import { useState, useEffect } from 'react';
import { createPortal } from 'react-dom';

const T = {
  bg: '#0e1018', surf: '#161b27', surf2: '#1d2235', border: '#252d3d',
  text: '#e8e6f0', dim: '#8f8da8', blue: '#4299e1', green: '#52b788',
  amber: '#ed8936', red: '#f56565', purple: '#b48af7',
};

const SECTIONS = [
  {
    title: 'SCI Basics',
    color: T.green,
    entries: [
      {
        term: 'SCI (Software Carbon Intensity)',
        def: 'Grams of CO₂ equivalent your app emits per functional unit. Lower is better. It\'s a rate — not a total — so it stays comparable even as your app scales.',
        example: 'SCI = 0.005 gCO₂e / page_view means each page view emits 5 milligrams of carbon.',
      },
      {
        term: 'Functional Unit',
        def: 'The action your app performs that you divide carbon by. Must match what your app actually does.',
        example: 'A music app uses "listening-hour". A CI pipeline uses "build-run". A website uses "page_view". Picking the wrong unit makes comparisons meaningless.',
      },
      {
        term: 'Operational Carbon',
        def: 'CO₂ from the electricity your servers consume while running. Depends on grid carbon intensity, CPU/memory/network usage, and PUE.',
        example: 'Running a server in Montreal (99% renewable) emits far less operational carbon than the same workload in a coal-heavy region.',
      },
      {
        term: 'Embodied Carbon',
        def: 'CO₂ already emitted when the hardware was manufactured. FairScore allocates your share based on how long you use the server relative to its full lifespan.',
        example: 'A server with 500 kg embodied carbon over a 4-year life allocates ~125 kg/year to your workload.',
      },
      {
        term: 'Card Colors',
        def: 'Green = best SCI in your visible set. Amber = middle third. Red = highest. Colors recalibrate every time you add, remove, or filter a card — they\'re relative, not absolute.',
        example: 'If you clone a card and tune it down, the original may shift from green to amber as the new card takes best-in-class.',
      },
    ],
  },
  {
    title: 'Simulate Your App Fields',
    color: T.blue,
    entries: [
      {
        term: 'Server Type',
        def: 'The hardware spec of one machine — CPU cores, RAM, TDP (thermal design power), and embodied carbon. Determines how much energy a single server uses.',
        example: 'aws-c5-4xlarge = 16 vCPUs, 32 GB RAM, ~135 W TDP. A smaller instance like aws-t3-medium uses ~20 W — 6× less per server.',
      },
      {
        term: 'Region',
        def: 'Where your servers run. Each region has a grid carbon intensity (gCO₂/kWh). Greener grids cut operational carbon directly.',
        example: 'ca-central-1 (Montreal) is 99% renewable at ~20 gCO₂/kWh. us-east-1 (Virginia) is ~390 gCO₂/kWh. Same workload = 20× difference in operational carbon.',
      },
      {
        term: 'Server Count',
        def: 'How many identical instances run your app in parallel. Total carbon and energy scale linearly with this number.',
        example: '3 servers at count=3 triples your total carbon vs. 1 server — but SCI stays the same if your functional unit count also scales with capacity.',
      },
      {
        term: 'CPU / Memory %',
        def: 'Average utilization per server across the measurement window. Enter the typical utilization of one machine — the pipeline multiplies energy by server count to get the system total.',
        example: 'A batch job might spike to 90% CPU. A mostly-idle API server might sit at 5%. Idle servers still consume ~12% of their max power (the TEADS idle floor).',
      },
      {
        term: 'Outbound data traffic (Network Egress)',
        def: 'Outbound bandwidth per server, in Gbps. The pipeline multiplies this by server count. Enter per-server egress, not total app egress — e.g. if 3 servers each send 1 Gbps, enter 1.',
        example: 'A video streaming server sending 2.8 Gbps continuously adds significant energy vs. a text API server sending near-zero. This is why streaming apps have higher SCI than simple APIs.',
      },
      {
        term: 'Functional Unit Type',
        def: 'The event category you\'re measuring per. Must match the nature of the workload.',
        example: '"streaming-hour" adds an estimate for the energy viewers\' devices use while watching. "listening-hour" and "page_view" only measure the carbon from the cloud or physical machines hosting the app — not what happens on the user\'s device.',
      },
      {
        term: 'Functional Units / Hour',
        def: 'How many of those events happen in a typical hour. SCI divides total hourly carbon by this number.',
        example: 'A music app with 283,000 listening-hours per hour and 20 g total hourly carbon → SCI = 20 / 283,000 = 0.00007 gCO₂e / listening-hour.',
      },
    ],
  },
  {
    title: 'CA-CRI — Resilience Score',
    color: T.purple,
    entries: [
      {
        term: 'What is CA-CRI?',
        def: 'Carbon-Aware Component Resilience Index. It measures how much of your infrastructure exists purely for redundancy vs. doing useful work. High redundancy = lower risk but higher carbon cost.',
        example: 'A score of 85 means your resilience setup is well-matched to your SLA. A score of 30 means you\'re carrying far more standby capacity than your RTO actually requires.',
      },
      {
        term: 'RTO (Recovery Time Objective)',
        def: 'The maximum acceptable downtime if your app fails — in minutes. This is your SLA floor, not a target boot time.',
        example: 'RTO = 5 min means users can tolerate a 5-minute outage. If your server takes 3 min to boot and 15 min to warm up, cold-start alone can\'t meet that RTO.',
      },
      {
        term: 'VM Boot Time',
        def: 'How long a server actually takes to start from stopped. Combined with warm-up buffer, this determines whether cold-start failover is fast enough for your RTO.',
        example: 'Boot = 3 min + warm-up = 15 min = 18 min total. If RTO = 5 min, you need pre-warmed hot standbys running at all times.',
      },
      {
        term: 'Failover Share',
        def: 'The fraction of your fleet that exists purely as standby. High values mean most of your servers are idle backup, which inflates carbon without serving users.',
        example: 'Failover share = 95% with 20 servers means 19 servers are on standby for 1 active server. CA-CRI will flag this as over-provisioned and suggest scaling down.',
      },
      {
        term: 'Hardware Age (years)',
        def: 'How old the physical servers are. Older hardware is less energy-efficient and closer to end-of-life. The tool factors this into whether a hardware refresh would reduce SCI.',
        example: 'A 1-year-old server is well within efficient life. At 4+ years the tool may recommend replacing it — newer generations typically deliver 20–40% better performance per watt.',
      },
      {
        term: 'Warm-up Buffer',
        def: 'How long after boot before your app can actually serve traffic. This is separate from OS boot time — it\'s application-level initialization.',
        example: 'A JVM service needs 15 min to JIT-compile hot paths and fill caches. A Go binary might be ready in 2 seconds. This directly affects how much pre-warmed standby you need.',
      },
      {
        term: 'Peak Hours (optional)',
        def: 'The busiest window of the day, in 24-hour format. Outside this window the tool checks whether standby servers could be safely retired to save carbon.',
        example: 'Peak 8–17 means 9 AM–5 PM. From 5 PM to 9 AM, if traffic drops 80%, CA-CRI may recommend scaling to 1 server instead of 5 — cutting overnight carbon by 80%.',
      },
      {
        term: 'How the R Score is Calculated',
        def: 'R combines four factors: L (age-adjusted failure likelihood), I (per-server impact = 1 ÷ server count), D (dependency exposure = 1 − failover share), and Ψ (recovery ratio = (detect + restore) ÷ RTO). Formula: R = 1 − L × I × D × Ψ. Because I = 1 ÷ N, more servers means each failure matters less — so fleet size is baked directly into the resilience score.',
        example: 'Three fleets, all at 50% CPU:\n\nGood (new HW, 30% failover, 2 min restore, RTO 10 min)\n  2 servers → R = 0.978   10 servers → R = 0.996\n\nModerate (2yr HW, 20% failover, 3 min restore, RTO 5 min)\n  2 servers → R = 0.813   10 servers → R = 0.963\n\nPoor (3yr HW, 5% failover, 5 min restore, RTO 6 min)\n  2 servers → R = 0.533   10 servers → R = 0.907\n\nThe poor fleet scores R = 0.953 for the whole app under the old formula — it looked fine. With per-server impact (I = 1/N), 2 servers correctly drops to R = 0.533.',
      },
      {
        term: 'Resilience Floor — Minimum Safe Server Count',
        def: 'The minimum number of servers your resilience parameters require to keep R ≥ 0.90, regardless of CPU load. Derived as: ceil(L × D × Ψ ÷ 0.10). If utilisation says you could run fewer servers but the floor is higher, resilience is the binding constraint — not capacity.',
        example: 'Good params → floor = 1. Run as few as utilisation allows.\n\nModerate params → floor = 4. Running 2 servers drops R to 0.813 — a single failure puts 50% of capacity at risk and you cannot recover within RTO.\n\nPoor params → floor = 10. With 5 servers and poor failover, R = 0.813. The recommendation flags: add servers or improve failover share and boot time before scaling down.',
      },
    ],
  },
];

function Section({ section }) {
  const [open, setOpen] = useState(true);
  return (
    <div style={{ marginBottom: 12 }}>
      <button
        onClick={() => setOpen(v => !v)}
        style={{
          width: '100%', display: 'flex', alignItems: 'center', justifyContent: 'space-between',
          background: T.surf2, border: `1px solid ${T.border}`, borderRadius: open ? '8px 8px 0 0' : 8,
          padding: '10px 14px', cursor: 'pointer', color: T.text,
        }}
      >
        <span style={{ fontWeight: 700, fontSize: 14, color: section.color }}>{section.title}</span>
        {open ? <ChevronDown size={14} color={T.dim}/> : <ChevronRight size={14} color={T.dim}/>}
      </button>
      {open && (
        <div style={{ border: `1px solid ${T.border}`, borderTop: 'none', borderRadius: '0 0 8px 8px', overflow: 'hidden' }}>
          {section.entries.map((entry, i) => (
            <div key={i} style={{
              padding: '12px 14px',
              borderBottom: i < section.entries.length - 1 ? `1px solid ${T.border}` : 'none',
              background: i % 2 === 0 ? T.surf : T.surf2,
            }}>
              <div style={{ fontWeight: 600, fontSize: 13, color: T.text, marginBottom: 4 }}>{entry.term}</div>
              <div style={{ fontSize: 13, color: T.dim, lineHeight: 1.55, marginBottom: 6 }}>{entry.def}</div>
              <div style={{
                fontSize: 12, color: T.text, background: T.bg,
                border: `1px solid ${T.border}`, borderRadius: 6,
                padding: '6px 10px', lineHeight: 1.5,
              }}>
                <span style={{ color: section.color, fontWeight: 600, marginRight: 4 }}>Example:</span>
                {entry.example}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export function Panel({ onClose }) {
  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  return createPortal(
    <>
      {/* backdrop */}
      <div onClick={onClose} style={{ position: 'fixed', inset: 0, background: '#00000066', zIndex: 200 }}/>
      {/* panel */}
      <div style={{
        position: 'fixed', top: 0, right: 0, bottom: 0,
        width: '100%', maxWidth: 520,
        background: T.surf, borderLeft: `1px solid ${T.border}`,
        zIndex: 201, overflowX: 'hidden', overflowY: 'auto', display: 'flex', flexDirection: 'column',
      }}>
        {/* header */}
        <div style={{
          padding: '14px 16px', borderBottom: `1px solid ${T.border}`,
          background: T.surf2, display: 'flex', justifyContent: 'space-between',
          alignItems: 'center', flexShrink: 0, position: 'sticky', top: 0, zIndex: 1,
        }}>
          <div>
            <div style={{ fontWeight: 700, fontSize: 16 }}>Learn</div>
            <div style={{ fontSize: 12, color: T.dim, marginTop: 2 }}>Concepts, fields, and examples explained.</div>
          </div>
          <button
            onClick={onClose}
            style={{ background: 'none', border: `1px solid ${T.border}`, borderRadius: 6, padding: '6px 8px', cursor: 'pointer', color: T.text, lineHeight: 0 }}
          >
            <X size={14}/>
          </button>
        </div>

        {/* content */}
        <div style={{ padding: 16, flex: 1 }}>
          {SECTIONS.map(section => (
            <Section key={section.title} section={section}/>
          ))}
        </div>
      </div>
    </>,
    document.body
  );
}

export default function LearnButton({ fullWidth = false, style: extraStyle = {} }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        className="btn-secondary"
        onClick={() => setOpen(true)}
        title="Learn about SCI concepts and fields"
        style={{ padding: '5px 10px', width: fullWidth ? '100%' : undefined, justifyContent: fullWidth ? 'center' : undefined, ...extraStyle }}
      >
        <BookOpen size={13} style={{ verticalAlign: 'middle', marginRight: 4 }}/>Learn
      </button>
      {open && <Panel onClose={() => setOpen(false)}/>}
    </>
  );
}
