# Scout

Scout helps editors find missing Wikidata information and turn it into small editing tasks.

## User guide

For instructions on using Scout—including the country, topic, and missing-property
filters, task cards, pagination, and the Wikidata editing workflow—see the
[Scout User Guide](https://meta.wikimedia.org/wiki/Scout:_A_User_Guide_to_Finding_and_Completing_Wikidata_Tasks).

## Quick start

### Windows PowerShell

```powershell
cd path\to\Scout-hack-challenge-2026
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt -r requirements-dev.txt
python -m database.init_db
python app.py
```

### macOS/Linux

```bash
cd path/to/Scout-hack-challenge-2026
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
python -m database.init_db
python app.py
```

`database.init_db` creates the schema and imports the published campaign
definitions from `data/seed_campaigns.json`. To repeat the campaign import
later, run `python -m database.seed_campaigns`; rerunning it updates the same
campaign IDs and task-type assignments without adding duplicates.

Open <http://127.0.0.1:5000> in your browser.

The current homepage searches for **Nigerian musicians missing dates of birth**. Scout queries Wikidata directly when you click **Find tasks**.

## Run tests

With the virtual environment activated:

```bash
python -m pytest
```

The tests use mocked Wikidata responses and do not require network access.

## Optional Wikimedia login

Browsing works without login. To enable Wikimedia OAuth locally, set:

```powershell
$env:SECRET_KEY="replace-with-a-random-secret"
$env:WIKIMEDIA_CLIENT_SECRET="your-client-secret"
$env:WIKIMEDIA_REDIRECT_URI="your-registered-callback-url"
```

The OAuth callback must be registered with Wikimedia. Never commit the client secret.

## Interface languages

The language selector in the header lists every language that has a file in
`translations/`. The choice is remembered in a `scout_lang` cookie. Without
one, Scout uses the browser's preferred language, and `?uselang=fr` previews a
language for a single page view. Unsupported languages fall back to English, and
so do messages missing from a translation.

To add a language, copy `translations/en.json` to `translations/<code>.json`.
Set `@metadata.name` to the language's own name (for example `Hausa`) and
`@metadata.dir` to `ltr` or `rtl`, then translate the values. `qqq.json`
explains what each message is for.

## Label languages

Task cards show each Wikidata item's label in the interface language. The task
API takes `?lang=<code>`, for example `/api/tasks/?country=Q1033&topic=writers&type=missing_birthdate&lang=yo`.
Only codes listed in `LABEL_LANGUAGES` in `services/property_catalog.py` are
accepted; any other value uses the server default. That default is English
unless `SCOUT_LABEL_LANGUAGE` is set to a listed code.

A label is looked up in a fixed order: the selected language, then Wikidata's
language-neutral `mul` label, then English, then the stored label, then the
QID. Each task reports where its label came from in `labelLanguage`. When a
card shows another language's label, a small badge such as `EN` marks it, a
hint that the item still needs a label in your language.

Property applicability

Scout uses topics, entity types, and property applicability to determine which missing-information tasks can be offered to contributors.

Topics and entity types

A topic represents a subject area that Scout searches for. Examples include musicians, writers, politicians, actors, and footballers.

An entity type describes the kind of Wikidata item associated with a topic. In the current configuration, these topics use the "person" entity type, which represents a human being (Q5).

Each topic definition specifies its supported entity types. This allows Scout to determine which properties are relevant to the items returned for that topic.

How property applicability works

Each "PropertyDef" contains an "entity_types" field and a "topics" field.

- "entity_types" specifies the kinds of Wikidata items to which the property applies.
- "topics" specifies the topics for which the property is relevant.
- When "topics" is "None", the property can apply across all compatible topics.
- A property must match both the entity type and topic to be considered applicable.

Scout uses this information to determine which properties can be selected for a topic and which task types can be generated.

Working PropertyDef example

The "missing_genre" property is a working example in "services/property_catalog.py".

Its configuration includes:

- Key: "missing_genre"
- Wikidata property: Genre (P136)
- Entity type: "person"
- Applicable topic: "musicians"
- Generation rule: "missing_claim"

This means Scout can identify musicians whose Wikidata items do not have a genre statement. The property is available because its generation rule is implemented and can also be validated.

Intentionally hidden PropertyDef example

A property can be registered in the catalog without being available to contributors.

For example, imagine a "PropertyDef" for a missing qualifier with:

- Entity type: "person"
- Topic: "musicians"
- Generation rule: "future_rule"

If "future_rule" has no implemented query-generation and validation support, Scout will not expose that property in its task selectors or discovery results.

This is intentional. A property should not be offered as a task until Scout can reliably identify the missing information and validate whether the task is still open.

Why unsupported rules stay hidden

Scout maintains a list of implemented generation-rule types in "IMPLEMENTED_RULE_KINDS". Only rules with the required generation and validation support are considered implemented.

The "implemented_properties()" function filters the property catalog to return only properties that are ready for use. Other functions use this filtered list to populate property selectors, task definitions, and task discovery.

Keeping unsupported rules hidden prevents Scout from presenting tasks that it cannot correctly generate or verify. It also allows new properties to be registered for future development without exposing incomplete tasks to contributors.

## If tasks do not load

1. Confirm the app is running from this repository directory.
2. Check that port `5000` is not being used by another Scout process.
3. Try the API directly: <http://127.0.0.1:5000/api/tasks/countries>
4. Check the terminal for Wikidata Query Service errors.

## Main files

- `app.py` — starts the Flask application.
- `templates/index.html` — finder page.
- `routes/tasks.py` — task API.
- `data/seed_campaigns.json` — published campaign definitions.
- `database/seed_campaigns.py` — repeatable campaign database import.
- `services/property_catalog.py` — topics and missing-property definitions.
- `services/sparql_builder.py` — Wikidata queries.
- `data/tasks.db` — local SQLite database.
User Guide 
