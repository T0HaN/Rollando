from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect, Form, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from typing import Dict, List, Optional, Any
import json
import asyncio

app = FastAPI(title="D&D Companion")
templates = Jinja2Templates(directory="templates")

# In-memory storage for characters and rooms
characters: Dict[str, dict] = {}
rooms: Dict[str, dict] = {}  # room_id -> {"players": [], "messages": []}

# Pydantic models
class CharacterBase(BaseModel):
    name: str
    race: str
    class_name: str
    level: int = 1
    proficiency_bonus: int = 2
    
class CharacterStats(BaseModel):
    strength: int = 10
    dexterity: int = 10
    constitution: int = 10
    intelligence: int = 10
    wisdom: int = 10
    charisma: int = 10
    
class Skill(BaseModel):
    name: str
    ability: str
    proficient: bool = False
    bonus: int = 0
    
class Attack(BaseModel):
    name: str
    attack_bonus: int = 0
    damage_types: List[dict] = []  # [{"type": "slashing", "dice": "1d8", "bonus": 0}]
    effects: str = ""
    
class Spell(BaseModel):
    name: str
    level: int = 0
    dc: int = 0
    slots_used: int = 0
    slots_total: int = 0
    
class Item(BaseModel):
    name: str
    quantity: int = 1
    weight: float = 0.0
    attuned: bool = False
    modifiers: dict = {}
    
class Feature(BaseModel):
    name: str
    description: str
    uses_max: int = 0
    uses_current: int = 0
    recharge_type: str = "none"  # none, short_rest, long_rest

class CharacterCreate(CharacterBase):
    stats: CharacterStats = CharacterStats()
    skills: List[Skill] = []
    attacks: List[Attack] = []
    spells: List[Spell] = []
    inventory: List[Item] = []
    features: List[Feature] = []

class CharacterUpdate(BaseModel):
    name: Optional[str] = None
    race: Optional[str] = None
    class_name: Optional[str] = None
    level: Optional[int] = None
    proficiency_bonus: Optional[int] = None
    stats: Optional[CharacterStats] = None
    skills: Optional[List[Skill]] = None
    attacks: Optional[List[Attack]] = None
    spells: Optional[List[Spell]] = None
    inventory: Optional[List[Item]] = None
    features: Optional[List[Feature]] = None

class DiceRoll(BaseModel):
    character_id: str
    roll_type: str  # "skill", "attack", "spell", "ability", "custom"
    name: str
    dice: str  # e.g., "1d20+5"
    result: int
    total: int
    details: dict = {}

# Helper functions
def calculate_modifier(score: int) -> int:
    return (score - 10) // 2

def parse_dice(dice_str: str) -> tuple:
    """Parse dice string like '1d20+5' or '2d6+3'"""
    import re
    match = re.match(r'(\d+)d(\d+)([+-]\d+)?', dice_str)
    if not match:
        return 1, 20, 0
    num_dice = int(match.group(1))
    sides = int(match.group(2))
    bonus = int(match.group(3)) if match.group(3) else 0
    return num_dice, sides, bonus

def roll_dice(dice_str: str) -> tuple:
    """Roll dice and return (individual_rolls, total)"""
    import random
    num_dice, sides, bonus = parse_dice(dice_str)
    rolls = [random.randint(1, sides) for _ in range(num_dice)]
    total = sum(rolls) + bonus
    return rolls, total

# Routes
@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})

@app.get("/character/{char_id}", response_class=HTMLResponse)
async def character_sheet(request: Request, char_id: str):
    if char_id not in characters:
        raise HTTPException(status_code=404, detail="Character not found")
    char = characters[char_id]
    return templates.TemplateResponse("character.html", {
        "request": request, 
        "character": char,
        "char_id": char_id
    })

@app.post("/characters", response_class=JSONResponse)
async def create_character(character: CharacterCreate):
    import uuid
    char_id = str(uuid.uuid4())
    char_data = character.model_dump()
    char_data["id"] = char_id
    characters[char_id] = char_data
    return {"id": char_id, "message": "Character created"}

@app.get("/characters", response_class=JSONResponse)
async def list_characters():
    return {"characters": list(characters.values())}

@app.put("/characters/{char_id}", response_class=JSONResponse)
async def update_character(char_id: str, update: CharacterUpdate):
    if char_id not in characters:
        raise HTTPException(status_code=404, detail="Character not found")
    
    update_data = update.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        if value is not None:
            characters[char_id][key] = value
    
    return {"message": "Character updated", "character": characters[char_id]}

@app.get("/characters/{char_id}", response_class=JSONResponse)
async def get_character(char_id: str):
    if char_id not in characters:
        raise HTTPException(status_code=404, detail="Character not found")
    return characters[char_id]

@app.post("/characters/{char_id}/rest", response_class=JSONResponse)
async def rest_character(char_id: str, rest_type: str = Form(...)):
    if char_id not in characters:
        raise HTTPException(status_code=404, detail="Character not found")
    
    char = characters[char_id]
    if rest_type == "short":
        for feature in char.get("features", []):
            if feature.get("recharge_type") == "short_rest":
                feature["uses_current"] = feature.get("uses_max", 0)
    elif rest_type == "long":
        for feature in char.get("features", []):
            if feature.get("recharge_type") in ["short_rest", "long_rest"]:
                feature["uses_current"] = feature.get("uses_max", 0)
        # Also restore spell slots
        for spell in char.get("spells", []):
            spell["slots_used"] = 0
    
    return {"message": f"{rest_type} rest completed", "character": char}

# Room management
@app.post("/rooms", response_class=JSONResponse)
async def create_room():
    import uuid
    room_id = str(uuid.uuid4())
    rooms[room_id] = {"players": [], "messages": []}
    return {"room_id": room_id}

@app.get("/room/{room_id}", response_class=HTMLResponse)
async def room_view(request: Request, room_id: str):
    if room_id not in rooms:
        raise HTTPException(status_code=404, detail="Room not found")
    return templates.TemplateResponse("room.html", {
        "request": request,
        "room_id": room_id
    })

@app.websocket("/ws/{room_id}")
async def websocket_endpoint(websocket: WebSocket, room_id: str):
    await websocket.accept()
    
    if room_id not in rooms:
        rooms[room_id] = {"players": [], "messages": []}
    
    rooms[room_id]["players"].append(websocket)
    
    try:
        while True:
            data = await websocket.receive_text()
            message_data = json.loads(data)
            
            # Broadcast to all players in room
            for player in rooms[room_id]["players"]:
                await player.send_text(json.dumps(message_data))
            
            # Store message
            rooms[room_id]["messages"].append(message_data)
    except WebSocketDisconnect:
        rooms[room_id]["players"].remove(websocket)

# Smart dice rolling endpoint
@app.post("/roll", response_class=JSONResponse)
async def roll_dice_endpoint(roll_data: DiceRoll):
    char_id = roll_data.character_id
    if char_id not in characters:
        raise HTTPException(status_code=404, detail="Character not found")
    
    char = characters[char_id]
    rolls, total = roll_dice(roll_data.dice)
    
    result = {
        "character_id": char_id,
        "character_name": char.get("name", "Unknown"),
        "roll_type": roll_data.roll_type,
        "name": roll_data.name,
        "dice": roll_data.dice,
        "individual_rolls": rolls,
        "raw_total": sum(rolls),
        "total": total,
        "details": roll_data.details
    }
    
    return result

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
