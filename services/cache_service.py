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