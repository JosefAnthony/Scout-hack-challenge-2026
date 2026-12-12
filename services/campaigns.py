from services.property_catalog import campaign_task_types_are_valid


VALID_STATUSES = ("draft", "published", "unpublished", "archived")


def get_campaigns(status=None, search=None):
    campaigns = [
        {
            "id": "nigerian_musicians",
            "name": "Nigerian Musicians",
            "description": "Help document Nigerian musicians by adding missing birth dates and music genres.",
            "country": "nigeria",
            "geographic_scope": "Nigeria",
            "topic": "musicians",
            "task_types": ["missing_genre", "missing_birthdate"],
            "status": "published",
        },
        {
            "id": "african_writers",
            "name": "African Writers",
            "description": "Improve records for writers, starting with missing birth dates and descriptions in Ghana.",
            "country": "ghana",
            "geographic_scope": "Ghana",
            "topic": "writers",
            "task_types": ["missing_birthdate", "missing_description"],
            "status": "published",
        },
        {
            "id": "politicians_cleanup",
            "name": "African Politicians Cleanup",
            "description": "Strengthen Kenyan politicians' Wikidata records with descriptions and referenced statements.",
            "country": "kenya",
            "geographic_scope": "Kenya",
            "topic": "politicians",
            "task_types": ["missing_description", "missing_reference"],
            "status": "draft",
        },
        {
            "id": "women_in_science",
            "name": "African Women in Science",
            "description": "Close important data gaps for women in science across the African continent.",
            "country": "africa",
            "geographic_scope": "Across Africa",
            "topic": "women_scientists",
            "task_types": ["missing_birthdate", "missing_description", "missing_reference"],
            "status": "archived",
        },
    ]

    # Campaign task IDs remain unchanged; this only guards them against the
    # catalog so a future property rename cannot silently break a campaign.
    if not campaign_task_types_are_valid(campaigns):
        raise ValueError("A campaign uses a task type that is not applicable")

    if status and status in VALID_STATUSES:
        campaigns = [c for c in campaigns if c["status"] == status]

    if search:
        search_lower = search.lower().strip()
        campaigns = [
            c for c in campaigns
            if search_lower in c["name"].lower()
            or search_lower in c["description"].lower()
        ]

    return campaigns
