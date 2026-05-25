from services.sparql_builder import build_query
from utils.fetcher import run_query
from services.cache_service import save_tasks
from routes.tasks import generate_task_details, get_difficulty
import time

TOPICS = [
    "musicians",
    "writers",
    "politicians"
]

COUNTRIES = [
    "nigeria",
    "ghana",
    "kenya"
]

TASK_TYPES = [
    "missing_birthdate",
    "missing_genre"
    "missing_description",
    "missing_description,
    "missing_description"
]

print("Refreshing task cache...")

for country in COUNTRIES:

    for topic in TOPICS:

        for task_type in TASK_TYPES:

            print(f"Fetching: {country} | {topic} | {task_type}")

            query = build_query(country, topic, task_type)

            data = run_query(query)
            time.sleep(2)

            tasks = []

            for item in data:

                qid = item['item']['value'].split('/')[-1]
                label = item.get('itemLabel', {}).get('value', 'No label')

                message, action, property_name = generate_task_details(task_type)

                tasks.append({
                    "qid": qid,
                    "label": label,
                    "country": country,
                    "topic": topic,
                    "taskType": task_type,
                    "message": message,
                    "action": action,
                    "property": property_name,
                    "difficulty": get_difficulty(task_type),
                    "wikidataUrl": item['item']['value']
                })

            if tasks:
                save_tasks(tasks)
                print(f"Saved {len(tasks)} tasks")

print("Done refreshing.")