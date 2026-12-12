# Daily Utils Style System

This document defines the visual language and interaction contract for the Daily Utils frontend. It adapts the structure and UX principles of the reference style system to the current React/Vite utility toolbox.

## Core Philosophy

### Universal Principles

- **Task focus:** each utility should make one primary operation obvious and fast.
- **Spatial permanence:** loading, errors, and results must not unexpectedly move surrounding controls.
  - Reserve space for progress, output, and async status regions.
  - Keep scrollable output and result lists inside bounded containers.
  - Skeletons and loading placeholders must match the final geometry.
- **Semantic color:** color communicates action or state, not decoration.
  - Blue represents primary actions and progress.
  - Red represents failures.
  - Amber represents unavailable optional services or warnings.
  - Neutral tones represent structure, content, and inactive controls.
  - Every color-coded state also needs text, an icon, pattern, or shape.
- **Immediate feedback:** every action acknowledges input quickly, even when processing continues in the background.
- **Resilient workflows:** preserve user input, expose retry/cancel actions, and keep browser-only functionality usable when the network or local service is unavailable.
- **Progressive disclosure:** show only the controls needed for the primary task; reveal advanced options in place.

### Motion Principles

- Motion confirms feedback, progress, or direction. It must not be decorative.
- Start transitions immediately and keep ordinary UI transitions below 200ms.
- Use `ease-out` or linear timing for state changes.
- Prefer color, border, opacity, and small positional changes over large movement, glow, or parallax.
- Respect `prefers-reduced-motion`; disable decorative spins and reduce transitions when requested.
- Do not use `transition-all` when a specific property can be named.

## Application Context

Daily Utils is a browser-first React/Vite SPA containing text processing, file processing, local OCR/conversion, and chat search tools. The shared application shell provides:

- A centered responsive layout with a top navigation bar.
- A home link and global command menu.
- Online/offline status visibility.
- A central route registry used by navigation, home cards, and command search.
- Shared file upload and copy-to-clipboard controls.

Feature-specific workflows must remain inside their feature directories. Reuse components from `frontend/src/common/` before creating new shared abstractions.

## Visual Language

### Surfaces and Color Tokens

The application remains light, neutral, and practical. Do not introduce a second visual system for individual utilities.

| Role | Tailwind convention | Meaning |
| :--- | :--- | :--- |
| Application background | `bg-neutral-50` | Page and utility background |
| Panel background | `bg-white` or `bg-neutral-100` | Cards, forms, and result regions |
| Structural border | `border-neutral-200` or `border-neutral-300` | Dividers and panel boundaries |
| Strong border/focus | `border-neutral-500` | Active field or emphasized structure |
| Primary text | `text-neutral-800` | Headings and essential content |
| Secondary text | `text-neutral-600` or `text-neutral-500` | Metadata and instructions |
| Primary action | `blue-500` / `blue-600` | Actions, links, progress, focus emphasis |
| Error | `red-500` and neutral/red panel treatment | Failed processing or invalid input |
| Warning/unavailable | `amber-500` and amber panel treatment | Optional local service unavailable |

Rules:

- Do not use gradients, glass effects, heavy shadows, or decorative glow.
- Use `rounded-lg border-2` for cards and major panels unless an existing component establishes another convention.
- Use color consistently across all utilities; do not create page-specific semantic colors.
- Status colors must never be the only status signal.

### Typography

- Use the existing default stack: `Inter, Avenir, Helvetica, Arial, sans-serif`.
- Use sentence case for labels, headings, buttons, and status messages.
- Standard utility title: `text-3xl font-bold text-center`.
- Use `font-mono text-sm` for generated text, raw content, IDs, code, file metadata, and technical output.
- Use `font-variant-numeric: tabular-nums` for progress values, counters, page counts, timestamps, and durations where changing digits must not shift layout.
- Keep supporting text concise and directly useful to the task.

### Geometry and Spacing

- Standard utility container: `mx-auto max-w-4xl`.
- Split-pane and search interfaces: `max-w-6xl`.
- Application shell: `max-w-7xl` with responsive page padding.
- Use `gap-6` between major sections and `p-4` inside cards/panels.
- Use responsive `flex-col` and grid layouts by default; expand to rows only when the viewport supports it.
- Use minimum `48x48px` touch targets for interactive controls, especially upload, copy, cancel, and navigation controls.
- Keep long filenames, generated text, and search results wrapped, truncated, or inside bounded scrolling regions.

## Page and Component Patterns

### Utility Page

```tsx
<div className="mx-auto max-w-4xl">
  <h1 className="mb-8 text-center text-3xl font-bold">Tool Name</h1>
  <div className="flex flex-col gap-6">...</div>
</div>
```

### Common Components

- Use `FileUpload` for file selection and drag-and-drop.
- Use `CopyToClipboard` for copy actions and preserve its loading/copied states.
- Add new utilities to `pages/routes.tsx` with name, description, tags, icon, and visibility flags.
- Keep shared controls keyboard-operable and give icon-only controls an `aria-label`.
- Busy controls should visibly communicate disabled state without causing surrounding layout movement.
- Preserve the command menu's searchable navigation and recent-tool ordering.

### Inputs and Actions

Typical input:

```tsx
className="h-36 w-full rounded-lg border-2 border-neutral-200 bg-neutral-100 p-2 outline-none focus:border-neutral-500"
```

Typical action:

```tsx
className="rounded-md border-2 border-neutral-500 px-3 py-1 text-sm font-bold transition-colors duration-150 hover:border-blue-500 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-500"
```

Inputs must have visible labels or accessible names, clear focus treatment, and useful validation text. Do not require users to manually enter separators when a field can safely format dates, currency, or identifiers.

## Interaction Model and State Logic

### Feedback Loop

- Button acknowledgement target: 80-120ms.
- Panel or state swap target: 150-180ms.
- Navigation target: 200-250ms.
- Maximum perceived response target: 300ms before a visible pending state appears.
- Copy, upload, cancel, retry, and download actions must immediately change state or show a pending indicator.

### Async Processing States

Utilities that process files or use the local service must visibly support:

1. Idle: explain the expected input and primary action.
2. Uploading or pending: disable conflicting controls and preserve their dimensions.
3. Processing: show determinate progress when available, otherwise a stable spinner and status text.
4. Completed: show the result with copy, preview, or download actions in place.
5. Failed: show an in-place red error panel with a concise cause and retry path.
6. Cancelled: retain the input and explain that processing stopped.
7. Unavailable/offline: distinguish browser-capable tools from features that require the local server or network.

Use optimistic local updates only when failure can be reconciled without data loss. Preserve entered text and selected configuration during retries and recoverable failures.

### Undo and Confirmation

- Support undo for reversible transformations, replacements, edits, and list operations when practical.
- Do not require confirmation for routine reversible actions.
- Use confirmation only for genuinely irreversible destruction.
- Do not treat file upload, download, or clipboard operations as globally undoable unless the feature explicitly supports it.

## Navigation and Shortcuts

### Global Shortcut Map

| Trigger | Action | Context |
| :--- | :--- | :--- |
| `Cmd/Ctrl+K` | Open command menu | Global, except when text entry requires the key |
| `Escape` | Close dialog or cancel transient UI | Dialogs, menus, overlays |
| `Cmd/Ctrl+C` | Copy generated output | Only when no text selection exists and the utility opts in |
| `↑` / `↓` | Move through command results | Command menu |
| `Enter` | Select command result | Command menu |

- The command menu is the global navigation surface and must remain keyboard-first.
- Do not apply activity-tracking shortcuts such as `Space`, `1-9`, or `[`/`]` globally; they conflict with text fields and utility workflows.
- Utility-specific shortcuts must be scoped away from inputs and documented next to the relevant action.
- Do not hide frequent actions inside an overflow menu.

## Accessibility and Responsive UX

- Use semantic headings, links, buttons, inputs, and labels.
- Preserve visible focus states and logical task order in the tab sequence.
- Never rely on hover-only affordances.
- Pair icons with accessible names; `title` alone is insufficient for important controls.
- Programmatically focus the command menu input and the next likely input when opening a modal or starting a focused workflow.
- Keep dialogs labeled and described for assistive technology.
- Ensure mobile layouts work without precise pointing or hover.
- Keep primary actions prominent and reachable on narrow screens; bottom-third placement is useful for mobile action groups but is not a strict desktop rule.
- Stack split panes on small screens and retain bounded scrolling for large output.
- Maintain stable heights when grids collapse or async content appears.

## Offline and Local-Service Behavior

- Offline indicators must explain impact, not only show an icon.
- Browser-only tools and cached chat search should remain usable offline.
- Local-server tools should show a non-blocking unavailable state with setup or retry guidance.
- Polling must stop or slow when a job is no longer active.
- Cached results and job history should remain available where safe.
- Errors must stay in the current workflow; do not navigate users away from their input.

## Widgets and PWA Surfaces

The current application does not provide an OS desktop widget. If a future installable or widget surface is added, apply only these relevant principles:

- Show the most useful current value first with a glance-first hierarchy.
- Keep passive state read-only and low-resource.
- Reveal only two or three controls in active state.
- Put complex workflows in the main application through deep links.
- Avoid scroll-heavy widget layouts, authentication loops, and autoplay media.
- Adapt polling to visibility and honor reduced-resource conditions.

Do not implement always-on-top, wallpaper pinning, click-through, edge snapping, or widget-specific memory thresholds in the current browser application.

## Anti-Patterns

- Layout movement caused by loading, progress, or result insertion.
- Color-only status indicators.
- Hover-only controls or hidden primary actions.
- Decorative animation, glow, heavy shadow, or gradient styling.
- Full-page navigation for an in-place error or advanced option.
- Confirmation dialogs for reversible actions.
- Unbounded generated text, filenames, search results, or job history.
- Global shortcuts that fire while a user is typing.
- A second page-specific color or component system when an existing shared pattern applies.

## Implementation Metrics

- **Interaction count:** one obvious primary action should start the normal utility workflow.
- **Feedback latency:** visible acknowledgement within 120ms for direct actions.
- **Navigation latency:** route changes should show a stable loading region within 300ms.
- **Layout stability:** no visible shift when loading, progress, errors, or results appear; target CLS `0.0` for reserved regions.
- **Keyboard access:** all primary actions reachable without a mouse.
- **Touch access:** interactive controls at least `48x48px` on mobile.
- **Output usability:** generated content remains selectable, copyable, readable, and bounded.
- **Offline clarity:** users can identify whether the current feature works offline in under 300ms.

## Feature Design Output Requirements

When proposing a new utility or substantial interaction, document:

1. **Shortcut map:** keyboard and, where relevant, touch triggers.
2. **Spatial layout:** fixed anchors, responsive breakpoints, and bounded scroll regions.
3. **State logic:** idle, pending, progress, success, error, cancelled, offline, and unavailable behavior.
4. **Accessibility behavior:** focus movement, labels, status announcements, and keyboard order.
5. **Speed choice:** why the layout minimizes actions and visual search.
6. **Technical implementation:** only when requested; use Tailwind classes and semantic shared tokens rather than one-off styling.

## CSS and Tailwind Reference Tokens

```css
:root {
  --ui-page: theme(colors.neutral.50);
  --ui-surface: theme(colors.white);
  --ui-surface-muted: theme(colors.neutral.100);
  --ui-border: theme(colors.neutral.200);
  --ui-border-strong: theme(colors.neutral.500);
  --ui-text: theme(colors.neutral.800);
  --ui-text-muted: theme(colors.neutral.600);
  --ui-action: theme(colors.blue.500);
  --ui-error: theme(colors.red.500);
  --ui-warning: theme(colors.amber.500);
  --ui-radius-panel: 0.5rem;
  --ui-radius-control: 0.375rem;
  --ui-motion-fast: 120ms;
  --ui-motion-state: 180ms;
  --ui-motion-navigation: 250ms;
  --ui-font-ui: Inter, Avenir, Helvetica, Arial, sans-serif;
  --ui-font-data: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}
```

Use existing Tailwind theme values and shared components in preference to adding CSS variables. The reference tokens above describe semantic roles; they are not permission to introduce a separate visual theme.
