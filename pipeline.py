"""
Title -> Myanmar knowledge video pipeline.

  title (Myanmar or English)
    -> script   : OpenAI (if OPENAI_API_KEY) writes Myanmar scenes, otherwise
                  Wikipedia research + translation to Myanmar. A custom
                  Myanmar script can also be pasted in the web form.
    -> visuals  : Pexels stock video per scene (if PEXELS_API_KEY), otherwise
                  Wikimedia Commons images matched to the topic, animated
                  with a slow Ken Burns zoom.
    -> voice    : edge-tts Myanmar voices (Thiha / Nilar), with an automatic
                  gTTS (Google, lang=my) fallback if edge-tts is unreachable.
    -> render   : ffmpeg scene assembly + burned Myanmar subtitles + title
                  overlay -> MP4, plus .srt, script.txt and sources.txt.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import ssl
import subprocess
from dataclasses import dataclass
from pathlib import Path

import requests

VOICES = {"thiha": "my-MM-ThihaNeural", "nilar": "my-MM-NilarNeural"}
DIMS = {"9:16": (720, 1280), "16:9": (1280, 720), "1:1": (1080, 1080)}
UA = {"User-Agent": "KnowledgeMyanmarWeb/1.0 (educational video generator)"}


@dataclass
class Scene:
    narration: str                 # Myanmar text that is spoken + subtitled
    keyword: str = ""              # English visual search keyword
    visual: Path | None = None     # image or stock-video file
    is_video: bool = False
    audio: Path | None = None
    duration: float = 0.0
    start: float = 0.0


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def run(cmd: list[str], cwd: Path | None = None) -> None:
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "")[-1500:]
        raise RuntimeError(f"Command failed: {' '.join(cmd[:3])} ...\n{tail}")


def probe_duration(path: Path) -> float:
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "json", str(path)], text=True)
    return float(json.loads(out)["format"]["duration"])


def srt_time(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def has_myanmar(text: str) -> bool:
    return any("\u1000" <= ch <= "\u109f" for ch in text)



def _mymemory(text: str, source: str, target: str) -> str:
    src = "en" if source == "auto" else source
    resp = requests.get(
        "https://api.mymemory.translated.net/get",
        params={"q": text[:450], "langpair": f"{src}|{target}"},
        headers=UA, timeout=30)
    resp.raise_for_status()
    data = resp.json()
    translated = (data.get("responseData") or {}).get("translatedText", "")
    if str(data.get("responseStatus")) != "200" or "MYMEMORY WARNING" in translated:
        raise RuntimeError("MyMemory quota unavailable")
    return translated


def translate(texts: list[str], source: str, target: str,
              strict: bool = False) -> list[str]:
    """Translate a list of texts. In strict mode a failure raises instead of
    silently returning the untranslated source (which would produce an
    English script in a Myanmar video)."""
    import time

    from deep_translator import GoogleTranslator

    translator = GoogleTranslator(source=source, target=target)

    def google(text: str) -> str:
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                result = translator.translate(text)
                if target == "my" and not has_myanmar(result or ""):
                    raise RuntimeError("translation returned no Myanmar text")
                return result
            except Exception as exc:
                last_exc = exc
                time.sleep(2 + attempt * 3)
        raise RuntimeError(str(last_exc))

    def call(text: str) -> str:
        try:
            return google(text)
        except Exception:
            if strict:
                return _mymemory(text, source, target)
            raise

    sep = chr(10) + "@@@" + chr(10)
    out: list[str] = []
    chunk: list[str] = []
    chunk_len = 0

    def flush(batch: list[str]) -> None:
        if not batch:
            return
        try:
            parts = [p.strip() for p in call(sep.join(batch)).split("@@@")]
            if len(parts) != len(batch):
                raise ValueError("split mismatch")
            out.extend(parts)
        except Exception:
            for item in batch:
                try:
                    out.append(call(item) or item)
                except Exception:
                    if strict:
                        raise RuntimeError(
                            "ဘာသာပြန် service က အခုလောလောဆယ် အလုပ်မလုပ်ပါ "
                            "(rate limit ဖြစ်နိုင်ပါတယ်)။ ခဏနေမှ ပြန်စမ်းပါ၊ "
                            "OPENAI_API_KEY ထည့်ပါ၊ သို့မဟုတ် မြန်မာ script "
                            "ကိုယ်တိုင် ထည့်ပေးပါ။")
                    out.append(item)

    for text in texts:
        if chunk_len + len(text) > 1400 and chunk:
            flush(chunk)
            chunk, chunk_len = [], 0
        chunk.append(text)
        chunk_len += len(text) + len(sep)
    flush(chunk)
    return out


def english_title(title: str) -> str:
    """Best English search phrase for a Myanmar / mixed / English title.
    Mixed titles like "Black Hole ဆိုတာ ဘာလဲ" keep their English words;
    pure Myanmar titles are translated."""
    latin = " ".join(re.findall(r"[A-Za-z][A-Za-z0-9'\-]*", title)).strip()
    if len(latin) >= 3:
        return latin
    if has_myanmar(title):
        translated = translate([title], "auto", "en")[0]
        translated = re.sub(
            r"^(what is|what are|why|how|the story of|about)\s+", "",
            translated.strip().rstrip("?"), flags=re.I)
        return translated or title
    return title


# --------------------------------------------------------------------------- #
# step 1: script
# --------------------------------------------------------------------------- #

def wiki_page(title: str, lang: str) -> tuple[str, str, str] | None:
    """Fetch one Wikipedia page extract by exact title."""
    resp = requests.get(
        f"https://{lang}.wikipedia.org/w/api.php",
        params={"action": "query", "titles": title, "prop": "extracts",
                "explaintext": 1, "exsectionformat": "plain",
                "redirects": 1, "format": "json"},
        headers=UA, timeout=30)
    resp.raise_for_status()
    pages = resp.json().get("query", {}).get("pages", {})
    for page in pages.values():
        extract = (page.get("extract") or "").strip()
        if "missing" in page or len(extract) < 300:
            continue
        if "may refer to" in extract[:200]:
            continue
        url = f"https://{lang}.wikipedia.org/wiki/" + page["title"].replace(" ", "_")
        return page["title"], extract, url
    return None


def wiki_extract(query: str, lang: str) -> tuple[str, str, str] | None:
    """Return (page_title, extract, url) for the best Wikipedia match."""
    exact = wiki_page(query, lang)
    if exact and len(exact[1]) > 500:
        return exact
    resp = requests.get(
        f"https://{lang}.wikipedia.org/w/api.php",
        params={"action": "query", "list": "search", "srsearch": query,
                "srlimit": 5, "format": "json"},
        headers=UA, timeout=30)
    resp.raise_for_status()
    results = resp.json().get("query", {}).get("search", [])
    results.sort(key=lambda r: r["title"].lower() != query.lower())
    for result in results:
        page = wiki_page(result["title"], lang)
        if page and len(page[1]) > 500:
            return page
    return exact


def wiki_myanmar_version(en_title: str) -> tuple[str, str, str] | None:
    """The Myanmar Wikipedia version of an English page, via langlinks.
    Using it avoids machine translation entirely when it exists."""
    resp = requests.get(
        "https://en.wikipedia.org/w/api.php",
        params={"action": "query", "titles": en_title, "prop": "langlinks",
                "lllang": "my", "format": "json"},
        headers=UA, timeout=30)
    resp.raise_for_status()
    pages = resp.json().get("query", {}).get("pages", {})
    for page in pages.values():
        for link in page.get("langlinks", []):
            my_page = wiki_page(link["*"], "my")
            if my_page and len(my_page[1]) >= 600:
                return my_page
    return None


def clean_extract(extract: str) -> str:
    lines = []
    for line in extract.splitlines():
        line = line.strip()
        if not line or line.endswith("==") or line.startswith("=="):
            continue
        if line.lower() in {"see also", "references", "external links",
                            "further reading", "notes"}:
            break
        lines.append(line)
    text = " ".join(lines)
    text = re.sub(r"\[\d+\]", "", text)
    text = re.sub(r"\s+", " ", text)
    return text


def split_sentences(text: str, english: bool) -> list[str]:
    if english:
        parts = re.split(r"(?<=[.!?])\s+(?=[A-Z\"'])", text)
    else:
        parts = re.split(r"(?<=[။.!?])\s*", text)
    return [p.strip() for p in parts if len(p.strip()) >= 25]


def group_scenes(sentences: list[str], max_chars: int) -> list[str]:
    scenes, current = [], ""
    for sentence in sentences:
        if current and len(current) + len(sentence) > max_chars:
            scenes.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        scenes.append(current)
    return scenes


def script_from_wikipedia(title: str, title_en: str, minutes: float,
                          style: str, sources: list[str]) -> list[Scene]:
    target_seconds = minutes * 60
    found = None
    lang = "en"
    if has_myanmar(title):
        found = wiki_extract(title, "my")
        lang = "my" if found else "en"
    if not found:
        en_found = wiki_extract(title_en, "en")
        if not en_found and len(title_en.split()) > 2:
            en_found = wiki_extract(" ".join(title_en.split()[:3]), "en")
        if en_found:
            my_found = wiki_myanmar_version(en_found[0])
            if my_found:
                found, lang = my_found, "my"
            else:
                found, lang = en_found, "en"
    if not found:
        raise RuntimeError(
            f"“{title}” အကြောင်း Wikipedia မှာ မတွေ့ပါ။ "
            "ခေါင်းစဉ်ကို English လို ရေးကြည့်ပါ သို့မဟုတ် script ကိုယ်တိုင် ထည့်ပါ။")
    page_title, extract, url = found
    sources.append(f"Wikipedia ({lang}): {page_title} — {url}")
    text = clean_extract(extract)

    if lang == "my":
        sentences = split_sentences(text, english=False)
        # ~10 Myanmar chars per spoken second
        budget, picked, total = target_seconds * 10, [], 0
        for s in sentences:
            if total > budget:
                break
            picked.append(s)
            total += len(s)
        scene_texts = group_scenes(picked, max_chars=130)
    else:
        sentences = [s for s in split_sentences(text, english=True)
                     if len(s) <= 340]
        # English chars needed so the Myanmar translation fills the time
        budget, picked, total = target_seconds * 15, [], 0
        for s in sentences:
            if total > budget:
                break
            picked.append(s)
            total += len(s)
        english_scenes = group_scenes(picked, max_chars=200)
        scene_texts = translate(english_scenes, "en", "my", strict=True)

    if style == "fun":
        intro = f"ဒီနေ့တော့ {title} အကြောင်း မသိသေးတဲ့ စိတ်ဝင်စားစရာ အချက်တွေကို ကြည့်ရအောင်။"
    elif style == "story":
        intro = f"ဒီနေ့ ဇာတ်လမ်းကတော့ {title} အကြောင်းပဲ ဖြစ်ပါတယ်။ သေချာ နားထောင်ကြည့်ပါ။"
    else:
        intro = f"ဒီနေ့တော့ {title} အကြောင်း အသိပညာတွေကို လေ့လာကြည့်ရအောင်။"
    outro = ("ဒီအကြောင်းအရာက အသုံးဝင်ခဲ့ရင် နောက်ထပ် အသိပညာ video တွေ "
             "ကြည့်ရအောင် follow လုပ်ထားပါ။")
    scenes = [Scene(intro, title_en)]
    scenes += [Scene(t, title_en) for t in scene_texts if t.strip()]
    scenes.append(Scene(outro, title_en))
    return scenes


def script_from_openai(title: str, minutes: float, style: str) -> list[Scene]:
    api_key = os.environ["OPENAI_API_KEY"].strip()
    model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
    style_my = {"documentary": "documentary narration",
                "fun": "fun, surprising facts with a strong hook",
                "story": "storytelling with suspense"}.get(style, "documentary")
    resp = requests.post(
        "https://api.openai.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key}",
                 "Content-Type": "application/json"},
        json={
            "model": model, "temperature": 0.7,
            "messages": [
                {"role": "system", "content":
                 "You write Myanmar (Burmese) knowledge-video scripts. "
                 "Reply with ONLY a JSON array of objects: "
                 '[{"narration": "Myanmar spoken text for one scene", '
                 '"keyword": "English stock-visual search keyword"}]. '
                 "Each narration is 1-2 natural spoken Myanmar sentences. "
                 "Start with a hook, end with a follow call-to-action. "
                 "Only state well-established facts."},
                {"role": "user", "content":
                 f"Topic title: {title}\nStyle: {style_my}\n"
                 f"Target length: about {minutes} minute(s) of speech "
                 f"(roughly {int(minutes * 600)} Myanmar characters total)."},
            ],
        }, timeout=300)
    resp.raise_for_status()
    content = resp.json()["choices"][0]["message"]["content"].strip()
    content = re.sub(r"^```(?:json)?|```$", "", content, flags=re.M).strip()
    items = json.loads(content)
    scenes = [Scene(str(i["narration"]).strip(), str(i.get("keyword", title)))
              for i in items if str(i.get("narration", "")).strip()]
    if not scenes:
        raise RuntimeError("AI script generation returned no scenes.")
    return scenes


def script_from_custom(custom: str, title_en: str) -> list[Scene]:
    sentences = split_sentences(custom.replace("\n", " "), english=False)
    if not sentences:
        sentences = [ln.strip() for ln in custom.splitlines() if ln.strip()]
    return [Scene(t, title_en) for t in group_scenes(sentences, max_chars=130)]


# --------------------------------------------------------------------------- #
# step 2: matching visuals
# --------------------------------------------------------------------------- #
def commons_images(keyword: str, count: int, workdir: Path,
                   sources: list[str]) -> list[Path]:
    import time

    pages = {}
    for attempt in range(3):
        resp = requests.get(
            "https://commons.wikimedia.org/w/api.php",
            params={
                "action": "query", "generator": "search",
                "gsrsearch": f"{keyword} filetype:bitmap", "gsrnamespace": 6,
                "gsrlimit": count * 2, "prop": "imageinfo",
                "iiprop": "url|size|mime", "iiurlwidth": 1280, "format": "json",
            }, headers=UA, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        if "error" not in data:
            pages = data.get("query", {}).get("pages", {})
            break
        time.sleep(3 + attempt * 4)
    pages = sorted(pages.values(),
                   key=lambda p: p.get("index", 99))
    saved: list[Path] = []
    img_dir = workdir / "images"
    img_dir.mkdir(exist_ok=True)
    for page in pages:
        if len(saved) >= count:
            break
        info = (page.get("imageinfo") or [{}])[0]
        if info.get("mime") not in {"image/jpeg", "image/png"}:
            continue
        if info.get("width", 0) < 700:
            continue
        url = info.get("thumburl") or info.get("url")
        if not url:
            continue
        try:
            data = requests.get(url, headers=UA, timeout=60).content
        except requests.RequestException:
            continue
        if len(data) < 15_000:
            continue
        path = img_dir / f"img_{len(saved):02d}_{abs(hash(url)) % 99999}.jpg"
        path.write_bytes(data)
        saved.append(path)
        sources.append(
            "Image: https://commons.wikimedia.org/wiki/"
            + page["title"].replace(" ", "_"))
    return saved



def wikipedia_images(title_en: str, count: int, workdir: Path,
                     sources: list[str]) -> list[Path]:
    """Images used in the English Wikipedia article itself."""
    try:
        resp = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={"action": "query", "titles": title_en, "prop": "images",
                    "imlimit": 40, "redirects": 1, "format": "json"},
            headers=UA, timeout=30)
        resp.raise_for_status()
        pages = resp.json().get("query", {}).get("pages", {})
        file_titles = []
        for page in pages.values():
            for image in page.get("images", []):
                name = image["title"]
                if name.lower().endswith((".jpg", ".jpeg", ".png")) and not any(
                        skip in name.lower() for skip in
                        ("icon", "logo", "symbol", "commons-logo", "wikidata")):
                    file_titles.append(name)
        if not file_titles:
            return []
        resp = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={"action": "query", "titles": "|".join(file_titles[:25]),
                    "prop": "imageinfo", "iiprop": "url|size|mime",
                    "iiurlwidth": 1280, "format": "json"},
            headers=UA, timeout=30)
        resp.raise_for_status()
        info_pages = resp.json().get("query", {}).get("pages", {})
    except requests.RequestException:
        return []
    img_dir = workdir / "images"
    img_dir.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []
    for page in info_pages.values():
        if len(saved) >= count:
            break
        info = (page.get("imageinfo") or [{}])[0]
        if info.get("mime") not in {"image/jpeg", "image/png"}:
            continue
        if info.get("width", 0) < 600:
            continue
        url = info.get("thumburl") or info.get("url")
        if not url:
            continue
        try:
            data = requests.get(url, headers=UA, timeout=60).content
        except requests.RequestException:
            continue
        if len(data) < 15_000:
            continue
        path = img_dir / f"wiki_{len(saved):02d}_{abs(hash(url)) % 99999}.jpg"
        path.write_bytes(data)
        saved.append(path)
        sources.append("Image: https://en.wikipedia.org/wiki/"
                       + title_en.replace(" ", "_"))
    return saved


def pexels_video(keyword: str, ratio: str, workdir: Path,
                 sources: list[str]) -> Path | None:
    api_key = os.environ.get("PEXELS_API_KEY", "").strip()
    if not api_key:
        return None
    orientation = {"9:16": "portrait", "16:9": "landscape",
                   "1:1": "square"}.get(ratio, "landscape")
    resp = requests.get(
        "https://api.pexels.com/videos/search",
        params={"query": keyword, "per_page": 3, "orientation": orientation},
        headers={"Authorization": api_key}, timeout=30)
    if resp.status_code != 200:
        return None
    for video in resp.json().get("videos", []):
        files = [f for f in video.get("video_files", [])
                 if f.get("file_type") == "video/mp4" and f.get("width", 9999) <= 1280]
        if not files:
            continue
        files.sort(key=lambda f: -f.get("width", 0))
        path = workdir / f"stock_{abs(hash(keyword)) % 99999}.mp4"
        try:
            path.write_bytes(requests.get(files[0]["link"], timeout=120).content)
        except requests.RequestException:
            return None
        sources.append(f"Stock video: {video.get('url', 'Pexels')}")
        return path
    return None


def fallback_image(workdir: Path) -> Path:
    path = workdir / "fallback.png"
    run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
         "-i", "gradients=s=1280x1280:c0=0x1b2a4a:c1=0x0d0f14:x0=0:y0=0:x1=1280:y1=1280",
         "-frames:v", "1", str(path)])
    return path


def assign_visuals(scenes: list[Scene], title_en: str, ratio: str,
                   workdir: Path, sources: list[str]) -> None:
    pool = commons_images(title_en, count=max(8, len(scenes)), workdir=workdir,
                          sources=sources)
    if not pool:
        pool = wikipedia_images(title_en, count=max(8, len(scenes)),
                                workdir=workdir, sources=sources)
    keyword_cache: dict[str, list[Path]] = {}
    for i, scene in enumerate(scenes):
        stock = pexels_video(scene.keyword or title_en, ratio, workdir, sources)
        if stock:
            scene.visual, scene.is_video = stock, True
            continue
        if scene.keyword and scene.keyword.lower() != title_en.lower():
            if scene.keyword not in keyword_cache:
                keyword_cache[scene.keyword] = commons_images(
                    scene.keyword, count=2, workdir=workdir, sources=sources)
            specific = keyword_cache[scene.keyword]
            if specific:
                scene.visual = specific[i % len(specific)]
                continue
        if pool:
            scene.visual = pool[i % len(pool)]
    for scene in scenes:
        if scene.visual is None:
            scene.visual = fallback_image(workdir)


# --------------------------------------------------------------------------- #
# step 3: Myanmar voice
# --------------------------------------------------------------------------- #
async def _edge_tts(text: str, voice: str, rate: str, out: Path) -> None:
    import edge_tts
    import edge_tts.communicate as communicate_module

    # Behind a TLS-inspecting proxy, point edge-tts at the system CA bundle.
    ca_file = os.environ.get("SSL_CERT_FILE")
    if ca_file and Path(ca_file).exists():
        ctx = ssl.create_default_context()
        ctx.load_verify_locations(cafile=ca_file)
        communicate_module.SSL_CTX = ctx
    proxy = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")
    communicate = edge_tts.Communicate(text, voice, rate=rate, proxy=proxy)
    await communicate.save(str(out))


def tts_scene(text: str, voice_key: str, speed: float, out: Path) -> str:
    """Return which provider actually produced the audio."""
    voice = VOICES.get(voice_key, VOICES["thiha"])
    rate = f"{int(round((speed - 1.0) * 100)):+d}%"
    try:
        asyncio.run(_edge_tts(text, voice, rate, out))
        if out.exists() and out.stat().st_size > 2000:
            return f"edge-tts ({voice})"
        raise RuntimeError("edge-tts produced no audio")
    except Exception:
        from gtts import gTTS

        gTTS(text, lang="my").save(str(out))
        return "gTTS fallback (Google Myanmar voice)"


# --------------------------------------------------------------------------- #
# step 4: render
# --------------------------------------------------------------------------- #
def render_scene(scene: Scene, index: int, ratio: str, workdir: Path) -> Path:
    width, height = DIMS.get(ratio, DIMS["9:16"])
    audio_dur = probe_duration(scene.audio)
    scene.duration = audio_dur + 0.35
    frames = int(scene.duration * 30)
    out = workdir / f"scene_{index:03d}.mp4"

    if scene.is_video:
        vf = (f"scale={width}:{height}:force_original_aspect_ratio=increase,"
              f"crop={width}:{height},fps=30,format=yuv420p")
        run(["ffmpeg", "-y", "-v", "error", "-stream_loop", "-1",
             "-i", str(scene.visual), "-i", str(scene.audio),
             "-filter_complex",
             f"[0:v]{vf}[v];[1:a]apad,atrim=0:{scene.duration:.3f}[a]",
             "-map", "[v]", "-map", "[a]", "-t", f"{scene.duration:.3f}",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
             "-c:a", "aac", "-b:a", "160k", "-ar", "44100", str(out)])
    else:
        zoom_in = index % 2 == 0
        zoom = ("min(zoom+0.0012,1.15)" if zoom_in
                else "if(eq(on,1),1.15,max(zoom-0.0012,1.0))")
        vf = (f"scale={width * 2}:{height * 2}:force_original_aspect_ratio=increase,"
              f"crop={width * 2}:{height * 2},"
              f"zoompan=z='{zoom}':d={frames}:"
              f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
              f"s={width}x{height}:fps=30,format=yuv420p")
        run(["ffmpeg", "-y", "-v", "error", "-loop", "1",
             "-i", str(scene.visual), "-i", str(scene.audio),
             "-filter_complex",
             f"[0:v]{vf}[v];[1:a]apad,atrim=0:{scene.duration:.3f}[a]",
             "-map", "[v]", "-map", "[a]", "-t", f"{scene.duration:.3f}",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
             "-c:a", "aac", "-b:a", "160k", "-ar", "44100", str(out)])
    return out


def wrap_title(title: str, width: int) -> str:
    max_chars = 16 if width <= 720 else 30
    words, lines, current = title.split(), [], ""
    for word in words:
        if current and len(current) + len(word) + 1 > max_chars:
            lines.append(current)
            current = word
        else:
            current = f"{current} {word}".strip()
    if current:
        lines.append(current)
    return "\n".join(lines[:3])


def run_job(job_dir: Path, title: str, options: dict, progress) -> dict:
    job_dir.mkdir(parents=True, exist_ok=True)
    minutes = float(options.get("minutes", 1))
    ratio = options.get("ratio", "9:16")
    sources: list[str] = []

    progress(5, "ခေါင်းစဉ်ကို ပြင်ဆင်နေပါတယ်…")
    title_en = english_title(title)

    custom = (options.get("custom_script") or "").strip()
    if custom:
        progress(15, "ပေးထားတဲ့ script ကို scene ခွဲနေပါတယ်…")
        scenes = script_from_custom(custom, title_en)
        sources.append("Script: supplied by user")
    elif os.environ.get("OPENAI_API_KEY", "").strip():
        progress(15, "AI နဲ့ မြန်မာ script ရေးနေပါတယ်…")
        scenes = script_from_openai(title, minutes, options.get("style", "documentary"))
        sources.append("Script: OpenAI")
    else:
        progress(15, "အကြောင်းအရာကို ရှာဖွေပြီး မြန်မာ script ရေးနေပါတယ်…")
        scenes = script_from_wikipedia(
            title, title_en, minutes, options.get("style", "documentary"), sources)

    progress(35, f"အကြောင်းအရာနဲ့ လိုက်မယ့် ပုံ/video ရှာနေပါတယ် ({len(scenes)} scene)…")
    assign_visuals(scenes, title_en, ratio, job_dir, sources)

    progress(55, "မြန်မာအသံ ထုတ်နေပါတယ်…")
    voice_provider = ""
    audio_dir = job_dir / "audio"
    audio_dir.mkdir(exist_ok=True)
    for i, scene in enumerate(scenes):
        scene.audio = audio_dir / f"scene_{i:03d}.mp3"
        voice_provider = tts_scene(
            scene.narration, options.get("voice", "thiha"),
            float(options.get("speed", 1.0)), scene.audio)
    sources.append(f"Voice: {voice_provider}")

    progress(75, "Scene တွေ ဆက်ပြီး video တည်ဆောက်နေပါတယ်…")
    scene_files = [render_scene(scene, i, ratio, job_dir)
                   for i, scene in enumerate(scenes)]
    cursor = 0.0
    for scene in scenes:
        scene.start = cursor
        cursor += scene.duration
    total = cursor

    concat_list = job_dir / "concat.txt"
    concat_list.write_text(
        "".join(f"file '{f.name}'\n" for f in scene_files), encoding="utf-8")
    base = job_dir / "base.mp4"
    run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
         "-i", str(concat_list), "-c", "copy", str(base)])

    progress(88, "မြန်မာ subtitle နဲ့ ခေါင်းစဉ် ထည့်နေပါတယ်…")
    srt = job_dir / "myanmar.srt"
    srt.write_text("\n".join(
        f"{i}\n{srt_time(s.start)} --> {srt_time(s.start + s.duration - 0.2)}\n"
        f"{s.narration}\n" for i, s in enumerate(scenes, 1)), encoding="utf-8")
    (job_dir / "script.txt").write_text(
        f"{title}\n\n" + "\n\n".join(s.narration for s in scenes),
        encoding="utf-8")
    (job_dir / "sources.txt").write_text("\n".join(sources), encoding="utf-8")

    width, height = DIMS.get(ratio, DIMS["9:16"])
    # Title as an ASS subtitle: libass/fontconfig falls back to a Latin font
    # for English words inside a Myanmar title (drawtext cannot).
    title_lines = wrap_title(title, width).replace(chr(10), r"\N")
    font_size = 50 if width <= 720 else 58
    (job_dir / "title.ass").write_text(
        "[Script Info]\nScriptType: v4.00+\n"
        f"PlayResX: {width}\nPlayResY: {height}\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, "
        "BackColour, Bold, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV\n"
        f"Style: Title,Noto Sans Myanmar,{font_size},&H00FFFFFF,&H00000000,"
        "&H99000000,-1,3,14,0,8,30,30,56\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Text\n"
        f"Dialogue: 0,0:00:00.00,0:00:04.00,Title,{title_lines}\n",
        encoding="utf-8")
    vf_parts = ["subtitles=title.ass"]
    if options.get("burn_subtitle", True):
        style = ("FontName=Noto Sans Myanmar,"
                 f"FontSize={int(options.get('subtitle_size', 20))},"
                 "PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
                 "BorderStyle=1,Outline=2,Shadow=1,Alignment=2,MarginV=42")
        vf_parts.append(f"subtitles=myanmar.srt:force_style='{style}'")

    out = job_dir / "knowledge-video.mp4"
    run(["ffmpeg", "-y", "-v", "error", "-i", "base.mp4",
         "-vf", ",".join(vf_parts),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
         "-c:a", "copy", "-movflags", "+faststart", "knowledge-video.mp4"],
        cwd=job_dir)

    progress(100, "ပြီးပါပြီ။")
    return {
        "video": out.name, "srt": srt.name, "script": "script.txt",
        "sources": "sources.txt", "scenes": len(scenes),
        "duration": round(total, 1), "voice_provider": voice_provider,
    }
