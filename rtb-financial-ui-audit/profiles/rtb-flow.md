# RTB-Flow profile

Apply when repository name, documentation or routes identify RTB-Flow market analysis, order flow or microstructure. Confirm actual modules and deployment before using this guide.

## Discover first
Treat this profile as a guide, not a frozen architecture. Identify the repository, AGENTS.md, CLAUDE.md, PRODUCT.md, DESIGN.md and relevant documentation; discover actual users, product goals, routes, modules, frontend and chart libraries, components, tokens, tests, operational constraints, safe demo/replay setup and behavior to preserve. Code and current project documentation are authoritative. Record unavailable targets as not evaluated.

## Safety and evidence
Use simulated data, fixtures, demo or historical replay; never execute real trades. Capture representative states with viewport, browser, theme, date and dataset, without sensitive data. Compare rendered values with their source without materially rounding or hiding risk, negative values or uncertainty. Log suspected data anomalies separately for domain review; never change formulas or business logic as a visual fix.

Protect calculation engines, strategies, statistical formulas, backtesting, Monte Carlo, sensitivity and robustness criteria, order execution, risk management, caches, data construction, databases, API contracts, sources, paper/live trading, production configuration, credentials, result fidelity and determinism across backtest, replay, paper and live. Stop and propose separately if a visual fix requires a protected layer.

Scores are 0–100, evidence-backed only; record category coverage and unevaluated items. P0 blocks approval regardless of score. Compare before/after with the same rubric; never invent scores.

## Audit targets
Footprint, imbalances, liquidity heatmaps, DOM, order book and market depth; aggressive and passive orders; delta and CVD; Volume Profile, VPOC, VAH and VAL; VWAP, Open Interest and Funding Rate; price charts, market radar, indicators and tables; replay, paper trading, backtesting visualizations and real-time financial data.

## Verify especially
Information density and small-number legibility; price and volume alignment; color consistency and Bid/Ask and Buy/Sell semantics; intensity scales and heatmap contrast; marker size and visibility; chart overlays and time synchronization between panels; units and price precision; tooltips, zoom, scrolling and cursors; smoothness, CPU and memory consumption, rendering performance and long-session stability; clearly identified stale or disconnected data where applicable.

DOM-only tools miss Canvas, WebGL and some SVG issues: supplement inspection with actual screenshots, visual tests and appropriate rendering/CPU/memory profiling. Prefer frozen historical data, snapshots or deterministic replay for visual comparisons; record time and state. Never treat natural market updates as visual regressions.

## Scorecard weights
| Category | Weight |
|---|---:|
| Visual hierarchy | 10 |
| Financial visualization | 20 |
| Typography and numbers | 10 |
| Colors and contrast | 15 |
| Layout and spacing | 10 |
| Visual consistency | 5 |
| Performance | 15 |
| Usability | 10 |
| Accessibility | 5 |
