import sqlite3
import os

# Create data folder automatically
os.makedirs("data", exist_ok=True)

conn = sqlite3.connect("data/tasks.db")

cursor = conn.cursor()

cursor.execute("""
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    qid TEXT,
    label TEXT,
    country TEXT,
    topic TEXT,
    task_type TEXT,
    message TEXT,
    action TEXT,
    property TEXT,
    difficulty TEXT,
    wikidata_url TEXT
)
""")

conn.commit()
conn.close()

print("Database initialized.")