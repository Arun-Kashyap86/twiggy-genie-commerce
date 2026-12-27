"""Exercise the deployed Streamable HTTP endpoint with the official MCP client."""
import argparse
import asyncio
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

async def main(base):
    async with httpx.AsyncClient(timeout=30) as http:
        response=await http.post(base+"/api/eval/token",json={
            "diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":1000})
        response.raise_for_status()
        token=response.json()["token"]
    async with httpx.AsyncClient(headers={"Authorization":"Bearer "+token},timeout=30) as http:
        async with streamable_http_client(base+"/mcp",http_client=http) as (read,write,_):
            async with ClientSession(read,write) as session:
                await session.initialize()
                tools=await session.list_tools()
                print("Connected. Tools:",", ".join(t.name for t in tools.tools))
                async def call(name,args):
                    r=await session.call_tool(name,args)
                    if r.isError:
                        raise RuntimeError(str(r.content))
                    return r.structuredContent
                await call("add_to_cart",{"dish_id":"D0001"})
                preview=await call("preview_order",{})
                order=await call("place_order",{"confirmation_id":preview["confirmation_id"]})
                tracked=await call("track_order",{"order_id":order["order_id"]})
                print("Simulated order:",tracked["status"])

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--url",default="http://127.0.0.1:8000")
    asyncio.run(main(p.parse_args().url.rstrip("/")))
