from flask import Blueprint, request, jsonify
from services.sparql_builder import build_query
from utils.fetcher import run_query
from services.campaigns import get_campaigns
from services.cache_service import save_tasks, get_cached_tasks
task_routes = Blueprint('tasks', __name__)

import sqlite3

DB_PATH = "data/tasks.db"


# ================= SAVE TASKS =================
def save_tasks(tasks):

    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    for task in tasks:

        cursor.execute("""
        INSERT INTO tasks (
            qid,
            label,
            country,
            topic,
            task_type,
            message,
            action,
            property,
            difficulty,
            wikidata_url
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            task["qid"],
            task["label"],
            task["country"],
            task["topic"],
            task["taskType"],
            task["message"],
            task["action"],
            task["property"],
            task["difficulty"],
            task["wikidataUrl"]
        ))

    conn.commit()
    conn.close()


# ================= GET TASKS =================
def get_cached_tasks(country, topic, task_type):

    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    cursor.execute("""
    SELECT
        qid,
        label,
        task_type,
        message,
        action,
        property,
        difficulty,
        wikidata_url
    FROM tasks
    WHERE country = ?
    AND topic = ?
    AND task_type = ?
    LIMIT 20
    """, (country, topic, task_type))

    rows = cursor.fetchall()

    conn.close()

    tasks = []

    for row in rows:
        tasks.append({
            "qid": row[0],
            "label": row[1],
            "taskType": row[2],
            "message": row[3],
            "action": row[4],
            "property": row[5],
            "difficulty": row[6],
            "wikidataUrl": row[7]
        })

    return tasks

# ================= NORMAL TASK GENERATOR =================
@task_routes.route('/', methods=['GET'])
@task_routes.route('/', methods=['GET'])
def get_tasks():

    try:

        country = request.args.get('country', 'nigeria')
        topic = request.args.get('topic', 'musicians')
        task_type = request.args.get('type', 'missing_reference')

        # ================= CHECK CACHE FIRST =================
        cached = get_cached_tasks(country, topic, task_type)

        if cached:
            print("Returning cached tasks")
            return jsonify(cached)

        print("No cached tasks available.")
        return jsonify([])

        query = build_query(country, topic, task_type)

        data = run_query(query)

        tasks = []

        for item in data:

            qid = item['item']['value'].split('/')[-1]
            label = item.get('itemLabel', {}).get('value', 'No label')

            message, action, property_name = generate_task_details(task_type)

            task = {
                "qid": qid,
                "label": label,
                "country": country,
                "topic": topic,
                "taskType": task_type,
                "message": message,
                "action": action,
                "property": property_name,
                "wikidataUrl": item['item']['value'],
                "difficulty": get_difficulty(task_type)
            }

            tasks.append(task)

        # ================= SAVE CACHE =================
        if tasks:
            save_tasks(tasks)

        return jsonify(tasks)

    except Exception as e:
        print(e)
        return jsonify({"error": "Failed to fetch tasks"}), 500
    try:
        country = request.args.get('country', 'nigeria')
        topic = request.args.get('topic', 'musicians')
        task_type = request.args.get('type', 'missing_reference')

        query = build_query(country, topic, task_type)
        data = run_query(query)

        tasks = []
        for item in data:
            qid = item['item']['value'].split('/')[-1]
            label = item.get('itemLabel', {}).get('value', 'No label')

            message, action, property_name = generate_task_details(task_type)

            tasks.append({
                "qid": qid,
                "label": label,
                "taskType": task_type,
                "message": message,
                "action": action,
                "property": property_name,
                "wikidataUrl": item['item']['value'],
                "difficulty": get_difficulty(task_type)
            })

        return jsonify(tasks)

    except Exception as e:
        print(e)
        return jsonify({"error": "Failed to fetch tasks"}), 500


# ================= LIST CAMPAIGNS =================
@task_routes.route('/campaigns', methods=['GET'])
def list_campaigns():
    return jsonify(get_campaigns())


# ================= RUN CAMPAIGN =================
@task_routes.route('/campaign/<campaign_id>', methods=['GET'])
def run_campaign(campaign_id):
    try:
        campaigns = get_campaigns()
        campaign = next((c for c in campaigns if c["id"] == campaign_id), None)

        if not campaign:
            return jsonify({"error": "Campaign not found"}), 404

        all_tasks = []

        for task_type in campaign["task_types"]:
            query = build_query(
                campaign["country"],
                campaign["topic"],
                task_type
            )

            data = run_query(query)

            for item in data:
                qid = item['item']['value'].split('/')[-1]
                label = item.get('itemLabel', {}).get('value', 'No label')

                message, action, property_name = generate_task_details(task_type)

                all_tasks.append({
                    "qid": qid,
                    "label": label,
                    "taskType": task_type,
                    "message": message,
                    "action": action,
                    "property": property_name,
                    "wikidataUrl": item['item']['value'],
                    "difficulty": get_difficulty(task_type)
                })

        return jsonify(all_tasks[:30])

    except Exception as e:
        print(e)
        return jsonify({"error": "Campaign failed"}), 500


# ================= TASK DEFINITIONS =================
def generate_task_details(task_type):

    if task_type == "missing_reference":
        return (
            "This item likely lacks references",
            "Add a reliable source to support one of the statements",
            "Reference"
        )

    if task_type == "missing_birthdate":
        return (
            "Missing date of birth",
            "Find and add a valid birth date from a reliable source",
            "Date of Birth (P569)"
        )

    if task_type == "missing_genre":
        return (
            "Missing music genre",
            "Add the genre (e.g., Afrobeats, Hip-hop)",
            "Genre (P136)"
        )

    if task_type == "missing_description":
        return (
            "Missing description",
            "Write a short description (e.g., 'Nigerian musician')",
            "Description"
        )

    return ("Incomplete data", "Improve this item", "General")


def get_difficulty(task_type):
    if task_type in ["missing_description", "missing_birthdate"]:
        return "beginner"
    if task_type in ["missing_genre", "missing_reference"]:
        return "intermediate"
    return "general"