"""Web Mochi: one Mochi as a tiny website, to share through a temporary public link.

    python3 share_mochi.py Amy      (starts this site AND the temporary link)

Safe by design (the link is public, children use it):
  * the server only listens on 127.0.0.1, so ONLY the tunnel can reach it
  * every visitor needs the PIN shown on the Pi; 5 wrong PINs lock that visitor for 10 minutes
  * rate limit per visitor, and a daily cap on cloud AI calls (protects your key and your bill)
  * same order as the voice Mochi: safety check -> math -> taught facts -> cloud AI (not for Baby)
  * the API key never leaves the Pi, no files are served, request size is capped
  * the safety alerts go to data/alerts.txt, exactly like the voice Mochi

Settings (optional): AI_PET_WEB_PIN, AI_PET_WEB_MODEL (default gemini-3.8-flash),
AI_PET_WEB_DAILY_AI (default 300 cloud answers per day)
"""
import json, os, random, secrets, threading, time, urllib.error, urllib.request
from collections import defaultdict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import teach
from .chat import system_prompt, answer_from_facts
from .db import init_db, add_memory
from .live import Mochi, api_key
from .mathlocal import try_math, spoken_to_math
from .profiles import list_profiles, load_profile
from .safety import check_safety, reply_for, save_alert

MODEL = os.environ.get("AI_PET_WEB_MODEL", "gemini-3.8-flash")
BASE = os.environ.get("AI_PET_GEMINI_BASE", "https://generativelanguage.googleapis.com/v1beta")
try:
    DAILY_AI = int(os.environ.get("AI_PET_WEB_DAILY_AI", "300"))
except ValueError:
    DAILY_AI = 300
PER_MINUTE = 20        # requests per visitor per minute
PIN_TRIES = 5          # wrong PINs allowed ...
PIN_LOCK = 600         # ... per 10 minutes
MAX_BODY = 2048        # bytes
MAX_TEXT = 300         # characters a child can send
MAX_TOPIC, MAX_FACT = 40, 200


class Site:
    """All the rules of the website. The HTTP part below only calls these methods."""

    def __init__(self, child_id, pin):
        self.child_id = child_id
        self.pin = str(pin)
        self.lock = threading.Lock()
        self.hits = defaultdict(deque)     # visitor -> request times
        self.bad = defaultdict(list)       # visitor -> wrong-PIN times
        self.ai_day, self.ai_count = "", 0

    # ---- who may come in
    def too_fast(self, ip):
        t, q = time.time(), self.hits[ip]
        while q and t - q[0] > 60:
            q.popleft()
        q.append(t)
        return len(q) > PER_MINUTE

    def pin_check(self, ip, pin):
        """'ok', 'bad' or 'locked'."""
        t = time.time()
        self.bad[ip] = [x for x in self.bad[ip] if t - x < PIN_LOCK]
        if len(self.bad[ip]) >= PIN_TRIES:
            return "locked"
        if secrets.compare_digest(str(pin).encode(), self.pin.encode()):
            return "ok"
        self.bad[ip].append(t)
        return "bad"

    # ---- what Mochi knows
    def state(self):
        idx, name, desc, pts = teach.stage(self.child_id)
        need, nxt = teach.next_goal(self.child_id)
        facts = [{"topic": f["topic"], "fact": f["fact"]} for f in teach.all_facts(self.child_id)][-30:]
        return {"pet_owner": load_profile(self.child_id)["name"], "stage": name, "points": pts,
                "need": need, "next_stage": nxt, "facts": facts}

    def _cloud(self, text, system):
        key = api_key()
        if not key:
            return None
        today = time.strftime("%Y-%m-%d")
        if today != self.ai_day:
            self.ai_day, self.ai_count = today, 0
        if self.ai_count >= DAILY_AI:
            return "LIMIT"
        self.ai_count += 1
        body = {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": text}]}],
                "generationConfig": {"temperature": 0.7}}
        req = urllib.request.Request(
            BASE + "/models/" + MODEL + ":generateContent", data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "x-goog-api-key": key})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                data = json.loads(r.read().decode("utf-8"))
            parts = data["candidates"][0]["content"]["parts"]
            return " ".join(p.get("text", "") for p in parts).strip() or None
        except Exception:
            return None

    def chat(self, text):
        text = " ".join(str(text).split())[:MAX_TEXT]
        if not text:
            return {"reply": "Say something to me!", "source": "none"}
        child = load_profile(self.child_id)
        add_memory(self.child_id, "web_chat", text)
        kind = check_safety(text)                       # 1. safety, nothing goes to the cloud
        if kind:
            save_alert(child["name"], kind, "[web] " + text)
            return {"reply": reply_for(kind), "source": "safety"}
        m = try_math(spoken_to_math(text))              # 2. math on the Pi ('what is 2+3', 'five plus three')
        if m is not None:
            return {"reply": "That's " + m + "!", "source": "math"}
        facts = teach.find_facts(self.child_id, text)   # 3. what the child taught
        if facts:
            return {"reply": answer_from_facts(facts), "source": "taught"}
        idx = teach.stage(self.child_id)[0]             # 4. cloud AI, never for a Baby
        if idx == 0:
            return {"reply": "I don't know that yet. Can you teach me?", "source": "baby"}
        r = self._cloud(text, system_prompt(child, idx, facts))
        if r == "LIMIT":
            return {"reply": "I am tired today. Ask me again tomorrow!", "source": "limit"}
        if not r:
            return {"reply": "My big brain is sleeping. Try again later!", "source": "offline"}
        if r.startswith("[ALERT]"):
            save_alert(child["name"], "ai_flag", "[web] " + text)
            r = r[len("[ALERT]"):].strip()
        return {"reply": r, "source": "cloud"}

    def teach(self, topic, fact):
        topic = " ".join(str(topic).split())[:MAX_TOPIC]
        fact = " ".join(str(fact).split())[:MAX_FACT]
        if not topic or not fact:
            return {"reply": "Tell me the topic and what I should learn.", "grew": False}
        kind = check_safety(topic + " " + fact)
        if kind:
            save_alert(load_profile(self.child_id)["name"], kind, "[web teach] " + topic + ": " + fact)
            return {"reply": reply_for(kind), "grew": False}
        before = teach.stage(self.child_id)[0]
        teach.add_fact(self.child_id, topic, fact)
        add_memory(self.child_id, "taught", topic)
        idx, name, desc, pts = teach.stage(self.child_id)
        reply = "Thank you! I learned about " + topic + "."
        if idx > before:
            add_memory(self.child_id, "growth", "Grew to " + name + " at " + str(pts) + " points.")
            reply += " I feel different... I grew up! I am a " + name + " now!"
        return {"reply": reply, "grew": idx > before}


PAGE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Mochi</title>
<style>
*{box-sizing:border-box}body{margin:0;font-family:system-ui,sans-serif;background:#f4f1ff;color:#2b2540}
main{max-width:640px;margin:0 auto;padding:16px}h1{margin:8px 0;font-size:28px}
.card{background:#fff;border-radius:16px;padding:14px;margin:12px 0;box-shadow:0 2px 8px #0001}
#bar{font-weight:600;color:#5b3fd0}#log{height:300px;overflow:auto;display:flex;flex-direction:column;gap:8px}
.m{padding:8px 12px;border-radius:14px;max-width:85%;white-space:pre-wrap;word-wrap:break-word}
.me{align-self:flex-end;background:#5b3fd0;color:#fff}.pet{align-self:flex-start;background:#ece8ff}
input{font-size:16px;padding:10px;border:1px solid #cfc8f5;border-radius:10px;width:100%}
button{font-size:16px;padding:10px 14px;border:0;border-radius:10px;background:#5b3fd0;color:#fff;cursor:pointer}
button.alt{background:#8a7bd8}.row{display:flex;gap:8px;margin-top:8px}.row input{flex:1}
ul{margin:6px 0 0;padding-left:20px}small{color:#6f678f}.hide{display:none}
</style></head><body><main>
<h1>&#128054; Mochi</h1>
<div id="login" class="card"><b>Enter the PIN shown on the Pi</b>
<div class="row"><input id="pin" inputmode="numeric" maxlength="8" placeholder="PIN"><button id="go">Go</button></div>
<small id="loginmsg"></small></div>
<div id="app" class="hide">
<div class="card"><div id="bar"></div><small id="goal"></small></div>
<div class="card"><div id="log"></div>
<div class="row"><input id="text" maxlength="300" placeholder="Talk to Mochi..." autocomplete="off">
<button id="send">Send</button><button id="mic" class="alt" title="Talk">&#127908;</button></div>
<label><small><input type="checkbox" id="speak" style="width:auto"> Mochi talks out loud</small></label></div>
<div class="card"><b>Teach Mochi something new</b>
<div class="row"><input id="topic" maxlength="40" placeholder="Topic (like: cats)"></div>
<div class="row"><input id="fact" maxlength="200" placeholder="What should Mochi learn?"><button id="teach">Teach</button></div>
<ul id="facts"></ul></div></div>
<small>Mochi grows when you teach it. Nothing here is shared with other people.</small></main>
<script>
const $=id=>document.getElementById(id);let pin=sessionStorage.getItem("pin")||"";
async function api(path,data){const r=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json"},
body:JSON.stringify(Object.assign({pin:pin},data||{}))});let j={};try{j=await r.json()}catch(e){}return{status:r.status,data:j}}
function add(cls,text){const d=document.createElement("div");d.className="m "+cls;d.textContent=text;$("log").appendChild(d);
$("log").scrollTop=$("log").scrollHeight;if(cls==="pet"&&$("speak").checked&&window.speechSynthesis){
speechSynthesis.cancel();speechSynthesis.speak(new SpeechSynthesisUtterance(text))}}
function show(s){$("bar").textContent=s.pet_owner+"'s Mochi: "+s.stage+" • "+s.points+" points";
$("goal").textContent=s.next_stage?(s.need+" more points to become a "+s.next_stage):"Mochi is fully grown!";
const ul=$("facts");ul.textContent="";s.facts.forEach(f=>{const li=document.createElement("li");
li.textContent=f.topic+": "+f.fact;ul.appendChild(li)})}
async function enter(){const r=await api("/api/state");if(r.status===200){sessionStorage.setItem("pin",pin);
$("login").classList.add("hide");$("app").classList.remove("hide");show(r.data);
if(!$("log").children.length)add("pet","Hi! I am Mochi. Teach me something!")}
else{pin="";sessionStorage.removeItem("pin");$("loginmsg").textContent=r.status===429?"Too many tries. Wait a few minutes.":"Wrong PIN."}}
$("go").onclick=()=>{pin=$("pin").value.trim();enter()};$("pin").onkeydown=e=>{if(e.key==="Enter")$("go").click()};
async function send(){const t=$("text").value.trim();if(!t)return;$("text").value="";add("me",t);
const r=await api("/api/chat",{text:t});add("pet",r.data.reply||"Hmm, something went wrong.");if(r.data.state)show(r.data.state)}
$("send").onclick=send;$("text").onkeydown=e=>{if(e.key==="Enter")send()};
$("teach").onclick=async()=>{const r=await api("/api/teach",{topic:$("topic").value,fact:$("fact").value});
if(r.data.reply)add("pet",r.data.reply);if(r.data.state){show(r.data.state);$("topic").value="";$("fact").value=""}};
const SR=window.SpeechRecognition||window.webkitSpeechRecognition;
if(!SR){$("mic").classList.add("hide")}else{$("mic").onclick=()=>{const rec=new SR();rec.lang="en-US";
rec.onresult=e=>{$("text").value=e.results[0][0].transcript;send()};rec.start()}}
if(pin)enter();
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    server_version = "Mochi"

    def log_message(self, *a):          # keep the terminal quiet (no visitor addresses on screen)
        pass

    def _ip(self):
        return self.headers.get("Cf-Connecting-Ip") or self.client_address[0]

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if ctype == "text/html":
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.split("?")[0] in ("/", "/index.html"):
            self._send(200, PAGE.encode("utf-8"), "text/html")
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        site = self.server.site
        path = self.path.split("?")[0]
        if path not in ("/api/state", "/api/chat", "/api/teach"):
            return self._send(404, {"error": "not found"})
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = -1
        if size < 0 or size > MAX_BODY:
            return self._send(413, {"error": "too big"})
        try:
            req = json.loads(self.rfile.read(size).decode("utf-8") or "{}")
            if not isinstance(req, dict):
                raise ValueError
        except (ValueError, UnicodeDecodeError):
            return self._send(400, {"error": "bad request"})
        ip = self._ip()
        with site.lock:
            if site.too_fast(ip):
                return self._send(429, {"error": "slow down"})
            check = site.pin_check(ip, req.get("pin", ""))
            if check == "locked":
                return self._send(429, {"error": "locked"})
            if check == "bad":
                return self._send(403, {"error": "wrong pin"})
            if path == "/api/state":
                out = site.state()
            elif path == "/api/chat":
                out = site.chat(req.get("text", ""))
                out["state"] = site.state()
            else:
                out = site.teach(req.get("topic", ""), req.get("fact", ""))
                out["state"] = site.state()
        self._send(200, out)


def create_server(name=None, port=8000, pin=None, host="127.0.0.1"):
    """Build the server (not started). httpd.pin is the PIN visitors must type."""
    init_db()
    mochi = Mochi()
    if name:
        mochi.set_child(name)
    else:
        kids = list_profiles()
        if kids:
            mochi.child_id, mochi.name = kids[0]["id"], kids[0]["name"]
        else:
            mochi.set_child("Friend")
    pin = str(pin or os.environ.get("AI_PET_WEB_PIN") or "%04d" % random.SystemRandom().randrange(10000))
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    httpd.site = Site(mochi.child_id, pin)
    httpd.pin = pin
    httpd.child_name = mochi.name
    return httpd


def run(name=None, port=8000):
    """Local only (no public link): open http://127.0.0.1:PORT on the Pi itself."""
    httpd = create_server(name, port)
    print("Web Mochi for " + httpd.child_name + " on http://127.0.0.1:" + str(port) + "   PIN: " + httpd.pin)
    print("This is local only. Use share_mochi.py for a public link. Ctrl+C to stop.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nBye!")
