"""Decision-support layer: serves the Customs Command Dashboard and its JSON API.

Run with ``uvicorn customs.api:app --reload``. Builds the snapshot on first start if missing.
"""

import json
from functools import lru_cache

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from customs.config import ARTIFACTS_DIR, WEB_DIR

app = FastAPI(title="Customs Command Dashboard", version="0.1.0")


@lru_cache(maxsize=1)
def snapshot() -> dict:
    path = ARTIFACTS_DIR / "snapshot.json"
    if not path.exists():
        # Imported lazily: the ML stack is only needed when there is no snapshot to serve.
        from customs.pipeline import build_snapshot, write_snapshot

        write_snapshot(build_snapshot())
    return json.loads(path.read_text(encoding="utf-8"))


@app.get("/api/overview")
def overview() -> dict:
    s = snapshot()
    return {"meta": s["meta"], "summary": s["summary"], "quality": s["quality"], "drift": s["drift"]}


@app.get("/api/queue")
def queue(tier: str | None = Query(None, pattern="^(high|medium|low)$"), q: str | None = None) -> list[dict]:
    items = snapshot()["queue"]
    if tier:
        items = [i for i in items if i["tier"] == tier]
    if q:
        needle = q.lower()
        items = [i for i in items if any(needle in str(i[k]).lower()
                                         for k in ("decl_id", "hs_code", "hs_description", "agent_id", "origin"))]
    return items


@app.get("/api/declarations/{decl_id}")
def declaration(decl_id: str) -> dict:
    detail = snapshot()["details"].get(decl_id)
    if detail is None:
        raise HTTPException(404, f"Declaration {decl_id} is not in the open queue")
    return detail


@app.get("/api/traffic")
def traffic() -> dict:
    return snapshot()["traffic"]


@app.get("/api/models")
def models() -> dict:
    s = snapshot()
    return {"models": s["models"], "rings": s["rings"], "fairness": s["fairness"], "split": s["meta"]["split"]}


@app.get("/")
def index() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html")


app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
