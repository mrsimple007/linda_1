"""Speech output. ElevenLabs (online; switched by ELEVENLABS=on/off in .env, needs ELEVENLABS_API_KEY)
falls back to edge-tts (free), edge-tts (online, has ru/uz/en voices) falls back to macOS `say`.
Sentences are synthesized ahead of playback so speech flows without gaps."""
import asyncio, concurrent.futures, hashlib, os, pathlib, queue, re, shutil, subprocess, tempfile, threading, time
from linda.util import online

CACHE = pathlib.Path.home() / "Library" / "Caches" / "linda_tts"     # short phrases: synthesized once, then instant
CACHE_MAX_CHARS = 80
ELEVEN_URL = "https://api.elevenlabs.io/v1/text-to-speech/{}?output_format=mp3_44100_128"
_eleven_off_until = 0.0          # after a quota/key error ElevenLabs is skipped for a while (edge-tts speaks)
_eleven_slots = threading.Semaphore(2)   # free plan: 2 requests at a time; a 3rd gets 429
SENTENCE = re.compile(r"(?<=[.!?…])\s+(?=\S)")


def sentences(text, group=300):
    """First sentence alone (sound starts sooner), the rest grouped up to `group` chars (fewer edge-tts calls)."""
    parts = [p.strip() for p in SENTENCE.split(text) if p.strip()]
    if not parts:
        return [text]
    out = [parts[0]]
    for p in parts[1:]:
        if len(out) > 1 and len(out[-1]) + len(p) < group:
            out[-1] += " " + p
        else:
            out.append(p)
    return out


UZ_WORDS = re.compile(
    r"\b\w*[og]'\w*|\b(men|siz|sen|biz|nima|nega|qanday|qachon|qayer\w*|kim|necha\w*|yaxshi|salom|rahmat|"
    r"bugun\w*|ertaga|kecha|kerak|bilan|uchun|emas|yo'?q|ha|va|lekin|endi|hozir|vazifa\w*|reja\w*|"
    r"ber\w*|qil\w*|ayt\w*|ko'?rsat\w*|yoz\w*|eslat\w*|ochib|yop\w*|kun\w*|soat\w*|oy\w*|yil\w*|"
    r"tug'?il\w*|do'?st\w*|aka\w*|uka\w*|opa\w*|ona\w*|ota\w*)\b")
EN_WORDS = re.compile(r"\b(the|and|what|is|are|my|me|you|to|for|of|in|on|with|please|can|how|when|who)\b")


def detect_lang(text, hint="en"):
    letters = [c for c in text if c.isalpha()]
    if letters and sum("\u0400" <= c <= "\u04ff" for c in letters) / len(letters) > 0.3:
        return "ru"
    t = text.lower().replace("ʻ", "'").replace("’", "'").replace("‘", "'")
    if UZ_WORDS.search(t):
        return "uz"
    if hint == "uz" and not EN_WORDS.search(t):          # Latin, no English words, last turn was Uzbek
        return "uz"
    return "en"

def eleven_on():
    """The .env switch: ELEVENLABS=on -> ElevenLabs voices, anything else -> free edge-tts."""
    return (os.environ.get("ELEVENLABS", "off").strip().lower() in ("on", "1", "true", "yes")
            and bool(os.environ.get("ELEVENLABS_API_KEY")))


def eleven_voice(cfg, lang):
    """ElevenLabs voice id for this language, or None when ElevenLabs should not speak it."""
    if cfg.get("engine") not in ("edge", "elevenlabs") or not eleven_on():
        return None
    if time.time() < _eleven_off_until:
        return None
    return (cfg.get("voices", {}).get(lang) or {}).get("eleven") or None


def eleven_synth(cfg, text, lang):
    """-> mp3 bytes, or None (no key / no voice for this language / quota used up / error): caller uses edge-tts."""
    global _eleven_off_until
    vid = eleven_voice(cfg, lang)
    if not vid:
        return None
    import requests
    e = cfg.get("elevenlabs") or {}
    model = (cfg.get("voices", {}).get(lang) or {}).get("eleven_model") or e.get("model", "eleven_flash_v2_5")
    body = {"text": text, "model_id": model,
            "voice_settings": {"stability": e.get("stability", 0.5), "similarity_boost": e.get("similarity", 0.75),
                               "speed": e.get("speed", 1.0)}}
    if "v2_5" in model:                       # only the v2.5 models accept a forced language
        body["language_code"] = lang
    for attempt in (1, 2):
        try:
            with _eleven_slots:
                r = requests.post(ELEVEN_URL.format(vid), json=body, timeout=e.get("timeout_s", 15),
                                  headers={"xi-api-key": os.environ["ELEVENLABS_API_KEY"], "accept": "audio/mpeg"})
        except Exception as ex:
            print("[tts] elevenlabs unreachable, edge-tts instead:", ex)
            return None
        if r.status_code == 429 and "concurrent" in r.text and attempt == 1:
            time.sleep(0.5)                   # someone else (another Linda process) holds a slot
            continue
        break
    if r.status_code == 429 and "concurrent" in r.text:
        print("[tts] elevenlabs busy, edge-tts for this sentence")
        return None
    if r.status_code == 200 and r.content:
        return r.content
    pause = 60 if r.status_code == 429 else 3600 if r.status_code in (401, 402, 403) or "quota" in r.text else 0
    _eleven_off_until = time.time() + pause
    print(f"[tts] elevenlabs {r.status_code} ({r.text[:120]}), edge-tts instead"
          + (f" for {pause // 60} min" if pause else ""))
    return None


class Speaker:
    def __init__(self, cfg):
        self.cfg = cfg
        self.play_q = queue.Queue()
        self.pending, self.quiet_until, self.proc, self.n, self.gen = 0, 0.0, None, 0, 0
        self.lock = threading.Lock()
        self.tmp = tempfile.mkdtemp(prefix="linda_tts_")
        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=3)   # all pieces of a reply at once
        try:
            CACHE.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        threading.Thread(target=self._play_loop, daemon=True).start()

    def say(self, text, lang="en"):
        text = text.translate({0x202f: " ", 0xa0: " ", 0x2009: " ", 0x2010: "-", 0x2011: "-", 0x2212: "-"}).strip()
        if not text:
            return
        lang = detect_lang(text, lang)
        voice = self.cfg["voices"][lang]
        for part in sentences(text):         # synthesized in parallel, played in order
            with self.lock:
                self.pending += 1
                gen = self.gen
                self.n += 1
                n = self.n
            fut = self.pool.submit(self._synth, part, voice, gen, n, lang)
            self.play_q.put((part, voice, fut, gen))

    async def _edge(self, text, voice, path):
        import edge_tts
        await edge_tts.Communicate(text, voice, rate=self.cfg["edge_rate"]).save(path)

    @staticmethod
    def _rm(path):
        if path and os.path.exists(path):
            os.remove(path)

    def _cached(self, text, voice):
        if len(text) > CACHE_MAX_CHARS:
            return None
        rate = self.cfg.get("elevenlabs", {}) if voice.startswith("eleven:") else self.cfg["edge_rate"]
        key = hashlib.sha1(f"{voice}|{rate}|{text}".encode()).hexdigest()
        return CACHE / f"{key}.mp3"

    def _synth(self, text, voice, gen, n, lang="en"):
        """-> mp3 path, or None for macOS `say`."""
        if self.cfg["engine"] not in ("edge", "elevenlabs") or gen != self.gen:
            return None
        t0, path = time.time(), os.path.join(self.tmp, f"{n}.mp3")
        vid = eleven_voice(self.cfg, lang)
        if vid:                                   # ElevenLabs first; short phrases cached (saves credits)
            hit = self._cached(text, "eleven:" + vid)
            if hit and hit.exists():
                shutil.copyfile(hit, path)
                return path
            if online():
                audio = eleven_synth(self.cfg, text, lang)
                if audio:
                    pathlib.Path(path).write_bytes(audio)
                    if hit:
                        shutil.copyfile(path, hit)
                    print(f"[tts] elevenlabs {time.time() - t0:.2f}s: {text[:40]!r}")
                    return path
        hit = self._cached(text, voice["edge"])
        try:
            if hit and hit.exists():
                shutil.copyfile(hit, path)
                return path
            if not online():
                return None
            asyncio.run(self._edge(text, voice["edge"], path))
            if hit:
                shutil.copyfile(path, hit)
            print(f"[tts] synth {time.time() - t0:.2f}s: {text[:40]!r}")
            return path
        except Exception as e:
            print("[edge-tts failed, using say]", e)
            self._rm(path)
            return None

    def _play_loop(self):
        while True:
            text, voice, fut, gen = self.play_q.get()
            try:
                path = fut.result(timeout=20)
            except Exception:
                path = None
            if gen != self.gen:                  # stop() happened while synthesizing
                self._rm(path); continue
            cmd = (["afplay", path] if path else
                   ["say", "-v", voice["say"], "-r", str(self.cfg["say_rate"]), "--", text])
            try:
                self.proc = subprocess.Popen(cmd)
                self.proc.wait()
            finally:
                self._rm(path)
                with self.lock:
                    if gen == self.gen:  # stop() already zeroed the counter otherwise
                        self.pending -= 1
                    self.quiet_until = time.time() + 0.4

    def stop(self):
        with self.lock:
            self.gen += 1
            self.pending = 0
            self.quiet_until = time.time() + 0.4
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()

    def is_speaking(self):
        return self.pending > 0 or time.time() < self.quiet_until