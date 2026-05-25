import requests
import time

def run_query(query):

    url = "https://query.wikidata.org/sparql"

    headers = {
        "Accept": "application/sparql-results+json",
        "User-Agent": "WikidataTaskFinder/1.0 (https://www.wikidata.org)"
    }

    retries = 3

    for attempt in range(retries):

        try:

            response = requests.get(
                url,
                params={"query": query},
                headers=headers,
                timeout=30
            )

            # ================= SUCCESS =================
            if response.status_code == 200:

                data = response.json()

                return data["results"]["bindings"]

            # ================= HANDLE RATE LIMITS =================
            if response.status_code in [429, 502, 503]:

                wait_time = 5 * (attempt + 1)

                print(f"SPARQL ERROR: {response.status_code}")
                print(f"Retrying in {wait_time} seconds...")

                time.sleep(wait_time)

                continue

            # ================= OTHER ERRORS =================
            print("SPARQL ERROR:", response.status_code)
            print(response.text[:300])

            return []

        except Exception as e:

            wait_time = 5 * (attempt + 1)

            print("Fetch error:", e)
            print(f"Retrying in {wait_time} seconds...")

            time.sleep(wait_time)

    print("All retries failed.")

    return []