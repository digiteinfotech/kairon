"""Plaintext job owner. Not stored on the APScheduler document, which a reschedule replaces."""

OWNER_COLLECTION = "job_owners"


def record_job_owner(database, event_id: str, bot: str):
    if not event_id or not bot:
        return
    database.get_collection(OWNER_COLLECTION).update_one(
        {"_id": event_id},
        {"$set": {"bot": str(bot)}},
        upsert=True,
    )


def job_owned_by(database, event_id: str, bot: str) -> bool:
    if not event_id or not bot:
        return False
    document = database.get_collection(OWNER_COLLECTION).find_one({"_id": event_id}, {"bot": 1})
    return bool(document) and document.get("bot") == str(bot)


def drop_job_owner(database, event_id: str):
    if not event_id:
        return
    database.get_collection(OWNER_COLLECTION).delete_one({"_id": event_id})
