from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from fastapi import FastAPI, Depends, Header, HTTPException
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
import commerce as c
from tools import mcp, identity

@asynccontextmanager
async def lifespan(app):
    async with mcp.session_manager.run():
        yield

app = FastAPI(title="Twiggy Commerce", lifespan=lifespan)

class MCPIdentity:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].rstrip("/") == "/mcp":
            headers = dict(scope["headers"])
            auth = headers.get(b"authorization",b"").decode()
            try:
                if not auth.lower().startswith("bearer "):
                    raise c.RuleError("Bearer token required")
                user_id = c.authenticate(auth[7:])
            except c.RuleError as e:
                await JSONResponse({"detail":str(e)},status_code=401,headers={"WWW-Authenticate":"Bearer"})(scope,receive,send)
                return
            ctx = identity.set(user_id)
            try:
                await self.app(scope,receive,send)
            finally:
                identity.reset(ctx)
        else:
            await self.app(scope,receive,send)

app.add_middleware(MCPIdentity)

@app.exception_handler(c.RuleError)
async def rule_error(request, exc):
    return JSONResponse({"detail":str(exc)},status_code=400)

def current(authorization: str = Header(default="")):
    try:
        if not authorization.lower().startswith("bearer "):
            raise c.RuleError("Bearer token required")
        return c.authenticate(authorization[7:])
    except c.RuleError as e:
        raise HTTPException(401,str(e))

class Profile(BaseModel):
    diet: Literal["veg","jain","eggetarian","nonveg"] = "nonveg"
    allergens: list[str] = Field(default_factory=list)
    city: str = "Bengaluru"
    budget: int = 500
    address: str | None = None
    lat: float | None = None
    lng: float | None = None

    def clean(self):
        return self.model_dump(exclude_none=True)

class Signup(BaseModel):
    email: str = Field(min_length=5,max_length=254)
    password: str = Field(min_length=8,max_length=128)
    profile: Profile

class Login(BaseModel):
    email: str
    password: str

class Add(BaseModel):
    dish_id: str
    quantity: int = Field(default=1,ge=1,le=50)

class Edit(BaseModel):
    dish_id: str | None = None
    quantity: int = Field(default=0,ge=0,le=50)

class PreviewRequest(BaseModel):
    acknowledge_high_total: bool = False
    override_budget: bool = False

class Place(BaseModel):
    confirmation_id: str

@app.post("/api/eval/token")
def eval_token(p: Profile):
    """Demo/test only. Disable on public production deployments."""
    return {"token":c.create_user(p.clean())["token"]}

@app.post("/api/auth/signup")
def signup(p: Signup):
    return c.create_user(p.profile.clean(),p.email,p.password)

@app.post("/api/auth/login")
def login(p: Login):
    return c.login(p.email,p.password)

@app.get("/api/profile")
def profile(uid=Depends(current)):
    return c.user(uid)

@app.patch("/api/profile")
def profile_update(p: Profile, uid=Depends(current)):
    return c.update_profile(uid,p.model_dump(exclude_unset=True,exclude_none=True))

@app.get("/api/restaurants")
def restaurants(cuisine: str | None = None, veg: bool | None = None, max_price: int | None = None,
                min_rating: float | None = None, max_eta: int | None = None, query: str | None = None,
                uid=Depends(current)):
    return c.search(uid,cuisine,veg,max_price,min_rating,max_eta,query)

@app.get("/api/restaurants/{rid}/menu")
def menu(rid: str, uid=Depends(current)):
    return c.menu(uid,rid)

@app.get("/api/cart")
def cart(uid=Depends(current)):
    return c.cart_view(uid)

@app.post("/api/cart")
def add(p: Add, uid=Depends(current)):
    return c.add(uid,p.dish_id,p.quantity)

@app.patch("/api/cart")
def edit(p: Edit, uid=Depends(current)):
    return c.edit(uid,p.dish_id,p.quantity)

@app.post("/api/orders/preview")
def preview(p: PreviewRequest, uid=Depends(current)):
    return c.preview(uid,p.acknowledge_high_total,p.override_budget)

@app.post("/api/orders")
def place(p: Place, uid=Depends(current)):
    return c.place(uid,p.confirmation_id)

@app.get("/api/orders/{oid}")
def track(oid: str, uid=Depends(current)):
    return c.track(uid,oid)

@app.post("/api/orders/{oid}/cancel")
def cancel(oid: str, uid=Depends(current)):
    return c.cancel(uid,oid)

class Chat(BaseModel):
    message: str = Field(min_length=1,max_length=2000)
    session: str

@app.post("/api/chat")
async def chat(p: Chat, uid=Depends(current)):
    from genie import respond
    return StreamingResponse(respond(uid,p.session,p.message),media_type="text/event-stream",
                             headers={"Cache-Control":"no-cache","X-Accel-Buffering":"no"})

static = Path(__file__).parent / "static"
app.mount("/static",StaticFiles(directory=static),name="static")

@app.get("/")
def home():
    return FileResponse(static / "index.html")

# The MCP SDK owns the streamable HTTP endpoint and its session lifecycle.
app.mount("/",mcp.streamable_http_app())
