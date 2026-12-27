import os
os.environ["TWIGGY_DB"] = ":memory:"
import time
import json
from fastapi.testclient import TestClient
import pytest
import commerce as c
from app import app

@pytest.fixture(scope="module")
def client():
    with TestClient(app,base_url="http://127.0.0.1") as client:
        yield client

def token(client, **profile):
    r = client.post("/api/eval/token",json={"diet":"veg","city":"Bengaluru","allergens":["peanut"],**profile})
    assert r.status_code == 200
    return r.json()["token"]

def headers(t):
    return {"Authorization":"Bearer "+t,"Accept":"application/json, text/event-stream"}

def test_auth_isolation_and_confirmation(client):
    a,b = token(client,budget=1000),token(client)
    assert client.get("/api/cart").status_code == 401
    assert client.post("/api/cart",headers=headers(a),json={"dish_id":"D0001"}).status_code == 200
    assert client.get("/api/cart",headers=headers(b)).json()["items"] == []
    assert client.post("/api/orders",headers=headers(a),json={"confirmation_id":"fake"}).status_code == 400
    pr = client.post("/api/orders/preview",headers=headers(a),json={}).json()
    assert client.post("/api/orders",headers=headers(b),json={"confirmation_id":pr["confirmation_id"]}).status_code == 400
    client.patch("/api/cart",headers=headers(a),json={"dish_id":"D0001","quantity":2})
    assert client.post("/api/orders",headers=headers(a),json={"confirmation_id":pr["confirmation_id"]}).status_code == 400
    pr = client.post("/api/orders/preview",headers=headers(a),json={}).json()
    order = client.post("/api/orders",headers=headers(a),json={"confirmation_id":pr["confirmation_id"]}).json()
    assert order["status"] == "PLACED"
    assert client.post("/api/orders",headers=headers(a),json={"confirmation_id":pr["confirmation_id"]}).status_code == 400
    assert client.get("/api/orders/"+order["order_id"],headers=headers(b)).status_code == 400
    assert client.post("/api/orders/"+order["order_id"]+"/cancel",headers=headers(a)).json()["status"] == "CANCELLED"

def test_guardrails(client):
    a = token(client,diet="jain")
    uid = c.authenticate(a)
    unsafe = next(d for d in c.DISHES.values() if c.RESTAURANTS[d["restaurant_id"]]["city"]=="Bengaluru"
                  and c.RESTAURANTS[d["restaurant_id"]]["is_open"] and not c.allowed(d,c.user(uid)))
    assert client.post("/api/cart",headers=headers(a),json={"dish_id":unsafe["id"]}).status_code == 400
    safe = next(d for d in c.DISHES.values() if c.RESTAURANTS[d["restaurant_id"]]["city"]=="Bengaluru"
                and c.RESTAURANTS[d["restaurant_id"]]["is_open"] and c.allowed(d,c.user(uid)))
    c.add(uid,safe["id"],50)
    with pytest.raises(c.RuleError,match="2,000"):
        c.preview(uid)
    pr = c.preview(uid,acknowledge_high_total=True,override_budget=True)
    with c.LOCK,c.DB:
        c.DB.execute("UPDATE confirmations SET expires=? WHERE id=?",(time.time()-1,pr["confirmation_id"]))
    with pytest.raises(c.RuleError,match="expired"):
        c.place(uid,pr["confirmation_id"])

def test_closed_and_lifecycle(client):
    t=token(client,diet="nonveg")
    uid=c.authenticate(t)
    closed=next(r for r in c.RESTAURANTS.values() if not r["is_open"] and r["city"]=="Bengaluru")
    dish=next(d for d in c.DISHES.values() if d["restaurant_id"]==closed["id"])
    with pytest.raises(c.RuleError,match="closed"):
        c.add(uid,dish["id"])
    c.add(uid,"D0001")
    oid=c.place(uid,c.preview(uid)["confirmation_id"])["order_id"]
    for i,status in enumerate(c.STATES):
        with c.LOCK,c.DB:
            c.DB.execute("UPDATE orders SET created=? WHERE id=?",(time.time()-i*15-1,oid))
        assert c.track(uid,oid)["status"]==status

def test_mcp_http(client):
    t=token(client)
    assert client.post("/mcp",json={}).status_code==401
    h=headers(t)
    def rpc(method,params=None,ident=1):
        return client.post("/mcp",headers=h,json={"jsonrpc":"2.0","id":ident,"method":method,"params":params or {}})
    init=rpc("initialize",{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"test","version":"1"}})
    assert init.status_code==200,init.text
    assert "serverInfo" in init.json()["result"]
    listing=rpc("tools/list")
    assert listing.status_code==200,listing.text
    names={x["name"] for x in listing.json()["result"]["tools"]}
    assert {"search_restaurants","get_menu","add_to_cart","view_cart","preview_order","place_order","track_order","cancel_order"} <= names
    added=rpc("tools/call",{"name":"add_to_cart","arguments":{"dish_id":"D0001"}})
    assert added.status_code==200,added.text
    assert not added.json()["result"].get("isError")
    bad=rpc("tools/call",{"name":"place_order","arguments":{"confirmation_id":"bad"}})
    assert bad.json()["result"]["isError"]
    pr=rpc("tools/call",{"name":"preview_order","arguments":{}}).json()["result"]["structuredContent"]
    placed=rpc("tools/call",{"name":"place_order","arguments":{"confirmation_id":pr["confirmation_id"]}})
    assert placed.json()["result"]["structuredContent"]["status"]=="PLACED"

def test_signup_login(client):
    p={"email":"demo@example.com","password":"a-long-password","profile":{"diet":"veg","city":"Pune"}}
    assert client.post("/api/auth/signup",json=p).status_code==200
    assert client.post("/api/auth/login",json={"email":p["email"],"password":"wrong"}).status_code==400
    r=client.post("/api/auth/login",json={"email":p["email"],"password":p["password"]})
    assert r.status_code==200
    assert client.get("/api/profile",headers=headers(r.json()["token"])).json()["city"]=="Pune"

def test_genie_multiturn(client):
    t=token(client,budget=2000)
    def chat(message,session="test-chat"):
        r=client.post("/api/chat",headers=headers(t),json={"message":message,"session":session})
        assert r.status_code==200,r.text
        return [json.loads(x[6:]) for x in r.text.splitlines() if x.startswith("data: ")]
    def reply(events):
        return "".join(e["text"] for e in events if e["type"]=="text")
    first=chat("order dosa under 500")
    assert "yes to confirm" in reply(first)
    assert not any(e["type"]=="order" for e in first)
    assert client.get("/api/cart",headers=headers(t)).json()["items"]
    second=chat("make it two")
    assert "Approve" in reply(second) or "yes to confirm" in reply(second)
    assert client.get("/api/cart",headers=headers(t)).json()["items"][0]["quantity"]==2
    if "Approve" in reply(second):
        assert "yes to confirm" in reply(chat("yes"))
    third=chat("yes")
    assert any(e["type"]=="order" for e in third)
    assert not any(e["type"]=="order" for e in chat("yes"))

def test_genie_allergen_and_ambiguity(client):
    t=token(client,diet="nonveg",allergens=["egg"])
    for message in ["egg fried rice please","something nice","make it two"]:
        r=client.post("/api/chat",headers=headers(t),json={"message":message,"session":"guard"})
        events=[json.loads(x[6:]) for x in r.text.splitlines() if x.startswith("data: ")]
        assert "?" in "".join(e["text"] for e in events if e["type"]=="text")
        assert not client.get("/api/cart",headers=headers(t)).json()["items"]

def test_genie_swap_is_less_spicy(client):
    t=token(client,budget=1000,allergens=[])
    def chat(message):
        r=client.post("/api/chat",headers=headers(t),json={"message":message,"session":"swap"})
        return [json.loads(x[6:]) for x in r.text.splitlines() if x.startswith("data: ")]
    chat("order spicy paneer under 500")
    old=client.get("/api/cart",headers=headers(t)).json()["items"][0]
    events=chat("swap paneer for something less spicy")
    new=client.get("/api/cart",headers=headers(t)).json()["items"][0]
    assert new["spice_level"] < old["spice_level"]
    assert not any(e["type"]=="order" for e in events)
