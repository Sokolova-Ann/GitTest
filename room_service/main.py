import os
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect, Header, Depends
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager
from beanie import PydanticObjectId
from typing import Dict, List, Optional
from pydantic import BaseModel, Field, field_validator
import httpx
import uuid
from models import Room, ChatMessage, Poll, PollOption, Reaction, SyncEvent
import json
import time
import math
from collections import deque
from database import init_db
from pymongo.errors import DuplicateKeyError
from bson.errors import InvalidId

CATALOG_URL = os.getenv("CATALOG_URL", "http://127.0.0.1:8001")

@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    yield

app = FastAPI(title="Room Service", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

class ConnectionManager:
    def __init__(self):
        self.active_connections: Dict[str, List[WebSocket]] = {}

    async def connect(self, websocket: WebSocket, room_id: str):
        await websocket.accept()
        if room_id not in self.active_connections:
            self.active_connections[room_id] = []
        self.active_connections[room_id].append(websocket)

    def disconnect(self, websocket: WebSocket, room_id: str):
        if room_id in self.active_connections:
            if websocket in self.active_connections[room_id]: self.active_connections[room_id].remove(websocket)

    async def broadcast(self, room_id: str, message: dict):
        if room_id in self.active_connections:
            for connection in list(self.active_connections[room_id]):
                try: await connection.send_json(message)
                except Exception: pass

manager = ConnectionManager()

async def resolve_room(value):
    room = await Room.find_one(Room.code == value) or await Room.get(value)
    if not room: raise HTTPException(404, "Комната не найдена")
    return str(room.id)

async def resolve_remote(kind, value):
    from urllib.parse import quote
    async with httpx.AsyncClient() as client:
        response = await client.get(f"{CATALOG_URL}/{kind}/{quote(value, safe='')}")
    if response.status_code != 200: raise HTTPException(404, "Объект не найден")
    return response.json()["user_id" if kind == "identity" else "_id"]

@app.post("/rooms")
async def create_room(owner_id: str, room_code: str = "", film_id: str = None, resume: bool = False):
    owner_id = await resolve_remote("identity", owner_id)
    if film_id: film_id = await resolve_remote("films", film_id)
    room_code = room_code or uuid.uuid4().hex[:12]
    # Проверяем подписку и фильм (как и раньше)
    async with httpx.AsyncClient() as client:
        sub_resp = await client.get(f"{CATALOG_URL}/users/{owner_id}/subscription")
        if not sub_resp.json().get("is_active"):
            raise HTTPException(status_code=403, detail="Требуется подписка")
        if film_id:
            film_resp = await client.get(f"{CATALOG_URL}/films/{film_id}")
            access = await client.get(f"{CATALOG_URL}/films/{film_id}/access", params={"user_id":owner_id})
            if access.status_code != 200 or not access.json().get("available"): raise HTTPException(403,"Фильм недоступен по тарифу или лицензии")
            if film_resp.status_code != 200:
                raise HTTPException(status_code=404, detail="Фильм не найден в каталоге")

    try:
        new_room = Room(code=room_code, film_id=film_id, owner_id=owner_id, members=[owner_id])
        if resume and film_id:
            async with httpx.AsyncClient() as client:
                h=await client.get(f"{CATALOG_URL}/users/{owner_id}/history")
                if h.is_success:
                    new_room.position_sec=next((x["last_position_sec"] for x in h.json() if x["film_id"]==film_id),0)
        await new_room.create()
        return {"room_code": room_code, "room_id": str(new_room.id)}
    except DuplicateKeyError:
        raise HTTPException(status_code=400, detail="Этот код комнаты уже занят. Придумайте другой.")

@app.get("/rooms/{code}")
async def get_room(code: str):
    room = await Room.find_one(Room.code == code)
    if not room: raise HTTPException(status_code=404, detail="Комната не найдена")
    return room

@app.post("/rooms/{room_id}/history")
async def save_room_history(room_id: str, user_id: str):
    room_id = await resolve_room(room_id)
    user_id = await resolve_remote("identity", user_id)
    room = await Room.get(room_id)
    if room and room.film_id and (user_id in room.members or user_id in room.viewers):
        async with httpx.AsyncClient() as client:
            await client.post(f"{CATALOG_URL}/users/{user_id}/history?film_id={room.film_id}&position={int(room.position_sec)}")
    return {"ok": True}

# --- ГОЛОСОВАНИЕ ---
@app.post("/rooms/{room_id}/poll")
async def create_poll(room_id: str, film_ids: List[str], user_id: str):
    room_id = await resolve_room(room_id)
    user_id = await resolve_remote("identity", user_id)
    film_ids = [await resolve_remote("films", f) for f in film_ids]
    room = await Room.get(room_id)
    if not room: raise HTTPException(404, "Комната не найдена")
    
    if user_id != room.owner_id: raise HTTPException(403, "Только организатор")
    if room.status != "waiting": raise HTTPException(409, "Комната не в ожидании")
    if not 2 <= len(set(film_ids)) == len(film_ids) <= 5: raise HTTPException(422, "Выберите 2–5 разных фильмов")
    if await Poll.find_one(Poll.room_id == room_id, Poll.status == "open"): raise HTTPException(409, "Опрос уже открыт")
    films = []
    async with httpx.AsyncClient() as client:
        for fid in film_ids:
            r = await client.get(f"{CATALOG_URL}/films/{fid}")
            if r.status_code != 200: raise HTTPException(404, "Фильм недоступен")
            access=await client.get(f"{CATALOG_URL}/films/{fid}/access",params={"user_id":user_id})
            if not access.is_success or not access.json().get("available"): raise HTTPException(403,"Фильм недоступен")
            films.append((fid,r.json()["title"]))
    poll = Poll(room_id=room_id)
    await poll.create()
    for fid,title in films:
        await PollOption(poll_id=str(poll.id), film_id=fid, film_title=title).create()
    
    await manager.broadcast(room_id, {"type": "poll_created", "poll_id": str(poll.id)})
    return {"poll_id": str(poll.id)}

@app.get("/rooms/{room_id}/poll")
async def get_active_poll(room_id: str):
    room_id = await resolve_room(room_id)
    poll = await Poll.find_one(Poll.room_id == room_id, Poll.status == "open")
    if not poll: return None
    options = await PollOption.find(PollOption.poll_id == str(poll.id)).to_list()
    return {"id": str(poll.id), "options": options}

@app.post("/polls/{poll_id}/vote/{option_id}")
async def vote(poll_id: str, option_id: str, room_id: str, user_id: str):
    room_id = await resolve_room(room_id)
    user_id = await resolve_remote("identity", user_id)
    poll = await Poll.get(poll_id)
    if not poll or poll.room_id != room_id:
        raise HTTPException(404, "Голосование не найдено")
    if poll.status != "open":
        raise HTTPException(409, "Голосование завершено")
    try:
        option = await PollOption.get(option_id)
    except (InvalidId, ValueError):
        raise HTTPException(404, "Вариант не найден")
    if not option or option.poll_id != poll_id:
        raise HTTPException(404, "Вариант не найден")
    room=await Room.get(room_id)
    if user_id not in room.members: raise HTTPException(403,"Только участники")
    result = await Poll.find_one(Poll.id == poll_id, Poll.status == "open", {"voter_ids": {"$ne": user_id}}).update({"$addToSet": {"voter_ids": user_id}, "$set": {f"ballots.{user_id}":option_id}})
    if not result.modified_count:
        raise HTTPException(409, "Голос уже учтён или голосование закрыто")
    await PollOption.find_one(PollOption.id == option.id).update({"$inc": {"votes": 1}})
    await manager.broadcast(room_id, {"type": "poll_update"})
    return {"ok": True}

@app.post("/polls/{poll_id}/finish")
async def finish_poll(poll_id: str, room_id: str, user_id: str):
    room_id = await resolve_room(room_id)
    user_id = await resolve_remote("identity", user_id)
    room = await Room.get(room_id)
    if not room or room.owner_id != user_id: raise HTTPException(403, "Только организатор")
    poll = await Poll.get(poll_id)
    if not poll or poll.room_id != room_id:
        raise HTTPException(404, "Голосование не найдено")
    if poll.status != "open":
        raise HTTPException(409, "Голосование завершено")
    poll.status = "closed"
    await poll.save()
    
    options = await PollOption.find(PollOption.poll_id == poll_id).sort(-PollOption.votes).to_list()
    if options:
        winner = options[0]
        room = await Room.get(room_id)
        room.film_id = winner.film_id
        room.status = "active"
        await room.save()
        
        await manager.broadcast(room_id, {
            "type": "poll_finished", 
            "winner_film_id": winner.film_id,
            "winner_title": winner.film_title
        })
    return {"ok": True}

# --- ЧАТ И РЕАКЦИИ ---
@app.get("/rooms/{room_id}/chat")
async def get_chat(room_id: str):
    room_id = await resolve_room(room_id)
    try: r_id = PydanticObjectId(room_id)
    except: return []
    msgs = await ChatMessage.find(ChatMessage.room_id == r_id).to_list()
    return [chat_data(m) for m in msgs]

@app.post("/rooms/{room_id}/join")
async def join_room(room_id: str, user_id: str, accept_viewer: bool = False):
    room_id = await resolve_room(room_id)
    user_id = await resolve_remote("identity", user_id)
    room = await Room.get(room_id)
    if not room: raise HTTPException(404, "Комната не найдена")
    if room.status == "closed": raise HTTPException(409, "Комната закрыта")
    if user_id in room.viewers or (user_id not in room.members and len(room.members) >= 10):
        if user_id not in room.viewers and not accept_viewer: return {"role":"viewer_offer"}
        await Room.find_one(Room.id == room_id).update({"$addToSet":{"viewers":user_id}})
        return {"role": "viewer"}
    await Room.find_one(Room.id == room_id).update({"$addToSet": {"members": user_id}})
    return {"role": "owner" if user_id == room.owner_id else "member"}

@app.post("/rooms/{room_id}/leave")
async def leave_room(room_id: str, user_id: str):
    room_id = await resolve_room(room_id)
    user_id = await resolve_remote("identity", user_id)
    await Room.find_one(Room.id == room_id).update({"$pull": {"members": user_id, "viewers":user_id}})
    return {"ok": True}

@app.post("/rooms/{room_id}/close")
async def close_room(room_id: str, user_id: str):
    room_id = await resolve_room(room_id)
    user_id = await resolve_remote("identity", user_id)
    room = await Room.get(room_id)
    if not room or room.owner_id != user_id: raise HTTPException(403, "Только организатор")
    room.status = "closed"
    await room.save()
    await manager.broadcast(room_id, {"type":"closed"})
    return {"ok": True}

@app.post("/rooms/{room_id}/strict")
async def strict_room(room_id: str, user_id: str, enabled: bool):
    room_id = await resolve_room(room_id)
    user_id = await resolve_remote("identity", user_id)
    room = await Room.get(room_id)
    if not room or room.owner_id != user_id: raise HTTPException(403, "Только организатор")
    room.strict_mode = enabled
    await room.save()
    return {"ok": True}

@app.get("/rooms/{room_id}/reactions")
async def reactions(room_id: str):
    room_id = await resolve_room(room_id)
    return await Reaction.find(Reaction.room_id == room_id).to_list()

@app.websocket("/rooms/{room_id}/ws")
async def websocket_endpoint(websocket: WebSocket, room_id: str, user_id: str, email: str, admin_token: str = ""):
    if admin_token:
        if admin_token != os.getenv("ADMIN_TOKEN", "admin"):
            await websocket.close(code=1008); return
        room = await Room.get(room_id)
        if not room or room.status == "closed":
            await websocket.close(code=1008); return
        role = "viewer"
    else:
        try: role = (await join_room(room_id,user_id))["role"]
        except HTTPException:
            await websocket.close(code=1008)
            return
    if not admin_token:
        user_id = await resolve_remote("identity", user_id)
    if role == "viewer_offer": await websocket.close(code=1008); return
    await manager.connect(websocket, room_id)
    if not admin_token: presence.setdefault(room_id,{})[websocket]=user_id
    await manager.broadcast(room_id,{"type":"presence"})
    try:
        while True:
            data = await websocket.receive_text()
            room = await Room.get(room_id)
            if not room or room.status == "closed": break
            if role == "viewer": continue
            if user_id not in room.members: break
            try: msg = json.loads(data)
            except ValueError: msg = None
            if isinstance(msg,dict) and msg.get("type") == "sync":
                if room.strict_mode and user_id != room.owner_id:
                    await websocket.send_json({"type":"error","message":"Управлять плеером может только организатор"})
                    continue
                pos = msg.get("position")
                if not isinstance(pos,(int,float)) or not math.isfinite(pos) or pos < 0 or not isinstance(msg.get("is_playing"),bool): continue
                event_type = "seek" if abs(room.position_sec-pos)>2 else ("play" if msg["is_playing"] else "pause")
                if not msg.get("silent"): await SyncEvent(room_id=room_id,user_id=user_id,event_type=event_type,position_sec=pos).create()
                if msg["is_playing"]: room.status="active"
                room.position_sec = pos
                room.is_playing = msg["is_playing"]
                await room.save()
                await manager.broadcast(room_id, msg | {"user_id":user_id})
            elif isinstance(msg,dict) and msg.get("type") == "reaction":
                try:
                    await store_reaction(room, user_id, ReactionInput(username=user_id, emoji=msg.get("emoji"), position_sec=msg.get("position")))
                except (HTTPException, ValueError) as exc:
                    await websocket.send_json({"type":"error","message":str(getattr(exc,"detail","Некорректная реакция"))})
            else:
                try:
                    await store_chat(room, user_id, ChatInput(username=user_id, message=data))
                except (HTTPException, ValueError) as exc:
                    await websocket.send_json({"type":"error","message":str(getattr(exc,"detail","Некорректное сообщение"))})
    except WebSocketDisconnect: pass
    finally:
        manager.disconnect(websocket,room_id)
        presence.get(room_id,{}).pop(websocket,None)
        await manager.broadcast(room_id,{"type":"presence"})


def verify_admin(x_admin_token: str = Header(None)):
    if x_admin_token != os.getenv("ADMIN_TOKEN", "admin"):
        raise HTTPException(403, "Неверный код администратора")

@app.get("/admin/rooms", dependencies=[Depends(verify_admin)])
async def admin_rooms():
    return await Room.find_all().to_list()

@app.post("/admin/rooms/{room_id}/close", dependencies=[Depends(verify_admin)])
async def admin_close(room_id: str):
    room_id = await resolve_room(room_id)
    room = await Room.get(room_id)
    if not room: raise HTTPException(404, "Комната не найдена")
    room.status = "closed"
    await room.save()
    await manager.broadcast(room_id, {"type":"closed"})
    return {"ok":True}

@app.delete("/admin/rooms/{room_id}", dependencies=[Depends(verify_admin)])
async def admin_delete(room_id: str):
    room_id = await resolve_room(room_id)
    room = await Room.get(room_id)
    if not room: raise HTTPException(404, "Комната не найдена")
    await admin_close(room_id)
    for poll in await Poll.find(Poll.room_id == room_id).to_list():
        await PollOption.find(PollOption.poll_id == str(poll.id)).delete()
        await poll.delete()
    await SyncEvent.find(SyncEvent.room_id == room_id).delete()
    await Reaction.find(Reaction.room_id == room_id).delete()
    await ChatMessage.find(ChatMessage.room_id == PydanticObjectId(room_id)).delete()
    await room.delete()
    return {"ok":True}

@app.post("/by-code/{room_code}/poll/vote/{film_code}")
async def vote_by_code(room_code: str, film_code: str, username: str):
    room_id = await resolve_room(room_code)
    poll = await Poll.find_one(Poll.room_id == room_id, Poll.status == "open")
    if not poll: raise HTTPException(404, "Нет открытого голосования")
    film_id = await resolve_remote("films", film_code)
    option = await PollOption.find_one(PollOption.poll_id == str(poll.id), PollOption.film_id == film_id)
    if not option: raise HTTPException(404, "Вариант не найден")
    return await vote(str(poll.id), str(option.id), room_id, username)

@app.post("/by-code/{room_code}/poll/finish")
async def finish_by_code(room_code: str, username: str):
    room_id = await resolve_room(room_code)
    poll = await Poll.find_one(Poll.room_id == room_id, Poll.status == "open")
    if not poll: raise HTTPException(404, "Нет открытого голосования")
    return await finish_poll(str(poll.id), room_id, username)


class ChatInput(BaseModel):
    username: str = Field(min_length=1)
    message: str = Field(min_length=1, max_length=2000)
    position_sec: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)

    @field_validator("message")
    @classmethod
    def nonblank(cls, value):
        if not value.strip(): raise ValueError("Пустое сообщение")
        return value.strip()

class ReactionInput(BaseModel):
    username: str = Field(min_length=1)
    emoji: str = Field(min_length=1, max_length=16)
    position_sec: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)

    @field_validator("emoji")
    @classmethod
    def nonblank(cls, value):
        if not value.strip(): raise ValueError("Пустая реакция")
        return value.strip()

class ChatEdit(BaseModel):
    message: str = Field(min_length=1, max_length=2000)

reaction_windows = {}

def chat_data(m):
    return {"id":str(m.id), "user_id":m.user_id,"email":m.email,"message":m.message,"position_sec":m.position_sec}

async def member_room(room_id, username):
    room = await Room.get(await resolve_room(room_id))
    uid = await resolve_remote("identity", username)
    if room.status == "closed": raise HTTPException(409,"Комната закрыта")
    if uid not in room.members: raise HTTPException(403,"Только участники комнаты")
    return room, uid

async def store_chat(room, uid, data):
    async with httpx.AsyncClient() as client:
        r = await client.get(f"{CATALOG_URL}/users/{uid}/profile")
    if r.status_code != 200: raise HTTPException(404,"Пользователь не найден")
    m = ChatMessage(room_id=PydanticObjectId(room.id),user_id=uid,email=r.json()["username"],message=data.message,position_sec=room.position_sec if data.position_sec is None else data.position_sec)
    await m.create()
    result=chat_data(m)
    await manager.broadcast(str(room.id), {"type":"chat", **result})
    return result

async def store_reaction(room, uid, data):
    key=(str(room.id),uid); now=time.monotonic()
    for stale, window in list(reaction_windows.items()):
        if window and now-window[-1]>=1: reaction_windows.pop(stale,None)
    recent=reaction_windows.setdefault(key,deque())
    while recent and now-recent[0]>=1: recent.popleft()
    if len(recent)>=5: raise HTTPException(429,"Слишком много реакций")
    recent.append(now)
    r=Reaction(room_id=str(room.id),user_id=uid,emoji=data.emoji,position_sec=room.position_sec if data.position_sec is None else data.position_sec)
    await r.create()
    result={"id":str(r.id),"user_id":uid,"emoji":r.emoji,"position_sec":r.position_sec}
    await manager.broadcast(str(room.id),{"type":"reaction",**result,"position":r.position_sec})
    return result

@app.post("/rooms/{room_id}/chat")
async def post_chat(room_id: str, data: ChatInput):
    room,uid=await member_room(room_id,data.username)
    return await store_chat(room,uid,data)

@app.post("/rooms/{room_id}/reactions")
async def post_reaction(room_id: str, data: ReactionInput):
    room,uid=await member_room(room_id,data.username)
    return await store_reaction(room,uid,data)

async def find_item(model, item_id, room_id):
    try: item=await model.get(item_id)
    except (InvalidId,ValueError,TypeError): item=None
    if not item or str(item.room_id)!=room_id: raise HTTPException(404,"Запись не найдена")
    return item

@app.put("/rooms/{room_id}/chat/{message_id}",dependencies=[Depends(verify_admin)])
async def edit_chat(room_id: str,message_id: str,data: ChatEdit):
    room_id=await resolve_room(room_id)
    if not data.message.strip(): raise HTTPException(422,"Пустое сообщение")
    m=await find_item(ChatMessage,message_id,room_id)
    m.message=data.message.strip(); await m.save()
    await manager.broadcast(room_id,{"type":"chat_changed"})
    return chat_data(m)

@app.delete("/rooms/{room_id}/chat/{message_id}",dependencies=[Depends(verify_admin)])
async def delete_chat(room_id: str,message_id: str):
    room_id=await resolve_room(room_id)
    await (await find_item(ChatMessage,message_id,room_id)).delete()
    await manager.broadcast(room_id,{"type":"chat_changed"})
    return {"ok":True}

@app.delete("/rooms/{room_id}/reactions/{reaction_id}",dependencies=[Depends(verify_admin)])
async def delete_reaction(room_id: str,reaction_id: str):
    room_id=await resolve_room(room_id)
    await (await find_item(Reaction,reaction_id,room_id)).delete()
    await manager.broadcast(room_id,{"type":"reactions_changed"})
    return {"ok":True}

@app.delete("/admin/user-data/{internal_id}",dependencies=[Depends(verify_admin)])
async def purge_user_data(internal_id: str):
    user_id = internal_id
    for room in await Room.find(Room.owner_id==user_id).to_list():
        await admin_delete(str(room.id))
    await Room.get_pymongo_collection().update_many({"$or":[{"members":user_id},{"viewers":user_id}]},{"$pull":{"members":user_id,"viewers":user_id}})
    await ChatMessage.find(ChatMessage.user_id==user_id).delete()
    await Reaction.find(Reaction.user_id==user_id).delete()
    # Keep historical aggregate votes; remove personal voter identifiers.
    await Poll.get_pymongo_collection().update_many({"voter_ids":user_id},{"$pull":{"voter_ids":user_id},"$unset":{f"ballots.{user_id}":""}})
    for rid in list(manager.active_connections):
        await manager.broadcast(rid,{"type":"chat_changed"})
    return {"ok":True}

presence = {}
@app.get('/rooms/{room_id}/members')
async def members(room_id: str):
    room=await Room.get(await resolve_room(room_id)); online=set(presence.get(str(room.id),{}).values())
    result=[]
    async with httpx.AsyncClient() as client:
        for uid in dict.fromkeys(room.members+room.viewers):
            r=await client.get(f"{CATALOG_URL}/users/{uid}/profile")
            result.append({'user_id':uid,'username':r.json().get('username',uid) if r.is_success else uid,'role':'owner' if uid==room.owner_id else 'member' if uid in room.members else 'viewer','online':uid in online})
    return result

@app.get('/rooms/{room_id}/sync-events')
async def sync_events(room_id: str):
    return await SyncEvent.find(SyncEvent.room_id==await resolve_room(room_id)).sort(-SyncEvent.created_at).limit(100).to_list()

@app.post('/by-code/{room_code}/poll/propose/{film_code}')
async def propose_film(room_code: str, film_code: str, username: str):
    room, uid=await member_room(room_code,username)
    poll=await Poll.find_one(Poll.room_id==str(room.id),Poll.status=='open')
    if not poll: raise HTTPException(409,'Нет открытого голосования')
    fid=await resolve_remote('films',film_code)
    async with httpx.AsyncClient() as client:
        access=await client.get(f"{CATALOG_URL}/films/{fid}/access",params={'user_id':room.owner_id})
        if not access.is_success or not access.json().get('available'): raise HTTPException(403,'Фильм недоступен')
        film=(await client.get(f"{CATALOG_URL}/films/{fid}")).json()
    options=await PollOption.find(PollOption.poll_id==str(poll.id)).to_list()
    if len(options)>=5 or any(o.film_id==fid for o in options): raise HTTPException(409,'Лимит вариантов или фильм уже добавлен')
    await PollOption(poll_id=str(poll.id),film_id=fid,film_title=film['title']).create()
    await manager.broadcast(str(room.id),{'type':'poll_update'})
    return {'ok':True}
