"""A deterministic, tool-using conversational agent. No model key required."""
import json
import re
import time
from mcp.shared.memory import create_connected_server_and_client_session
from tools import mcp, identity
import commerce as c
from planner import select_dish

SESSIONS = {}
ALLERGEN_WORDS = {
    "peanut":["peanut","peanuts","groundnut","groundnuts"],
    "tree_nut":["tree nut","cashew","almond","walnut"],
    "milk":["dairy","milk","paneer","cheese","cream","ghee"],
    "gluten":["gluten","wheat"], "soy":["soy","soya"],
    "shellfish":["shellfish","prawn","prawns","shrimp","crab"],
    "egg":["egg","eggs"], "sesame":["sesame"], "fish":["fish"]
}
FOODS = ["chicken","biryani","paneer","dosa","rice","curry","prawn","egg","dosa","dosa",
         "dessert","samosa","noodles","pizza","burger","thali","dal","roti","idli","pasta",
         "momos","tikka","kebab","fish","sandwich","soup","salad","paratha","chaat"]
CUISINES = ["south indian","north indian","chinese","italian","bengali","mughlai","street food",
            "continental","japanese","thai","indian","mexican"]
YES = {"yes","yes please","confirm","place order","go ahead","sure","ok","okay","y"}
NO = {"no","cancel","stop","no thanks"}

def has(text, word):
    return bool(re.search(r"\b"+re.escape(word)+r"\b",text))

def event(kind, data):
    return "data: "+json.dumps({"type":kind,**data},ensure_ascii=False)+"\n\n"

def unpack(result):
    if result.isError:
        raise ValueError(" ".join(x.text for x in result.content if hasattr(x,"text")))
    if result.structuredContent is not None:
        return result.structuredContent
    return json.loads(next(x.text for x in result.content if hasattr(x,"text")))

def parse(text, profile):
    low = text.lower()
    price = re.search(r"(?:under|below|less than|budget(?: of)?|₹|rs\.?\s*)\s*₹?\s*(\d+)",low)
    minutes = re.search(r"(\d+)\s*(?:minutes|mins|min)\b",low)
    excluded = set(profile["allergens"])
    for allergen, words in ALLERGEN_WORDS.items():
        for word in words:
            if re.search(r"(?:no|without|avoid|allergic to|allergy to)\s+"+re.escape(word)+r"\b|\b"+re.escape(word)+r"[- ]free",low):
                excluded.add(allergen)
    diet = profile["diet"]
    if has(low,"jain"):
        diet = "jain"
    elif any(has(low,w) for w in ["vegetarian","veg","veggie"]):
        if diet != "jain":
            diet = "veg"
    return {"budget":int(price.group(1)) if price else profile["budget"],
            "eta":int(minutes.group(1)) if minutes else None,
            "exclude":sorted(excluded),"diet":diet,
            "spicy": 4 if (has(low,"spicy") or has(low,"hot")) and not any(has(low,w) for w in ["less spicy","not spicy"]) else None,
            "mild": 2 if any(has(low,w) for w in ["mild","less spicy","not spicy"]) else None}

def choose(text, restaurants, constraints, profile):
    low = text.lower()
    foods = [f for f in dict.fromkeys(FOODS) if has(low,f)]
    cuisine = next((x for x in CUISINES if has(low,x)),None)
    named = [r for r in restaurants if r["name"].lower() in low]
    if "swap" in low or "replace" in low:
        parts = re.split(r"\b(?:for|with)\b",low,maxsplit=1)
        if len(parts)==2:
            low = parts[1]
            foods = [f for f in dict.fromkeys(FOODS) if has(low,f)]
    candidates = []
    for r in restaurants:
        if named and r["id"] != named[0]["id"]:
            continue
        if cuisine and cuisine not in r["cuisine"].lower():
            continue
        for d in r["dishes"]:
            if constraints["diet"] == "veg" and d["veg_type"] != "veg":
                continue
            if constraints["diet"] == "jain" and not (d["veg_type"] == "veg" and d["jain_friendly"]):
                continue
            if c.dish_allergens(d) & set(constraints["exclude"]):
                continue
            if constraints["eta"] and d["eta_minutes"] > constraints["eta"]:
                continue
            if constraints["spicy"] and d["spice_level"] < constraints["spicy"]:
                continue
            if constraints["mild"] and d["spice_level"] > constraints["mild"]:
                continue
            hits = sum(has(d["name"].lower(),f) or f in d["name"].lower() for f in foods)
            if any(f in foods and f not in d["name"].lower() for f in ["chicken","prawn","egg","fish","paneer"]):
                continue
            if foods and not hits:
                continue
            if has(low,"dessert") and not any(x in d["name"].lower() for x in ["kheer","halwa","gulab","ice cream","kulfi","jalebi","cake","rasmalai","ladoo","barfi","payasam","sweet"]):
                continue
            candidates.append((hits,d["rating"],r["rating"],-d["eta_minutes"],d,r))
    candidates.sort(key=lambda x:x[:4],reverse=True)
    return candidates

def conflict(text, constraints):
    low = text.lower()
    if "swap" in low or "replace" in low:
        low = re.split(r"\b(?:for|with)\b",low,maxsplit=1)[-1]
    for allergen, words in {"shellfish":["prawn","prawns","shrimp","crab"],
                           "egg":["egg","eggs"],"milk":["paneer","cheese","milk"],
                           "peanut":["peanut","peanuts"],"soy":["soy","soya"],
                           "gluten":["wheat"],"tree_nut":["cashew","almond"]}.items():
        for word in words:
            if has(low,word) and allergen in constraints["exclude"] and not re.search(
                r"(?:no|without|avoid|allergic to)\s+"+word+r"\b|\b"+word+r"[- ]free",low):
                return "That request contains "+allergen.replace("_"," ")+", which is on your avoid list. Would you like a safe alternative?"
    if constraints["diet"] in {"veg","jain"} and any(has(low,w) for w in ["chicken","mutton","fish","prawn","egg","beef","pork"]):
        return "That request conflicts with your dietary preference. Would you like a vegetarian alternative?"
    return None

async def respond(uid, session_id, message):
    key = (uid,session_id[:100])
    now = time.time()
    for k in list(SESSIONS):
        if now-SESSIONS[k]["time"] > 3600:
            del SESSIONS[k]
    state = SESSIONS.setdefault(key,{"time":now,"pending":None})
    state["time"] = now
    low = message.strip().lower().rstrip(".!?")
    if low not in YES:
        state["pending"] = None
    ctx = identity.set(uid)
    try:
        async with create_connected_server_and_client_session(mcp) as client:
            async def call(name, args=None):
                args = args or {}
                visible = {**args}
                if "confirmation_id" in visible:
                    visible["confirmation_id"] = "[redacted]"
                yield_event = {"name":name,"arguments":visible}
                trace.append(event("tool",yield_event))
                result = unpack(await client.call_tool(name,args))
                return result

            trace = []
            def flush():
                out = trace[:]
                trace.clear()
                return out
            reply = ""
            try:
                if low in NO:
                    state["pending"] = None
                    reply = "Okay, I won’t place the order. Your cart is still available."
                elif low in YES and state.get("pending"):
                    pending = state.pop("pending")
                    if pending["kind"] == "limits":
                        pr = await call("preview_order",pending["flags"])
                        state["pending"] = {"kind":"order","id":pr["confirmation_id"]}
                        reply = preview_text(pr)
                        yield event("cart",{"cart":{"items":pr["items"],"total":pr["total"]}})
                    else:
                        order = await call("place_order",{"confirmation_id":pending["id"]})
                        state["pending"] = None
                        state["order_id"] = order["order_id"]
                        state.pop("constraints",None)
                        reply = "Order placed. Your order ID is "+order["order_id"]+"."
                        yield event("order",{"order_id":order["order_id"]})
                elif low.startswith("track"):
                    oid = re.search(r"\b[a-f0-9]{32}\b",low)
                    order_id = oid.group() if oid else state.get("order_id")
                    if order_id:
                        t = await call("track_order",{"order_id":order_id})
                        reply = "Your order is "+t["status"].replace("_"," ").lower()+"."
                    else:
                        reply = "What is your order ID?"
                elif re.search(r"\b(?:make it|quantity|change to)\s+(one|two|three|four|\d+)\b",low):
                    match = re.search(r"\b(?:make it|quantity|change to)\s+(one|two|three|four|\d+)\b",low)
                    num = {"one":1,"two":2,"three":3,"four":4}.get(match.group(1))
                    num = num or int(match.group(1))
                    cart = await call("view_cart")
                    if len(cart["items"]) != 1:
                        reply = "Which cart item should I change?" if cart["items"] else "What would you like to add first?"
                    else:
                        cart = await call("update_cart",{"dish_id":cart["items"][0]["id"],"quantity":num})
                        reply = await prepare(call,state,cart)
                        yield event("cart",{"cart":cart})
                elif low in YES:
                    reply = "There is no pending preview. Tell me what you’d like to order."
                elif low in {"cart","show cart","view cart"}:
                    cart = await call("view_cart")
                    reply = cart_text(cart)
                    yield event("cart",{"cart":cart})
                else:
                    p = c.user(uid)
                    constraints = parse(message,p)
                    swap = "swap" in low or "replace" in low
                    if swap and state.get("constraints"):
                        previous = state["constraints"]
                        constraints["exclude"] = sorted(set(constraints["exclude"]) | set(previous["exclude"]))
                        constraints["budget"] = min(constraints["budget"],previous["budget"])
                        if previous["diet"] in {"veg","jain"}:
                            constraints["diet"] = previous["diet"]
                        constraints["eta"] = constraints["eta"] or previous["eta"]
                    old = None
                    if swap:
                        cart = await call("view_cart")
                        target = re.split(r"\b(?:for|with)\b",low,maxsplit=1)[0]
                        matches = [x for x in cart["items"] if x["name"].lower() in target or
                                   any(has(target,f) and f in x["name"].lower() for f in FOODS)]
                        if len(matches)==1:
                            old = matches[0]
                            if "less spicy" in low:
                                constraints["mild"] = min(constraints["mild"] or 5,old["spice_level"]-1)
                                constraints["spicy"] = None
                    named = any(r["name"].lower() in low for r in c.RESTAURANTS.values() if r["city"]==p["city"])
                    meaningful = named or any(has(low,w) for w in FOODS+CUISINES+["jain","vegetarian","veg","spicy","mild","lunch","dinner","light","something","usual"])
                    problem = conflict(message,constraints)
                    missing_restaurant = re.search(r"\b(?:order|food) from\s+([^,]+)",low)
                    if swap and old is None:
                        reply = "Which cart item should I swap?"
                    elif missing_restaurant and not named:
                        reply = "I couldn’t find that open restaurant in your city. Would you like me to suggest a safe alternative?"
                    elif problem:
                        reply = problem
                    elif low in {"something nice","anything","food","order food","something"} or not meaningful:
                        reply = "What kind of food or cuisine would you like?"
                    else:
                        state["pending"] = None
                        qtymatch = re.search(r"\b(?:order\s+)?(\d+)\s+(?:paneer|chicken|biryani|dosa|of|portions|plates)",low)
                        qty = int(qtymatch.group(1)) if qtymatch else (2 if "for two" in low else 1)
                        data = await call("search_restaurants",{"limit":120,"max_price":constraints["budget"],
                            "max_eta":constraints["eta"],"min_spice":constraints["spicy"],
                            "max_spice":constraints["mild"],"exclude_allergens":constraints["exclude"]})
                        candidates = choose(message,data["restaurants"],constraints,p)
                        if not candidates:
                            reply = "I couldn’t find a dish that meets those dietary, allergy, price and delivery constraints. Would you like to change one of them?"
                        elif qty < 1 or qty > 50:
                            reply = "How many portions would you like, between 1 and 50?"
                        else:
                            affordable = [x for x in candidates if x[4]["price"]*qty <= constraints["budget"]]
                            ranked = affordable or candidates
                            dish = await select_dish(message,ranked,call)
                            if dish["price"]*qty > constraints["budget"] and dish["price"]*qty <= 2000:
                                reply = "That quantity exceeds your budget. What budget should I use?"
                            else:
                                if swap:
                                    await call("update_cart",{"dish_id":old["id"],"quantity":0})
                                if not reply:
                                    cart = await call("add_to_cart",{"dish_id":dish["id"],"quantity":qty})
                                    state["constraints"] = constraints
                                    reply = await prepare(call,state,cart)
                                    yield event("cart",{"cart":cart})
            except (ValueError,c.RuleError) as e:
                reply = str(e)
            for item in flush():
                yield item
            for i in range(0,len(reply),36):
                yield event("text",{"text":reply[i:i+36]})
            yield event("done",{})
    finally:
        identity.reset(ctx)

def cart_text(cart):
    return ", ".join(str(x["quantity"])+" × "+x["name"] for x in cart["items"])+" · ₹"+str(cart["total"]) if cart["items"] else "Your cart is empty."

def preview_text(pr):
    return "Review your cart\n"+cart_text(pr)+"\nShall I place this order? Reply yes to confirm."

async def prepare(call,state,cart):
    if cart["total"] > 2000:
        state["pending"] = {"kind":"limits","flags":{"acknowledge_high_total":True,"override_budget":True}}
        return cart_text(cart)+"\nThis exceeds ₹2,000. Do you explicitly approve this amount for a new preview?"
    budget = state.get("constraints",{}).get("budget")
    if budget and cart["total"] > budget:
        state["pending"] = {"kind":"limits","flags":{"override_budget":True}}
        return cart_text(cart)+"\nThis exceeds your requested budget. Approve this amount for a new preview?"
    try:
        pr = await call("preview_order")
    except ValueError as e:
        if "budget" in str(e).lower():
            state["pending"] = {"kind":"limits","flags":{"override_budget":True}}
            return cart_text(cart)+"\nThis exceeds your default budget. Approve this amount for a new preview?"
        raise
    state["pending"] = {"kind":"order","id":pr["confirmation_id"]}
    return preview_text(pr)
