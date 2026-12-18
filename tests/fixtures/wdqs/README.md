# WDQS Fixtures

Deterministic JSON fixtures for testing the WDQS fetcher without network access.

## Fixtures

- `successful_query.json` - A successful WDQS response with two result bindings.
- `empty_query.json` - An empty WDQS response (no bindings).
- `malformed_response.json` - Invalid JSON (plain text) used to test malformed
  response handling.

## Refreshing Fixtures

When the WDQS response format changes or new test cases are needed:

1. Run a query against the live WDQS endpoint:

   ```bash
   curl -G "https://query.wikidata.org/sparql" \
     --data-urlencode 'query=YOUR_SPARQL_QUERY' \
     -H 'Accept: application/sparql-results+json' \
     -o tests/fixtures/wdqs/new_fixture.json
   ```

2. Validate that the JSON structure matches the expected SPARQL results format:

   ```json
   {
     "results": {
       "bindings": []
     }
   }
   ```

3. Reduce the fixture to minimal representative data (two or three bindings at
   most).

4. Update or add tests in `tests/test_fetcher.py` (and discovery tests where
   useful) to load the fixture through `load_fixture()`.

5. Run the fetcher tests to verify:

   ```bash
   python -m pytest tests/test_fetcher.py tests/test_discover_tasks.py -v
   ```

## Fixture Format

All successful and empty fixtures follow the WDQS SPARQL JSON Results format.
The malformed fixture is intentionally plain text rather than valid JSON so
error-handling tests can verify that malformed responses are rejected.
