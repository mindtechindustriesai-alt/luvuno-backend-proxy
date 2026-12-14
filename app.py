"""
MindTech Intelligence Router — v6.1 (honest telemetry + TENSORA-compatible)

Serves TENSORA /api/v1/research/chat via POST /api/chat.
Payload:  {prompt, history:[{role,content}], system_prompt}
Response: {success, reply, provider, has_live_context, sources, telemetry}

telemetry.chsh_s is null and telemetry.quantum_status is "NOT_VERIFIED".
No fabricated quantum values. No fabricated provenance stamps.
"""
import os
import uuid
import logging
from typing import List, Optional

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger("luvuno")

APP_VERSION = "6.1"
app = FastAPI(title="MindTech Intelligence Router", version=APP_VERSION)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in os.getenv("CORS_ORIGINS", "*").split(",") if o.strip()] or ["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "X-API-Key"],
)

TAVILY_API_KEY = os.environ.get("TAVILY_API_KEY")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
LUVUNO_API_KEY = os.environ.get("LUVUNO_API_KEY", "").strip()


class ChatMessage(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=12000)
    history: Optional[List[ChatMessage]] = []
    system_prompt: Optional[str] = "You are a helpful AI assistant."


@app.middleware("http")
async def api_key_guard(request: Request, call_next):
    if LUVUNO_API_KEY and request.url.path.startswith("/api/"):
        if request.headers.get("x-api-key") != LUVUNO_API_KEY:
            return JSONResponse({"detail": "A valid X-API-Key header is required."}, status_code=401)
    return await call_next(request)


@app.get("/")
async def root():
    return {
        "status": "online",
        "engine": "MindTech Intelligence Router",
        "version": APP_VERSION,
        "tavily_active": bool(TAVILY_API_KEY),
        "gemini_active": bool(GEMINI_API_KEY),
        "endpoints": ["/health", "/api/chat"],
    }


@app.get("/health")
async def health():
    return {
        "status": "healthy",
        "version": APP_VERSION,
        "tavily_active": bool(TAVILY_API_KEY),
        "gemini_active": bool(GEMINI_API_KEY),
    }


@app.post("/api/chat")
async def chat_gateway(req: ChatRequest):
    live_context = ""
    sources = []

    if TAVILY_API_KEY:
        try:
            async with httpx.AsyncClient() as client:
                tavily_res = await client.post(
                    "https://api.tavily.com/search",
                    json={
                        "api_key": TAVILY_API_KEY,
                        "query": req.prompt,
                        "search_depth": "advanced",
                        "include_answer": True,
                        "max_results": 5,
                    },
                    timeout=15.0,
                )
                if tavily_res.status_code == 200:
                    data = tavily_res.json()
                    if data.get("answer"):
                        live_context = f"\n[CURRENT INFO]: {data['answer']}\n"
                    for r in data.get("results", []):
                        live_context += f"\n[SOURCE: {r.get('url')}]\n{r.get('content')}\n"
                        if r.get("url"):
                            sources.append(r["url"])
        except Exception as e:
            logger.warning("Tavily error: %s", e)

    final_user_content = req.prompt
    if live_context:
        final_user_content = (
            f"{live_context}\n\n"
            "Based on the extensive sources above, answer the following request thoroughly. "
            "If an essay is requested, write a full, multi-paragraph essay. Be comprehensive.\n\n"
            f"Request: {req.prompt}"
        )

    if not GEMINI_API_KEY:
        return {
            "success": False,
            "reply": "Gemini API key is missing.",
            "provider": "None",
            "telemetry": {"chsh_s": None, "quantum_status": "NOT_VERIFIED"},
        }

    url = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    headers = {
        "x-goog-api-key": GEMINI_API_KEY,
        "Content-Type": "application/json",
    }

    models_to_try = ["gemini-3.5-flash-lite", "gemini-3.8-flash"]
    errors_log = []

    for model_name in models_to_try:
        contents = []
        for msg in (req.history or [])[-6:]:
            contents.append({
                "role": "user" if msg.role == "user" else "model",
                "parts": [{"text": msg.content}],
            })
        contents.append({"role": "user", "parts": [{"text": final_user_content}]})

        payload = {
            "systemInstruction": {"parts": [{"text": req.system_prompt or "You are a helpful AI assistant."}]},
            "contents": contents,
            "generationConfig": {"temperature": 0.8, "maxOutputTokens": 2048},
        }

        try:
            async with httpx.AsyncClient() as client:
                ai_res = await client.post(url.format(model=model_name), headers=headers, json=payload, timeout=45.0)

                if ai_res.status_code == 200:
                    ai_data = ai_res.json()
                    reply = ai_data["candidates"][0]["content"]["parts"][0]["text"]

                    if sources:
                        reply += "\n\n**Sources:**\n"
                        for s in sorted(set(sources)):
                            reply += f"- {s}\n"

                    return {
                        "success": True,
                        "reply": reply,
                        "provider": model_name,
                        "has_live_context": bool(live_context),
                        "sources": sorted(set(sources)),
                        "telemetry": {
                            "provenance_id": uuid.uuid4().hex[:12].upper(),
                            "chsh_s": None,
                            "quantum_status": "NOT_VERIFIED",
                            "patent": "SA 2026/05142",
                            "engine": f"MindTech-Intelligence-Router-v{APP_VERSION}",
                            "intel_boost": "tavily_active" if live_context else "inactive",
                            "model": model_name,
                        },
                    }

                elif ai_res.status_code == 503:
                    errors_log.append(f"{model_name}: 503")
                    continue
                else:
                    errors_log.append(f"{model_name}: {ai_res.status_code}")
                    break

        except httpx.ReadTimeout:
            errors_log.append(f"{model_name}: Timeout")
            continue
        except Exception as e:
            errors_log.append(f"{model_name}: {str(e)}")
            break

    return {
        "success": False,
        "reply": f"All AI engines are currently unavailable. (Errors: {' | '.join(errors_log)})",
        "provider": "None",
        "telemetry": {
            "chsh_s": None,
            "quantum_status": "NOT_VERIFIED",
            "intel_boost": "inactive",
        },
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", 10000)), reload=False)
