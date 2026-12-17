# Inline editor interaction model

Scout currently requires users to leave the results page to complete some
Wikidata tasks. This document records how the inline editor appears and
behaves within Scout.

## 1. Existing results page and task detail interface

- **Results page** (`templates/index.html`): tasks are listed as cards. Each
  card holds the task summary and an editor trigger button that controls a
  hidden editor region inside the same card.
- **Task detail page** (`templates/task_detail.html`): shows one task. The
  editor is mounted under the task summary with
  `ScoutTaskEditor.mountSingle()`.
- Both pages use the shared editor script `static/task-editor.js`.

## 2. Comparison of editor layouts

| | Side drawer | Modal | Expandable card | Dedicated inline section |
| --- | --- | --- | --- | --- |
| Task stays visible while editing | Partly | No | Yes, directly above the form | Partly, separated from the card |
| User keeps place in the results list | Yes | Yes | Yes | No, user scrolls between list and section |
| Mobile | Becomes a full-screen sheet | Becomes full screen and hides context | Card is already full width | Long scroll jumps |
| Keyboard focus | Needs a focus trap | Needs a focus trap | Normal tab order | Focus jumps away from the card |
| Same pattern on results and detail pages | No | Yes | Yes | No |

## 3. Selected approach: expandable card

The editor opens inside the task card, below the task summary, and pushes
later cards down.

**Why:**

- Scout tasks add one missing value, so a drawer or modal covers the page
  for a small form.
- The task context stays directly above the form while editing.
- Users keep their place in the results list.
- It works the same on desktop and mobile without a separate view.
- It needs no focus trap or overlay.
- The same component is used on the results page and the task detail page.

## 4. Opening and closing the editor

**Open:** select the editor trigger in the task card. The trigger has
`aria-controls` pointing at the editor and changes from
`aria-expanded="false"` to `"true"`. On the results page only one editor is
open at a time; opening another card's editor closes the current one.

**Close:**

- Cancel button
- The trigger button again
- `Escape`
- Successful save

If the form has unsaved changes, closing (except after a successful save)
first asks the user to confirm discarding the changes.

## 5. Back, Escape and focus return

- **Browser Back:** opening the editor does not add a history entry, so Back
  leaves the page as it does without the editor.
- **Escape:** closes the open editor. If the discard confirmation is showing,
  `Escape` dismisses it and returns to editing.
- **Focus return:** when the editor opens, focus moves to the first enabled
  field. When it closes for any reason, focus returns to the trigger that
  opened it and the previous scroll position is restored.

## 6. Editor states

```mermaid
stateDiagram-v2
    [*] --> Loading: Open editor
    Loading --> Editing: Current data loaded
    Loading --> Error: Load failed
    Editing --> Saving: Save
    Saving --> Success: Saved
    Saving --> Error: Save failed
    Saving --> Conflict: Item changed since loading
    Error --> Loading: Retry
    Error --> Editing: Adjust values
    Conflict --> Loading: Reload current value
    Success --> [*]: Editor closes, focus returns to trigger
```

| State | What the user sees |
| --- | --- |
| Loading | Loading message in the card; form hidden. |
| Editing | Form with current values, Save and Cancel. |
| Saving | Save button reads "Saving…"; controls disabled. |
| Success | Saved value and confirmation in the card; editor closes. |
| Error | Message explaining what failed, with Retry; entered values kept. |
| Conflict | Message that the item changed on Wikidata, with the current value and Reload; entered values kept. |

### Wireframe

```text
┌──────────────────────────────────────────────────────────┐
│ Item label (Q...)        Missing: property      [Edit]   │
├──────────────────────────────────────────────────────────┤
│ Item label (Q...)        Missing: property      [Close]  │
│ ┌──────────────────────────────────────────────────────┐ │
│ │ Value  [                         ]                   │ │
│ │ Status: Loading / Saving / Saved / Error / Conflict  │ │
│ │                              [Cancel] [Save changes] │ │
│ └──────────────────────────────────────────────────────┘ │
├──────────────────────────────────────────────────────────┤
│ Item label (Q...)        Missing: property      [Edit]   │
└──────────────────────────────────────────────────────────┘
```

## 7. Desktop and mobile behavior

**Desktop:** the editor spans the card width below the task summary. Later
cards move down; nothing overlays the list.

**Mobile:** the same expandable card is used, with no separate full-screen
view. Fields stack in one column at full card width. Opening, closing,
Escape, Back and focus return behave the same as on desktop.
