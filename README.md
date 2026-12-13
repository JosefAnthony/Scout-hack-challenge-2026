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

##API reference

Scout provides two GET endpoints for retrieving tasks and campaign definitions.

1. List tasks — "/api/tasks/"

Example request

GET /api/tasks/?country=Q1033&topic=writers&type=missing_birthdate&limit=10

You can also use the root endpoint without the trailing slash:

GET /api/tasks

Query parameters

Parameter| Description| Default
"country"| Country QID or "all" to include all countries.| "all"
"topic"| Topic filter, or "all" for all topics.| "all"
"type"| Task type filter, or "any" for any task type.| "any"
"difficulty"| Optional difficulty filter. Must be a supported difficulty.| No filter
"live"| Set to "1" or "true" to affect cache-status handling when using the fallback path.| "0"
"meta"| Optional boolean-style parameter. Accepted values are "1" and "true"; it currently does not change the response.| "0"
"lang"| Preferred Wikidata label language. Must be listed in "LABEL_LANGUAGES"; unsupported codes use the server default.| Server default
"limit"| Number of tasks requested. Valid range: 1–20.| "20"
"cursor"| Non-negative pagination cursor.| No cursor

The available topics, task types and difficulties are defined by the application's property catalogue. Country values should be valid Wikidata country QIDs or "all".

Successful response

The endpoint returns a JSON object containing:

{
  "tasks": [
    {
      "qid": "Q12345",
      "label": "Example item",
      "labelLanguage": "en",
      "country": "Nigeria",
      "topic": "writers",
      "taskType": "missing_birthdate"
    }
  ],
  "total": 1,
  "limit": 10,
  "labelLanguage": "en",
  "cursor": null,
  "nextCursor": null,
  "capped": false,
  "sampled": false,
  "discovering": false
}

The task shown is an illustrative example of the response structure, not a guaranteed result from Wikidata.

- "tasks": list of matching tasks.
- "total": total count reported for the result.
- "limit": requested page size.
- "labelLanguage": language applied to label lookup.
- "cursor": cursor supplied for the request.
- "nextCursor": cursor for requesting the next page, or "null" when unavailable.
- "capped": indicates whether the result was capped.
- "sampled": indicates whether broad results were sampled.
- "discovering": indicates that Scout is still discovering tasks or recovering from an initial query failure.

Each task's "labelLanguage" identifies the language used for its label.

Response headers

The endpoint may include an "X-Scout-Cache" header. Its value indicates the cache/query state:

- "hit"
- "miss"
- "queued"

Errors

Invalid query parameters return HTTP "400" with an error message.

Example:

{
  "error": "Invalid limit"
}

Unexpected server errors return HTTP "500":

{
  "error": "Failed to fetch tasks"
}

2. List campaigns — "/api/tasks/campaigns"

This endpoint returns campaign definitions stored by Scout.

Example request

GET /api/tasks/campaigns

You can filter campaigns by status:

GET /api/tasks/campaigns?status=published

Query parameters

Parameter| Description
"status"| Optional campaign status: "draft", "published", "unpublished", or "archived".

When a supported status is supplied, only campaigns with that status are returned. If the parameter is omitted or its value is unsupported, the endpoint returns all campaigns.

Successful response

The endpoint returns a JSON array:

[
  {
    "id": "example-campaign",
    "name": "Example campaign",
    "description": "An example campaign description.",
    "country": "Nigeria",
    "geographic_scope": "country",
    "topic": "writers",
    "status": "published",
    "task_types": [
      "missing_birthdate"
    ]
  }
]

The campaign above is illustrative. Actual campaigns depend on the definitions imported into the local database.

Each campaign contains:

- "id": unique campaign identifier.
- "name": campaign name.
- "description": campaign description.
- "country": associated country.
- "geographic_scope": geographical scope of the campaign.
- "topic": associated topic.
- "status": campaign publication status.
- "task_types": task types included in the campaign.

If the campaign database is empty, Scout imports its seed campaign definitions before returning the results.

Errors

If a campaign contains an unsupported task type, the endpoint returns HTTP "400" with an error message:

{
  "error": "A campaign uses a task type that is not applicable"
}

Unexpected server errors return HTTP "500":

{
  "error": "Failed to fetch campaigns"
}

3. Testing the API examples locally

Start Scout using the Quick start instructions above. The API routes can then be accessed through "http://127.0.0.1:5000".

For example:

curl "http://127.0.0.1:5000/api/tasks/campaigns"

curl "http://127.0.0.1:5000/api/tasks/campaigns?status=published"

curl "http://127.0.0.1:5000/api/tasks/?country=Q1033&topic=writers&type=missing_birthdate&limit=10"

To verify behaviour without relying on a live Wikidata Query Service, run the project's test suite:

python -m pytest

The tests use mocked Wikidata responses, so they do not require network access.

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
