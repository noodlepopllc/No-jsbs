import os

# Pin OpenMP to the 6500Y's 2 physical cores BEFORE importing openvino_genai
os.environ["OMP_NUM_THREADS"] = "2"

import re
import sys
import hashlib
import sqlite3
import datetime
import markdown
from pathlib import Path


# --- CONFIGURATION (Intel Pentium Gold 6500Y / OpenVINO GenAI Incremental Fork) ---
BASE_DIR = Path(__file__).resolve().parent
POSTS_DIR = BASE_DIR / "posts"
DOCS_DIR = BASE_DIR / "docs"
DB_FILE = BASE_DIR / "site.db"
MODEL_DIR = str(BASE_DIR / "qwen3-0.6b-ov-int4")
OV_CACHE_DIR = str(BASE_DIR / "ov_cache")

TARGET_DEVICE = "CPU"
MAX_LLM_CHARS = 2000

_pipe = None


def get_pipeline():
    """Lazy-loads OpenVINO GenAI only when a new or edited post needs summarization."""
    global _pipe
    import openvino_genai as ov_genai
    if _pipe is None:
        print(f"Loading Qwen3 OpenVINO GenAI ({TARGET_DEVICE}) for new/modified posts...")
        pipeline_config = {"PERFORMANCE_HINT": "LATENCY", "CACHE_DIR": OV_CACHE_DIR}
        if TARGET_DEVICE == "CPU":
            pipeline_config["INFERENCE_NUM_THREADS"] = "2"
            pipeline_config["ENABLE_HYPER_THREADING"] = "NO"
        _pipe = ov_genai.LLMPipeline(MODEL_DIR, TARGET_DEVICE, **pipeline_config)
    return _pipe


def setup_database():
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS search_index (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT,
            slug TEXT UNIQUE,
            url TEXT UNIQUE,
            description TEXT,
            keywords TEXT,
            html_body TEXT,
            is_rss INTEGER DEFAULT 1,
            created_at TEXT,
            content_hash TEXT
        )
    """)
    # Migrate older site.db automatically if content_hash column is missing
    cols = [row[1] for row in cursor.execute("PRAGMA table_info(search_index)").fetchall()]
    if "content_hash" not in cols:
        cursor.execute("ALTER TABLE search_index ADD COLUMN content_hash TEXT")
    conn.commit()
    return conn


def clean_and_truncate_for_llm(raw_markdown, max_chars=MAX_LLM_CHARS):
    fence = chr(96) * 3
    text = re.sub(rf"{fence}[\s\S]*?{fence}", " ", raw_markdown)
    text = re.sub(r"!\[.*?\]\(.*?\)", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_chars]


def ask_qwen_genai(system_instruction, user_content, max_tokens=180):
    import openvino_genai as ov_genai
    lt, gt = chr(60), chr(62)
    prompt = (
        f"{lt}|im_start|{gt}system\n{system_instruction}{lt}|im_end|{gt}\n"
        f"{lt}|im_start|{gt}user\n{user_content} /no_think{lt}|im_end|{gt}\n"
        f"{lt}|im_start|{gt}assistant\n{lt}think{gt}\n\n{lt}/think{gt}\n\n"
    )
    gen_config = ov_genai.GenerationConfig()
    gen_config.max_new_tokens = max_tokens
    gen_config.do_sample = False

    raw_out = get_pipeline().generate(prompt, gen_config)
    if f"{lt}/think{gt}" in raw_out:
        raw_out = raw_out.split(f"{lt}/think{gt}")[-1]
    cleaned = re.sub(rf"{lt}/?think{gt}", "", raw_out)
    return cleaned.strip()


def extract_metadata_single_pass(raw_markdown):
    snippet = clean_and_truncate_for_llm(raw_markdown, max_chars=MAX_LLM_CHARS)
    system_prompt = (
        "Summarize the article in 2 sentences, then output 5 comma-separated keywords. "
        "Format strictly as:\nSUMMARY: <text>\nKEYWORDS: <k1, k2, k3, k4, k5>"
    )
    response = ask_qwen_genai(system_prompt, snippet, max_tokens=180)

    summary_matches = re.findall(
        r"SUMMARY\s*:\s*(.+?)(?=\s*KEYWORDS\s*:|$)", response, flags=re.IGNORECASE | re.DOTALL
    )
    keyword_matches = re.findall(r"KEYWORDS\s*:\s*(.+)", response, flags=re.IGNORECASE)
    summary = summary_matches[-1].strip() if summary_matches else response.strip()

    if not summary:
        summary = snippet[:220].rsplit(" ", 1)[0] + "..."

    keywords = keyword_matches[-1].strip().rstrip(".") if keyword_matches else "article, guide, notes"
    return summary, keywords


def extract_title_via_python(markdown_text, fallback_slug):
    match = re.search(r"^#\s+(.+)$", markdown_text, re.MULTILINE)
    return match.group(1).strip() if match else fallback_slug.replace("-", " ").title()


def add_robot(siteurl="yourwebsite.com"):
    robot = BASE_DIR / "robots.txt"
    content = (
        "\nUser-agent: GPTBot\nUser-agent: ChatGPT-User\nUser-agent: ClaudeBot\n"
        "User-agent: PerplexityBot\nUser-agent: OAI-SearchBot\n"
        "Disallow: /docs/\nDisallow: /posts/\nAllow: /llms.txt\nAllow: /feed.php\n\n"
        f"Sitemap: {siteurl}"
    )
    if not robot.exists():
        robot.write_text(content, encoding="utf-8")


def compile_site(siteurl="yourwebsite.com"):
    print("Running no-jsbs Incremental Pipeline (6500Y OpenVINO GenAI)...")
    os.makedirs(POSTS_DIR, exist_ok=True)
    os.makedirs(DOCS_DIR, exist_ok=True)
    add_robot(siteurl)
    conn = setup_database()
    cursor = conn.cursor()

    files = [f for f in os.listdir(POSTS_DIR) if f.endswith(".md")]
    active_slugs = {f.replace(".md", "") for f in files}

    # Prune deleted posts from SQLite and /docs before rebuilding index.html
    existing_rows = cursor.execute("SELECT slug FROM search_index").fetchall()
    for (old_slug,) in existing_rows:
        if old_slug not in active_slugs:
            cursor.execute("DELETE FROM search_index WHERE slug = ?", (old_slug,))
            stale_html = DOCS_DIR / f"{old_slug}.html"
            if stale_html.exists():
                stale_html.unlink()
            print(f" -> Removed deleted post: {old_slug}")

    if not files:
        print(f"No markdown files found inside {POSTS_DIR}.")
        conn.commit()
        conn.close()
        return

    for filename in files:
        slug = filename.replace(".md", "")
        url = f"docs/{slug}.html"
        with open(POSTS_DIR / filename, "r", encoding="utf-8") as f:
            raw_markdown = f.read()

        file_hash = hashlib.sha256(raw_markdown.encode("utf-8")).hexdigest()
        title = extract_title_via_python(raw_markdown, slug)
        html_body_php = markdown.markdown(raw_markdown, extensions=["fenced_code", "codehilite", "tables"])
        html_body_static = re.sub(r'src=["\']images/(.+?)["\']', r'src="../images/\1"', html_body_php)

        cached = cursor.execute(
            "SELECT description, keywords, created_at, content_hash FROM search_index WHERE slug = ?",
            (slug,),
        ).fetchone()

        if "-NORSS" in filename:
            summary, keywords, is_rss_visible = "Direct access document utility layout.", "utility, internal, tool", 0
            post_date = cached[2] if cached else datetime.date.today().isoformat()
        elif cached and cached[3] == file_hash and cached[0]:
            summary, keywords, post_date = cached[0], cached[1], cached[2]
            is_rss_visible = 1
            print(f" -> [CACHED] {filename} unchanged (rebuilding HTML & index)...")
        else:
            print(f" -> [LLM] Extracting metadata for {filename}...")
            summary, keywords = extract_metadata_single_pass(raw_markdown)
            post_date = cached[2] if cached else datetime.date.today().isoformat()
            is_rss_visible = 1

        # 2. Write physical static file using standard relative links (../images/)
        full_html_page = f"""<!DOCTYPE html>
<html lang='en'>
<head>
<meta charset='UTF-8'>
<meta name='viewport' content='width=device-width, initial-scale=1.0'>
<title>{title}</title>
<style>
    :root {{ --bg: #ffffff; --text: #18181b; --code-bg: #f4f4f5; --border: #e4e4e7; --link: #2563eb; }}
    @media (prefers-color-scheme: dark) {{ :root {{ --bg: #09090b; --text: #f4f4f5; --code-bg: #18181b; --border: #27272a; --link: #60a5fa; }} }}
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background-color: var(--bg); color: var(--text); line-height: 1.7; padding: 40px 24px; max-width: 800px; margin: 0 auto; font-size: 1.1rem; }}
    a {{ color: var(--link); text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
    .back-btn {{ display: inline-block; margin-bottom: 32px; font-size: 0.95rem; font-weight: 500; }}
    h1 {{ font-size: 2.5rem; font-weight: 800; letter-spacing: -0.03em; margin-bottom: 8px; }}
    hr {{ border: 0; border-top: 1px solid var(--border); margin: 32px 0; }}
    article img {{ max-width: 100%; height: auto; display: block; margin: 32px auto; border-radius: 8px; border: 1px solid var(--border); }}
    pre {{ background-color: var(--code-bg); padding: 16px; border-radius: 8px; border: 1px solid var(--border); overflow-x: auto; font-size: 0.9rem; }}
    code {{ font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; background-color: var(--code-bg); padding: 2px 6px; border-radius: 4px; font-size: 0.9em; }}
    pre code {{ padding: 0; background-color: transparent; border-radius: 0; }}
    table {{ width: 100%; border-collapse: collapse; margin: 24px 0; font-size: 0.95rem; }}
    th, td {{ border: 1px solid var(--border); padding: 10px 14px; text-align: left; }}
    th {{ background-color: var(--code-bg); font-weight: 600; }}
</style>
<link rel="alternate" type="text/markdown" href="../posts/{slug}.md" title="Raw Markdown Version">
<link rel="icon" href="data:image/svg+xml,<svg xmlns='http://w3.org' viewBox='0 0 100 100'><text y='.9em' font-size='90'>⚡</text></svg>">
</head>
<body>
<p><a href='index.html' class='back-btn'>← Back to Static Library Archive</a></p>
<article>
{html_body_static}
</article>
</body>
</html>"""
        with open(os.path.join(DOCS_DIR, f"{slug}.html"), "w", encoding="utf-8") as f:
            f.write(full_html_page)

        # 3. Cache everything inside SQLite, passing the cleaned PHP body (images/)
        cursor.execute(
            """
            INSERT OR REPLACE INTO search_index
            (title, slug, url, description, keywords, html_body, is_rss, created_at, content_hash)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (title, slug, url, summary, keywords, html_body_php, is_rss_visible, post_date, file_hash),
        )


    # Generate standalone index directory (docs/index.html) safely via unpacked tuples
    cursor.execute(
        "SELECT title, url, description, created_at FROM search_index ORDER BY created_at DESC"
    )
    all_rows = cursor.fetchall()
    archive_list_html = ""
    for row in all_rows:
        p_title, p_url, p_desc, p_date = row[0], row[1], row[2], row[3]
        clean_url = p_url.replace("docs/", "")
        archive_list_html += f'<div class="archive-item"><h3><a href="{clean_url}">{p_title}</a></h3><span class="date">Published: {p_date}</span><p>{p_desc}</p></div>\n'

    static_index_content = f"""<!DOCTYPE html>\n<html lang='en'>\n<head>\n<meta charset='UTF-8'>\n<title>Static Library Archive</title>\n<style>body {{ font-family: sans-serif; max-width: 700px; margin: 0 auto; padding: 40px 24px; line-height: 1.6; }} .archive-item {{ margin-bottom: 24px; padding-bottom: 24px; border-bottom: 1px solid #eee; }} .date {{ color: #666; font-size: 0.85rem; }}</style>\n</head>\n<body>\n<h1>Static Library Archive</h1><hr>\n<main>\n{archive_list_html}\n</main>\n</body>\n</html>"""
    with open(os.path.join(DOCS_DIR, "index.html"), "w", encoding="utf-8") as f:
        f.write(static_index_content)

    conn.commit()

    # =========================================================================
    # AI DISCOVERY STEP: GENERATE AUTOMATED METADATA MAP (llms.txt)
    # =========================================================================
    cursor.execute(
        "SELECT title, url, description FROM search_index WHERE is_rss = 1 ORDER BY created_at DESC"
    )
    ai_rows = cursor.fetchall()

    llms_txt_content = (
        "# no-jsbs Knowledge Engine Archive\n\n"
        "> A minimal, fast, and automated text resource map designed explicitly for LLMs and AI crawlers.\n\n"
        "## System Configuration\n"
        f"- Site Interface: http://{siteurl}\n"
        f"- System Core Map: http://{siteurl}\n\n"
        "## Factual Document Archive\n"
    )
    for row in ai_rows:
        p_title, p_url, p_desc = row[0], row[1], row[2]
        llms_txt_content += f"- [{p_title}](http://{siteurl}/{p_url}): {p_desc}\n"

    with open(BASE_DIR / "llms.txt", "w", encoding="utf-8") as f:
        f.write(llms_txt_content)

    print(f"AI crawler directory successfully compiled inside {BASE_DIR / 'llms.txt'}!")
    conn.close()
    print("Database index matrix completely synced!")


if __name__ == "__main__":
    website = sys.argv[1] if len(sys.argv) == 2 else "yourwebsite.com"
    compile_site(website)
