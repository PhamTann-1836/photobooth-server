import asyncio
import io
import os
import secrets
import time
from typing import Optional

from fastapi import FastAPI, UploadFile, File, Form, Header, HTTPException
from fastapi.responses import Response, JSONResponse
from PIL import Image, ImageOps, ImageDraw, ImageFile, UnidentifiedImageError

# ---------- Configuration ----------
Image.MAX_IMAGE_PIXELS = 20_000_000
ImageFile.LOAD_TRUNCATED_IMAGES = False

app = FastAPI(title="Photobooth Preview Server", version="0.2.0")

SESSION_TTL_SECONDS = int(os.getenv("SESSION_TTL_SECONDS", "3600"))
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", str(12 * 1024 * 1024)))
MAX_IMAGE_SIDE = int(os.getenv("MAX_IMAGE_SIDE", "4000"))
MAX_SESSIONS = int(os.getenv("MAX_SESSIONS", "100"))
CANVAS_SIZE = (1200, 1200)

# In-memory prototype storage. Sessions are lost on restart/redeploy and are
# not shared between multiple server instances.
SESSIONS = {}
STATE_LOCK = asyncio.Lock()


def check_api_key(provided: Optional[str]) -> None:
    expected = os.getenv("API_KEY")
    if expected and provided != expected:
        raise HTTPException(status_code=401, detail="Invalid or missing API key")


def cleanup_sessions_locked() -> None:
    now = time.time()
    expired = [
        sid for sid, data in SESSIONS.items()
        if now - data["updated_at"] > SESSION_TTL_SECONDS
    ]
    for sid in expired:
        SESSIONS.pop(sid, None)


def validate_session_id(session_id: str) -> str:
    session_id = (session_id or "").strip()
    if not session_id or len(session_id) > 128:
        raise HTTPException(status_code=400, detail="Invalid session_id")
    return session_id


async def read_upload(upload: UploadFile, label: str, rgba: bool = False) -> Image.Image:
    raw = await upload.read(MAX_UPLOAD_BYTES + 1)
    if not raw:
        raise HTTPException(status_code=400, detail=f"{label} is empty")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=f"{label} is too large")

    try:
        with Image.open(io.BytesIO(raw)) as source:
            source.load()
            image = ImageOps.exif_transpose(source)
            if max(image.size) > MAX_IMAGE_SIDE:
                image.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE), Image.Resampling.LANCZOS)
            return image.convert("RGBA" if rgba else "RGB")
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise HTTPException(
            status_code=400,
            detail=f"{label} is not a valid supported image"
        )


def fit_cover(source: Image.Image, size) -> Image.Image:
    sw, sh = source.size
    tw, th = size
    scale = max(tw / sw, th / sh)
    resized = source.resize(
        (round(sw * scale), round(sh * scale)),
        Image.Resampling.LANCZOS
    )
    left = (resized.width - tw) // 2
    top = (resized.height - th) // 2
    return resized.crop((left, top, left + tw, top + th))


def render_preview(session) -> bytes:
    canvas = Image.new("RGB", CANVAS_SIZE, (238, 238, 238))
    draw = ImageDraw.Draw(canvas)

    width, height = CANVAS_SIZE
    gap = 14
    cell_w = (width - gap * 3) // 2
    cell_h = (height - gap * 3) // 2

    positions = [
        (gap, gap),
        (gap * 2 + cell_w, gap),
        (gap, gap * 2 + cell_h),
        (gap * 2 + cell_w, gap * 2 + cell_h),
    ]

    for index, position in enumerate(positions):
        x, y = position
        box = (x, y, x + cell_w, y + cell_h)
        photo = session["photos"].get(index)

        if photo is None:
            draw.rectangle(box, fill=(220, 220, 220))
        else:
            canvas.paste(fit_cover(photo, (cell_w, cell_h)), position)

    frame = session.get("frame")
    if frame is not None:
        overlay = frame.resize(CANVAS_SIZE, Image.Resampling.LANCZOS)
        canvas_rgba = canvas.convert("RGBA")
        canvas_rgba.alpha_composite(overlay)
        canvas = canvas_rgba.convert("RGB")

    output = io.BytesIO()
    canvas.save(output, format="JPEG", quality=92, optimize=True)
    return output.getvalue()


def get_session_status(session_id: str, session: dict) -> dict:
    received = sorted(session["photos"].keys())
    return {
        "session_id": session_id,
        "photos_received": len(received),
        "received_slots": received,
        "complete": len(received) == 4,
        "has_frame": session.get("frame") is not None,
    }


@app.get("/")
def home():
    return {
        "status": "ok",
        "service": "Photobooth Preview Server",
        "version": app.version,
        "docs": "/docs",
        "health": "/health",
    }


@app.get("/health")
def health():
    return {"status": "healthy"}


@app.post("/sessions")
async def create_session(x_api_key: Optional[str] = Header(None)):
    check_api_key(x_api_key)

    async with STATE_LOCK:
        cleanup_sessions_locked()

        if len(SESSIONS) >= MAX_SESSIONS:
            raise HTTPException(
                status_code=503,
                detail="Session capacity reached; try again later"
            )

        session_id = secrets.token_urlsafe(24)
        now = time.time()
        SESSIONS[session_id] = {
            "photos": {},
            "frame": None,
            "created_at": now,
            "updated_at": now,
        }

    return {"session_id": session_id, "slots": [0, 1, 2, 3]}


@app.post("/generateFilteredImage")
async def generate_filtered_image(
    session_id: str = Form(...),
    slot_index: int = Form(..., ge=0, le=3),
    photo: UploadFile = File(...),
    frame: Optional[UploadFile] = File(None),
    x_api_key: Optional[str] = Header(None),
):
    """
    Preview API contract (prototype):
      multipart/form-data:
        session_id: session token
        slot_index: 0, 1, 2, or 3
        photo: one image
        frame: optional transparent overlay image

    Returns the current 2x2 preview as image/jpeg.
    This is NOT yet confirmed to match Locket's native API contract.
    """
    check_api_key(x_api_key)
    session_id = validate_session_id(session_id)

    photo_image = await read_upload(photo, "Photo")
    frame_image = await read_upload(frame, "Frame", rgba=True) if frame else None

    async with STATE_LOCK:
        cleanup_sessions_locked()

        if session_id not in SESSIONS:
            now = time.time()
            if len(SESSIONS) >= MAX_SESSIONS:
                raise HTTPException(
                    status_code=503,
                    detail="Session capacity reached; try again later"
                )
            SESSIONS[session_id] = {
                "photos": {},
                "frame": None,
                "created_at": now,
                "updated_at": now,
            }

        session = SESSIONS[session_id]
        session["photos"][slot_index] = photo_image
        if frame_image is not None:
            session["frame"] = frame_image
        session["updated_at"] = time.time()

        result = render_preview(session)
        status = get_session_status(session_id, session)

    headers = {
        "X-Photobooth-Session": session_id,
        "X-Photobooth-Photos-Received": str(status["photos_received"]),
        "X-Photobooth-Complete": "true" if status["complete"] else "false",
        "Cache-Control": "no-store",
    }
    return Response(content=result, media_type="image/jpeg", headers=headers)


@app.get("/sessions/{session_id}")
async def session_status(
    session_id: str,
    x_api_key: Optional[str] = Header(None),
):
    check_api_key(x_api_key)
    session_id = validate_session_id(session_id)

    async with STATE_LOCK:
        cleanup_sessions_locked()
        session = SESSIONS.get(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found")
        return get_session_status(session_id, session)


@app.get("/sessions/{session_id}/preview")
async def session_preview(
    session_id: str,
    x_api_key: Optional[str] = Header(None),
):
    check_api_key(x_api_key)
    session_id = validate_session_id(session_id)

    async with STATE_LOCK:
        cleanup_sessions_locked()
        session = SESSIONS.get(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found")
        result = render_preview(session)

    return Response(
        content=result,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )


@app.delete("/sessions/{session_id}")
async def delete_session(
    session_id: str,
    x_api_key: Optional[str] = Header(None),
):
    check_api_key(x_api_key)
    session_id = validate_session_id(session_id)

    async with STATE_LOCK:
        existed = SESSIONS.pop(session_id, None) is not None

    return JSONResponse({"deleted": existed})
