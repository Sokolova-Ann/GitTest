from typing import Optional, List
from beanie import Document, PydanticObjectId, Indexed
from pydantic import Field
import datetime

class Room(Document):
    id: Optional[str] = Field(default_factory=lambda: str(PydanticObjectId()), alias="_id")
    code: Indexed(str, unique=True) # <--- Теперь код уникальный!
    film_id: Optional[str] = None 
    owner_id: str
    status: str = "waiting"
    created_at: datetime.datetime = Field(default_factory=lambda: datetime.datetime.now(datetime.UTC))
    
    members: List[str] = Field(default_factory=list)
    viewers: List[str] = Field(default_factory=list)
    strict_mode: bool = False
    is_playing: bool = False
    position_sec: float = 0

    class Settings:
        name = "rooms"

class ChatMessage(Document):
    room_id: PydanticObjectId
    user_id: str
    email: str
    message: str
    position_sec: float = 0
    created_at: datetime.datetime = Field(default_factory=lambda: datetime.datetime.now(datetime.UTC))

    class Settings:
        name = "messages"

class PollOption(Document):
    poll_id: str
    film_id: str
    film_title: str
    votes: int = 0

    class Settings:
        name = "poll_options"

class Poll(Document):
    id: Optional[str] = Field(default_factory=lambda: str(PydanticObjectId()), alias="_id")
    room_id: str
    voter_ids: List[str] = Field(default_factory=list)
    ballots: dict[str,str] = Field(default_factory=dict)
    status: str = "open" # open, closed
    
    class Settings:
        name = "polls"

class Reaction(Document):
    room_id: str
    user_id: str
    emoji: str
    position_sec: float
    class Settings:
        name = "reactions"

class SyncEvent(Document):
    room_id: str
    user_id: str
    event_type: str
    position_sec: float
    created_at: datetime.datetime = Field(default_factory=lambda: datetime.datetime.now(datetime.UTC))
    class Settings:
        name = "sync_events"
