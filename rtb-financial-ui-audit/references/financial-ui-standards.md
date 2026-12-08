# Financial UI audit checklists

Apply each applicable check; mark unavailable evidence and non-applicable items rather than inventing results.

## Visual design

- [ ] Assess visual hierarchy, layout and information architecture.
- [ ] Check grids, alignment, margins, padding and spacing.
- [ ] Assess density and proportions for the user's task.
- [ ] Check consistency, iconography, borders and shadows.
- [ ] Identify unnecessary decorative elements.

## Typography

- [ ] Check font family, size, weight and line height.
- [ ] Check hierarchy, contrast and legibility, including small numbers.
- [ ] Verify tabular numerals, decimal alignment and consistent formats.

## Color

- [ ] Assess palette, contrast and semantic consistency.
- [ ] Check positive and negative states, alerts, neutral information and selections.
- [ ] Check dark and light themes where supported and color accessibility.
- [ ] Provide redundant cues beyond color, such as labels or shapes.

## Financial and statistical visualization

- [ ] Check chart selection, scales, axes, units, legends, labels and tooltips.
- [ ] Check scenario comparability, percentiles and distributions.
- [ ] Identify missing data, precision, uncertainty and potentially misleading representations.
- [ ] Check financial units, currency consistency, absolute versus percentage values, decimal precision and numeric alignment.
- [ ] Distinguish real and simulated results, backtest and live, IS and OOS; expose uncertainty and risk.
- [ ] Check sensitivity stability regions, dense table legibility, sign presentation and consistency with backend data. Record suspected data anomalies separately; do not propose formula or robustness changes as visual fixes.
- [ ] Check bid/ask and buy/sell semantics, price and volume alignment, heatmap intensity scale and contrast.
- [ ] Check marker size and visibility, chart overlays, cross-panel time synchronization, tooltips, zoom, scrolling and cursors.
- [ ] Check rendering smoothness, CPU and memory, long-session stability, and clearly identify stale or disconnected data.
- [ ] Load the installed `visualization` SKILL.md when relevant. It is primarily Plotly-oriented: apply compatible library-neutral principles elsewhere; do not impose Plotly or transplant library-specific implementation.

## UX and interaction

- [ ] Check navigation, filters, search and sorting.
- [ ] Check tables, pagination or virtualization, forms, menus and buttons.
- [ ] Check tooltips, modals, hover and focus states.
- [ ] Check loading, empty and error states and recovery from failure.

## Technical quality

- [ ] Check responsive design, accessibility and performance.
- [ ] Check overflow, console errors and resource consumption.
- [ ] Check component reuse and design tokens.
- [ ] Check visual and functional regressions.
- [ ] Check target browser and resolution compatibility.

## Product context

Do not penalize high density automatically when a financial terminal needs it and remains legible. For public-facing products additionally check interpretation, mobile experience, accessibility, load time, technical SEO, navigation, indicator explanations, understandable data, visual identity, cross-page consistency and loading/error states. Do not apply desktop-terminal density rules indiscriminately to public interfaces.
