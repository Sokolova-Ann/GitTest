from beanie import Document, Indexed
from pydantic import Field, EmailStr
from typing import Optional
from bson import ObjectId
import datetime

class Film(Document):
    id: Optional[str] = Field(default_factory=lambda: str(ObjectId()), alias="_id")
    code: Optional[str] = None
    title: str
    genre: str
    duration_sec: int
    rating: float
    poster_url: Optional[str] = None
    description: str = ""
    release_year: Optional[int] = None
    stream_url: Optional[str] = None
    author: str = ""
    license: str = ""
    license_until: Optional[str] = None
    allowed_plans: list[str] = Field(default_factory=lambda: ["monthly", "quarterly"])


    class Settings:
        name = "films"

class Subscription(Document):
    user_id: str
    is_active: bool = True
    plan: str = "monthly"
    expires_at: Optional[datetime.datetime] = None

    class Settings:
        name = "subscriptions"

class User(Document):
    username: Optional[str] = None
    email: Optional[EmailStr] = None
    password: str
    display_name: str = ""
    avatar_url: str = ""

    class Settings:
        name = "users"

class Friendship(Document):
    user_id: str        # Кто отправил заявку
    friend_id: str      # Кому отправили
    friend_email: str   # Email того, кому отправили
    status: str = "pending"  # "pending" или "accepted"

    class Settings:
        name = "friendships"

class WatchHistory(Document):
    user_id: str
    film_id: str
    film_title: str
    last_position_sec: int
    watched_at: datetime.datetime = Field(default_factory=lambda: datetime.datetime.now(datetime.UTC))

    class Settings:
        name = "watch_history"
class Payment(Document):
    user_id: str
    plan: str
    amount: int
    status: str
    created_at: datetime.datetime = Field(default_factory=lambda: datetime.datetime.now(datetime.UTC))
    class Settings:
        name = 'payments'

class Plan(Document):
    code: str
    price: int
    days: int
    class Settings:
        name = "plans"
