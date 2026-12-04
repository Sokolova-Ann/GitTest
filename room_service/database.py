import os
from beanie import init_beanie
from pymongo import AsyncMongoClient
from models import Room, ChatMessage, Poll, PollOption, Reaction, SyncEvent

async def init_db():
    client = AsyncMongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27017"))
    await init_beanie(
        database=client.rooms_db,
        document_models=[Room, ChatMessage, Poll, PollOption, Reaction, SyncEvent]
    )
