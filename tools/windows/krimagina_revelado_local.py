"""Narrow loopback adapter for Edit KR Imagina manual adjustments."""
import asyncio
import base64
import json
from pathlib import Path
import re

import httpx
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

ORIGIN = "https://edit.krimagina.com"
HOST = "127.0.0.1:18743"
PILOT = "http://127.0.0.1:18741"
ENGINE = "ollama-local-d8b0f5e9760c"
MODEL = "qwen3.5:4b"
LIMIT = 700000
BOUNDS = {"exposure": (-20, 20), "highlights": (-30, 0), "shadows": (0, 30),
          "temperature": (-12, 12), "contrast": (-12, 12), "saturation": (-8, 4)}
PROMPT = ("Analyze this photo for conservative real estate exposure and color finishing. Return only a single JSON object "
          "with exactly these integer keys and ranges: exposure [-20,20], highlights [-30,0], shadows [0,30], "
          "temperature [-12,12], contrast [-12,12], saturation [-8,4]. Zero means no change. "
          "Preserve the scene, natural colors and neutral whites; avoid increasing saturation on colorful scenes. No Markdown.")
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
lock = asyncio.Lock()

def trusted(r):
    return r.headers.get("host") == HOST and r.headers.get("origin") == ORIGIN

def cors():
    return {"Access-Control-Allow-Origin": ORIGIN, "Vary": "Origin", "Cache-Control": "no-store"}

def error(status, text, trusted_request=False):
    return JSONResponse({"error": text}, status_code=status, headers=cors() if trusted_request else {})

def parse_adjustments(text):
    match = re.fullmatch(r"\s*(?:\x60\x60\x60(?:json)?\s*)?(\{[^{}]{1,500}\})(?:\s*\x60\x60\x60)?\s*", text, re.I)
    if not match:
        raise ValueError("Invalid response shape")
    result = json.loads(match[1])
    if set(result) != set(BOUNDS):
        raise ValueError("Unexpected adjustment keys")
    for key, (low, high) in BOUNDS.items():
        if type(result[key]) is not int or not low <= result[key] <= high:
            raise ValueError("Invalid adjustment")
    return result

@app.options("/ajustes")
async def preflight(r: Request):
    if not trusted(r) or r.headers.get("access-control-request-method") != "POST":
        return error(403, "Origen no autorizado.")
    return Response(status_code=204, headers={**cors(), "Access-Control-Allow-Methods": "POST",
        "Access-Control-Allow-Headers": "Content-Type, X-KR-Analisis", "Access-Control-Allow-Private-Network": "true"})

@app.post("/ajustes")
async def adjustments(r: Request):
    if not trusted(r) or r.headers.get("x-kr-analisis") != "local-v1":
        return error(403, "Origen no autorizado.")
    if r.headers.get("content-type") != "image/jpeg":
        return error(415, "Se esperaba una vista JPEG.", True)
    if lock.locked():
        return error(429, "Ya hay un análisis local en curso.", True)
    try:
        size = int(r.headers.get("content-length", "0"))
        if not 3 <= size <= LIMIT:
            return error(413, "Vista previa demasiado grande.", True)
        photo = bytearray()
        async for part in r.stream():
            if len(photo) + len(part) > LIMIT:
                return error(413, "Vista previa demasiado grande.", True)
            photo.extend(part)
        if len(photo) != size or not photo.startswith(b"\xff\xd8\xff"):
            return error(415, "La vista previa no es un JPEG válido.", True)
    except (ValueError, RuntimeError):
        return error(400, "Solicitud local inválida.", True)
    async with lock:
        try:
            private = Path(__file__).parent / ".krai-pilot" / "local-credentials.json"
            with private.open(encoding="utf-8-sig") as file:
                password = json.load(file)["KRAI_ADMIN_PASSWORD"]
            async with httpx.AsyncClient(timeout=56, trust_env=False, follow_redirects=False) as client:
                login = await client.post(PILOT + "/api/auth/login", json={"password": password}, timeout=5)
                login.raise_for_status()
                headers = {"Authorization": "Bearer " + login.json()["access_token"]}
                engine = await client.get(PILOT + "/api/engine-registry/" + ENGINE, headers=headers, timeout=5)
                engine.raise_for_status()
                meta = engine.json()
                if meta.get("adapter") != "pilot_ollama" or meta.get("config", {}).get("model") != MODEL:
                    return error(503, "No se encontró el modelo local verificado.", True)
                reply = await client.post(PILOT + "/api/engine-registry/" + ENGINE + "/test", headers=headers,
                    json={"task": "vision", "prompt": PROMPT, "input": {"image_b64": base64.b64encode(photo).decode("ascii"), "image_mime_type": "image/jpeg"}})
                reply.raise_for_status()
                result = reply.json()
                if not result.get("ok"):
                    return error(502, "Ollama no devolvió resultados.", True)
                return JSONResponse({"adjustments": parse_adjustments(result["text"]), "model": MODEL}, headers=cors())
        except httpx.TimeoutException:
            return error(504, "Ollama agotó el tiempo.", True)
        except (OSError, KeyError, TypeError, ValueError, httpx.HTTPError):
            return error(502, "No se pudo completar el análisis local.", True)

@app.get("/health")
async def health(r: Request):
    if r.headers.get("host") != HOST or r.headers.get("origin") not in (None, ORIGIN):
        return error(403, "Origen no autorizado.")
    return JSONResponse({"status": "ok", "service": "krimagina-analisis-local"}, headers={"Cache-Control": "no-store"})

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=18743, access_log=False)
