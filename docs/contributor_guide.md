# Contributor Guide: Adding a New Editable Task Type

This guide explains how to add a new editable task type to Scout through the task-type registry. It covers the complete workflow from registry registration to frontend form implementation, backend payload mapping, and testing.

## Table of Contents

1. [Overview](#overview)
2. [Architecture Overview](#architecture-overview)
3. [The Task-Type Registry](#the-task-type-registry)
4. [Adding a New Task Type](#adding-a-new-task-type)
5. [Frontend Form Implementation](#frontend-form-implementation)
6. [Backend Payload Mapping](#backend-payload-mapping)
6. [Running Mock-Based Tests Locally](#running-mock-based-tests-locally)
7. [Running Unit, Integration, and Browser Tests](#running-unit-integration-and-browser-tests)
8. [Five-Minute Demo Script](#five-minute-demo-script)
9. [Verification Checklist](#verification-checklist)

---

## Overview

Scout's inline editing feature allows contributors to fill in missing Wikidata information directly from the task detail page. Each editable "task type" represents a specific missing property (e.g., date of birth, genre, description) that can be discovered via SPARQL queries and validated via the Wikidata API.

The task-type registry in `services/property_catalog.py` is the single source of truth for all editable task types. Adding a new task type involves registering a `PropertyDef` in the catalog, which automatically makes it available for discovery, validation, and the editing workflow.

---

## Architecture Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                    TASK-TYPE REGISTRY                          │
│  (services/property_catalog.py)                                │
│  ┌───────────────────────────────────────────────────────────┐  │
│  │ PropertyDef: key, label, description, category,          │  │
│  │             property_id, display_label, message, action, │  │
│  │             difficulty, hint, entity_types, topics,       │  │
│  │             sort_order, GenerationRule                    │  │
│  └───────────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                    DISCOVERY (WDQS)                            │
│  • gap_sparql(task_type) → SPARQL FILTER for missing gaps     │
│  • is_gap_open() → validates gap is still open                │
│  • build_tasks() → builds task objects from SPARQL results    │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                    FRONTEND (task_detail.html)                 │
│  • Renders task detail with "Edit on Wikidata" link           │
│  • visit-tracking.js records visits when user clicks edit     │
│  • Displays task metadata: label, property, action, hint      │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                    VALIDATION (wbgetentities)                  │
│  • is_gap_open() validates gap still exists on Wikidata       │
│  • gap_language() handles description language fallback       │
│  • validation_service filters open tasks                       │
└─────────────────────────────────────────────────────────────────┘
```

---

## The Task-Type Registry

The registry lives in `services/property_catalog.py`. Key components:

### PropertyDef (dataclass)

```python
@dataclass(frozen=True)
class PropertyDef:
    key: str                    # Stable task ID (e.g., "missing_birthdate")
    label: str                  # Human-readable label ("Date of birth")
    description: str            # Longer description for UI
    category: str               # CATEGORY_CLAIM | CATEGORY_DESCRIPTION | CATEGORY_REFERENCE
    property_id: Optional[str]  # Wikidata property ID (e.g., "P569")
    display_label: str          # UI label with property ID ("Date of Birth (P569)")
    message: str                # Missing message ("Missing date of birth")
    action: str                 # User-facing action ("Find and add a valid birth date...")
    difficulty: str             # "beginner" | "intermediate" | "general"
    hint: str                   # Guidance for editors
    entity_types: tuple[str, ...]  # e.g., ("person",)
    topics: Optional[tuple[str, ...]]  # None = all topics, or specific topics
    sort_order: int             # Display priority
    generation: GenerationRule  # SPARQL generation & validation rules
```

### GenerationRule (dataclass)

```python
@dataclass(frozen=True)
class GenerationRule:
    kind: str                    # "missing_claim" | "missing_description" | "missing_reference"
    property_id: Optional[str]   # Wikidata property ID (required for claim/reference)
    language: Optional[str]      # For description rules: language code or None
    value_variable: str          # SPARQL variable name (default: "gapValue")
    statement_variable: str      # For reference rules (default: "statement")
```

### Key Registry Functions

| Function | Purpose |
|----------|---------|
| `get_property(task_type)` | Get PropertyDef by key |
| `implemented_properties()` | List all ready-to-use properties |
| `property_task_types()` | List all stable task IDs |
| `property_applies_to_topic(task_type, topic)` | Check if task applies to topic |
| `gap_sparql(task_type)` | Get SPARQL FILTER for missing gap |
| `is_gap_open(task_type, entity)` | Validate gap still exists |
| `validate_selection(topic, task_type)` | Validate user selections |

---

## Adding a New Task Type

### Step 1: Define the PropertyDef

Add a new entry to the `PROPERTIES` dict in `services/property_catalog.py`:

```python
"missing_my_property": PropertyDef(
    key="missing_my_property",                    # Stable task ID
    label="My Property",                          # Human-readable label
    description="The person's my property (P999).",  # Description
    category=CATEGORY_CLAIM,                      # CLAIM | DESCRIPTION | REFERENCE
    property_id="P999",                           # Wikidata property ID
    display_label="My Property (P999)",           # UI display
    message="Missing my property",                # Missing message
    action="Add the missing my property value",   # User action text
    difficulty="beginner",                        # beginner | intermediate | general
    hint="Check official sources for the value.", # Editor guidance
    entity_types=("person",),                     # Applicable entity types
    topics=None,                                  # None = all topics, or ("musicians",)
    sort_order=70,                                # Display order
    generation=GenerationRule(
        kind=RULE_MISSING_CLAIM,                  # missing_claim | missing_description | missing_reference
        property_id="P999",                       # Wikidata property ID
        value_variable="myProperty",              # SPARQL variable
    ),
),
```

### Step 2: Choose the Right Generation Rule Kind

| Kind | Use Case | Required Fields |
|------|----------|-----------------|
| `missing_claim` | Missing Wikidata claim (property absent) | `property_id`, `value_variable` |
| `missing_description` | Missing description in a language | `language` (optional) |
| `missing_reference` | Claim exists but lacks references | `property_id`, `statement_variable` |

### Step 3: Validate the Property

Run the validation to ensure your property is correctly defined:

```bash
python -c "from services.property_catalog import get_property; p = get_property('missing_my_property'); print('OK:', p.key, p.generation.is_implemented())"
```

### Step 4: Verify Property Applicability

Test that your property applies to the intended topics:

```bash
python -c "from services.property_catalog import property_applies_to_topic; print(property_applies_to_topic('missing_my_property', 'musicians'))"
```

---

## Frontend Form Implementation

The task detail page (`templates/task_detail.html`) renders the editing interface. The edit link is generated from the task data:

```html
<a class="btn-primary task-detail-edit-link"
   href="{{ task.wikidata_url }}"
   target="_blank"
   rel="noopener">{{ t('scout-task-detail-edit') }}</a>
```

The `wikidata_url` is constructed in `task_types.py` as:
```python
"wikidataUrl": item['item']['value']  # Full Wikidata entity URL
```

When a user clicks the edit link, `visit-tracking.js` records the visit:

```javascript
function trackVisit(qid) {
    if (!document.body.dataset.trackVisits || !qid) return;
    var payload = { qid: qid };
    if (document.body.dataset.campaignId) {
        payload.campaign_id = document.body.dataset.campaignId;
    }
    fetch("/api/tasks/visits", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        keepalive: true
    }).catch(function () {
        // Best-effort tracking
    });
}
```

### Adding Custom Frontend Behavior (if needed)

If your task type needs a custom form (e.g., multi-field input), you would:

1. Add a new template partial in `templates/_task_form_missing_my_property.html`
2. Include it in `task_detail.html` with a conditional
3. Add client-side validation if needed

However, for most claim types, the standard "Edit on Wikidata" link is sufficient since Wikidata's own editor handles the form.

---

## Backend Payload Mapping

The backend doesn't directly handle form submissions for inline editing—the user is redirected to Wikidata's editor. The backend's role is:

1. **Discovery**: Generate SPARQL to find items missing the property
2. **Validation**: Confirm the gap still exists via `wbgetentities`
3. **Tracking**: Record visits when users click the edit link

### Key Backend Functions

| Function | File | Purpose |
|----------|------|---------|
| `gap_sparql(task_type)` | `property_catalog.py` | Generate SPARQL FILTER |
| `is_gap_open(task_type, entity)` | `property_catalog.py` | Validate gap exists |
| `record_visit(username, qid)` | `visit_service.py` | Record user visit |
| `build_tasks()` | `task_types.py` | Build task objects from SPARQL |
| `record_campaign_task_open()` | `campaign_analytics.py` | Campaign analytics |

No additional backend code is needed for a new task type—the registry handles everything automatically.

---

## Running Mock-Based Tests Locally

Scout uses a deterministic local mock for Wikidata services. This allows running all tests offline without network access.

### Starting the Mock Service Manually

```bash
# Start the mock Wikidata service on port 8765
python tests/mock_wikidata.py --port 8765

# In another terminal, run the app with mock URLs
export SCOUT_WDQS_URL=http://127.0.0.1:8765/sparql
export SCOUT_WIKIDATA_API_URL=http://127.0.0.1:8765/w/api.php
python app.py
```

### Running Tests with Mock Service

All tests automatically use the mock service via pytest fixtures. Run tests:

```bash
# Run all tests
python -m pytest

# Run specific test modules
python -m pytest tests/test_mock_wikidata.py -v
python -m pytest tests/test_property_catalog.py -v
python -m pytest tests/test_contributions.py -v
python -m pytest tests/test_campaign_analytics.py -v

# Run with coverage
python -m pytest --cov=services --cov=routes --cov=utils

# Run type checking
python -m mypy
```

### Test Fixtures

The mock service uses deterministic fixtures from `tests/fixtures/mock_wikidata.json`:

- **Entities**: Pre-defined Wikidata entities (Q1001, Q1002, Q1003) with claims, labels, descriptions
- **WDQS bindings**: Pre-defined SPARQL query results matching specific query patterns

### Adding New Fixtures for Your Task Type

To test your new task type, add entries to `tests/fixtures/mock_wikidata.json`:

1. Add entity data under `entities` with the appropriate claims
2. Add WDQS fixture under `wdqs` with `contains` patterns matching your SPARQL query

Example for a new property `P999`:
```json
{
  "entities": {
    "Q2001": {
      "id": "Q2001",
      "labels": { "en": { "value": "Test Item" } },
      "descriptions": { "en": { "value": "Test item" } },
      "claims": {}
    }
  },
  "wdqs": [{
    "name": "my_new_property_query",
    "contains": ["FILTER NOT EXISTS { ?item wdt:P999 ?myProperty. }"],
    "bindings": [{
      "item": { "type": "uri", "value": "http://www.wikidata.org/entity/Q2001" },
      "topicName": { "type": "literal", "value": "musicians" },
      "taskType": { "type": "literal", "value": "missing_my_property" }
    }]
  }]
}
```

---

## Running Unit, Integration, and Browser Tests

### Unit Tests

```bash
# Run all unit tests
python -m pytest tests/test_property_catalog.py tests/test_task_types.py -v

# Property catalog specific
python -m pytest tests/test_property_catalog.py -v
```

### Integration Tests

```bash
# API integration tests (use mock Wikidata)
python -m pytest tests/test_api.py -v

# Campaign analytics
python -m pytest tests/test_campaign_analytics.py -v

# Contributions
python -m pytest tests/test_contributions.py -v
```

### Browser Tests (Playwright)

```bash
# Install browsers first (one-time)
python -m playwright install chromium

# Run browser smoke tests
python -m pytest tests/test_browser_smoke.py -v

# Run accessibility tests
python -m pytest tests/test_accessibility.py -v
```

### Full Test Suite

```bash
# Run everything
python -m pytest --cov=services --cov=routes --cov=utils

# Quick sanity check
python -m pytest tests/test_property_catalog.py tests/test_contributions.py -x
```

---

## Five-Minute Demo Script

This script demonstrates the complete editing workflow for a new contributor.

### Prerequisites

```bash
# 1. Start the mock Wikidata service (terminal 1)
python tests/mock_wikidata.py --port 8765

# 2. Set environment variables (terminal 2)
export SCOUT_WDQS_URL=http://127.0.0.1:8765/sparql
export SCOUT_WIKIDATA_API_URL=http://127.0.0.1:8765/w/api.py
export SECRET_KEY="demo-secret-key"

# 3. Start the app
python app.py
```

### Demo Script (5 Minutes)

#### 1. Introduction (30 seconds)
> "Scout helps editors find missing Wikidata information and turn it into small editing tasks. Let me show you the complete workflow from task discovery to editing on Wikidata."

#### 2. Task Discovery (1 minute)
1. Open `http://127.0.0.1:5000` in your browser
2. Select **Country**: Nigeria
3. Select **Topic**: Musicians
4. Select **Type**: Any missing property
4. Click **Find tasks**
5. Observe the task cards showing missing properties for Nigerian musicians

> "Scout discovers tasks by querying Wikidata for people matching the selected country and topic who are missing specific properties."

#### 3. Task Detail & Editor Opening (1.5 minutes)
1. Click on a task card (e.g., "Ada Example - Missing date of birth")
2. Observe the task detail page showing:
   - Item label and QID
   - Country, topic, difficulty
   - Missing property and action guidance
   - Hint for finding the information
3. Click **"Edit on Wikidata"** button
3. Observe the visit is recorded (check browser network tab for POST to `/api/tasks/visits`)
4. Wikidata opens in a new tab with the item ready for editing

> "When a contributor clicks 'Edit on Wikidata', Scout records the visit so we can track which tasks were opened and later match them to actual Wikidata edits."

#### 4. Completing the Edit on Wikidata (1.5 minutes)
1. On Wikidata, add the missing property (e.g., date of birth P569)
2. Add a reference (required for all edits)
3. Save the edit
2. Return to Scout and refresh the task list
3. The edited task should no longer appear (validated as resolved)

> "Scout validates tasks against Wikidata on each page load. Once a gap is filled, the task is marked resolved and removed from the list."

#### 5. Campaign Analytics (30 seconds)
1. Go to `/campaigns` page
2. Sign in as a maintainer (set `CAMPAIGN_MAINTAINERS=yourusername`)
3. View campaign analytics showing task opens and completions
3. Export CSV with `/campaigns/manage/analytics.csv`

> "Campaign maintainers can track engagement: how many contributors opened tasks and how many resulted in actual Wikidata edits."

---

## Verification Checklist

Before submitting a new task type, verify:

- [ ] **PropertyDef added** to `PROPERTIES` in `property_catalog.py`
- [ ] **GenerationRule** uses correct `kind` and required fields
- [ ] `is_implemented()` returns `True` for the new property
- [ ] Property applies to intended topics via `property_applies_to_topic()`
- [ ] Mock fixtures added to `tests/fixtures/mock_wikidata.json`
- [ ] Property appears in `implemented_properties()` list
- [ ] Property appears in `property_task_types()` list
- [ ] Property appears in `property_options()` for selectors
- [ ] Property label appears in `task_labels()` for UI
- [ ] Mock fixtures match SPARQL query patterns
- [ ] Unit tests pass: `python -m pytest tests/test_property_catalog.py -v`
- [ ] Integration tests pass: `python -m pytest tests/test_mock_wikidata.py -v`
- [ ] Type checking passes: `python -m mypy`
- [ ] No usernames or free-text content exposed in analytics

---

## Example: Adding "Missing Official Website" (Already Implemented)

The `missing_official_website` property demonstrates a complete implementation:

```python
"missing_official_website": PropertyDef(
    key="missing_official_website",
    label="Official website",
    description="The item's official website (P856).",
    category=CATEGORY_CLAIM,
    property_id="P856",
    display_label="Official website (P856)",
    message="Missing official website",
    action="Add an official website from a reliable source",
    difficulty="beginner",
    hint=(
        "Check the person's official site, a verified profile, or a "
        "reliable biography. Only add a site that is clearly official."
    ),
    entity_types=("person",),
    topics=None,
    sort_order=50,
    generation=GenerationRule(
        kind=RULE_MISSING_CLAIM,
        property_id="P856",
        value_variable="officialWebsite",
    ),
),
```

This property:
- Uses `missing_claim` rule (property absent)
- Has property_id "P856" (Wikidata official website property)
- Applies to all topics (topics=None)
- Has beginner difficulty with helpful hint
- Is fully tested via mock fixtures

---

## Quick Reference: Key Files

| File | Purpose |
|------|---------|
| `services/property_catalog.py` | Task-type registry (PropertyDef, GenerationRule) |
| `services/task_types.py` | Task building, difficulty, hints |
| `services/validation_service.py` | Gap validation via wbgetentities |
| `services/visit_service.py` | Visit tracking for analytics |
| `templates/task_detail.html` | Task detail page with edit link |
| `static/visit-tracking.js` | Client-side visit tracking |
| `tests/fixtures/mock_wikidata.json` | Deterministic test fixtures |
| `tests/mock_wikidata.py` | Local mock Wikidata server |

---

## Summary

Adding a new editable task type to Scout is straightforward:

1. **Add a `PropertyDef`** to `services/property_catalog.py` with the appropriate `GenerationRule`
2. **Verify** it appears in `implemented_properties()` and applies to target topics
3. **Add mock fixtures** to `tests/fixtures/mock_wikidata.json` for testing
4. **Run tests** to verify the complete workflow works with mocks
5. **No frontend or backend code changes needed**—the registry drives everything

The registry-driven architecture ensures consistency and makes it easy to extend Scout's editing capabilities.