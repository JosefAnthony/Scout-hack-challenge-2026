#!/usr/bin/env python
import sys

with open('routes/tasks.py.orig', 'r') as f:
    content = f.read()

# Step 1: Add the entity_search import after task_edit_service import
content = content.replace(
    'from services.task_edit_service import apply_inline_edit',
    'from services.task_edit_service import apply_inline_edit\n\nfrom services.entity_search import search_entities'
)

# Step 2: Add the route before the NORMAL TASK GENERATOR marker
route_block = """@task_routes.route('/entities/search', methods=['GET'])
def search_entities_endpoint() -> ResponseReturnValue:
    \"\"\"Search Wikidata entities for the inline editor autocomplete.

    Accepts ?search=<query> and ?language=<lang> parameters.
    Returns a JSON list of entity suggestions with QID, label, and description.

    * Queries are validated for length (1-200 characters).
    * Language defaults to en if not supplied or invalid.
    * Upstream API errors are returned as structured error responses.
    * The response format is compatible with the frontend autocomplete
      component's expected data shape.
    \"\"\"
    query = request.args.get('search', '')
    language = request.args.get('language', '')

    # Validate query
    if not query or not query.strip():
        return jsonify({\"error\": \"Search query is required.\"}), 400

    validated_query = query.strip()
    if len(validated_query) > 200:
        return jsonify({\"error\": \"Search query is too long (max 200 characters).\"}), 400

    # Perform the search
    from services.entity_search import search_entities as _search

    result = _search(validated_query, language)

    if result.get("error"):
        return jsonify({"error": result["error"]}), 502

    # Format entities for the autocomplete component
    from services.entity_search import format_entity_for_autocomplete as _format

    formatted = [_format(e) for e in entities := result.get("entities", [])]

    return jsonify({"entities": formatted})


"""

marker = '# ================= NORMAL TASK GENERATOR ================='
if marker in content:
    content = content.replace(marker, route + marker)
    print('Route added')
else:
    print('Marker not found - appending at end')
    content += route

with open('routes/tasks.py', 'w') as f:
    f.write(content)
print('Done')