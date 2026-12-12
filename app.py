"""JARVIS NEXUS v5.0: Fast Multilingual Assistant, Studio Tiers, Privacy Page & Account Deletion."""
import ast
import asyncio
import base64
import hashlib
import hmac
import io
import json
import operator
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent
DB = Path(os.environ.get("JARVIS_DB", str(ROOT / "jarvis.db")))
WORKSPACE_DIR = Path(os.environ.get("JARVIS_WORKSPACE", str(ROOT / "workspace")))
TOKEN = os.environ.get("JARVIS_TOKEN", "")
PUBLIC_MODE = os.environ.get("JARVIS_PUBLIC_MODE", "1").strip().lower() in ("1", "true", "yes", "on")
SESSION_SECRET = os.environ.get("JARVIS_SESSION_SECRET", "").strip() or (
    TOKEN if len(TOKEN) >= 32 else hashlib.sha256((str(ROOT) + "|jarvis-nexus-v5").encode("utf-8")).hexdigest()
)
SESSION_COOKIE = "jarvis_sid"

app = FastAPI(title="JARVIS NEXUS v5.0", docs_url=None, redoc_url=None, openapi_url=None)
_hits = defaultdict(deque)
_hit_lock = threading.Lock()
_oauth_states = {}


def now():
    return datetime.now(timezone.utc).isoformat()


def connect():
    DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB, timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY,role TEXT,content TEXT,created TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY,title TEXT NOT NULL,done INTEGER DEFAULT 0,created TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS reminders(id INTEGER PRIMARY KEY,title TEXT NOT NULL,due TEXT NOT NULL,fired INTEGER DEFAULT 0,created TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,action TEXT NOT NULL,detail TEXT,created TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY,v TEXT NOT NULL,updated TEXT)")
    c.commit()
    return c


def kv_get(k, default=""):
    with connect() as c:
        row = c.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return row["v"] if row else default


def kv_set(k, v):
    with connect() as c:
        c.execute(
            "INSERT INTO kv(k,v,updated) VALUES(?,?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v, updated=excluded.updated",
            (k, v, now()),
        )


def _sign_sid(raw_id: str) -> str:
    sig = hmac.new(SESSION_SECRET.encode("utf-8"), raw_id.encode("utf-8"), hashlib.sha256).hexdigest()[:24]
    return f"{raw_id}.{sig}"


def _verify_sid(cookie_val: str) -> str:
    if not cookie_val or "." not in cookie_val:
        return ""
    raw_id, sig = cookie_val.rsplit(".", 1)
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,48}", raw_id):
        return ""
    expected = hmac.new(SESSION_SECRET.encode("utf-8"), raw_id.encode("utf-8"), hashlib.sha256).hexdigest()[:24]
    return raw_id if hmac.compare_digest(sig, expected) else ""


def get_session_id(request: Request) -> str:
    sid = _verify_sid(request.cookies.get(SESSION_COOKIE, ""))
    if sid:
        return sid
    if kv_get("google_refresh_token") or kv_get("google_access_token"):
        return "default"
    return "guest"


def user_kv_get(request: Request, key: str, default: str = "") -> str:
    sid = get_session_id(request)
    if sid != "default":
        val = kv_get(f"u:{sid}:{key}", "")
        if val:
            return val
    return kv_get(key, default)


def user_kv_set(request: Request, key: str, value: str):
    sid = get_session_id(request)
    target_key = key if sid == "default" else f"u:{sid}:{key}"
    kv_set(target_key, value)


def throttle(key, limit=120, window=60):
    t = time.monotonic()
    with _hit_lock:
        if len(_hits) > 10000:
            for k in list(_hits)[:5000]:
                if not _hits[k] or _hits[k][-1] < t - window:
                    _hits.pop(k, None)
        q = _hits[key]
        while q and q[0] < t - window:
            q.popleft()
        if len(q) >= limit:
            raise HTTPException(429, "Rate limit exceeded. Try again later.")
        q.append(t)


def auth(request: Request):
    supplied = request.headers.get("X-Jarvis-Token", "").strip()
    if supplied and len(TOKEN) >= 32 and hmac.compare_digest(supplied, TOKEN):
        throttle("auth:" + supplied[:12], 240)
        return True
    if PUBLIC_MODE:
        client_key = request.client.host if request.client else "pub"
        throttle("pub:" + client_key, 240)
        return True
    if len(TOKEN) < 32:
        raise HTTPException(503, "JARVIS_TOKEN must be configured (at least 32 characters)")
    raise HTTPException(401, "Invalid JARVIS token")


@app.middleware("http")
async def secure(request: Request, call_next):
    if request.url.path.startswith("/api/"):
        try:
            throttle("ip:" + (request.client.host if request.client else "ip:unknown"), 300)
        except HTTPException as e:
            return JSONResponse({"detail": e.detail}, status_code=e.status_code)

    existing_cookie = request.cookies.get(SESSION_COOKIE, "")
    has_valid_sid = bool(_verify_sid(existing_cookie))
    new_signed_sid = ""
    if not has_valid_sid:
        new_raw = secrets.token_urlsafe(12)
        new_signed_sid = _sign_sid(new_raw)
        request.state._new_sid = new_raw

    response = await call_next(request)
    if new_signed_sid:
        is_https = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
        response.set_cookie(
            SESSION_COOKIE,
            new_signed_sid,
            max_age=60 * 60 * 24 * 30,
            httponly=True,
            samesite="lax",
            secure=is_https,
            path="/",
        )

    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Permissions-Policy"] = "camera=(), geolocation=(), payment=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; media-src 'self' blob: data:; connect-src 'self'; font-src 'self' data:; "
        "object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
    )
    if request.url.path == "/" or request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


class Chat(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    voice_mode: bool = False
    language: str = "auto"


class Task(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class Reminder(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    due: str


class FileWriteRequest(BaseModel):
    path: str = Field(min_length=1, max_length=160)
    content: str = Field(max_length=50000)


class ProfileSyncRequest(BaseModel):
    email: str = Field(default="", max_length=160)
    phone: str = Field(default="", max_length=40)


class StudioRequest(BaseModel):
    tool: str = Field(pattern="^(coding|data_analyst|web_design|poster_banner|deep_research)$")
    prompt: str = Field(min_length=2, max_length=12000)
    language: str = "auto"
    tier: str = Field(default="basic", pattern="^(basic|advance|pro)$")


OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}


def calc(s):
    if len(s) > 100:
        raise ValueError("Expression too long")

    def walk(n, d=0):
        if d > 15:
            raise ValueError("Expression too deep")
        if isinstance(n, ast.Expression):
            return walk(n.body, d + 1)
        if isinstance(n, ast.Constant) and type(n.value) in (int, float) and abs(n.value) < 1e12:
            return n.value
        if isinstance(n, ast.UnaryOp) and type(n.op) in (ast.UAdd, ast.USub):
            return walk(n.operand, d + 1) * (1 if isinstance(n.op, ast.UAdd) else -1)
        if isinstance(n, ast.BinOp) and type(n.op) in OPS:
            a, b = walk(n.left, d + 1), walk(n.right, d + 1)
            if isinstance(n.op, ast.Pow) and (abs(b) > 10 or abs(a) > 1e6):
                raise ValueError("Exponent too large")
            if isinstance(n.op, (ast.Div, ast.FloorDiv, ast.Mod)) and b == 0:
                raise ValueError("Division by zero")
            v = OPS[type(n.op)](a, b)
            if abs(v) > 1e15:
                raise ValueError("Result too large")
            return v
        raise ValueError("Only arithmetic allowed")

    return walk(ast.parse(s, mode="eval"))


def audit(action, detail=""):
    with connect() as c:
        c.execute("INSERT INTO audit(action,detail,created) VALUES(?,?,?)", (action, detail[:200], now()))


def resolve_workspace_file(rel_path: str) -> Path:
    WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
    cleaned = rel_path.strip().replace("\\", "/")
    if not cleaned or cleaned.startswith("/") or ".." in Path(cleaned).parts:
        raise HTTPException(400, "Invalid relative workspace path")
    target = (WORKSPACE_DIR / cleaned).resolve()
    base = WORKSPACE_DIR.resolve()
    if base not in target.parents:
        raise HTTPException(400, "Path must stay inside workspace")
    return target


def normalize_punjabi_speech(text: str) -> str:
    s = str(text or "").strip()
    if not s:
        return s
    s = re.sub(r"\s+([।?!,.:;])", r"\1", s)
    s = s.replace("।", ". ")
    return re.sub(r"\s+", " ", s).strip()


SYSTEM = (
    "You are JARVIS NEXUS v5.0, a fast, natural, warm human-like voice assistant. "
    "Use everyday conversational bolchal. Never use stiff, translated, or bookish phrasing. "
    "Strictly follow [CONVERSATION LANGUAGE] and script. "
    "When language is Punjabi (Gurmukhi or Roman), speak pure Punjabi (theth Punjabi words like tuhada, main, daso, madad, kran, haan, ji, ki haal hai). NEVER use Hindi words like aapki, madad karne ke liye, taiyar baithi haan, hamesha. "
    "Never pretend you placed or connected a live phone call yourself; if asked about a call, say you opened the dialer or ask whom to call. "
    "Never use markdown, bullets, asterisks, emojis, or tags like [[SPEAK:...]] in replies. "
    "Always finish your sentence cleanly. Keep voice replies short (1 crisp sentence)."
)


def ai_provider():
    if os.environ.get("GEMINI_API_KEY", "").strip():
        return "gemini"
    if os.environ.get("OPENAI_API_KEY", "").strip():
        return "openai"
    return "none"


def clean_reply_text(raw_reply: str, language: str = "auto") -> str:
    cleaned = re.sub(r"\[\[SPEAK:[\s\S]*?(?:\]\]|$)", "", str(raw_reply or ""), flags=re.IGNORECASE).strip()
    if language == "pa-IN":
        cleaned = re.sub(r"[\u0900-\u097F\u0C00-\u0C7F]+", "", cleaned).strip()
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if cleaned and cleaned[-1] not in ".!?।":
        cleaned += "।" if language == "pa-IN" else "."
    return cleaned


def call_llm(system_prompt: str, user_prompt: str, max_tokens: int = 160, temperature: float = 0.15, timeout: int = 14) -> str:
    provider = ai_provider()
    if provider == "none":
        raise HTTPException(503, "AI is not configured. Set GEMINI_API_KEY or OPENAI_API_KEY on the server.")
    if provider == "gemini":
        key = os.environ["GEMINI_API_KEY"].strip()
        model = os.environ.get("GEMINI_MODEL", "gemini-flash-lite-latest").strip()
        if not model or not all(c.isalnum() or c in "-_." for c in model):
            raise HTTPException(503, "Invalid GEMINI_MODEL configuration")
        url = "https://generativelanguage.googleapis.com/v1beta/models/" + model + ":generateContent"
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {"maxOutputTokens": max_tokens, "temperature": temperature},
        }
        headers = {"x-goog-api-key": key, "Content-Type": "application/json"}
    else:
        key = os.environ["OPENAI_API_KEY"].strip()
        url = "https://api.openai.com/v1/chat/completions"
        payload = {
            "model": os.environ.get("OPENAI_MODEL", "gpt-4.1-mini"),
            "messages": [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
            "max_completion_tokens": max_tokens,
        }
        headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}

    last_exc = None
    for attempt in range(2):
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                data = json.load(response)
            if provider == "gemini":
                parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                answer = "\n".join(part.get("text", "") for part in parts if isinstance(part, dict))
            else:
                answer = data["choices"][0]["message"]["content"]
            if not isinstance(answer, str) or not answer.strip():
                raise ValueError("Empty model reply")
            return answer.strip()
        except urllib.error.HTTPError as e:
            last_exc = e
            if e.code in (429, 500, 502, 503, 504) and attempt == 0:
                time.sleep(0.35)
                continue
            if e.code in (401, 403):
                raise HTTPException(502, provider.upper() + " rejected the API key or permissions (upstream " + str(e.code) + ").") from e
            if e.code == 404:
                raise HTTPException(502, provider.upper() + " model unavailable (upstream 404).") from e
            raise HTTPException(502, provider.upper() + " provider error (upstream " + str(e.code) + ").") from e
        except (TimeoutError, urllib.error.URLError) as e:
            last_exc = e
            if attempt == 0:
                time.sleep(0.25)
                continue
            raise HTTPException(504, "AI provider connection timed out or failed.") from e
        except Exception as e:
            raise HTTPException(502, "AI provider returned an invalid or empty response.") from e
    raise HTTPException(504, "AI provider connection timed out or failed.") from last_exc


def ai_reply(message, voice_mode=False, language="auto"):
    language_names = {
        "auto": "the exact language and writing script of the user's question",
        "en-IN": "English",
        "en-US": "English",
        "en-GB": "English",
        "hi-IN": "natural everyday Hindi in Devanagari script",
        "es-ES": "Spanish",
        "fr-FR": "French",
        "de-DE": "German",
        "pt-BR": "Brazilian Portuguese",
        "ar-SA": "Arabic",
        "ja-JP": "Japanese",
        "ko-KR": "Korean",
        "zh-CN": "Mandarin Chinese",
        "it-IT": "Italian",
        "ru-RU": "Russian",
        "bn-IN": "Bengali",
        "ta-IN": "Tamil",
        "te-IN": "Telugu",
        "pa-IN": (
            "simple, warm, everyday spoken Punjabi STRICTLY in Gurmukhi script "
            "(examples: ਹਾਂਜੀ, ਮੈਂ ਤੁਹਾਡੀ ਮਦਦ ਲਈ ਹਾਜ਼ਰ ਹਾਂ। ਦੱਸੋ ਮੈਂ ਕੀ ਮਦਦ ਕਰਾਂ?, "
            "ਮੇਰਾ ਨਾਮ ਜਾਰਵਿਸ ਨੇਕਸਸ ਹੈ। ਦੱਸੋ ਕਿੱਦਾਂ ਮਦਦ ਕਰਾਂ?, ਠੀਕ ਹੈ ਜੀ, ਸਮਝ ਗਈ। "
            "Never use Hindi words like aapki or taiyar baithi haan)"
        ),
        "pa-Latn-IN": (
            "pure everyday spoken Punjabi written ONLY in Roman (Latin) script "
            "(examples: Hanji, main tuhadi madad layi haazir haan. Daso main ki madad kran?, "
            "Mera naam Jarvis Nexus hai, daso kiddan madad kran?, Theek hai ji, samajh gayi. "
            "NEVER use Hindi words like aapki, karne ke liye, hamesha, taiyar baithi haan)"
        ),
        "ur-PK": "Urdu",
    }
    selected = language_names.get(language, "the language of the question")
    prompt_text = (
        message
        + "\n\n[CONVERSATION LANGUAGE: Respond ONLY in "
        + selected
        + ". Never switch languages.]"
    )
    if voice_mode:
        prompt_text += (
            "\n[VOICE RESPONSE: 1 short, complete, natural spoken sentence (max 14 words). Plain text only.]"
        )
    max_tokens = (55 if language in ("pa-IN", "pa-Latn-IN") else 70) if voice_mode else (180 if language in ("pa-IN", "pa-Latn-IN") else 240)
    answer = call_llm(SYSTEM, prompt_text, max_tokens=max_tokens, temperature=0.15, timeout=14)
    cleaned = clean_reply_text(answer, language)
    speak_str = normalize_punjabi_speech(cleaned) if language == "pa-IN" else cleaned
    return cleaned, speak_str


class SpeechRequest(BaseModel):
    text: str = Field(min_length=1, max_length=1800)
    language: str = Field(default="hi-IN", pattern="^(pa-IN|hi-IN|en-IN|en-GB|en-US)$")


TTS_VOICES = {
    "hi-IN": "hi-IN-SwaraNeural",
    "en-IN": "en-IN-NeerjaNeural",
    "en-US": "en-US-JennyNeural",
    "en-GB": "en-GB-SoniaNeural",
}


@app.post("/api/tts", dependencies=[Depends(auth)])
async def tts(req: SpeechRequest):
    throttle("tts:global", 120, 60)
    try:
        import edge_tts
    except ImportError as exc:
        raise HTTPException(503, "Install edge-tts in the active Python environment") from exc
    try:
        fallback = False
        spoken_input = req.text.strip()
        if req.language == "pa-IN":
            selected = TTS_VOICES["hi-IN"]
            fallback = True
            rate = "-4%"
            spoken_input = normalize_punjabi_speech(spoken_input)
        else:
            selected = TTS_VOICES[req.language]
            rate = "+10%" if req.language.startswith("en") else "+8%"

        async def synthesize():
            data = bytearray()
            async for chunk in edge_tts.Communicate(spoken_input, voice=selected, rate=rate).stream():
                if chunk.get("type") == "audio":
                    data.extend(chunk["data"])
                    if len(data) > 8_000_000:
                        raise ValueError("Audio exceeds size limit")
            return bytes(data)

        data = await asyncio.wait_for(synthesize(), timeout=6)
        if len(data) < 600:
            raise ValueError("Incomplete or empty audio received")
        if not (data.startswith(b"ID3") or (len(data) > 1 and data[0] == 255 and (data[1] & 224) == 224)):
            raise ValueError("TTS returned data that does not look like MP3")
        return Response(
            data,
            media_type="audio/mpeg",
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": 'inline; filename="jarvis-speech.mp3"',
                "X-Jarvis-TTS-Voice": selected,
                "X-Jarvis-TTS-Fallback": "hi-IN" if fallback else "none",
            },
        )
    except HTTPException:
        raise
    except asyncio.TimeoutError as exc:
        raise HTTPException(504, "Neural speech timed out") from exc
    except Exception as exc:
        raise HTTPException(502, "Neural speech generation failed (" + type(exc).__name__ + ")") from exc


class DocumentRequest(BaseModel):
    title: str = Field(min_length=1, max_length=180)
    content: str = Field(min_length=1, max_length=30000)
    format: str


def expand_detailed_content(title: str, content: str) -> str:
    raw = content.strip()
    if len(raw) >= 450 and "\n" in raw:
        return raw
    if ai_provider() == "none":
        return raw
    doc_prompt = (
        f"Create a clear, thorough, well-structured document for the title: '{title}'.\n"
        f"User input/notes: {raw}\n\n"
        "Include these exact sections using Markdown headings:\n"
        "## Overview\n"
        "Write 2 clear paragraphs explaining the topic and context.\n"
        "## Key Details & Breakdown\n"
        "Write 4 to 6 bullet points covering core concepts, features, or steps with practical detail.\n"
        "## Practical Use Cases & Best Practices\n"
        "Write 3 bullet points or 1 short paragraph showing real-world application and tips.\n"
        "## Summary\n"
        "Write 1 concise concluding paragraph.\n"
        "Use clear, accurate, easy-to-read English unless the input is clearly in another language."
    )
    try:
        return call_llm(
            "You are a structured technical and business document writer. Produce thorough, well-organized, accurate content.",
            doc_prompt,
            max_tokens=900,
            temperature=0.3,
            timeout=15,
        )
    except Exception:
        return raw


def document_sections(text):
    sections = []
    for block in re.split(r"\n\s*\n", text.strip()):
        block = block.strip()
        if not block:
            continue
        for line in block.splitlines():
            line = line.strip()
            if not line:
                continue
            if re.match(r"^#{1,4}\s+", line):
                sections.append(("heading", re.sub(r"^#{1,4}\s+", "", line)))
            elif re.match(r"^\*\*[^*]+\*\*\s*:?$", line):
                sections.append(("heading", line.strip("* :")))
            elif re.match(r"^[-*]\s+", line):
                sections.append(("bullet", re.sub(r"^[-*]\s+", "", line)))
            else:
                sections.append(("paragraph", line.replace("**", "")))
    return sections[:250]


@app.post("/api/document", dependencies=[Depends(auth)])
def generate_document(req: DocumentRequest):
    throttle("document:global", 35, 60)
    if req.format not in ("pdf", "docx"):
        raise HTTPException(400, "Choose pdf or docx")
    detailed_text = expand_detailed_content(req.title, req.content)
    sections = document_sections(detailed_text)
    try:
        if req.format == "docx":
            from docx import Document

            d = Document()
            sec = d.sections[0]
            sec.header.paragraphs[0].text = "JARVIS NEXUS v5.0  |  AI DOCUMENT"
            d.add_heading(req.title, 0)
            for typ, txt in sections:
                if typ == "heading":
                    d.add_heading(txt, level=1)
                elif typ == "bullet":
                    d.add_paragraph(txt, style="List Bullet")
                else:
                    d.add_paragraph(txt)
            d.add_paragraph("Prepared using JARVIS AI. Verify factual claims before sharing.")
            bio = io.BytesIO()
            d.save(bio)
            data = bio.getvalue()
            media = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            ext = "docx"
        else:
            from reportlab.lib import colors
            from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
            from reportlab.pdfbase import pdfmetrics
            from reportlab.pdfbase.ttfonts import TTFont
            from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
            from xml.sax.saxutils import escape

            font = "Helvetica"
            candidates = [
                str(ROOT / "fonts" / "NotoSansGurmukhi-Regular.ttf"),
                str(ROOT / "fonts" / "NotoSans-Regular.ttf"),
                "C:/Windows/Fonts/raavi.ttf",
                "/usr/share/fonts/truetype/noto/NotoSansGurmukhi-Regular.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            ]
            for candidate in candidates:
                if Path(candidate).is_file():
                    try:
                        pdfmetrics.registerFont(TTFont("JarvisUnicode", candidate))
                        font = "JarvisUnicode"
                        break
                    except Exception:
                        pass

            def fmt_pdf(s: str) -> str:
                return escape(normalize_punjabi_speech(s))

            styles = getSampleStyleSheet()
            styles.add(ParagraphStyle(name="JTitle", fontName=font, fontSize=19, leading=26, textColor=colors.HexColor("#15304f"), spaceAfter=18))
            styles.add(ParagraphStyle(name="JHead", fontName=font, fontSize=13, leading=19, textColor=colors.HexColor("#087c9d"), spaceBefore=13, spaceAfter=7))
            styles.add(ParagraphStyle(name="JBody", fontName=font, fontSize=10.5, leading=17, spaceAfter=9))
            bio = io.BytesIO()
            doc = SimpleDocTemplate(bio, pagesize=(595.28, 841.89), leftMargin=52, rightMargin=52, topMargin=55, bottomMargin=55, title=fmt_pdf(req.title))
            story = [Paragraph(fmt_pdf(req.title), styles["JTitle"])]
            for typ, txt in sections:
                style = styles["JHead"] if typ == "heading" else styles["JBody"]
                story.append(Paragraph(("• " if typ == "bullet" else "") + fmt_pdf(txt), style))
            story.append(Spacer(1, 20))
            story.append(Paragraph("Prepared using JARVIS AI. Verify factual claims before sharing.", styles["JBody"]))

            def footer(c, d):
                c.setFont(font, 8)
                c.setFillColor(colors.grey)
                c.drawString(52, 30, "JARVIS NEXUS v5.0  |  AI-generated draft")
                c.drawRightString(542, 30, str(d.page))

            doc.build(story, onFirstPage=footer, onLaterPages=footer)
            data = bio.getvalue()
            media = "application/pdf"
            ext = "pdf"
        filename = "JARVIS-" + re.sub(r"[^A-Za-z0-9_-]+", "-", req.title).strip("-")[:55] + "." + ext
        return Response(
            content=data,
            media_type=media,
            headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
        )
    except Exception as e:
        raise HTTPException(500, "Document generation failed. Check server logs and installed document dependencies.") from e


@app.post("/api/studio", dependencies=[Depends(auth)])
def run_studio(req: StudioRequest):
    throttle("studio:global", 60, 60)
    if req.tier == "basic" and req.tool == "deep_research":
        raise HTTPException(402, "Deep Research is available on Advance and Pro tiers.")
    prompts_map = {
        "coding": (
            "You are a helpful software engineer. For Basic tier, give clean code and clear explanation. "
            "For Advance/Pro tiers, give production-grade architecture, full implementation, edge cases, and debugging steps."
        ),
        "data_analyst": (
            "You are a practical data analyst. Summarize key metrics, trends, anomalies, SQL/Python steps, "
            "and clear business recommendations."
        ),
        "web_design": (
            "You are a UI/UX designer and frontend developer. Provide layout structure, color/typography ideas, "
            "responsive mobile-first guidance, and clean HTML/CSS/JS or React snippets."
        ),
        "poster_banner": (
            "You are a creative poster and banner specialist. For Basic tier, provide crisp headline/subtext ideas "
            "and layout outlines. For Advance/Pro tiers, also provide visual composition, color palette, and detailed image prompts."
        ),
        "deep_research": (
            "You are a thorough research analyst. Break down the topic clearly with key facts, trade-offs, "
            "and practical next steps."
        ),
    }
    user_msg = req.prompt.strip()
    if req.language == "pa-IN":
        user_msg += "\n\nRespond clearly in natural Gurmukhi Punjabi while keeping code/technical terms accurate."
    elif req.language == "pa-Latn-IN":
        user_msg += "\n\nRespond clearly in natural bolchal Punjabi (Roman script) while keeping code/technical terms accurate."
    max_tok = 1600 if req.tier == "pro" else (1100 if req.tier == "advance" else 650)
    result = call_llm(prompts_map[req.tool], user_msg, max_tokens=max_tok, temperature=0.25, timeout=16)
    audit("studio." + req.tool, f"{req.tier} | {user_msg[:100]}")
    return {"tool": req.tool, "tier": req.tier, "output": result}


@app.delete("/api/account", dependencies=[Depends(auth)])
def delete_account(request: Request):
    sid = get_session_id(request)
    keys_to_clear = [
        "user_email",
        "user_phone",
        "onboarding_done",
        "google_access_token",
        "google_refresh_token",
        "google_token_expires",
        "google_account_email",
    ]
    with connect() as c:
        if sid and sid != "default":
            for k in keys_to_clear:
                c.execute("DELETE FROM kv WHERE k=?", (f"u:{sid}:{k}",))
        else:
            for k in keys_to_clear:
                c.execute("DELETE FROM kv WHERE k=?", (k,))
        c.execute("DELETE FROM messages")
        c.execute("DELETE FROM tasks")
        c.execute("DELETE FROM reminders")
        c.execute("DELETE FROM audit")
    return {"ok": True, "deleted": True}


@app.post("/api/profile/sync", dependencies=[Depends(auth)])
def sync_profile(req: ProfileSyncRequest, request: Request):
    email = req.email.strip()
    phone = re.sub(r"[^\d+\-\s()]", "", req.phone.strip())
    if not email and not phone:
        raise HTTPException(400, "Please enter an email ID or contact number")
    if email:
        user_kv_set(request, "user_email", email)
        if not user_kv_get(request, "google_account_email"):
            user_kv_set(request, "google_account_email", email)
    if phone:
        user_kv_set(request, "user_phone", phone)
    user_kv_set(request, "onboarding_done", "1")
    audit("profile.sync", f"{email or '-'} | {phone or '-'}")
    return {
        "ok": True,
        "email": user_kv_get(request, "user_email") or user_kv_get(request, "google_account_email"),
        "phone": user_kv_get(request, "user_phone"),
        "synced": True,
    }


def google_oauth_config(request: Request):
    cid = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
    csec = os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
    redirect_uri = os.environ.get("GOOGLE_REDIRECT_URI", "").strip()
    if not redirect_uri:
        proto = request.headers.get("x-forwarded-proto", request.url.scheme)
        host = request.headers.get("host", "127.0.0.1:8000")
        redirect_uri = f"{proto}://{host}/api/google/callback"
    return cid, csec, redirect_uri


def google_access_token(request: Request):
    tok = user_kv_get(request, "google_access_token")
    exp = float(user_kv_get(request, "google_token_expires", "0") or "0")
    if tok and time.time() < exp - 60:
        return tok
    refresh_tok = user_kv_get(request, "google_refresh_token")
    cid, csec, _ = google_oauth_config(request)
    if not (refresh_tok and cid and csec):
        raise HTTPException(401, "Google account not connected yet.")
    body = urllib.parse.urlencode(
        {"client_id": cid, "client_secret": csec, "refresh_token": refresh_tok, "grant_type": "refresh_token"}
    ).encode("utf-8")
    req = urllib.request.Request("https://oauth2.googleapis.com/token", data=body, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            data = json.load(resp)
        tok = data["access_token"]
        user_kv_set(request, "google_access_token", tok)
        user_kv_set(request, "google_token_expires", str(time.time() + int(data.get("expires_in", 3600))))
        return tok
    except Exception as exc:
        raise HTTPException(401, "Google session expired. Reconnect Google account.") from exc


def _decode_jwt_email(id_token_str: str) -> str:
    try:
        parts = id_token_str.split(".")
        if len(parts) < 2:
            return ""
        payload_b64 = parts[1] + "=" * (-len(parts[1]) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_b64.encode("utf-8")).decode("utf-8"))
        return str(payload.get("email") or payload.get("name") or "")
    except Exception:
        return ""


@app.get("/api/google/status", dependencies=[Depends(auth)])
def google_status(request: Request):
    cid, csec, _ = google_oauth_config(request)
    connected = bool(user_kv_get(request, "google_refresh_token") or user_kv_get(request, "google_access_token"))
    email = user_kv_get(request, "user_email") or user_kv_get(request, "google_account_email")
    phone = user_kv_get(request, "user_phone")
    done = bool(connected or user_kv_get(request, "onboarding_done") == "1")
    return {
        "configured": bool(cid and csec),
        "connected": connected,
        "account": email,
        "email": email,
        "phone": phone,
        "onboarding_done": done,
    }


@app.get("/api/google/auth-url", dependencies=[Depends(auth)])
def google_auth_url(request: Request):
    cid, csec, redirect_uri = google_oauth_config(request)
    if not (cid and csec):
        raise HTTPException(503, "Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in server environment variables.")
    state = secrets.token_urlsafe(24)
    sid = get_session_id(request)
    if sid == "guest":
        sid = getattr(request.state, "_new_sid", "") or secrets.token_urlsafe(12)
    _oauth_states[state] = {"exp": time.time() + 600, "sid": sid}
    scopes = " ".join([
        "openid",
        "email",
        "profile",
        "https://www.googleapis.com/auth/gmail.readonly",
        "https://www.googleapis.com/auth/gmail.send",
        "https://www.googleapis.com/auth/contacts.readonly",
        "https://www.googleapis.com/auth/contacts.other.readonly",
    ])
    params = urllib.parse.urlencode({
        "client_id": cid,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": scopes,
        "access_type": "offline",
        "prompt": "select_account",
        "state": state,
    })
    return {"url": "https://accounts.google.com/o/oauth2/v2/auth?" + params}


@app.get("/api/google/callback")
def google_callback(request: Request, code: str = "", state: str = ""):
    entry = _oauth_states.pop(state, None)
    if not code or not entry or entry.get("exp", 0) < time.time():
        raise HTTPException(400, "Invalid or expired OAuth state")
    sid = entry.get("sid") or "default"
    cid, csec, redirect_uri = google_oauth_config(request)
    body = urllib.parse.urlencode({
        "code": code,
        "client_id": cid,
        "client_secret": csec,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }).encode("utf-8")
    req = urllib.request.Request("https://oauth2.googleapis.com/token", data=body, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.load(resp)
        acc_tok = data["access_token"]
        kv_set(f"u:{sid}:google_access_token", acc_tok)
        kv_set(f"u:{sid}:google_token_expires", str(time.time() + int(data.get("expires_in", 3600))))
        if data.get("refresh_token"):
            kv_set(f"u:{sid}:google_refresh_token", data["refresh_token"])
        email = _decode_jwt_email(data.get("id_token", ""))
        if not email:
            try:
                ureq = urllib.request.Request("https://www.googleapis.com/oauth2/v2/userinfo", headers={"Authorization": "Bearer " + acc_tok})
                with urllib.request.urlopen(ureq, timeout=8) as uresp:
                    udata = json.load(uresp)
                email = str(udata.get("email") or udata.get("name") or "")
            except Exception:
                email = ""
        if email:
            kv_set(f"u:{sid}:google_account_email", email)
            if not kv_get(f"u:{sid}:user_email"):
                kv_set(f"u:{sid}:user_email", email)
        kv_set(f"u:{sid}:onboarding_done", "1")
        audit("google.connect", email or sid)
        resp_redir = RedirectResponse(url="/?google=connected")
        is_https = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
        resp_redir.set_cookie(
            SESSION_COOKIE,
            _sign_sid(sid),
            max_age=60 * 60 * 24 * 30,
            httponly=True,
            samesite="lax",
            secure=is_https,
            path="/",
        )
        return resp_redir
    except Exception as exc:
        raise HTTPException(502, "Failed to exchange Google OAuth code") from exc


def _extract_people(connections, ql=""):
    items = []
    for person in connections:
        name = (person.get("names") or [{}])[0].get("displayName", "")
        email = (person.get("emailAddresses") or [{}])[0].get("value", "")
        phone = (person.get("phoneNumbers") or [{}])[0].get("value", "")
        if ql and ql not in (name + " " + email + " " + phone).lower():
            continue
        if name or email or phone:
            items.append({"name": name or email or phone, "email": email, "phone": phone})
    return items


@app.get("/api/google/contacts", dependencies=[Depends(auth)])
def google_contacts(request: Request, q: str = "", limit: int = 2500):
    tok = google_access_token(request)
    safe_limit = max(1, min(int(limit or 2500), 5000))
    ql = q.strip().lower()
    out = []
    seen_keys = set()

    def add_unique(batch):
        for c in batch:
            key = (c["name"].lower(), c["email"].lower(), re.sub(r"\D+", "", c["phone"]))
            if key not in seen_keys:
                seen_keys.add(key)
                out.append(c)
                if len(out) >= safe_limit:
                    return True
        return False

    try:
        page_token = ""
        for _ in range(25):
            params = {
                "personFields": "names,emailAddresses,phoneNumbers",
                "pageSize": 500,
                "sortOrder": "FIRST_NAME_ASCENDING",
            }
            if page_token:
                params["pageToken"] = page_token
            url = "https://people.googleapis.com/v1/people/me/connections?" + urllib.parse.urlencode(params)
            req = urllib.request.Request(url, headers={"Authorization": "Bearer " + tok})
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.load(resp)
            if add_unique(_extract_people(data.get("connections", []), ql)):
                break
            page_token = data.get("nextPageToken", "")
            if not page_token:
                break

        if len(out) < safe_limit:
            other_token = ""
            for _ in range(10):
                oparams = {
                    "readMask": "names,emailAddresses,phoneNumbers",
                    "pageSize": 500,
                }
                if other_token:
                    oparams["pageToken"] = other_token
                ourl = "https://people.googleapis.com/v1/otherContacts?" + urllib.parse.urlencode(oparams)
                oreq = urllib.request.Request(ourl, headers={"Authorization": "Bearer " + tok})
                try:
                    with urllib.request.urlopen(oreq, timeout=12) as oresp:
                        odata = json.load(oresp)
                    if add_unique(_extract_people(odata.get("otherContacts", []), ql)):
                        break
                    other_token = odata.get("nextPageToken", "")
                    if not other_token:
                        break
                except Exception:
                    break

        return {"contacts": out, "total": len(out)}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, "Could not fetch Google Contacts") from exc


@app.get("/api/google/emails", dependencies=[Depends(auth)])
def google_emails(request: Request):
    tok = google_access_token(request)
    list_req = urllib.request.Request(
        "https://gmail.googleapis.com/gmail/v1/users/me/messages?maxResults=6",
        headers={"Authorization": "Bearer " + tok},
    )
    try:
        with urllib.request.urlopen(list_req, timeout=12) as resp:
            msgs = json.load(resp).get("messages", [])
        items = []
        for m in msgs[:5]:
            m_req = urllib.request.Request(
                f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{m['id']}?format=metadata&metadataHeaders=Subject&metadataHeaders=From",
                headers={"Authorization": "Bearer " + tok},
            )
            with urllib.request.urlopen(m_req, timeout=10) as mr:
                md = json.load(mr)
            hdrs = {h["name"].lower(): h["value"] for h in md.get("payload", {}).get("headers", [])}
            items.append({"id": m["id"], "from": hdrs.get("from", ""), "subject": hdrs.get("subject", "(No subject)"), "snippet": md.get("snippet", "")[:140]})
        return {"emails": items}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, "Could not fetch Gmail inbox") from exc


@app.get("/api/files", dependencies=[Depends(auth)])
def list_workspace_files():
    WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
    items = []
    for p in sorted(WORKSPACE_DIR.rglob("*")):
        if p.is_file():
            items.append({"path": p.relative_to(WORKSPACE_DIR).as_posix(), "bytes": p.stat().st_size})
    return items[:100]


@app.post("/api/files/write", dependencies=[Depends(auth)])
def write_workspace_file(req: FileWriteRequest):
    target = resolve_workspace_file(req.path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(req.content, encoding="utf-8")
    rel = target.relative_to(WORKSPACE_DIR).as_posix()
    audit("file.write", rel)
    return {"path": rel, "bytes": target.stat().st_size}


@app.get("/api/files/read", dependencies=[Depends(auth)])
def read_workspace_file(path: str):
    target = resolve_workspace_file(path)
    if not target.is_file():
        raise HTTPException(404, "File not found")
    return {"path": target.relative_to(WORKSPACE_DIR).as_posix(), "content": target.read_text(encoding="utf-8")}


@app.get("/api/health")
def health():
    provider = ai_provider()
    return {
        "ok": True,
        "service": "jarvis-nexus-v5",
        "version": "5.0.0",
        "public_mode": PUBLIC_MODE,
        "ai_configured": provider != "none",
        "ai_provider": provider,
        "token_configured": len(TOKEN) >= 32,
    }


@app.get("/api/tasks", dependencies=[Depends(auth)])
def tasks():
    with connect() as c:
        return [dict(r) for r in c.execute("SELECT * FROM tasks ORDER BY id DESC LIMIT 200")]


@app.post("/api/tasks", dependencies=[Depends(auth)])
def add_task(t: Task):
    if not t.title.strip():
        raise HTTPException(400, "Empty title")
    with connect() as c:
        cur = c.execute("INSERT INTO tasks(title,created) VALUES (?,?)", (t.title.strip(), now()))
        newid = cur.lastrowid
    audit("task.create", str(newid))
    return {"id": newid, "title": t.title.strip(), "done": 0}


@app.post("/api/tasks/{task_id}/toggle", dependencies=[Depends(auth)])
def toggle(task_id: int):
    with connect() as c:
        cur = c.execute("UPDATE tasks SET done=1-done WHERE id=?", (task_id,))
        if not cur.rowcount:
            raise HTTPException(404, "Task not found")
    audit("task.toggle", str(task_id))
    return {"ok": True}


@app.delete("/api/tasks/{task_id}", dependencies=[Depends(auth)])
def delete(task_id: int):
    with connect() as c:
        cur = c.execute("DELETE FROM tasks WHERE id=?", (task_id,))
        if not cur.rowcount:
            raise HTTPException(404, "Task not found")
    audit("task.delete", str(task_id))
    return {"ok": True}


@app.get("/api/history", dependencies=[Depends(auth)])
def history():
    with connect() as c:
        return [dict(r) for r in c.execute("SELECT * FROM (SELECT * FROM messages ORDER BY id DESC LIMIT 60) ORDER BY id")]


@app.post("/api/chat", dependencies=[Depends(auth)])
def chat(q: Chat):
    throttle("chat:global", 90, 60)
    msg = q.message.strip()
    if not msg:
        raise HTTPException(400, "Empty message")
    low = msg.lower()
    speak_text = None
    try:
        if low.startswith(("calculate ", "calc ")):
            expr = msg.split(" ", 1)[1]
            reply = f"{expr} = {calc(expr)}"
            mode = "calculator"
        elif low in ("time", "date", "today", "what time is it"):
            reply = "Current UTC time: " + now()
            mode = "clock"
        elif low.startswith("add task "):
            task = add_task(Task(title=msg[9:]))
            reply = "Task created: " + task["title"]
            mode = "tasks"
        elif low in ("help", "commands"):
            reply = "Try: calculate 23*7, add task Review proposal, time."
            mode = "help"
        else:
            reply, speak_text = ai_reply(msg, q.voice_mode, q.language)
            mode = "ai"
    except HTTPException as e:
        if e.status_code in (502, 503, 504):
            if q.language == "pa-IN":
                reply = "ਹਾਂਜੀ, ਮੈਂ ਤੁਹਾਡੀ ਮਦਦ ਲਈ ਹਾਜ਼ਰ ਹਾਂ। ਕਿਰਪਾ ਕਰਕੇ ਥੋੜ੍ਹੀ ਦੇਰ ਬਾਅਦ ਦੁਬਾਰਾ ਦੱਸੋ।"
            elif q.language == "pa-Latn-IN":
                reply = "Hanji, main tuhadi madad layi haazir haan. Kirpa karke thodi der baad dobara daso."
            elif q.language == "hi-IN":
                reply = "Haanji, main sun rahi hoon. Kripya thodi der baad dobara bolein."
            else:
                reply = "I heard you, though the network was slow. Please try again in a moment."
            speak_text = reply
            mode = "fallback"
        else:
            raise
    except (ValueError, ZeroDivisionError, SyntaxError, OverflowError) as e:
        raise HTTPException(400, str(e))
    with connect() as c:
        c.execute("INSERT INTO messages(role,content,created) VALUES(?,?,?)", ("user", msg, now()))
        c.execute("INSERT INTO messages(role,content,created) VALUES(?,?,?)", ("assistant", reply, now()))
    return {"reply": reply, "speak_text": speak_text or reply, "mode": mode}


@app.post("/api/reminders", dependencies=[Depends(auth)])
def add_reminder(r: Reminder):
    try:
        due = datetime.fromisoformat(r.due.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(400, "Invalid due date")
    if due.tzinfo is None or due <= datetime.now(timezone.utc):
        raise HTTPException(400, "Future timezone-aware date required")
    if not r.title.strip():
        raise HTTPException(400, "Empty title")
    with connect() as c:
        cur = c.execute("INSERT INTO reminders(title,due,created) VALUES(?,?,?)", (r.title.strip(), due.astimezone(timezone.utc).isoformat(), now()))
        newid = cur.lastrowid
    audit("reminder.create", str(newid))
    return {"id": newid, "due": due.isoformat()}


@app.get("/api/reminders", dependencies=[Depends(auth)])
def reminders():
    with connect() as c:
        c.execute("UPDATE reminders SET fired=1 WHERE fired=0 AND due<=?", (now(),))
        return [dict(r) for r in c.execute("SELECT * FROM reminders ORDER BY due DESC LIMIT 100")]


@app.get("/api/audit", dependencies=[Depends(auth)])
def audit_log():
    with connect() as c:
        return [dict(r) for r in c.execute("SELECT * FROM audit ORDER BY id DESC LIMIT 40")]


@app.get("/api/research", dependencies=[Depends(auth)])
def research(q: str):
    if not q.strip() or len(q) > 120:
        raise HTTPException(400, "Query must be 1–120 characters")
    headers = {"User-Agent": "JARVIS-NEXUS-v5/5.0"}
    gen_url = "https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
        {"action": "query", "generator": "search", "gsrsearch": q, "gsrlimit": 5, "prop": "extracts", "exintro": 1, "explaintext": 1, "exsentences": 2, "format": "json"}
    )
    try:
        with urllib.request.urlopen(urllib.request.Request(gen_url, headers=headers), timeout=10) as r:
            data = json.load(r)
        results = [
            {
                "title": p.get("title", ""),
                "summary": p.get("extract", "")[:600],
                "url": "https://en.wikipedia.org/wiki/" + urllib.parse.quote(p.get("title", "").replace(" ", "_")),
            }
            for p in data.get("query", {}).get("pages", {}).values()
            if p.get("title")
        ]
        if not results:
            sr_url = "https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
                {"action": "query", "list": "search", "srsearch": q, "srlimit": 5, "format": "json"}
            )
            with urllib.request.urlopen(urllib.request.Request(sr_url, headers=headers), timeout=10) as sr:
                sdata = json.load(sr)
            results = [
                {
                    "title": item.get("title", ""),
                    "summary": re.sub(r"<[^>]+>", "", item.get("snippet", ""))[:600] or "Wikipedia search match.",
                    "url": "https://en.wikipedia.org/wiki/" + urllib.parse.quote(item.get("title", "").replace(" ", "_")),
                }
                for item in sdata.get("query", {}).get("search", [])
                if item.get("title")
            ]
    except Exception as e:
        raise HTTPException(502, "Wikipedia lookup unavailable") from e
    return {"provider": "Wikipedia", "results": results}


class DesktopLaunch(BaseModel):
    name: str
    confirm: bool = False


@app.post("/api/desktop/open", dependencies=[Depends(auth)])
def desktop_open(req: DesktopLaunch, request: Request):
    if not req.confirm:
        raise HTTPException(400, "Explicit confirmation required")
    if sys.platform != "win32" or os.environ.get("JARVIS_LOCAL_DESKTOP", "") != "1":
        raise HTTPException(501, "Local desktop launch is disabled. Set JARVIS_LOCAL_DESKTOP=1 only on your own Windows PC.")
    if request.client is None or request.client.host not in ("127.0.0.1", "::1"):
        raise HTTPException(403, "Localhost only")
    if request.headers.get("host", "").split(":")[0] not in ("127.0.0.1", "localhost", "[::1]"):
        raise HTTPException(403, "Localhost host required")
    commands = {"notepad": ["notepad.exe"], "calculator": ["calc.exe"], "paint": ["mspaint.exe"], "explorer": ["explorer.exe"]}
    if req.name not in commands:
        raise HTTPException(400, "Unsupported desktop application")
    try:
        subprocess.Popen(commands[req.name], shell=False, close_fds=True)
    except OSError as exc:
        raise HTTPException(502, "Windows could not launch " + req.name) from exc
    audit("desktop.open", req.name)
    return {"launched": req.name}


class VideoLookup(BaseModel):
    query: str = Field(min_length=2, max_length=140)


@app.post("/api/video/lookup", dependencies=[Depends(auth)])
def video_lookup(req: VideoLookup):
    throttle("video:global", 45, 60)
    try:
        from yt_dlp import YoutubeDL
    except ImportError as exc:
        raise HTTPException(503, "Video lookup requires yt-dlp (pip install yt-dlp)") from exc
    try:
        opts = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "extract_flat": True,
            "socket_timeout": 3,
            "retries": 0,
            "extractor_retries": 0,
            "noplaylist": True,
        }
        with YoutubeDL(opts) as ydl:
            info = ydl.extract_info("ytsearch2:" + req.query, download=False)
        entries = (info or {}).get("entries") or []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            vid = entry.get("id", "")
            if isinstance(vid, str) and re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
                return {
                    "id": vid,
                    "title": str(entry.get("title") or req.query)[:180],
                    "watch_url": "https://www.youtube.com/watch?v=" + vid,
                }
        raise HTTPException(404, "No playable video identifier found; open YouTube search instead")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, "YouTube lookup failed; open YouTube search instead") from exc


@app.get("/.well-known/assetlinks.json", include_in_schema=False)
def assetlinks():
    pkg = os.environ.get("TWA_PACKAGE_NAME", "com.jarvis.nexus.app").strip()
    fp = os.environ.get("TWA_SHA256_FINGERPRINT", "").strip()
    if not fp:
        return JSONResponse([])
    return JSONResponse([
        {
            "relation": ["delegate_permission/common.handle_all_urls"],
            "target": {"namespace": "android_app", "package_name": pkg, "sha256_cert_fingerprints": [fp]},
        }
    ])


@app.get("/privacy", response_class=HTMLResponse)
def privacy_page():
    return """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>Privacy Policy — JARVIS-AI NEXUS</title>
<style>
body{font-family:Segoe UI,Arial,sans-serif;background:#020914;color:#e6f7ff;max-width:820px;margin:auto;padding:24px;line-height:1.65}
h1,h2{color:#38e8ff}
.card{background:#061a30;border:1px solid #167a9e;border-radius:12px;padding:18px;margin-top:16px}
</style>
</head>
<body>
<h1>Privacy Policy — JARVIS-AI NEXUS</h1>
<p><strong>Effective Date:</strong> December 2026 | <strong>Contact:</strong> sraveena08@gmail.com</p>
<div class="card">
<h2>1. Information We Collect</h2>
<p>JARVIS-AI NEXUS stores optional profile contact details (email and phone number), chat messages, tasks, reminders, workspace notes, and—when explicitly authorized via Google OAuth—read-only Google Contacts and Gmail metadata.</p>
</div>
<div class="card">
<h2>2. How Data Is Used</h2>
<p>Data is used to provide voice/text assistant responses, look up contacts for phone dialing, manage tasks/reminders, and generate documents or studio drafts. We do not sell user data or Google user data to third parties or ad networks.</p>
</div>
<div class="card">
<h2>3. Voice &amp; AI Processing</h2>
<p>Voice input uses your browser/device speech recognition engine, and prompts are processed through configured AI services. Avoid speaking sensitive financial credentials or government IDs.</p>
</div>
<div class="card">
<h2>4. Security &amp; Account Deletion</h2>
<p>All traffic uses HTTPS encryption. You can permanently delete your profile, messages, tasks, reminders, and connected Google tokens anytime via <strong>Delete Account</strong> in the app or by writing to <strong>sraveena08@gmail.com</strong>.</p>
</div>
</body>
</html>"""


@app.get("/", response_class=HTMLResponse)
def home():
    return (ROOT / "index.html").read_text(encoding="utf-8")


@app.get("/{filename}", include_in_schema=False)
def static(filename: str):
    if filename not in ("hologram.webp", "reference-hero.webp", "jarvis-nexus-logo.png", "icon-192.png", "icon-512.png", "manifest.webmanifest"):
        raise HTTPException(404, "Not found")
    return FileResponse(ROOT / filename, media_type="application/manifest+json" if filename.endswith("webmanifest") else None)
