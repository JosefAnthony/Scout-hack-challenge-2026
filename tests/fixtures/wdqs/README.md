# WDQS Fixtures

Deterministic JSON fixtures for testing the WDQS fetcher without network access.

## Fixtures

- `successful_query.json` - A successful WDQS response with two result bindings
- `empty_query.json` - An empty WDQS response (no bindings)
- `malformed_response.json` - Invalid JSON (plain text) to test malformed response handling

## Refreshing Fixtures

When the WDQS response format changes or new test cases are needed:

1. Run the query against the live WDQS endpoint:
   ```bash
   curl -G "https://query.wikidata.org/sparql" \
     --data-urlencode 'query=YOUR_SPARQL_QUERY' \
     -H 'Accept: application/sparql-results+json' \
     -o tests/fixtures/wdqs/new_fixture.json
   ```

2. Validate the JSON structure matches the expected SPARQL results format:
   ```json
   {
     "results": {
       "bindings": [...]
     }
   }
   ```

3. Reduce the fixture to minimal representative data (2-3 bindings max).

4. Update or add tests in `tests/test_fetcher.py` to use the new fixture via `load_fixture()`.

5. Run the fetcher tests to verify:
   ```bash
   python -m pytest tests/test_fetcher.py -v
   ```

## Fixture Format

All fixtures follow the WDQS SPARQL JSON Results format:
- Successful/empty: Full JSON with `results.bindings` array
- Malformed: Plain text (not valid JSON) to test error handling