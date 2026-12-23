# FairScore SCI Platform

A carbon intensity measurement and optimisation platform for enterprise applications. Simulate, compare, and reduce the Software Carbon Intensity (SCI) of your infrastructure — with built-in resilience scoring, language energy optimisation, and live grid data.

Built on the [GSF SCI specification (ISO/IEC 21031)](https://sci.greensoftware.foundation/).

---

## Screenshots

### SCI Dashboard — Multi-Application Carbon Comparison
![SCI Dashboard](docs/screenshots/sci-dashboard.png)

### Azure DevOps — Agent Utilization & Build-Hour Heatmap
![Utilization Heatmap](docs/screenshots/utilization-heatmap.png)

### Language Optimizer — Three-Tier Analysis Results
![Language Optimizer](docs/screenshots/language-optimizer-tiers.png)

---

## Features

### SCI Dashboard
- Real hardware configurations (AWS m5.2xlarge, c5.4xlarge, Azure D4s v3, GCP n2-standard-4, Dell R740)
- Actual embodied carbon data from Boavizta API
- Hourly usage metrics with realistic workload patterns
- Implements the GSF SCI specification (ISO/IEC 21031)

### Simulate Your App
Add any custom application alongside the built-in portfolio. Configure server type, region, CPU/memory utilisation, functional unit, and resilience parameters. Clone cards to compare scenarios side-by-side. Changes recalculate SCI in real time.

### Infrastructure Optimisation Engine
Three types of recommendations:
1. **Region Relocation** — Move to lower-carbon regions using live grid data
2. **Server Right-Sizing** — Downsize over-provisioned instances
3. **Time-Shifting** — Schedule batch jobs during low-carbon hours

### CA-CRI — Carbon-Aware Component Resilience Index
Scores how well your server fleet handles failures and whether its redundancy is carbon-justified. The R score is computed per server (`I = 1/N`) so fleet size is part of the resilience calculation. Derives a minimum safe server count from your actual resilience parameters (failure likelihood, failover share, recovery time, RTO) rather than a binary threshold. Flags over-provisioned standby capacity as a carbon reduction opportunity.

### Live Grid Carbon Intensity
- **EIA Open Data API** — live US grid mix by balancing authority (NYISO, CAISO, MISO, etc.)
- **Electricity Maps** and **WattTime v3** — international real-time MOER data
- Fallback to IEA 2022 static intensities when no credentials are present

### Scope 3 Downstream Carbon
For streaming workloads (`streaming-hour` functional unit), the platform estimates end-user device energy and adds it to the SCI calculation.

### Language Optimizer (AI-Powered)
Upload any source file and the three-tier pipeline identifies which functions should be rewritten in a more energy-efficient language and generates the replacement code, ready for GraalVM polyglot embedding.

---

## Quick Start

### Prerequisites
- Docker ≥ 20.10
- Docker Compose v2

### 1. Clone and configure
```bash
git clone https://github.com/fairscore-app/sci-enterprise-platform.git
cd sci-enterprise-platform
cp .env.example .env
# Add your API keys — all optional, platform runs on static data without them
```

### 2. Launch
```bash
docker compose up --build
```

That's it. All three services start together. No local Python or Node install required — everything runs inside Docker.

| Service | URL | Description |
|---------|-----|-------------|
| SCI Dashboard | http://localhost:3000 | Multi-app carbon comparison |
| Backend API | http://localhost:5000 | SCI calculation engine |
| Language Optimizer | http://localhost:8000 | Code energy analysis |

### 3. Explore
- View all built-in applications ranked by SCI score
- Use **Simulate Your App** to add and compare your own configuration
- Click any app for carbon breakdown and optimisation recommendations
- Drop a Java/Python/JS/Ruby file into the Language Optimization card

---

## Three-Tier Analysis Pipeline

The Language Optimizer uses a tiered system that avoids calling an AI API for every function. Each tier only passes functions upward when it cannot confidently classify them.

```
Source file
    │
    ▼
┌─────────────────────────────────────────────────────┐
│  TIER 1 — Rule Engine             (instant, no API) │
│  Keyword signal matching vs SLE'17 benchmark cats   │
│  Confidence ≥ 0.85 → direct recommendation         │
└───────────────────┬─────────────────────────────────┘
                    │ unmatched / low confidence
                    ▼
┌─────────────────────────────────────────────────────┐
│  TIER 2 — CodeBERT + SVM          (fast, no API)   │
│  768-dim CLS embeddings, SVM trained on 127 examples│
│  Confidence ≥ 0.75 → recommendation                │
└───────────────────┬─────────────────────────────────┘
                    │ still unclassified
                    ▼
┌─────────────────────────────────────────────────────┐
│  TIER 3 — AI Provider       (Claude/OpenAI/Ollama)  │
│  AI-based classification and language recommendation│
│  Pluggable via AIProvider interface                 │
└─────────────────────────────────────────────────────┘
```

### Tier 1 — Rule Engine

Detects known SLE'17 benchmark patterns from function names, parameter types, and body keywords. Runs in milliseconds with no external calls.

**Built-in SLE'17 patterns:**

| Pattern | Key signals | Target | Why |
|---------|------------|--------|-----|
| `sorting` | sort, merge, quicksort, compareTo | C | Best raw numeric throughput |
| `monte_carlo` | montecarlo, simulation, random, gaussian | C | Tight FP loop, SIMD-friendly |
| `hash_map_counting` | HashMap, kmer, nucleotide, frequency | Rust | Safe hash maps (K-Nucleotide) |
| `fasta` | BlockingQueue, AtomicInteger, DNA, nucleotide | Rust | Memory-safe concurrency |
| `binary_trees` | TreeNode, leftChild, rightChild, recursive | Rust | Ownership model eliminates GC |
| `deep_recursion` | ackermann, fibonacci, recursive depth | C++ | Stack discipline |
| `orchestration` | process, pipeline, workflow, System.out | keep | Coordination cost exceeds savings |
| `trivial` | getter, setter, toString, < 5 lines | keep | Interop overhead dominates |

### Tier 2 — Local CodeBERT Classifier

A scikit-learn SVM trained on 127 hand-labeled examples of the SLE'17 benchmark categories. At runtime, it extracts a 768-dimensional CLS embedding from the function source using CodeBERT, then classifies it.

- Training: `python scripts/train_classifier.py` (one-time, ~2 min on CPU)
- Model: `models/codebert/sle17_classifier.pkl`
- Threshold: confidence ≥ 0.65 to attempt classification, ≥ 0.75 to commit
- Disable: set `ENABLE_TIER2=false` in `.env` to skip straight to Tier 3

### Tier 3 — AI Provider

Handles functions that Tiers 1 and 2 could not confidently classify. The AI sees the full function source plus pre-analysis hints from earlier tiers. Also generates all rewritten code in the target language.

**Graceful degradation:** if no AI credentials are configured, Tier 1 and Tier 2 results are still returned. Functions that needed Tier 3 are marked `keep` with a `No AI subscription` note.

---

## CA-CRI Formula

```
L   = L0 × (1 + beta) ^ years        age-adjusted failure likelihood
I   = 1 / N                           per-server impact (fleet size)
D   = 1 − failover_share              dependency exposure
Ψ   = (t_detect + t_restore) / RTO   recovery time ratio

R   = 1 − L × I × D × Ψ             resilience score per server (0–1)

min_servers = ceil(L × D × Ψ / 0.10) resilience floor (R ≥ 0.90 threshold)
```

**Why I = 1/N matters:** losing 1 of 2 servers eliminates 50% of capacity. Losing 1 of 10 eliminates 10%. Fleet size is now baked into the score — a small fleet with poor failover parameters is correctly scored as less resilient than a large fleet with the same parameters.

---

## Energy Savings Calculation

All energy efficiency recommendations derive from the SLE'17 paper:

> Pereira et al. (2017). *Energy Efficiency Across Programming Languages: How Do Energy, Time, and Memory Relate?* SLE'17, Vancouver, Canada.

| Language | Energy factor | vs Java | vs Python |
|----------|:---:|:---:|:---:|
| C | 1.00× | −50% | −99% |
| Rust | 1.03× | −48% | −99% |
| C++ | 1.34× | −32% | −98% |
| Java | 1.98× | baseline | −97% |
| Python | 75.88× | +3,733% | baseline |

```
energy_savings_percent = (1 - E_target / E_source) × 100
```

---

## Pluggable AI Provider

```python
class AIProvider(ABC):
    @property
    def available(self) -> bool: ...
    def complete(self, prompt: str, max_tokens: int) -> str: ...
```

| Provider | `AI_PROVIDER=` | Key env var |
|----------|---------------|-------------|
| Anthropic Claude (default) | `anthropic` | `ANTHROPIC_API_KEY` |
| OpenAI GPT-4o | `openai` | `OPENAI_API_KEY`, `OPENAI_MODEL` |
| Ollama (local, no key) | `ollama` | `OLLAMA_URL`, `OLLAMA_MODEL` |

---

## Application Portfolio (built-in)

| Application | Server Config | Region | Workload Pattern | Functional Unit |
|-------------|---------------|--------|------------------|-----------------|
| **AzureDevOps** | 11× vSphere build node | on-premises | Burst (CI/CD) | pipeline_run |
| **CustomerLeads** | 1× vSphere worker | on-premises | Steady-state | api_request |
| **ExpertMusic** | configurable | configurable | Steady-state | listening-hour |
| **ExpertSearch** | configurable | configurable | Steady-state | api_request |
| **ExpertVideos** | configurable | configurable | Continuous | streaming-hour |
| **MeritVal** | configurable | configurable | On-demand | api_request |

---

## Credential Files

The platform runs fully on static fallback data — **no credentials are required to start**. Each integration degrades gracefully:

| Missing credential | Fallback behaviour |
|---|---|
| `EIA_API_KEY` | Grid intensity uses static values |
| `ELECTRICITY_MAPS_TOKEN` / `WATTTIME_*` | Grid intensity uses static IEA 2022 values |
| `ga4-service-account.json` / `GA4_PROPERTY_ID` | Functional units use static hourly estimates |
| `ADO_PAT` / `ADO_ORGS` | Build counts use static estimates |
| `ucp-bundle` / `KUBECONFIG_DIR` | Prometheus metrics disabled |
| `ANTHROPIC_API_KEY` / AI provider key | Tier 1 + Tier 2 results returned; Tier 3 marked "No AI subscription" |
| `ENABLE_TIER2=false` | Tier 2 skipped; Tier 1 + Tier 3 only |

### Key environment variables (`.env`)

| Variable | Purpose |
|---|---|
| `EIA_API_KEY` | Live US grid carbon intensity via EIA Open Data API |
| `ELECTRICITY_MAPS_TOKEN` | Live grid carbon intensity (international) |
| `WATTTIME_USER` / `WATTTIME_PASS` | Live MOER data (alternative to Electricity Maps) |
| `AI_PROVIDER` | `anthropic` \| `openai` \| `ollama` (default: `anthropic`) |
| `ANTHROPIC_API_KEY` | Tier 3 AI analysis via Claude |
| `OPENAI_API_KEY` / `OPENAI_MODEL` | Tier 3 via OpenAI |
| `OLLAMA_URL` / `OLLAMA_MODEL` | Tier 3 via local Ollama |
| `ENABLE_TIER2` | `true` (default) \| `false` to skip CodeBERT |
| `GA4_PROPERTY_ID` | Live functional unit counts via GA4 |
| `ADO_PAT` / `ADO_ORGS` | Live Azure DevOps pipeline counts |
| `KUBECONFIG_DIR` | Path to MKE/Prometheus client bundle |

---

## API Endpoints

### SCI Backend (port 5000)

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/health` | Health check |
| GET | `/api/apps` | List all applications |
| GET | `/api/servers` | List server configurations |
| GET | `/api/regions` | List regions with carbon intensity |
| GET | `/api/compare` | Full comparison (apps + recommendations + regions) |
| POST | `/api/language-optimize` | Proxy to Language Optimizer |

### Language Optimizer (port 8000)

| Method | Path | Description |
|--------|------|-------------|
| GET | `/health` | Health check + classifier status |
| GET | `/config.json` | Active AI provider + availability |
| POST | `/api/analyze` | Analyze source file (three-tier pipeline) |
| POST | `/api/generate` | Analyze + generate polyglot package zip |
| POST | `/api/benchmark` | Analyze + build + run benchmark (Docker) |

---

## File Structure

```
sci-enterprise-platform/
├── .env                          # secrets — copy from .env.example, never commit
├── .env.example                  # committed template, all values blank
├── docker-compose.yml            # all three services
│
├── backend/                      # SCI calculation engine (Flask, port 5000)
│   ├── app.py                    # routes, SCI engine, CA-CRI, recommendations
│   ├── sci_core.py               # GSF SCI formula implementation
│   ├── providers/
│   │   ├── grid/                 # EIA, Electricity Maps, WattTime providers
│   │   ├── metrics/              # Prometheus + static metrics providers
│   │   └── replicas/             # Kubernetes replica count provider
│   └── Dockerfile
│
├── frontend/                     # React dashboard (Caddy, port 3000)
│   └── src/
│       ├── App.jsx               # main dashboard
│       └── components/
│           ├── LearnPanel.jsx    # glossary + formula reference
│           └── GrowthImpact.jsx  # Jevons paradox / growth impact panel
│
├── services/
│   └── language-optimizer/       # Three-tier code analysis (FastAPI, port 8000)
│       ├── analyzer/
│       │   ├── ai_provider.py    # AIProvider ABC + Anthropic/OpenAI/Ollama
│       │   ├── ai_analyzer.py    # Three-tier orchestration
│       │   ├── rule_engine.py    # Tier 1: SLE'17 pattern matching
│       │   ├── local_classifier.py # Tier 2: CodeBERT + SVM
│       │   └── code_validator.py # Compile-validate generated C/C++/Rust
│       ├── generator/
│       │   └── code_generator.py # GraalVM polyglot package generator
│       ├── api/server.py         # FastAPI endpoints
│       └── scripts/
│           └── train_classifier.py # One-time Tier 2 SVM training
│
└── data/
    ├── servers/                  # Server spec JSON files
    ├── apps/                     # Per-app config + hourly metrics CSV
    └── regions/grid-regions.json
```

---

## References

- [Pereira et al. (2017) — Energy Efficiency Across Programming Languages](https://dl.acm.org/doi/10.1145/3136014.3136031)
- [Green Software Foundation — SCI Specification](https://sci.greensoftware.foundation/)
- [ISO/IEC 21031 — SCI Specification](https://www.iso.org/standard/86612.html)
- [GraalVM Polyglot / Sulong LLVM Runtime](https://www.graalvm.org/latest/reference-manual/llvm/)
- [Microsoft CodeBERT](https://github.com/microsoft/CodeBERT)
- [EIA Open Data API](https://www.eia.gov/opendata/)
- [WattTime API v3](https://docs.watttime.org/)
- [Electricity Maps API](https://api.electricitymap.org/)
- [Boavizta API — Embodied Carbon](https://doc.api.boavizta.org/)

---

## Questions?

Open an issue at [github.com/fairscore-app/sci-enterprise-platform/issues](https://github.com/fairscore-app/sci-enterprise-platform/issues).

---

## License

The source code in this repository is released under the [MIT License](LICENSE),
© 2026 Clifton Reddy.

The MIT License does not cover the FairScore name and logo, or the hosted service
at fairscore.app and its data. You're welcome to say that your project is based on
FairScore, but please don't suggest it is the official project or endorsed by it.
