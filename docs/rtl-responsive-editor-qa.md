# Inline editor RTL and responsive QA checklist

- **Date:** 2026-12-17
- **Scope:** Shared inline task editor on the task finder and task detail page,
  including loading, editing, submitting, success, validation-error, and
  conflict states.
- **Evidence:** 16 screenshots in `docs/screenshots/rtl-responsive/`, plus DOM
  overflow/alignment measurements collected with Playwright against the local
  Flask app and deterministic mocked task/edit/entity responses.

## Locale and viewport matrix

### RTL locales

Scout currently ships no localized or RTL locale: all templates declare
`lang="en"` and no translation catalog or locale switcher exists. RTL QA was
therefore run by emulating `dir="rtl"` with representative RTL language codes
and mixed Arabic task content:

| Locale / script | How tested | Result |
| --- | --- | --- |
| Arabic (`ar`, RTL) | `dir="rtl"`, `lang="ar"`, Arabic task content, desktop 1280×900 and narrow 320×568 | Layout usable; no overflow |
| Hebrew (`he`, RTL) | `dir="rtl"`, `lang="he"`, desktop 1280×900 | Layout usable; no overflow |
| Persian (`fa`, RTL) | `dir="rtl"`, `lang="fa"`, narrow 390×844 | Layout usable; no overflow |
| Urdu (`ur`, RTL) | `dir="rtl"`, `lang="ur"`, narrow 390×844 | Layout usable; no overflow |

Because the interface strings remain English during emulation, mixed-direction
punctuation artifacts (for example leading periods or a leading ellipsis) are
expected until real RTL localization and bidi isolation are added; they are
recorded as a follow-up below.

### Viewports

| Viewport | Width class | Checked states | Result |
| --- | --- | --- | --- |
| 1280×900 | Desktop | Editing, loading, submitting, success, validation error, conflict, detail editor (LTR/RTL) | Pass; no horizontal overflow |
| 768×1024 | Tablet | Editing (LTR/RTL) | Pass; no overflow, controls in viewport |
| 390×844 | Large phone | Editing (LTR/RTL), RTL locale spot checks | Pass; no overflow |
| 375×667 | Phone | Editing (LTR/RTL) | Pass; no overflow |
| 360×740 | Phone | Editing (LTR/RTL) | Pass; no overflow |
| 320×568 | Small phone | Editing, loading, submitting, success, validation error, conflict, detail editor (LTR/RTL) | Pass with usability notes; no overflow |

Every measured scenario reported `documentElement.scrollWidth === viewport
width`, zero editor controls outside the viewport, and form controls inheriting
`direction: rtl` in RTL mode. The editor stack, action buttons, loading panel,
error/conflict regions, and success toast all wrapped without clipping at
320 px. Control height measured 34.8 px minimum (64 px textareas) on mobile —
usable, but below the 44 px recommended touch target (follow-up FUP-4).

## State checklist

| State | Desktop RTL | Narrow 320 px (LTR / RTL) | Notes / observations |
| --- | --- | --- | --- |
| Loading (`missing_reference`) | [Screenshot](screenshots/rtl-responsive/rtl-desktop-1280-loading.png) | [LTR](screenshots/rtl-responsive/narrow-320-loading.png) | Spinner and loading copy stay inside the panel; retry/error region remains hidden. Spinner uses a physical `border-right-color` (FUP-2). |
| Editing (`missing_description`, `missing_genre`) | [Finder](screenshots/rtl-responsive/rtl-desktop-1280-editing.png), [Detail](screenshots/rtl-responsive/rtl-desktop-1280-detail-editing.png) | [LTR](screenshots/rtl-responsive/narrow-320-editing.png), [RTL](screenshots/rtl-responsive/rtl-narrow-320-editing.png), [Detail](screenshots/rtl-responsive/narrow-320-detail-editing.png) | Labels, inputs, help text, required markers, language panel, and Save/Cancel actions align with document direction. Language callout accent border stays physically left in RTL (FUP-2). |
| Submitting | [Screenshot](screenshots/rtl-responsive/rtl-desktop-1280-submitting.png) | [320 px](screenshots/rtl-responsive/narrow-320-submitting.png) | Save button becomes disabled, shows `Saving…`, and controls remain usable. Ellipsis appears on the leading side under RTL emulation (FUP-3). |
| Success | [Screenshot](screenshots/rtl-responsive/rtl-desktop-1280-success.png) | [320 px](screenshots/rtl-responsive/narrow-320-success.png) | Success message is visible and wraps inside `max-width`; toast stays anchored bottom-right in RTL and visually overlaps footer copy at narrow widths (FUP-1). |
| Validation error | [Screenshot](screenshots/rtl-responsive/rtl-desktop-1280-validation-error.png) | [320 px](screenshots/rtl-responsive/narrow-320-validation-error.png) | Field errors map under the correct controls; summary list wraps at both widths. List padding is physically left in RTL (FUP-2). |
| Conflict | [Screenshot](screenshots/rtl-responsive/rtl-desktop-1280-conflict.png) | [LTR 320 px](screenshots/rtl-responsive/narrow-320-conflict.png), [RTL 320 px](screenshots/rtl-responsive/rtl-narrow-320-conflict.png) | General alert stays inside the editor, editor remains open for retry, and no overflow occurs. |

## Screenshot index

All screenshots are full-page captures in
`docs/screenshots/rtl-responsive/`:

- `rtl-desktop-1280-editing.png`
- `rtl-desktop-1280-loading.png`
- `rtl-desktop-1280-submitting.png`
- `rtl-desktop-1280-success.png`
- `rtl-desktop-1280-validation-error.png`
- `rtl-desktop-1280-conflict.png`
- `rtl-desktop-1280-detail-editing.png`
- `narrow-320-editing.png`
- `narrow-320-loading.png`
- `narrow-320-submitting.png`
- `narrow-320-success.png`
- `narrow-320-validation-error.png`
- `narrow-320-conflict.png`
- `narrow-320-detail-editing.png`
- `rtl-narrow-320-editing.png`
- `rtl-narrow-320-conflict.png`

## Follow-up tasks

| ID | Priority | Summary | Details / acceptance criteria |
| --- | --- | --- | --- |
| **FUP-1** | Medium | Make the success status toast RTL-aware and narrow-screen safe | `.task-editor-status` uses physical `right: 18px` and overlaps underlying/footer content at narrow widths. Switch to logical inset placement (`inset-inline-end`/`inset-inline-start` as appropriate for RTL) and account for bottom safe area; verify RTL desktop and 320 px layouts with no obscured interactive content. |
| **FUP-2** | Medium | Convert directional CSS in the editor and shared chrome to logical properties | Physical properties remain in `.task-editor-language` (`border-left`), `.task-editor-validation ul` (`padding-left`), `.task-editor-spinner` (`border-right-color`), `.button.is-loading::after` (`margin-left`), `.task-editor-status` (`right`), `.results-context::before` (`margin-right`), `.toolbar-actions` (`margin-left: auto`), `.account` and login margins/borders, and `.task-detail-card`/notice accent borders. Replace with `border-inline-*`, `padding-inline-*`, `margin-inline-*`, and `inset-inline-*`; confirm LTR visual parity and RTL border/bullet placement. |
| **FUP-3** | Medium | Add bidi isolation and real RTL localization readiness | RTL was emulated over English strings; punctuation in English status/help copy shifts under `dir="rtl"` (for example `.again`, `…Saving`, `.Find Wikidata gaps`). Add `<bdi>`/`dir="auto"` or `unicode-bidi` isolation around dynamic task text, status messages, and errors; when localization is introduced, add translated RTL strings and a locale/direction switch with native-speaker review. |
| **FUP-4** | Low | Increase mobile touch targets | Inputs, selects, and buttons measured 34.8 px high at narrow widths. Raise primary editor controls to at least 44 px touch height at ≤600 px and re-check 320 px layouts for overflow and action wrapping. |
| **FUP-5** | Low | Add automated RTL/responsive regression coverage | Add Playwright assertions for `dir="rtl"` (`ar`/`he`) and narrow viewports (320, 375, 390, 768) covering editing, loading, submitting, success, validation-error, and conflict states: no horizontal overflow, controls/regions inside viewport, and RTL direction inheritance. |

No blocking RTL or narrow-screen overflow issues were found; all editor states
remained usable at 320 px and in emulated RTL.
