import io
import os
import time
import secrets
from typing import Optional

from fastapi import FastAPI, UploadFile, File, Form, Header, HTTPException
from fastapi.responses import Response, JSONResponse
from PIL import Image, ImageOps, ImageDraw, ImageFile

Image.MAX_IMAGE_PIXELS = 20_000_000
ImageFile.LOAD_TRUNCATED_IMAGES = False

app = FastAPI(title="Photobooth Preview Server", version="0.1.0")

# Prototype storage: sessions live in RAM and disappear when the server restarts.
# For a production/public service, replace this with Redis or object storage.
SESSIONS = {}
SESSION_TTL_SECONDS = int(os.getenv("SESSION_TTL_SECONDS", "3600"))
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", str(12 * 1024 * 1024)))
MAX_IMAGE_SIDE = 6000
CANVAS_SIZE = (1200, 1200)

def check_api_key(provided: Optional[str]):
    expected = os.getenv("API_KEY")
    if expected and provided != expected:
        raise HTTPException(status_code=401, detail="Invalid or missing API key")

def cleanup_sessions():
    now = time.time()
    expired = [sid for sid, data in SESSIONS.items()
               if now - data["updated_at"] > SESSION_TTL_SECONDS]
    for sid in expired:
        del SESSIONS[sid]

async def read_image(upload: UploadFile, label: str) -> Image.Image:
    raw = await upload.read(MAX_UPLOAD_BYTES + 1)
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=f"{label} is too large")
    try:
        image = Image.open(io.BytesIO(raw))
        image.load()
        image = ImageOps.exif_transpose(image).convert("RGB")
        if max(image.size) > MAX_IMAGE_SIDE:
            image.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
        return image
    except Exception:
        raise HTTPException(status_code=400, detail=f"{label} is not a valid supported image")

def fit_cover(source: Image.Image, size):
    sw, sh = source.size
    tw, th = size
    scale = max(tw / sw, th / sh)
    resized = source.resize((round(sw * scale), round(sh * scale)), Image.Resampling.LANCZOS)
    left = (resized.width - tw) // 2
    top = (resized.height - th) // 2
    return resized.crop((left, top, left + tw, top + th))

def render_preview(session):
    canvas = Image.new("RGB", CANVAS_SIZE, (238, 238, 238))
    draw = ImageDraw.Draw(canvas)
    w, h = CANVAS_SIZE
    gap = 14
    cell_w = (w - gap * 3) // 2
    cell_h = (h - gap * 3) // 2
    positions = [
        (gap, gap), (gap * 2 + cell_w, gap),
        (gap, gap * 2 + cell_h), (gap * 2 + cell_w, gap * 2 + cell_h)
    ]

    for index, pos in enumerate(positions):
        x, y = pos
        box = (x, y, x + cell_w, y + cell_h)
        if index in session["photos"]:
            tile = fit_cover(session["photos"][index], (cell_w, cell_h))
            canvas.paste(tile, pos)
        else:
            draw.rectangle(box, fill=(220, 220, 220))
            # Empty cells are deliberately blank; no text is burned into the image.

    # Optional transparent PNG frame overlay. It should have the same 1200x1200
    # canvas dimensions for accurate alignment.
    if session.get("frame") is not None:
        overlay = session["frame"].convert("RGBA").resize(CANVAS_SIZE, Image.Resampling.LANCZOS)
        canvas = canvas.convert("RGBA")
        canvas.alpha_composite(overlay)
        canvas = canvas.convert("RGB")

    output = io.BytesIO()
    canvas.save(output, format="JPEG", quality=92, optimize=True)
    return output.getvalue()

@app.get("/")
def home():
    return {"status": "ok", "service": "Photobooth Preview Server", "docs": "/docs"}

@app.get("/health")
def health():
    return {"status": "healthy"}

@app.post("/generateFilteredImage")
async def generate_filtered_image(
    session_id: str = Form(...),
    slot_index: int = Form(..., ge=0, le=3),
    photo: UploadFile = File(...),
    frame: Optional[UploadFile] = File(None),
    x_api_key: Optional[str] = Header(None),
):
    """
    Prototype API:
      - Send one photo per request.
      - slot_index is 0, 1, 2, or 3 in capture order.
      - Optionally send a transparent PNG frame on the first request.
      - Returns a JPEG preview containing all photos received so far.
    """
    check_api_key(x_api_key)
    cleanup_sessions()

    if not session_id or len(session_id) > 128:
        raise HTTPException(status_code=400, detail="Invalid session_id")

    image = await read_image(photo, "Photo")
    uploaded_frame = None
    if frame is not None:
        raw_frame = await frame.read(MAX_UPLOAD_BYTES + 1)
        if len(raw_frame) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Frame is too large")
        try:
            uploaded_frame = Image.open(io.BytesIO(raw_frame)).convert("RGBA")
            uploaded_frame.load()
        except Exception:
            raise HTTPException(status_code=400, detail="Frame must be a valid PNG or image")

    session = SESSIONS.setdefault(session_id, {
        "photos": {},
        "frame": None,
        "updated_at": time.time(),
        "created_at": time.time()
    })

    if uploaded_frame is not None:
        session["frame"] = uploaded_frame

    session["photos"][slot_index] = image
    session["updated_at"] = time.time()

    result = render_preview(session)
    count = len(session["photos"])
    complete = count == 4

    headers = {
        "X-Photobooth-Session": session_id,
        "X-Photobooth-Photos-Received": str(count),
        "X-Photobooth-Complete": "true" if complete else "false",
        "Cache-Control": "no-store",
    }
    return Response(content=result, media_type="image/jpeg", headers=headers)

@app.delete("/sessions/{session_id}")
def delete_session(session_id: str, x_api_key: Optional[str] = Header(None)):
    check_api_key(x_api_key)
    existed = SESSIONS.pop(session_id, None) is not None
    return JSONResponse({"deleted": existed})

@app.post("/sessions")
def create_session(x_api_key: Optional[str] = Header(None)):
    check_api_key(x_api_key)
    cleanup_sessions()
    session_id = secrets.token_urlsafe(18)
    SESSIONS[session_id] = {
        "photos": {}, "frame": None,
        "created_at": time.time(), "updated_at": time.time()
    }
    return {"session_id": session_id, "slots": [0, 1, 2, 3]}
