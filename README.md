# no-jsbs 🚀

The local AI-powered static site compiler with zero JavaScript bloat, utilizing local Hugging Face models for metadata generation, SQLite indexing, and PHP-driven static serving.

---

## 💎 Features

- **No-JS Architecture:** Pure static HTML/CSS output with zero front-end JavaScript scripts or hydration.
- **Local AI Pipelines:** Supports standard Hugging Face pipelines (`HuggingFaceTB/SmolLM3-3B`) or OpenVINO GenAI forks (`Qwen/Qwen3-0.6B`) for local keyword and snippet extraction.
- **Incremental Builds:** Uses SHA-256 content hashes inside `site.db` to bypass LLM re-inference on unchanged Markdown articles.
- **Static & LLM Outputs:** Generates standalone HTML pages in `/docs`, along with `llms.txt`, `robots.txt`, and an RSS 2.0 feed (`feed.php`).

---

## 🛠 Installation Requirements

Requires **Python 3.10+** and **PHP 8+** with the `sqlite3` and `pdo_sqlite` extensions enabled.

### Standard Pipeline (`no-jsbs.py`)
```bash
pip install markdown torch transformers accelerate
```

### OpenVINO GenAI Fork (`compile_site_6500y.py`)
Optimized for low-TDP x86-64 hardware using OpenVINO:
```bash
pip install "optimum[openvino]" openvino-genai markdown

optimum-cli export openvino \
  --model Qwen/Qwen3-0.6B \
  --task text-generation-with-past \
  --weight-format int4 \
  --group-size 128 \
  --ratio 0.8 \
  ./qwen3-0.6b-ov-int4
```

---

## 🚀 Usage Workflow

1. Place Markdown articles in the `/posts` directory (add `-NORSS` to filenames to exclude them from feeds).
2. Run the compiler:
   - **Standard:** `python no-jsbs.py yourdomain.com`
   - **OpenVINO:** `python compile_site_6500y.py yourdomain.com`
3. Serve the site locally via PHP:
   ```bash
   php -S localhost:8080
   ```
