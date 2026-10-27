def get_campaigns():
    return [
        {
            "id": "nigerian_musicians",
            "name": "🎵 Nigerian Musicians",
            "country": "nigeria",
            "topic": "musicians",
            "task_types": ["missing_genre", "missing_birthdate"]
        },
        {
            "id": "african_writers",
            "name": "📚 African Writers",
            "country": "ghana",
            "topic": "writers",
            "task_types": ["missing_birthdate", "missing_description"]
        },
        {
            "id": "politicians_cleanup",
            "name": "🏛 African Politicians Cleanup",
            "country": "kenya",
            "topic": "politicians",
            "task_types": ["missing_description", "missing_reference"]
        },
        {
            "id": "women_in_science",
            "name": "🔬 African Women in Science",
            "country": "africa",
            "topic": "women_scientists",
            "task_types": ["missing_birthdate", "missing_description", "missing_reference"]
        }
    ]
