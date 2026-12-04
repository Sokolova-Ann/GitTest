from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager
from typing import List, Optional
from pydantic import BaseModel, Field
from bson.errors import InvalidId
import datetime
import hashlib
import hmac
import secrets
import os
import re
import httpx
from pymongo.errors import DuplicateKeyError

def hash_password(password):
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 600000).hex()
    return f"pbkdf2_sha256${salt}${digest}"

def check_password(password, stored):
    if not stored.startswith("pbkdf2_sha256$"):
        return hmac.compare_digest(password.encode(), stored.encode())
    try:
        _, salt, digest = stored.split("$")
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 600000).hex()
        return hmac.compare_digest(actual, digest)
    except ValueError:
        return False

from models import Film, Subscription, User, Friendship, WatchHistory
from database import init_db
from fastapi import FastAPI, HTTPException, Header, Depends

@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    for code, values in PLANS.items():
        if not await Plan.find_one(Plan.code == code):
            await Plan(code=code, **values).create()
    await migrate_identifiers()
    if os.getenv("SEED_FILMS", "1") == "1":
        await seed_films()
    await migrate_identifiers()
    yield

app = FastAPI(title="Catalog Service", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

class AuthRequest(BaseModel):
    username: Optional[str] = Field(None, pattern=r"^[a-zA-Z0-9_]{3,32}$")
    email: Optional[str] = None  # legacy clients
    password: str = Field(min_length=1)
    display_name: str = Field(default="", max_length=100)

async def migrate_identifiers():
    for user in await User.find_all().to_list():
        if not user.username:
            base = re.sub(r"[^a-zA-Z0-9_]", "_", (user.email or "user").split("@")[0]).lower()[:20]
            base = base if len(base)>=3 else "user_"+base
            candidate = base
            while await User.find_one(User.username == candidate):
                candidate = base + "_" + secrets.token_hex(3)
            user.username = candidate
            await user.save()
    for friendship in await Friendship.find_all().to_list():
        friend = await User.get(friendship.friend_id)
        if friend and friendship.friend_email != friend.username:
            friendship.friend_email = friend.username
            await friendship.save()
    for film in await Film.find_all().to_list():
        if not film.code:
            film.code = await new_film_code(film.title)
            await film.save()
    await User.get_pymongo_collection().create_index("username", unique=True, sparse=True)
    await Film.get_pymongo_collection().create_index("code", unique=True, sparse=True)

async def new_film_code(title):
    base = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40] or "film"
    code = base
    while await Film.find_one(Film.code == code):
        code = base + "-" + secrets.token_hex(3)
    return code

async def resolve_user(value):
    user = await User.find_one(User.username == value.lower())
    if not user:
        try: user = await User.get(value)
        except (InvalidId, ValueError, TypeError): pass
    if not user: raise HTTPException(404, "Пользователь не найден")
    return str(user.id)

async def resolve_film(value):
    film = await Film.find_one(Film.code == value)
    if not film: film = await Film.get(value)
    if not film: raise HTTPException(404, "Фильм не найден")
    return str(film.id)

class FilmUpdate(BaseModel):
    title: str = Field(min_length=1)
    genre: str = Field(min_length=1)
    duration_sec: int = Field(gt=0)
    rating: float = Field(ge=0, le=10)
    poster_url: Optional[str] = None
    description: str = ""
    release_year: Optional[int] = None
    stream_url: Optional[str] = None
    author: str = ""
    license: str = ""
    license_until: Optional[str] = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    allowed_plans: List[str] = Field(default_factory=lambda: ["monthly", "quarterly"])


FilmCreate = FilmUpdate

@app.post("/users/register")
async def register(req: AuthRequest):
    if not req.username and not req.email: raise HTTPException(422, "Укажите логин")
    username = (req.username or re.sub(r"[^a-zA-Z0-9_]", "_", req.email.split("@")[0])[:32]).lower()
    if await User.find_one(User.username == username): raise HTTPException(400, "Логин уже занят")
    if req.email and await User.find_one(User.email == req.email): raise HTTPException(400, "Email уже занят")
    try:
        user = User(username=username, email=req.email, password=hash_password(req.password), display_name=req.display_name)
        await user.create()
    except DuplicateKeyError: raise HTTPException(400, "Логин уже занят")
    except ValueError: raise HTTPException(422, "Некорректные данные")
    return {"message": "Успешная регистрация", "user_id": str(user.id), "username": username}

@app.post("/users/login")
async def login(req: AuthRequest):
    user = await User.find_one(User.username == req.username.lower()) if req.username else (await User.find_one(User.email == req.email) if req.email else None)
    if not user or not check_password(req.password, user.password):
        raise HTTPException(status_code=401, detail="Неверный логин или пароль")
    if not user.password.startswith("pbkdf2_sha256$"):
        user.password = hash_password(req.password)
        await user.save()
    return {"message": "Вход выполнен", "user_id": str(user.id), "username": user.username}

@app.get("/users/{user_id}/subscription")
async def check_sub(user_id: str):
    user_id = await resolve_user(user_id)
    sub = await Subscription.find_one(Subscription.user_id == user_id)
    return {"is_active": bool(sub and sub.is_active and (not sub.expires_at or sub.expires_at.replace(tzinfo=datetime.UTC) > datetime.datetime.now(datetime.UTC)))}

@app.post("/users/{user_id}/subscribe")
async def subscribe(user_id: str):
    user_id = await resolve_user(user_id)
    sub = await Subscription.find_one(Subscription.user_id == user_id)
    if not sub:
        sub = Subscription(user_id=user_id, is_active=True, expires_at=datetime.datetime.now(datetime.UTC)+datetime.timedelta(days=30))
        await sub.create()
    else:
        sub.is_active = True
        sub.expires_at = datetime.datetime.now(datetime.UTC)+datetime.timedelta(days=30)
        await sub.save()
    return {"message": "Подписка оформлена"}

# --- ДРУЗЬЯ ---
@app.get("/users/{user_id}/friends", response_model=List[Friendship])
async def get_friends(user_id: str):
    user_id = await resolve_user(user_id)
    return await Friendship.find(
        Friendship.user_id == user_id, 
        Friendship.status == "accepted"
    ).to_list()

@app.get("/users/{user_id}/friend_requests")
async def get_friend_requests(user_id: str):
    user_id = await resolve_user(user_id)
    # Ищем заявки, где получатель - это user_id, а статус - pending
    reqs = await Friendship.find(
        Friendship.friend_id == user_id, 
        Friendship.status == "pending"
    ).to_list()
    
    result = []
    for req in reqs:
        # Находим того, кто отправил заявку
        sender = await User.get(req.user_id)
        if sender:
            result.append({
                "user_id": req.user_id,              # ID отправителя
                "friend_email": sender.username,        # Email отправителя
                "status": req.status
            })
    return result

@app.post("/users/{user_id}/friends")
async def add_friend(user_id: str, friend_email: str):
    user_id = await resolve_user(user_id)
    friend = await User.find_one(User.username == friend_email.lower()) or await User.find_one(User.email == friend_email)
    if not friend:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    if str(friend.id) == user_id:
        raise HTTPException(status_code=400, detail="Нельзя добавить себя")
    
    exists = await Friendship.find_one(Friendship.user_id == user_id, Friendship.friend_id == str(friend.id))
    if exists:
        raise HTTPException(status_code=400, detail="Заявка уже отправлена или вы уже друзья")
        
    new_f = Friendship(user_id=user_id, friend_id=str(friend.id), friend_email=friend.username, status="pending")
    await new_f.create()
    return {"message": "Заявка отправлена"}

@app.post("/users/{user_id}/friends/{friend_id}/accept")
async def accept_friend(user_id: str, friend_id: str):
    user_id = await resolve_user(user_id)
    friend_id = await resolve_user(friend_id)
    req = await Friendship.find_one(Friendship.user_id == friend_id, Friendship.friend_id == user_id, Friendship.status == "pending")
    if not req:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    
    req.status = "accepted"
    await req.save()
    
    sender = await User.get(friend_id)
    if sender:
        reverse_f = Friendship(user_id=user_id, friend_id=friend_id, friend_email=sender.username, status="accepted")
        await reverse_f.create()
        
    return {"message": "Теперь вы друзья"}

@app.delete("/users/{user_id}/friends/{friend_id}")
async def remove_friend(user_id: str, friend_id: str):
    user_id = await resolve_user(user_id)
    friend_id = await resolve_user(friend_id)
    await Friendship.find(Friendship.user_id == user_id, Friendship.friend_id == friend_id).delete()
    await Friendship.find(Friendship.user_id == friend_id, Friendship.friend_id == user_id).delete()
    return {"message": "Удалено"}

# --- ИСТОРИЯ ПРОСМОТРОВ ---
@app.post("/users/{user_id}/history")
async def save_history(user_id: str, film_id: str, position: int):
    user_id = await resolve_user(user_id)
    film_id = await resolve_film(film_id)
    film = await Film.get(film_id)
    title = film.title if film else "Неизвестный фильм"
    
    history = await WatchHistory.find_one(WatchHistory.user_id == user_id, WatchHistory.film_id == film_id)
    if history:
        history.last_position_sec = position
        history.watched_at = datetime.datetime.now(datetime.UTC)
        await history.save()
    else:
        new_h = WatchHistory(user_id=user_id, film_id=film_id, film_title=title, last_position_sec=position)
        await new_h.create()
    return {"message": "История сохранена"}

@app.get("/users/{user_id}/history")
async def get_history(user_id: str):
    user_id = await resolve_user(user_id)
    return await WatchHistory.find(WatchHistory.user_id == user_id).sort(-WatchHistory.watched_at).to_list()

ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "admin")

# Функция-зависимость для проверки токена
def verify_admin(x_admin_token: str = Header(None)):
    if x_admin_token != ADMIN_TOKEN:
        raise HTTPException(status_code=403, detail="Доступ запрещен: вы не администратор")
    return True


# --- ФИЛЬМЫ ---
@app.post("/films", response_model=Film, dependencies=[Depends(verify_admin)])
async def add_film(data: FilmCreate):
    film = Film(**data.model_dump(), code=await new_film_code(data.title))
    await film.create()
    return film

@app.get("/films", response_model=List[Film])
async def get_films(q: str = "", genre: str = "", sort: str = "", page: Optional[int] = None):
    import re
    from fastapi import HTTPException
    filters = {}
    if q: filters["title"] = {"$regex": re.escape(q), "$options": "i"}
    if genre: filters["genre"] = {"$regex": re.escape(genre), "$options": "i"}
    query = Film.find(filters)
    if sort in ("rating", "release_year"): query = query.sort("-" + sort)
    else: query = query.sort("_id")
    if page is not None:
        if page < 1: raise HTTPException(422, "Неверная страница")
        query = query.skip((page-1)*20).limit(20)
    return await query.to_list()

@app.get("/genres")
async def get_genres():
    return sorted({f.genre for f in await Film.find_all().to_list() if f.genre})

@app.get("/films/{film_id}", response_model=Film)
async def get_film(film_id: str):
    film_id = await resolve_film(film_id)
    try:
        film = await Film.get(film_id)
    except (InvalidId, TypeError):
        raise HTTPException(status_code=404, detail="Фильм не найден")
    if not film:
        raise HTTPException(status_code=404, detail="Фильм не найден")
    return film

@app.delete("/films/{film_id}", dependencies=[Depends(verify_admin)])
async def delete_film(film_id: str):
    film_id = await resolve_film(film_id)
    try:
        film = await Film.get(film_id)
    except (InvalidId, TypeError):
        raise HTTPException(status_code=404, detail="Фильм не найден")
        
    if not film:
        raise HTTPException(status_code=404, detail="Фильм не найден")
        
    await film.delete()
    return {"message": "Фильм успешно удален"}

# --- АДМИН ПАНЕЛЬ ---

# Секретный ключ для входа (в реальном проекте его хранят в .env)
# Эндпоинт для получения списка всех пользователей (только для админа)
@app.get("/admin/users", dependencies=[Depends(verify_admin)])
async def get_all_users():
    users = await User.find_all().to_list()
    # Возвращаем без паролей
    return [{"id": str(u.id), "email": u.email, "username": u.username, "display_name":u.display_name, "avatar_url":u.avatar_url} for u in users]

# Удаление фильма (теперь только для админа)
@app.delete("/admin/films/{film_id}", dependencies=[Depends(verify_admin)])
async def admin_delete_film(film_id: str):
    film_id = await resolve_film(film_id)
    try:
        film = await Film.get(film_id)
    except (InvalidId, TypeError):
        raise HTTPException(status_code=404, detail="Фильм не найден")
    if not film:
        raise HTTPException(status_code=404, detail="Фильм не найден")
    await film.delete()
    return {"message": "Фильм удален"}

@app.put("/admin/films/{film_id}", response_model=Film, dependencies=[Depends(verify_admin)])
async def admin_update_film(film_id: str, data: FilmUpdate):
    film_id = await resolve_film(film_id)
    try:
        film = await Film.get(film_id)
    except (InvalidId, TypeError):
        raise HTTPException(status_code=404, detail="Фильм не найден")
    if not film:
        raise HTTPException(status_code=404, detail="Фильм не найден")
    for field, value in data.model_dump().items():
        setattr(film, field, value)
    await film.save()
    return film

# Выдача подписки пользователю вручную (если он заплатил наличными, например)
@app.post("/admin/users/{user_id}/give_sub", dependencies=[Depends(verify_admin)])
async def admin_give_sub(user_id: str):
    user_id = await resolve_user(user_id)
    sub = await Subscription.find_one(Subscription.user_id == user_id)
    if not sub:
        sub = Subscription(user_id=user_id, is_active=True, expires_at=datetime.datetime.now(datetime.UTC)+datetime.timedelta(days=30))
        await sub.create()
    else:
        sub.is_active = True
        sub.expires_at = datetime.datetime.now(datetime.UTC)+datetime.timedelta(days=30)
        await sub.save()
    return {"message": "Подписка выдана"}

async def seed_films():
    old_base = "https://commondatastorage.googleapis.com/gtv-videos-bucket/sample/"
    for title, genre, duration, year, file, url, license in [
        ("Big Buck Bunny", "Анимация", 596, 2008, "BigBuckBunny.mp4", "https://storage.googleapis.com/gtv-videos-bucket/sample/BigBuckBunny.mp4", "CC BY 3.0"),
        ("Sintel", "Фэнтези", 888, 2010, "Sintel.mp4", "https://download.blender.org/durian/movies/Sintel.2010.720p.mp4", "CC BY 3.0"),
        ("Elephants Dream", "Фантастика", 653, 2006, "ElephantsDream.mp4", "https://storage.googleapis.com/gtv-videos-bucket/sample/ElephantsDream.mp4", "CC BY 2.5"),
        ("Tears of Steel", "Фантастика", 734, 2012, "TearsOfSteel.mp4", "https://download.blender.org/demo/movies/ToS/tears_of_steel_720p.mp4", "CC BY 3.0")]:
        film = await Film.find_one(Film.title == title)
        if not film:
            await Film(title=title, genre=genre, duration_sec=duration, release_year=year,
                       rating=0, code=await new_film_code(title), stream_url=url, author="Blender Foundation / Blender Studio", license=license).create()
        elif not film.stream_url or film.stream_url == old_base+file:
            film.stream_url = url
            await film.save()
    if not await Film.find_one(Film.title == "Тестовое видео (офлайн)"):
        await Film(title="Тестовое видео (офлайн)", genre="Документальный", duration_sec=20, rating=0, code=await new_film_code("offline-demo"),
                   description="Технический ролик для проверки плеера и синхронизации без интернета.",
                   stream_url="/media/demo.mp4", author="СмотримВместе", license="CC0").create()

class ProfileUpdate(BaseModel):
    display_name: str = Field(max_length=100)
    avatar_url: str = ""

@app.get("/users/{user_id}/profile")
async def profile(user_id: str):
    user_id = await resolve_user(user_id)
    try: user = await User.get(user_id)
    except (ValueError, InvalidId): user = None
    if not user: raise HTTPException(404, "Пользователь не найден")
    return {"display_name": user.display_name, "avatar_url": user.avatar_url, "email": user.email, "username": user.username}

@app.put("/users/{user_id}/profile")
async def update_profile(user_id: str, data: ProfileUpdate):
    user_id = await resolve_user(user_id)
    await profile(user_id)
    user = await User.get(user_id)
    user.display_name = data.display_name
    user.avatar_url = data.avatar_url
    await user.save()
    return await profile(user_id)

@app.delete("/users/{user_id}/subscription")
async def cancel_subscription(user_id: str):
    user_id = await resolve_user(user_id)
    sub = await Subscription.find_one(Subscription.user_id == user_id)
    if sub:
        sub.is_active = False
        await sub.save()
    return {"is_active": False}

from models import Payment, Plan
PLANS = {"monthly":{"price":299,"days":30},"quarterly":{"price":799,"days":90}}
class Checkout(BaseModel):
    plan: str = 'monthly'
    promo: str = ''
    success: bool = True

@app.get('/plans')
async def plans():
    return {p.code: {"price":p.price,"days":p.days} for p in await Plan.find_all().to_list()}

@app.post('/users/{user_id}/checkout')
async def checkout(user_id: str, data: Checkout):
    user_id = await resolve_user(user_id)
    await profile(user_id)
    available = await plans()
    if data.plan not in available: raise HTTPException(422,'Неизвестный тариф')
    if data.promo and data.promo.upper()!='DEMO10': raise HTTPException(422,'Неверный промокод')
    plan=available[data.plan]; amount=round(plan['price']*(0.9 if data.promo else 1))
    payment=Payment(user_id=user_id,plan=data.plan,amount=amount,status='success' if data.success else 'failed')
    await payment.create()
    if not data.success: raise HTTPException(402,'Тестовый платеж отклонен')
    await subscribe(user_id)
    sub=await Subscription.find_one(Subscription.user_id==user_id)
    sub.plan=data.plan; sub.expires_at=datetime.datetime.now(datetime.UTC)+datetime.timedelta(days=plan['days']); await sub.save()
    return {'payment_id':str(payment.id),'amount':amount,'expires_at':sub.expires_at,'mode':'test'}

@app.get('/users/{user_id}/payments')
async def payments(user_id: str):
    user_id = await resolve_user(user_id)
    return await Payment.find(Payment.user_id==user_id).to_list()

@app.get('/admin/payments',dependencies=[Depends(verify_admin)])
async def admin_payments():
    return await Payment.find_all().to_list()

@app.get("/identity/{username}")
async def identity(username: str):
    return {"user_id": await resolve_user(username)}


@app.put("/admin/users/{user_id}",dependencies=[Depends(verify_admin)])
async def admin_update_user(user_id: str,data: ProfileUpdate):
    return await update_profile(user_id,data)

@app.delete("/admin/users/{user_id}",dependencies=[Depends(verify_admin)])
async def admin_delete_user(user_id: str):
    uid=await resolve_user(user_id)
    async with httpx.AsyncClient(timeout=8) as client:
        try:
            r=await client.delete(f"{os.getenv('ROOM_URL','http://127.0.0.1:8002')}/admin/user-data/{uid}",headers={"X-Admin-Token":ADMIN_TOKEN})
            r.raise_for_status()
        except httpx.HTTPError:
            raise HTTPException(503,"Не удалось очистить данные комнат; повторите запрос")
    await Friendship.find({"$or":[{"user_id":uid},{"friend_id":uid}]}).delete()
    await Subscription.find(Subscription.user_id==uid).delete()
    await WatchHistory.find(WatchHistory.user_id==uid).delete()
    await Payment.get_pymongo_collection().update_many({"user_id":uid},{"$set":{"user_id":"deleted"}})
    await (await User.get(uid)).delete()
    return {"ok":True}

class PlanEdit(BaseModel):
    price: int = Field(gt=0)
    days: int = Field(gt=0)

@app.put('/admin/plans/{code}', dependencies=[Depends(verify_admin)])
async def update_plan(code: str, data: PlanEdit):
    p = await Plan.find_one(Plan.code == code)
    if not p: raise HTTPException(404, 'Тариф не найден')
    p.price=data.price; p.days=data.days; await p.save(); return p

@app.get('/films/{film_id}/access')
async def film_access(film_id: str, user_id: str):
    film=await Film.get(await resolve_film(film_id))
    uid=await resolve_user(user_id)
    sub=await Subscription.find_one(Subscription.user_id==uid)
    licensed=not film.license_until or film.license_until >= datetime.date.today().isoformat()
    return {'available': bool(licensed and (await check_sub(uid))['is_active'] and sub and sub.plan in film.allowed_plans), 'licensed':licensed}
