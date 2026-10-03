#!/usr/bin/env python3
"""Build /home/jack/skills_catalog.txt from the Hermes skills central index."""
import json, re, datetime

INDEX = "/home/jack/.hermes/skills/.hub/index-cache/hermes-index.json"
OUT = "/home/jack/skills_catalog.txt"
OFFICIAL_CAT = "https://hermes-agent.nousresearch.com/docs/reference/optional-skills-catalog"

data = json.load(open(INDEX))
skills = data["skills"]
print("raw index entries:", len(skills))

# Map github repo -> task source name (vendor taps are their own sources)
REPO_SOURCE = {
    "openai/skills": "openai",
    "anthropics/skills": "anthropic",
    "huggingface/skills": "huggingface",
    "NVIDIA/skills": "nvidia",
}

def skill_source(s):
    if s["source"] == "github":
        return REPO_SOURCE.get(s.get("repo"), "github")
    return s["source"]

def build_link(s):
    src = s["source"]
    ident = s["identifier"]
    extra = s.get("extra") or {}
    if src == "official":
        return OFFICIAL_CAT
    if src == "skills.sh":
        u = extra.get("detail_url")
        if u: return u
        # canonical pattern: https://skills.sh/<canonical-id>
        canon = ident[len("skills-sh/"):] if ident.startswith("skills-sh/") else ident
        return f"https://skills.sh/{canon}"
    if src == "browse-sh":
        u = extra.get("source_url")
        if u: return u
        slug = ident[len("browse-sh/"):] if ident.startswith("browse-sh/") else ident
        return f"https://browse.sh/api/skills/{slug}"
    if src == "lobehub":
        slug = ident[len("lobehub/"):] if ident.startswith("lobehub/") else ident
        return f"https://chat-agents.lobehub.com/{slug}.json"
    if src == "clawhub":
        slug = ident
        if ident.startswith("@") and "/" in ident:
            # owner-form not present in index; handle defensively
            slug = ident.split("/",1)[1]
        return f"https://clawhub.ai/api/v1/skills/{slug}"
    if src == "github":
        # owner/repo/path
        parts = ident.split("/", 2)
        if len(parts) >= 2:
            suffix = f"/tree/main/{parts[2]}" if len(parts) == 3 else ""
            return f"https://github.com/{parts[0]}/{parts[1]}{suffix}"
        return "UNVERIFIED"
    return "UNVERIFIED"

# --- category classification ------------------------------------------------
# Priority-ordered buckets. category labels chosen by the task specification.
BUCKETS = [
    ("SDR / Radio / RF", ["sdr", "hackrf", "rtl-sdr", "gnuradio", "rtlsdr", "frequency", "radio", "ham", "rf ", "hf ", "vhf", "uhf", "transceiver", "iq capture", "signal", "spectrum", "freq", "wfm", "nbfm", "meshtastic", "lorra", "lora", "antenna", "dx cluster", "airband", "rtl sdr", "satellite", "doppler"]),
    ("Bluetooth / BLE", ["bluetooth", "ble", "blea", "gatt", "hci", "hci0", "btmon", "btmgmt", "beacon"]),
    ("Networking", ["network", "tcp", "udp", "dns", "http", "https", "wifi", "wlan", "router", "subnet", "ip address", "firewall", "vpn", "proxy", "tls", "ssl", "http/", "dhcp", "ipv4", "ipv6", "internet", "port", "traffic", "curl", "wget", "rest api", "api request", "endpoint", "webhook", "http ", "socket", "lan ", "nas", "server", "cloudflare", "web request"]),
    ("Security / Pentest", ["pentest", "penetration", "security", "hack", "exploit", "malware", "c2 ", "phishing", "recon", "osint", "nmap", "metasploit", "msf", "wscan", "wpscan", "burp", "zap", "credentials", "password", "crack", "hash", "privesc", "privilege", "vuln", "cve", "payload", "backdoor", "rootkit", "scan", "enumeration", "sniff", "arp", "crackmap", "hashcat", "john", "hydra", "sqlmap", "xss", "sqli", "injection", "forensic", "incident", "red team", "blue team", "threat", "crypt", "deobfuscat", "reverse engineer", "defense", "ethical", "authorized "]),
    ("DevOps / Infrastructure", ["docker", "kubernetes", "k8s", "terraform", "ansible", "kubern", "aws", "azure", "gcp", "google cloud", "deploy", "ci/cd", "github actions", "devops", "linux", "ubuntu", "debian", "systemd", "shell script", "bash", "zsh", "sysadmin", "server admin", "git ", "gitlab", "container", "virtualiz", "vmware", "vagrant", "jenkins", "observability", "grafana", "prometheus", "monitoring", "logging", "backup", "cron", "infrastruct", "microservice", "nginx", "apache", "proxy ", "postgres", "mysql", "mongodb", "redis", "database", "sql query", "redis", "kubernetes", "vps", "ssh ", "terminal"]),
    ("Docs / Office / Productivity", ["docx", "pdf", "pptx", "xlsx", "word document", "excel", "powerpoint", "spreadsheet", "office", "document", "slide", "presentation", "notion", "airtable", "google docs", "google sheets", "calendar", "email", "outlook", "gmail", "resume", "cv ", "letter", "report", "memo", "invoice", "meeting notes", "minutes"]),
    ("Media / Content", ["video", "audio", "image", "music", "youtube", "podcast", "mp3", "mp4", "gif", "spectrogram", "mel", "transcri", "subtitle", "lyric", "song", "photography", "photo ", "editing", "render", "animation", "3d", "voice", "tts", "speech", "sound", "audio file", "record"]),
    ("Research / Academic / Science", ["research", "paper", "arxiv", "academic", "literature", "scholar", "citation", "journal", "thesis", "scientific", "lab", "experiment", "biology", "chemistry", "physics", "genomic", "protein", "data science", "statistic", "quantitative", "ml research", "deep learning research", "openscience", "science"]),
    ("AI Agents / LLM", ["llm", "ai agent", "agent", "prompt", "claude", "gpt", "openai", "anthropic", "gemini", "mistral", "llama", "model", "assistant", "chatbot", "coding assistant", "code agent", "autonom", "multi-agent", "subagent", "llm-wiki", "chat", "copilot", "prompt engineering", "system prompt", "context window", "fine-tun", "rag", "retrieval"]),
    ("Hardware / Embedded", ["esp32", "arduino", "raspberry", "microcontroller", "firmware", "embedded", "gpio", "pwm", "sensor", "iot", "usb ", "uart", "spi", "i2c", "mcu", "chip", "pcb", "soldering", "robotics", "ev ", "camera", "servo", "sdcard"]),
]

def classify(s):
    text = " ".join([
        s.get("name",""), s.get("description",""),
        " ".join(s.get("tags") or []),
        str((s.get("extra") or {}).get("category","")),
    ]).lower()
    # use the category from extra when meaningful (walk over all buckets anyway)
    for label, kws in BUCKETS:
        for k in kws:
            if k in text:
                return label
    return "Other"

# official uses the embedded category path
def official_category(s):
    ident = s["identifier"]  # official/<cat>/<name>
    parts = ident.split("/")
    if len(parts) >= 3:
        return parts[1].replace("-"," ").title()
    return None

def trims_desc(d):
    d = (d or "").strip().replace("\n"," ").replace("\r"," ")
    return d[:200] + ("..." if len(d) > 200 else "")

# --- group by category ------------------------------------------------------
from collections import defaultdict, Counter
groups = defaultdict(list)
src_counts = Counter()
for s in skills:
    sname = skill_source(s)
    src_counts[sname] += 1
    cat = official_category(s) if sname == "official" else classify(s)
    if not cat: cat = "Other"
    link = build_link(s)
    nm = s["name"].strip().replace("|", "/").replace("\n", " ").replace("\r", "")
    groups[cat].append((nm, link, sname, s["trust_level"], trims_desc(s["description"])))

# sort group headings alphabetically, entries by name within group
lines = []
header = []
header.append("=" * 78)
header.append("HERMES SKILLS HUB — FULL CATALOG")
header.append("=" * 78)
header.append("")
header.append(f"Generated : {datetime.date.today().isoformat()} (index built {data.get('generated_at','?')})")
header.append(f"Index     : {INDEX}")
header.append(f"Total skills cataloged : {len(skills)} (index skill_count field: {data.get('skill_count')})")
header.append("")
header.append("Per-source breakdown (source = upstream registry key):")
for name in sorted(src_counts, key=lambda k: -src_counts[k]):
    header.append(f"  {name:<12} {src_counts[name]:>7}")
header.append("")
header.append("CATEGORY KEY: categories are auto-assigned from name/description/tags. Official skills")
header.append("use their embedded identifier path (official/<category>/<name>).")
header.append("Lines map to sources: official = Hermes optional-skills catalog page; skills.sh = skills.sh")
header.append("detail page; browse-sh = browse.sh github blob; lobehub = chat-agents.lobehub.com JSON;")
header.append("clawhub = clawhub.ai API detail (JSON); github/nvidia/openai/anthropic/huggingface = GitHub tree link.")
header.append("")
header.append("Note on accuracy: every entry below comes from the daily central index actually served by")
header.append("the Skills Hub. A completely empty category group is omitted. Source counts reflect the")
header.append("index snapshot, which may lag upstream registries slightly.")
lines.extend(header)

for cat in sorted(groups.keys()):
    lines.append("")
    lines.append("=" * 78)
    lines.append(f"=== {cat.upper()} ===  ({len(groups[cat])} skills)")
    lines.append("=" * 78)
    for name, link, sname, trust, desc in sorted(groups[cat], key=lambda x: x[0].lower()):
        lines.append(f"{name} | {link} | {sname} | {trust}")
        if desc:
            lines.append(f"    {desc}")
    lines.append("")

with open(OUT, "w") as f:
    f.write("\n".join(lines))

print("WROTE", OUT)
print("total entries:", len(skills))
print("groups:", {k: len(v) for k, v in sorted(groups.items())})
print("source counts:", dict(src_counts))