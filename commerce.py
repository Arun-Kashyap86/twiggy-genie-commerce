"""Shared commerce rules. All mutation paths go through this module."""
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sqlite3
import threading
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).parent
RESTAURANTS = {r["id"]: r for r in json.loads((ROOT / "data/restaurants.json").read_text(encoding="utf-8"))}
DISHES = {d["id"]: d for d in json.loads((ROOT / "data/dishes.json").read_text(encoding="utf-8"))}
CENTERS = {"bengaluru": (12.9716,77.5946), "mumbai": (19.076,72.8777),
           "delhi": (28.6139,77.209), "hyderabad": (17.385,78.4867),
           "chennai": (13.0827,80.2707), "pune": (18.5204,73.8567)}
LOCK = threading.RLock()
DB = sqlite3.connect(os.environ.get("TWIGGY_DB", str(ROOT / "twiggy.sqlite")), check_same_thread=False)
DB.row_factory = sqlite3.Row
DB.execute("PRAGMA foreign_keys=ON")
DB.executescript("""
CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, email TEXT UNIQUE, password TEXT,
 token_hash TEXT UNIQUE NOT NULL, profile TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS cart(user_id TEXT REFERENCES users(id), dish_id TEXT, quantity INTEGER,
 PRIMARY KEY(user_id,dish_id));
CREATE TABLE IF NOT EXISTS confirmations(id TEXT PRIMARY KEY, user_id TEXT REFERENCES users(id),
 revision INTEGER, expires REAL, snapshot TEXT, used INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY, user_id TEXT REFERENCES users(id),
 created REAL, snapshot TEXT, cancelled INTEGER DEFAULT 0);
""")
DB.commit()

class RuleError(ValueError):
    pass

def uid():
    return uuid.uuid4().hex

def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()

def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    key = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 310000).hex()
    return salt + ":" + key

def normalize_allergen(a):
    a = a.lower().strip().replace(" ", "_").replace("-", "_")
    return {"peanuts":"peanut", "groundnut":"peanut", "groundnuts":"peanut",
            "nuts":"tree_nut", "tree_nuts":"tree_nut", "dairy":"milk",
            "eggs":"egg", "prawns":"shellfish", "shrimp":"shellfish",
            "soybean":"soy", "sesame_seeds":"sesame"}.get(a,a)

def profile_clean(p):
    diet = str(p.get("diet", "nonveg")).lower().replace("-", "")
    if diet not in {"veg","jain","eggetarian","nonveg"}:
        raise RuleError("Unknown diet")
    city = str(p.get("city", "Bengaluru")).strip().title()
    if city.lower() not in CENTERS:
        raise RuleError("City must be one of the six supported cities")
    budget = int(p.get("budget", 500))
    if budget <= 0 or budget > 100000:
        raise RuleError("Invalid budget")
    lat, lng = CENTERS[city.lower()]
    lat, lng = float(p.get("lat",lat)), float(p.get("lng",lng))
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        raise RuleError("Invalid coordinates")
    return {"diet":diet, "allergens":sorted(set(normalize_allergen(a) for a in p.get("allergens",[]))),
            "city":city, "budget":budget, "address":str(p.get("address",city))[:300], "lat":lat,"lng":lng}

def create_user(profile, email=None, password=None):
    p = profile_clean(profile)
    token, user_id = secrets.token_urlsafe(32), uid()
    with LOCK, DB:
        try:
            DB.execute("INSERT INTO users(id,email,password,token_hash,profile) VALUES(?,?,?,?,?)",
                       (user_id,email.lower() if email else None,password_hash(password) if password else None,digest(token),json.dumps(p)))
        except sqlite3.IntegrityError as e:
            raise RuleError("Email already registered") from e
    return {"token":token, "user_id":user_id, "profile":p}

def login(email, password):
    with LOCK, DB:
        r = DB.execute("SELECT * FROM users WHERE email=?", (email.lower(),)).fetchone()
        if not r or not r["password"] or not hmac.compare_digest(password_hash(password,r["password"].split(":")[0]),r["password"]):
            raise RuleError("Invalid credentials")
        token = secrets.token_urlsafe(32)
        DB.execute("UPDATE users SET token_hash=? WHERE id=?", (digest(token),r["id"]))
        return {"token":token,"user_id":r["id"],"profile":json.loads(r["profile"])}

def authenticate(token):
    with LOCK:
        r = DB.execute("SELECT id FROM users WHERE token_hash=?", (digest(token),)).fetchone()
    if not r:
        raise RuleError("Invalid bearer token")
    return r["id"]

def user(user_id):
    with LOCK:
        r = DB.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    if not r:
        raise RuleError("Unknown user")
    return json.loads(r["profile"])

def update_profile(user_id, changes):
    with LOCK, DB:
        old = user(user_id)
        if changes.get("city",old["city"]).lower() != old["city"].lower():
            old.pop("lat",None)
            old.pop("lng",None)
        p = profile_clean({**old, **changes})
        DB.execute("UPDATE users SET profile=?,revision=revision+1 WHERE id=?", (json.dumps(p),user_id))
        for row in DB.execute("SELECT dish_id FROM cart WHERE user_id=?",(user_id,)).fetchall():
            d = DISHES[row["dish_id"]]
            if not allowed(d,p) or RESTAURANTS[d["restaurant_id"]]["city"].lower()!=p["city"].lower():
                DB.execute("DELETE FROM cart WHERE user_id=? AND dish_id=?",(user_id,d["id"]))
        return p

def eta(r, d, p):
    lat1,lat2 = map(math.radians,(p["lat"],r["lat"]))
    dl = math.radians(r["lng"]-p["lng"])
    a = math.sin((lat2-lat1)/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin(dl/2)**2
    km = 6371 * 2 * math.asin(min(1,math.sqrt(a)))
    return d["prep_minutes"] + 5 + math.ceil(km / 18 * 60)

def dish_allergens(d):
    result = set(map(normalize_allergen,d["allergens"]))
    ingredients = {"peanut":["peanut","groundnut"],"milk":["paneer","cheese","cream","ghee","milk"],
                   "egg":["egg","eggs"],"shellfish":["prawn","prawns","shrimp","crab"],
                   "tree_nut":["cashew","almond","walnut"],"fish":["fish"]}
    for allergen, words in ingredients.items():
        if any(re.search(r"\b"+word+r"\b",d["name"].lower()) for word in words):
            result.add(allergen)
    return result

def allowed(d,p):
    return (p["diet"] == "nonveg" or
            p["diet"] == "eggetarian" and d["veg_type"] in {"veg","egg"} or
            p["diet"] == "veg" and d["veg_type"] == "veg" or
            p["diet"] == "jain" and d["veg_type"] == "veg" and d["jain_friendly"]) and not (
            dish_allergens(d) & set(p["allergens"]))

def search(user_id, cuisine=None, veg=None, max_price=None, min_rating=None, max_eta=None,
           query=None, max_spice=None, min_spice=None, limit=20, exclude_allergens=None):
    p = user(user_id)
    p["allergens"] += [normalize_allergen(a) for a in (exclude_allergens or [])]
    results = []
    for r in RESTAURANTS.values():
        if not r["is_open"] or r["city"].lower()!=p["city"].lower():
            continue
        if cuisine and cuisine.lower() not in r["cuisine"].lower():
            continue
        if min_rating is not None and r["rating"] < min_rating:
            continue
        ds = []
        for d in DISHES.values():
            if d["restaurant_id"] != r["id"] or not allowed(d,p):
                continue
            if veg is True and d["veg_type"] != "veg":
                continue
            if max_price is not None and d["price"] > max_price:
                continue
            if query and query.lower() not in (d["name"]+" "+r["name"]+" "+r["cuisine"]).lower():
                continue
            if max_spice is not None and d["spice_level"] > max_spice or min_spice is not None and d["spice_level"] < min_spice:
                continue
            minutes = eta(r,d,p)
            if max_eta is not None and minutes > max_eta:
                continue
            ds.append({**d,"eta_minutes":minutes})
        if ds:
            ds.sort(key=lambda d:(-d["rating"],d["eta_minutes"],d["price"]))
            results.append({**r,"dishes":ds,"eta_minutes":min(d["eta_minutes"] for d in ds)})
    results.sort(key=lambda r:(-r["rating"],r["eta_minutes"]))
    return {"restaurants":results[:max(1,min(limit,120))]}

def menu(user_id, restaurant_id):
    p = user(user_id)
    r = RESTAURANTS.get(restaurant_id)
    if not r or r["city"].lower()!=p["city"].lower():
        raise RuleError("Restaurant not found in your city")
    return {"restaurant":r,"dishes":[{**d,"eta_minutes":eta(r,d,p)} for d in DISHES.values()
            if d["restaurant_id"]==restaurant_id and allowed(d,p)]}

def cart_view(user_id):
    with LOCK:
        rows = DB.execute("SELECT dish_id,quantity FROM cart WHERE user_id=? ORDER BY dish_id",(user_id,)).fetchall()
        items = [{**DISHES[r["dish_id"]],"quantity":r["quantity"],
                  "subtotal":DISHES[r["dish_id"]]["price"]*r["quantity"]} for r in rows]
        return {"items":items,"total":sum(d["subtotal"] for d in items)}

def add(user_id, dish_id, quantity=1):
    if not 1 <= quantity <= 50:
        raise RuleError("Quantity must be 1 to 50")
    with LOCK, DB:
        p = user(user_id)
        d = DISHES.get(dish_id)
        if not d:
            raise RuleError("Dish not found")
        r = RESTAURANTS[d["restaurant_id"]]
        if not r["is_open"] or r["city"].lower()!=p["city"].lower():
            raise RuleError("Restaurant is closed or outside your city")
        if not allowed(d,p):
            raise RuleError("Dish conflicts with your diet or allergens")
        old = DB.execute("SELECT quantity FROM cart WHERE user_id=? AND dish_id=?",(user_id,dish_id)).fetchone()
        if (old["quantity"] if old else 0)+quantity > 50:
            raise RuleError("Maximum quantity is 50")
        DB.execute("INSERT INTO cart VALUES(?,?,?) ON CONFLICT(user_id,dish_id) DO UPDATE SET quantity=quantity+excluded.quantity",(user_id,dish_id,quantity))
        DB.execute("UPDATE users SET revision=revision+1 WHERE id=?",(user_id,))
        return cart_view(user_id)

def edit(user_id, dish_id=None, quantity=0):
    if not 0 <= quantity <= 50:
        raise RuleError("Invalid quantity")
    with LOCK, DB:
        if dish_id is None:
            DB.execute("DELETE FROM cart WHERE user_id=?",(user_id,))
        elif quantity == 0:
            DB.execute("DELETE FROM cart WHERE user_id=? AND dish_id=?",(user_id,dish_id))
        else:
            if not DB.execute("SELECT 1 FROM cart WHERE user_id=? AND dish_id=?",(user_id,dish_id)).fetchone():
                raise RuleError("Item not in cart")
            DB.execute("UPDATE cart SET quantity=? WHERE user_id=? AND dish_id=?",(quantity,user_id,dish_id))
        DB.execute("UPDATE users SET revision=revision+1 WHERE id=?",(user_id,))
        return cart_view(user_id)

def validate_cart(user_id):
    p, cart = user(user_id), cart_view(user_id)
    if not cart["items"]:
        raise RuleError("Cart is empty")
    for d in cart["items"]:
        r = RESTAURANTS[d["restaurant_id"]]
        if not allowed(d,p) or not r["is_open"] or r["city"].lower()!=p["city"].lower():
            raise RuleError("Cart no longer meets your profile or restaurant availability")
    return p,cart

def preview(user_id, acknowledge_high_total=False, override_budget=False):
    with LOCK, DB:
        p, cart = validate_cart(user_id)
        if cart["total"] > 2000 and not acknowledge_high_total:
            raise RuleError("Total exceeds ₹2,000. Ask the user again before requesting a high-total preview.")
        if cart["total"] > p["budget"] and not override_budget:
            raise RuleError("Total exceeds your default budget. Explicit approval is required to override it.")
        revision = DB.execute("SELECT revision FROM users WHERE id=?",(user_id,)).fetchone()[0]
        cid = secrets.token_urlsafe(24)
        DB.execute("INSERT INTO confirmations(id,user_id,revision,expires,snapshot) VALUES(?,?,?,?,?)",
                   (cid,user_id,revision,time.time()+300,json.dumps(cart)))
        return {**cart,"confirmation_id":cid,"expires_in_seconds":300,
                "message":"Review this cart and explicitly confirm before placing the order."}

def place(user_id, confirmation_id):
    with LOCK, DB:
        c = DB.execute("SELECT * FROM confirmations WHERE id=? AND user_id=?",(confirmation_id,user_id)).fetchone()
        rev = DB.execute("SELECT revision FROM users WHERE id=?",(user_id,)).fetchone()[0]
        if not c or c["used"] or c["expires"] < time.time() or c["revision"] != rev:
            raise RuleError("Invalid, expired, used or stale confirmation. Preview again.")
        _, cart = validate_cart(user_id)
        oid = uid()
        DB.execute("INSERT INTO orders(id,user_id,created,snapshot) VALUES(?,?,?,?)",(oid,user_id,time.time(),json.dumps(cart)))
        DB.execute("UPDATE confirmations SET used=1 WHERE id=?",(confirmation_id,))
        DB.execute("DELETE FROM cart WHERE user_id=?",(user_id,))
        DB.execute("UPDATE users SET revision=revision+1 WHERE id=?",(user_id,))
        return {"order_id":oid,"status":"PLACED","cart":cart}

STATES = ["PLACED","ACCEPTED","PREPARING","OUT_FOR_DELIVERY","DELIVERED"]
def track(user_id, order_id):
    with LOCK:
        r = DB.execute("SELECT * FROM orders WHERE id=? AND user_id=?",(order_id,user_id)).fetchone()
        if not r:
            raise RuleError("Order not found")
        elapsed = time.time()-r["created"]
        status = "CANCELLED" if r["cancelled"] else STATES[min(4,int(elapsed//15))]
        return {"order_id":order_id,"status":status,"cart":json.loads(r["snapshot"])}

def cancel(user_id, order_id):
    with LOCK, DB:
        t = track(user_id,order_id)
        if t["status"] not in {"PLACED","ACCEPTED"}:
            raise RuleError("Order can no longer be cancelled")
        DB.execute("UPDATE orders SET cancelled=1 WHERE id=? AND user_id=?",(order_id,user_id))
        return track(user_id,order_id)
