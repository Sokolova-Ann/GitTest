import os
from beanie import init_beanie
from pymongo import AsyncMongoClient
from models import Film, Subscription, User, Friendship, WatchHistory, Payment, Plan

async def init_db():
    client = AsyncMongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27017"))
    await init_beanie(
        database=client.catalog_db,
        document_models=[Film, Subscription, User, Friendship, WatchHistory, Payment, Plan]
    )
