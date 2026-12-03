from fastapi import FastAPI, HTTPException, Request, Form
from fastapi.responses import HTMLResponse, StreamingResponse
import io
import urllib.parse
import json
from pydantic import BaseModel
import yt_dlp
import os

app = FastAPI(title="YouTube Channel Scraper")

# Define request model
class ScrapeRequest(BaseModel):
    url: str

def format_duration(seconds):
    if seconds is None:
        return "N/A"
    try:
        seconds = int(seconds)
        h = seconds // 3600
        m = (seconds % 3600) // 60
        s = seconds % 60
        if h > 0:
            return f"{h}:{m:02d}:{s:02d}"
        else:
            return f"{m}:{s:02d}"
    except Exception:
        return "N/A"

@app.get("/", response_class=HTMLResponse)
async def read_root():
    template_path = os.path.join("templates", "index.html")
    if not os.path.exists(template_path):
        return HTMLResponse("<h1>Templates folder or index.html missing</h1>", status_code=404)
    with open(template_path, "r", encoding="utf-8") as f:
        html_content = f.read()
    return HTMLResponse(content=html_content)

@app.post("/api/scrape")
async def scrape_channel(request: ScrapeRequest):
    url = request.url.strip()
    if not url:
        raise HTTPException(status_code=400, detail="URL cannot be empty")
    
    # Basic validation for YouTube URL
    if "youtube.com" not in url and "youtu.be" not in url:
        raise HTTPException(status_code=400, detail="Please enter a valid YouTube URL (e.g. youtube.com/@channel)")
    
    ydl_opts = {
        'extract_flat': True,
        'skip_download': True,
        'quiet': True,
        'no_warnings': True,
    }
    
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            
            if not info:
                raise HTTPException(status_code=404, detail="No information could be retrieved from this URL")
            
            # Channel title - prefer channel/uploader over playlist title
            channel_name = (
                info.get('channel')
                or info.get('uploader')
                or info.get('title')
                or 'Unknown Channel'
            )
            channel_url = info.get('webpage_url', url)
            
            videos = []
            entries = info.get('entries', [])
            
            # If the URL is a direct video rather than a channel/playlist
            if not entries and (info.get('webpage_url_basename') == 'watch' or info.get('_type') == 'video'):
                entries = [info]
            
            for idx, entry in enumerate(entries, 1):
                video_id = entry.get('id')
                if not video_id:
                    continue
                
                # Title
                title = entry.get('title') or "Untitled Video"
                
                # Video URL
                video_url = entry.get('url')
                if not video_url or not video_url.startswith('http'):
                    video_url = f"https://www.youtube.com/watch?v={video_id}"
                
                # Duration
                duration_sec = entry.get('duration')
                duration_str = format_duration(duration_sec)
                
                # Thumbnail
                thumbnail = entry.get('thumbnail')
                if not thumbnail:
                    # Fallback thumbnail
                    thumbnail = f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg"
                
                videos.append({
                    "index": idx,
                    "id": video_id,
                    "title": title,
                    "url": video_url,
                    "duration_seconds": duration_sec,
                    "duration_string": duration_str,
                    "thumbnail": thumbnail,
                    "view_count": entry.get('view_count'),
                    "uploader": entry.get('uploader') or channel_name
                })
                
            return {
                "success": True,
                "channel_name": channel_name,
                "channel_url": channel_url,
                "total_count": len(videos),
                "videos": videos
            }
            
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error scraping channel: {str(e)}")

@app.post("/api/export-csv")
async def export_csv(videos: str = Form(...), channel_name: str = Form(...)):
    try:
        video_list = json.loads(videos)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid videos data")
        
    output = io.StringIO()
    output.write("\uFEFF") # UTF-8 BOM
    output.write("채널명,영상 링크,재생시간\n")
    
    for v in video_list:
        escaped_channel = channel_name.replace('"', '""')
        video_url = v.get('url', '')
        duration = v.get('duration_string', 'N/A')
        output.write(f"\"{escaped_channel}\",\"{video_url}\",\"{duration}\"\n")
        
    csv_data = output.getvalue()
    output.close()
    
    safe_channel_name = "".join(c for c in channel_name if c not in '\\/:*?"<>|')
    filename = f"{safe_channel_name} 영상 링크와 재생시간.csv"
    encoded_filename = urllib.parse.quote(filename)
    
    headers = {
        'Content-Disposition': f'attachment; filename*=UTF-8\'\'{encoded_filename}'
    }
    
    return StreamingResponse(
        io.BytesIO(csv_data.encode('utf-8')),
        media_type='text/csv;charset=utf-8',
        headers=headers
    )

@app.post("/api/export-json")
async def export_json(videos: str = Form(...), channel_name: str = Form(...)):
    try:
        video_list = json.loads(videos)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid videos data")
        
    json_data = json.dumps(video_list, indent=2, ensure_ascii=False)
    
    safe_channel_name = "".join(c for c in channel_name if c not in '\\/:*?"<>|')
    filename = f"{safe_channel_name} 영상 링크와 재생시간.json"
    encoded_filename = urllib.parse.quote(filename)
    
    headers = {
        'Content-Disposition': f'attachment; filename*=UTF-8\'\'{encoded_filename}'
    }
    
    return StreamingResponse(
        io.BytesIO(json_data.encode('utf-8')),
        media_type='application/json;charset=utf-8',
        headers=headers
    )

# ---------------------------------------------------------------------------
# Transcript extraction
# ---------------------------------------------------------------------------
import re
import html
import urllib.request
import urllib.error
from typing import List

MAX_TRANSCRIPT_VIDEOS = 20
MAX_SUBTITLE_BYTES = 5 * 1024 * 1024
SUBTITLE_TIMEOUT = 15
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
YT_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be", "www.youtu.be"}
SUBTITLE_HOST_SUFFIXES = (".youtube.com", ".googlevideo.com")
SUBTITLE_LANG_PRIORITY = ["ko", "en"]


class TranscriptRequest(BaseModel):
    videos: List[str]  # video IDs or YouTube URLs
    languages: List[str] = ["ko", "en"]


def extract_video_id(value):
    """Return an 11-char YouTube video ID from an ID or YouTube URL, else None."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if VIDEO_ID_RE.match(value):
        return value
    try:
        u = urllib.parse.urlparse(value)
    except Exception:
        return None
    if u.scheme not in ("http", "https") or u.username or u.password:
        return None
    host = (u.hostname or "").lower()
    if host not in YT_HOSTS:
        return None
    vid = None
    if host.endswith("youtu.be"):
        vid = u.path.strip("/").split("/")[0]
    elif u.path == "/watch":
        vid = (urllib.parse.parse_qs(u.query).get("v") or [None])[0]
    else:
        m = re.match(r"^/(?:shorts|embed|live|v)/([^/?#]+)", u.path)
        vid = m.group(1) if m else None
    return vid if vid and VIDEO_ID_RE.match(vid) else None


def _is_safe_subtitle_url(url):
    try:
        u = urllib.parse.urlparse(url)
    except Exception:
        return False
    host = (u.hostname or "").lower()
    return u.scheme == "https" and not u.username and any(
        host == s[1:] or host.endswith(s) for s in SUBTITLE_HOST_SUFFIXES
    )


class _NoUnsafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _is_safe_subtitle_url(newurl):
            raise urllib.error.URLError("Redirect to disallowed host")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _download_subtitle(url):
    if not _is_safe_subtitle_url(url):
        raise ValueError("Subtitle URL host not allowed")
    opener = urllib.request.build_opener(_NoUnsafeRedirect)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with opener.open(req, timeout=SUBTITLE_TIMEOUT) as resp:
        data = resp.read(MAX_SUBTITLE_BYTES + 1)
    if len(data) > MAX_SUBTITLE_BYTES:
        raise ValueError("Subtitle too large")
    return data.decode("utf-8", errors="replace")


def _clean_text(text):
    text = html.unescape(text).replace("\u200b", "")
    return re.sub(r"\s+", " ", text).strip()


def parse_json3(raw):
    data = json.loads(raw)
    lines = []
    for ev in data.get("events", []) if isinstance(data, dict) else []:
        segs = ev.get("segs") if isinstance(ev, dict) else None
        if not segs:
            continue
        line = _clean_text("".join(s.get("utf8", "") for s in segs if isinstance(s, dict)))
        if line and (not lines or lines[-1] != line):
            lines.append(line)
    return "\n".join(lines)


_VTT_TIME_RE = re.compile(r"^(?:\d+:)?\d{1,2}:\d{2}[.,]\d{3}\s*-->")
_TAG_RE = re.compile(r"<[^>]*>")


def parse_vtt(raw):
    lines = []
    in_cue = False
    skip_block = False
    for line in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        s = line.strip()
        if not s:
            in_cue = skip_block = False
            continue
        if s.startswith(("WEBVTT", "Kind:", "Language:")) and not in_cue:
            continue
        if s.startswith(("NOTE", "STYLE", "REGION")) and not in_cue:
            skip_block = True
            continue
        if skip_block:
            continue
        if _VTT_TIME_RE.match(s):
            in_cue = True
            continue
        if not in_cue:
            continue  # cue identifier
        text = _clean_text(_TAG_RE.sub("", s))
        if text and (not lines or lines[-1] != text):
            lines.append(text)
    return "\n".join(lines)


def _pick_track(info, languages):
    """Pick (url, ext, lang, kind). Per language priority: manual, then automatic."""
    for lang in languages:
        for kind, key in (("manual", "subtitles"), ("auto", "automatic_captions")):
            tracks = info.get(key) or {}
            cands = [k for k in tracks if k == lang or k.startswith(lang + "-")]
            cands.sort(key=lambda k: (k != lang, len(k)))
            for code in cands:
                formats = {f.get("ext"): f for f in tracks[code] if isinstance(f, dict) and f.get("url")}
                for ext in ("json3", "vtt"):
                    if ext in formats:
                        return formats[ext]["url"], ext, code, kind
    return None


def _fetch_info(video_id):
    opts = {"skip_download": True, "quiet": True, "no_warnings": True, "noplaylist": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        return ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)


def extract_transcript(video_id, languages=None):
    languages = languages or SUBTITLE_LANG_PRIORITY
    info = _fetch_info(video_id)
    if not info:
        raise ValueError("No video info")
    picked = _pick_track(info, languages)
    if not picked:
        raise LookupError("No Korean or English subtitles available")
    url, ext, lang, kind = picked
    raw = _download_subtitle(url)
    text = parse_json3(raw) if ext == "json3" else parse_vtt(raw)
    if not text:
        raise LookupError("Subtitle was empty")
    return {"title": info.get("title"), "language": lang, "source": kind, "format": ext, "text": text}


@app.post("/api/transcripts")
def get_transcripts(request: TranscriptRequest):
    """Request: {"videos": ["id or url", ...]} (max MAX_TRANSCRIPT_VIDEOS).
    Response: {"success", "total", "succeeded", "failed",
      "results": [{"input","id","success","title","language","source","format","text","error"}]}"""
    if not request.videos:
        raise HTTPException(status_code=400, detail="No videos selected")
    if len(request.videos) > MAX_TRANSCRIPT_VIDEOS:
        raise HTTPException(status_code=400, detail=f"Too many videos (max {MAX_TRANSCRIPT_VIDEOS})")
    langs = [l for l in request.languages if re.fullmatch(r"[A-Za-z]{2,3}", l)] or SUBTITLE_LANG_PRIORITY
    results, seen = [], set()
    for raw in request.videos:
        vid = extract_video_id(raw)
        item = {"input": raw, "id": vid, "success": False, "title": None, "language": None,
                "source": None, "format": None, "text": None, "error": None}
        if not vid:
            item["error"] = "Invalid YouTube video ID or URL"
        elif vid in seen:
            item["error"] = "Duplicate video"
        else:
            seen.add(vid)
            try:
                item.update(extract_transcript(vid, langs))
                item["success"] = True
            except LookupError as e:
                item["error"] = str(e)
            except Exception as e:
                item["error"] = f"Failed to extract transcript: {str(e)[:200]}"
        results.append(item)
    ok = sum(1 for r in results if r["success"])
    return {"success": True, "total": len(results), "succeeded": ok, "failed": len(results) - ok, "results": results}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=True)
