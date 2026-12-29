import asyncio, json, os, random, subprocess, time, xml.etree.ElementTree as ET
from pathlib import Path
import requests
import edge_tts

TOPIC = os.getenv("TOPIC") or "रोचक तथ्य"          # चैनल का विषय
COUNT = int(os.getenv("COUNT") or 1)               # कितने वीडियो
VOICE = "hi-IN-MadhurNeural"                       # महिला आवाज़: hi-IN-SwaraNeural
MODELS = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.8-flash"]
OUT = Path("output").resolve()
HISTORY = Path("history.txt")


def headlines():
    """Google News से ताज़ा सुर्खियाँ (आइडिया के लिए)।"""
    try:
        r = requests.get("https://news.google.com/rss/search",
                         params={"q": TOPIC, "hl": "hi", "gl": "IN", "ceid": "IN:hi"}, timeout=30)
        return [i.findtext("title") for i in ET.fromstring(r.content).iter("item")][:15]
    except Exception as e:
        print("News नहीं मिली:", e)
        return []


def gemini(prompt):
    key = os.environ["GEMINI_API_KEY"]
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json"}}
    for attempt in range(3):
        for model in MODELS:
            r = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                headers={"x-goog-api-key": key}, json=body, timeout=120)
            if r.ok:
                try:
                    data = json.loads(r.json()["candidates"][0]["content"]["parts"][0]["text"])
                    if data.get("scenes"):
                        return data
                except Exception as e:
                    print(model, "जवाब समझ नहीं आया:", e)
            else:
                print(model, r.status_code, r.text[:300])
        time.sleep(30)
    raise SystemExit("Gemini से स्क्रिप्ट नहीं बन पाई। ऊपर का error देखें।")


def make_script(done):
    return gemini(f"""तुम हिंदी YouTube Shorts के लेखक हो। विषय: {TOPIC}
ताज़ा सुर्खियाँ (सिर्फ़ आइडिया के लिए): {headlines()}
ये टॉपिक पहले बन चुके हैं, दोहराना मत: {done[-60:]}

40-50 सेकंड की एक मौलिक स्क्रिप्ट लिखो। पहली लाइन ध्यान खींचे।
सिर्फ़ पक्के तथ्य लिखो, कुछ मनगढ़ंत नहीं। 6 से 8 सीन, हर सीन में एक छोटा वाक्य।
सिर्फ़ JSON दो:
{{"title": "...", "description": "...", "tags": ["..."],
  "scenes": [{{"text": "हिंदी वाक्य", "search": "2-3 English words for stock video"}}]}}""")


def run(*cmd, cwd=None):
    subprocess.run(cmd, check=True, cwd=cwd)


def duration(path):
    return float(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)]))


def stock_video(query, path):
    """Pexels key हो तो असली footage, वरना False।"""
    key = os.getenv("PEXELS_API_KEY")
    if not key:
        return False
    try:
        r = requests.get("https://api.pexels.com/videos/search", headers={"Authorization": key},
                         params={"query": query, "orientation": "portrait", "per_page": 8}, timeout=30)
        video = random.choice(r.json()["videos"])
        files = [f for f in video["video_files"] if f.get("height")]
        best = min(files, key=lambda f: abs(f["height"] - 1920))
        path.write_bytes(requests.get(best["link"], timeout=120).content)
        return True
    except Exception as e:
        print("Footage नहीं मिली:", query, e)
        return False


async def speak(text, path):
    await edge_tts.Communicate(text, VOICE, rate="+8%").save(str(path))


def backup_speak(text, path):
    """Backup आवाज़ (Google Translate), जब edge-tts न चले।"""
    parts, line = [], ""
    for word in text.split():
        if line and len(line) + len(word) > 180:
            parts.append(line)
            line = ""
        line = f"{line} {word}".strip()
    parts.append(line)
    data = b""
    for part in parts:
        r = requests.get("https://translate.google.com/translate_tts",
                         params={"ie": "UTF-8", "client": "tw-ob", "tl": "hi", "q": part},
                         headers={"User-Agent": "Mozilla/5.0"}, timeout=60)
        r.raise_for_status()
        data += r.content
    raw = path.with_suffix(".raw.mp3")
    raw.write_bytes(data)
    run("ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), "-filter:a", "atempo=1.15", str(path))


def speak_all(texts, paths):
    """पूरे वीडियो में एक ही आवाज़ रहे।"""
    try:
        for text, path in zip(texts, paths):
            for attempt in range(3):
                try:
                    asyncio.run(speak(text, path))
                    break
                except Exception as e:
                    if attempt == 2:
                        raise
                    time.sleep(5)
    except Exception as e:
        print("edge-tts नहीं चला, backup आवाज़ इस्तेमाल हो रही है:", e)
        for text, path in zip(texts, paths):
            backup_speak(text, path)


def subtitle_file(text, seconds, path):
    end = f"0:00:{seconds:05.2f}"
    path.write_text(f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, Bold, BorderStyle, Outline, Alignment, MarginL, MarginR, MarginV
Style: S,Noto Sans Devanagari,78,&H00FFFFFF,&H00000000,1,1,6,2,80,80,480

[Events]
Format: Layer, Start, End, Style, Text
Dialogue: 0,0:00:00.00,{end},S,{text}
""", encoding="utf-8")


def make_video(script, folder):
    folder.mkdir(parents=True, exist_ok=True)
    work = folder / "work"
    work.mkdir(exist_ok=True)
    clips = []
    speak_all([s["text"] for s in script["scenes"]],
              [work / f"{n}.mp3" for n in range(len(script["scenes"]))])
    for n, scene in enumerate(script["scenes"]):
        audio, footage = work / f"{n}.mp3", work / f"{n}.src.mp4"
        seconds = duration(audio)
        subtitle_file(scene["text"].replace("\n", " "), seconds, work / f"{n}.ass")
        if stock_video(scene.get("search", TOPIC), footage):
            source = ["-stream_loop", "-1", "-i", footage.name]
        else:
            color = random.choice(["0x14213d", "0x3d1430", "0x0b3d2e", "0x2b2b52"])
            source = ["-f", "lavfi", "-i", f"color=c={color}:s=1080x1920"]
        run("ffmpeg", "-y", "-loglevel", "error", *source, "-i", audio.name,
            "-map", "0:v", "-map", "1:a",
            "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
                   f"fps=30,subtitles={n}.ass",
            "-t", f"{seconds:.2f}", "-c:v", "libx264", "-preset", "veryfast",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "44100", "-ac", "2",
            f"{n}.mp4", cwd=work)
        clips.append(f"file '{n}.mp4'")
    (work / "list.txt").write_text("\n".join(clips))
    run("ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
        "-i", "list.txt", "-c", "copy", str(folder / "video.mp4"), cwd=work)
    for f in work.iterdir():
        f.unlink()
    work.rmdir()


def main():
    done = HISTORY.read_text(encoding="utf-8").splitlines() if HISTORY.exists() else []
    for i in range(COUNT):
        script = make_script(done)
        folder = OUT / f"video-{i + 1}"
        make_video(script, folder)
        lines = "\n".join(s["text"] for s in script["scenes"])
        (folder / "details.txt").write_text(
            f"TITLE:\n{script['title']}\n\nDESCRIPTION:\n{script['description']}\n\n"
            f"TAGS:\n{', '.join(script['tags'])}\n\nSCRIPT (तथ्य जाँच लें):\n{lines}\n",
            encoding="utf-8")
        done.append(script["title"])
        HISTORY.write_text("\n".join(done), encoding="utf-8")
        print("तैयार:", script["title"])


if __name__ == "__main__":
    main()
