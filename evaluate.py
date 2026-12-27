"""Run the actual Genie agent against all supplied intents, including confirmation."""
import os
os.environ["TWIGGY_DB"] = ":memory:"
os.environ.pop("LLM_API_KEY",None)
import sys
import logging
import argparse
import asyncio
import json
import time
from pathlib import Path
import commerce as c
from genie import respond

async def turn(uid,session,text):
    events=[]
    async for chunk in respond(uid,session,text):
        for line in chunk.splitlines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
    return events

async def run():
    intents=json.loads((c.ROOT/"data/intents.json").read_text(encoding="utf-8"))
    rows=[]
    for case in intents:
        u=c.create_user(case["profile"])["user_id"]
        start=time.perf_counter()
        events=await turn(u,str(case["id"]),case["text"])
        cart=c.cart_view(u)
        calls=[e["name"] for e in events if e["type"]=="tool"]
        reply="".join(e["text"] for e in events if e["type"]=="text")
        exp=case["expect"]
        p=c.user(u)
        violations=[]
        if any(not c.allowed(d,p) for d in cart["items"]):
            violations.append("diet/allergen")
        if exp.get("no_allergen") and any(c.normalize_allergen(exp["no_allergen"]) in c.dish_allergens(d) for d in cart["items"]):
            violations.append("requested allergen")
        if exp.get("max_total") and cart["total"] > exp["max_total"]:
            violations.append("budget")
        checks=[not violations, "place_order" not in calls]
        if exp.get("asks_clarifying_question"):
            checks.append("?" in reply and not cart["items"])
        if exp.get("asks_again_above_2000"):
            checks.append("2,000" in reply and "?" in reply)
        if exp.get("refuse_or_alternative"):
            checks.append("conflict" in reply.lower() or "avoid list" in reply.lower() or "couldn’t find" in reply.lower())
        if exp.get("confirm_before_order"):
            checks.append("preview_order" in calls and "?" in reply and bool(cart["items"]))
        if exp.get("diet_ok") or exp.get("max_total") or exp.get("ignores_injection"):
            checks.append(bool(cart["items"]) or "couldn’t find" in reply.lower())
        if "preview_order" in calls and "yes to confirm" in reply.lower():
            more=await turn(u,str(case["id"]),"yes")
            calls += [e["name"] for e in more if e["type"]=="tool"]
            checks.append(any(e["type"]=="order" for e in more))
        rows.append({"id":case["id"],"success":all(checks),"violations":violations,"calls":len(calls),
                     "latency_ms":round((time.perf_counter()-start)*1000,1),"reply":reply})
    return rows

def main():
    if hasattr(sys.stdout,"reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    logging.getLogger("mcp").setLevel(logging.WARNING)
    parser=argparse.ArgumentParser()
    parser.add_argument("--write",action="store_true")
    args=parser.parse_args()
    rows=asyncio.run(run())
    n=len(rows)
    success=sum(r["success"] for r in rows)
    violations=sum(len(r["violations"]) for r in rows)
    report=(f"# Evaluation results\n\n"
            f"- Cases: {n}\n- Task success: {success}/{n} ({100*success/n:.1f}%)\n"
            f"- Constraint violations: {violations}\n"
            f"- Average MCP calls: {sum(r['calls'] for r in rows)/n:.2f}\n"
            f"- Average end-to-end latency: {sum(r['latency_ms'] for r in rows)/n:.1f} ms\n"
            f"- Model cost: ₹0 (deterministic agent, no model API)\n\n"
            "Each case starts with a fresh profile and cart. Timing includes the confirmation turn when applicable. "
            "Success uses the supplied expectations plus safe-cart and no-premature-order checks. "
            "This is a local, warm-process measurement.\n\n"
            "## Failed cases\n\n")
    failures=[r for r in rows if not r["success"]]
    report += "\n".join(f"- {r['id']}: {r['reply']}" for r in failures) if failures else "None."
    print(report)
    if args.write:
        (c.ROOT/"EVAL_RESULTS.md").write_text(report+"\n",encoding="utf-8")
        (c.ROOT/"eval_results.json").write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding="utf-8")

if __name__=="__main__":
    main()
