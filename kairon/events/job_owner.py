"""Plaintext job owner. Not stored on the APScheduler document, which a reschedule replaces."""

import pickle  # nosec B403 - only reads the scheduler's own server-written job_state

from loguru import logger

OWNER_COLLECTION = "job_owners"


def record_job_owner(database, event_id: str, bot: str):
    if not event_id or not bot:
        return
    # Filtering on the bot too makes another bot's id raise DuplicateKeyError instead of taking it over.
    database.get_collection(OWNER_COLLECTION).update_one(
        {"_id": event_id, "bot": str(bot)},
        {"$set": {"bot": str(bot)}},
        upsert=True,
    )


def job_owned_by(database, event_id: str, bot: str) -> bool:
    if not event_id or not bot:
        return False
    document = database.get_collection(OWNER_COLLECTION).find_one({"_id": event_id}, {"bot": 1})
    return bool(document) and document.get("bot") == str(bot)


def adopt_legacy_job(database, job_collection: str, event_id: str, bot: str) -> bool:
    """Jobs saved before owners were recorded: take the bot the host wrote into the stored job."""
    if database.get_collection(OWNER_COLLECTION).find_one({"_id": event_id}, {"bot": 1}):
        return False
    job = database.get_collection(job_collection).find_one({"_id": event_id}, {"job_state": 1})
    if not job:
        return False
    try:
        # The scheduler unpickles this same server-written field to run the job.
        data = pickle.loads(job["job_state"])["args"][-1]  # nosec B301
        objects = data.get("predefined_objects") or data
        owner = objects.get("bot") or (objects.get("slot") or {}).get("bot")
    except Exception as e:
        logger.warning("Cannot read the owner of job {}: {}", event_id, e)
        return False
    if owner != bot:
        return False
    record_job_owner(database, event_id, bot)
    return True


def drop_job_owner(database, event_id: str):
    if not event_id:
        return
    database.get_collection(OWNER_COLLECTION).delete_one({"_id": event_id})
