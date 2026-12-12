# Contributing to FairScore SCI Platform

Thank you for your interest in contributing! FairScore is an open platform for measuring real-time Software Carbon Intensity (SCI), built on the [GSF SCI specification](https://sci.greensoftware.foundation/).

## Branching model

| Branch | Purpose |
|--------|---------|
| `main` | Stable, production-ready code. Deployed to FairScore.app. |
| `dev`  | Integration branch. All PRs target this branch. |

**Do not submit PRs directly to `main`.** All contributions go through `dev` first, where they are reviewed and tested before being promoted to `main`.

## How to contribute

1. **Fork** the repository to your own GitHub account
2. **Clone** your fork locally
   ```bash
   git clone https://github.com/<your-username>/sci-enterprise-platform.git
   cd sci-enterprise-platform
   ```
3. **Create a feature branch** from `dev`
   ```bash
   git checkout dev
   git checkout -b feature/your-feature-name
   ```
4. **Make your changes** and commit with a clear message
   ```bash
   git commit -m "Add: brief description of what you did"
   ```
5. **Push** to your fork
   ```bash
   git push origin feature/your-feature-name
   ```
6. **Open a Pull Request** from your fork's feature branch → `fairscore-sci/sci-enterprise-platform:dev`

## PR guidelines

- Keep PRs focused — one feature or fix per PR
- Describe what you changed and why in the PR description
- Reference any related issues with `#issue-number`
- PRs require at least one approval before merging

## Areas to contribute

- SCI calculation improvements (new hardware profiles, cloud regions, grid providers)
- Language energy benchmark data
- UI/UX improvements
- Documentation and examples
- Bug reports via [GitHub Issues](https://github.com/fairscore-sci/sci-enterprise-platform/issues)

## Code of conduct

This project follows the [Green Software Foundation Code of Conduct](https://greensoftware.foundation/code-of-conduct). Please be respectful and constructive in all interactions.

## Questions?

Open an issue or reach out via the [GSF Community](https://greensoftware.foundation/community).
