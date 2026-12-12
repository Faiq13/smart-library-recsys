"""Scrape 100+ real books with verified cover URLs from Open Library Search API.

Saves deterministic JSON output to data/scraped_books.json for seed_data.py.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

BASE_DIR = Path(__file__).resolve().parent.parent
OUTPUT_PATH = BASE_DIR / "data" / "scraped_books.json"

# 13 categories (12 requested academic/literature categories + Teknologi for test/recsys continuity)
CATEGORIES: list[dict[str, Any]] = [
    {
        "name": "Ilmu Komputer",
        "query": "computer science algorithms programming compilers",
        "target": 10,
        "context": (
            "Membahas fondasi ilmu komputer, struktur data, algoritma, pemrograman terstruktur, "
            "sistem operasi, dan komputasi modern untuk mahasiswa dan praktisi."
        ),
    },
    {
        "name": "Data Science",
        "query": "machine learning data analysis",
        "target": 10,
        "context": (
            "Mengulas analisis data, pembelajaran mesin, pemodelan statistik, visualisasi data, "
            "ekstraksi fitur, serta kecerdasan buatan berbasis data."
        ),
    },
    {
        "name": "Teknologi",
        "query": "software engineering distributed systems architecture database",
        "target": 10,
        "context": (
            "Panduan rekayasa perangkat lunak, arsitektur sistem terdistribusi, basis data, "
            "layanan API, cloud deployment, dan desain sistem informasi modern."
        ),
    },
    {
        "name": "Matematika",
        "query": "mathematics calculus linear algebra probability",
        "target": 9,
        "context": (
            "Menguraikan konsep matematika murni dan terapan meliputi kalkulus, aljabar linear, "
            "teori bilangan, probabilitas, dan penalaran logis formal."
        ),
    },
    {
        "name": "Ekonomi",
        "query": "economics macroeconomics finance global markets",
        "target": 9,
        "context": (
            "Mengkaji teori ekonomi makro dan mikro, kebijakan moneter, pasar keuangan, "
            "pembangunan ekonomi, serta dinamika perdagangan global."
        ),
    },
    {
        "name": "Manajemen",
        "query": "business management leadership organization strategy",
        "target": 9,
        "context": (
            "Berisi prinsip manajemen strategis, kepemimpinan organisasi, pengelolaan operasi, "
            "inovasi bisnis, dan pengambilan keputusan manajerial."
        ),
    },
    {
        "name": "Psikologi",
        "query": "psychology human behavior",
        "target": 9,
        "context": (
            "Menjelajahi psikologi kognitif, perilaku manusia, motivasi, kesehatan mental, "
            "pengambilan keputusan, serta perkembangan kepribadian."
        ),
    },
    {
        "name": "Sejarah",
        "query": "world history civilization modern empire",
        "target": 9,
        "context": (
            "Menelusuri perjalanan sejarah peradaban manusia, transformasi sosial politik, "
            "arsip peristiwa penting, dan dampaknya terhadap dunia modern."
        ),
    },
    {
        "name": "Filsafat",
        "query": "philosophy ethics logic epistemology metaphysics",
        "target": 9,
        "context": (
            "Membahas pemikiran filsafat klasik dan kontemporer mengenai etika, epistemologi, "
            "logika kritis, kebebasan berpikir, dan makna eksistensi."
        ),
    },
    {
        "name": "Hukum",
        "query": "constitutional law jurisprudence justice legal",
        "target": 9,
        "context": (
            "Mengulas ilmu hukum, konstitusi, keadilan sosial, sistem peradilan, "
            "hak asasi manusia, dan tata kelola regulasi negara."
        ),
    },
    {
        "name": "Kesehatan",
        "query": "medicine health nutrition",
        "target": 9,
        "context": (
            "Memaparkan ilmu kedokteran, kesehatan masyarakat, anatomi, pencegahan penyakit, "
            "gizi klinis, dan praktik hidup sehat berbasis bukti ilmiah."
        ),
    },
    {
        "name": "Teknik",
        "query": "electrical mechanical engineering",
        "target": 9,
        "context": (
            "Membahas prinsip rekayasa teknik, mekanika, sistem kelistrikan, material, "
            "robotika, serta perancangan infrastruktur dan manufaktur."
        ),
    },
    {
        "name": "Sastra",
        "query": "classic literature world novel fiction",
        "target": 9,
        "context": (
            "Karya sastra dan fiksi pilihan yang mengangkat tema kemanusiaan, konflik sosial, "
            "perjalanan batin tokoh, dan kekayaan bahasa naratif."
        ),
    },
]

HEADERS = {
    "User-Agent": "SmartPustakaCatalogBot/1.0 (Academic Library Project)",
    "Accept": "application/json",
}


def _normalize_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", title.lower())


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _extract_first_sentence(doc: dict[str, Any]) -> str:
    fs = doc.get("first_sentence")
    if isinstance(fs, list) and fs:
        candidate = str(fs[0])
    elif isinstance(fs, dict):
        candidate = str(fs.get("value") or "")
    elif isinstance(fs, str):
        candidate = fs
    else:
        return ""
    candidate = _clean_text(candidate)
    if len(candidate) > 220:
        candidate = candidate[:217].rsplit(" ", 1)[0] + "..."
    return candidate


def _extract_subjects(doc: dict[str, Any]) -> list[str]:
    raw_subjects = doc.get("subject") or []
    cleaned: list[str] = []
    seen: set[str] = set()
    for subj in raw_subjects:
        s = _clean_text(str(subj))
        if not s or len(s) > 45 or len(s) < 3:
            continue
        if any(ch in s for ch in ("--", ":", "/", "(", ")")):
            continue
        low = s.lower()
        if low in seen or low in ("accessible book", "protected daisy", "in library", "lending library"):
            continue
        seen.add(low)
        cleaned.append(s)
        if len(cleaned) >= 5:
            break
    return cleaned


def _build_synopsis(
    title: str,
    author: str,
    category_name: str,
    category_context: str,
    year: int | None,
    first_sentence: str,
    subjects: list[str],
) -> str:
    parts: list[str] = []
    year_str = f" (terbitan pertama {year})" if year else ""
    parts.append(f'"{title}" karya {author}{year_str} merupakan rujukan kategori {category_name}.')
    if first_sentence:
        parts.append(first_sentence)
    if subjects:
        parts.append(f"Topik kunci yang dibahas mencakup {', '.join(subjects)}.")
    parts.append(category_context)
    return _clean_text(" ".join(parts))


def _fetch_openlibrary_docs(query: str, limit: int = 35) -> list[dict[str, Any]]:
    params = urllib.parse.urlencode(
        {
            "q": query,
            "limit": limit,
            "fields": "key,title,author_name,cover_i,first_publish_year,subject,first_sentence",
        }
    )
    url = f"https://openlibrary.org/search.json?{params}"
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=25) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data.get("docs") or []


def scrape_catalog() -> list[dict[str, Any]]:
    books: list[dict[str, Any]] = []
    seen_titles: set[str] = set()

    for cat_idx, cat in enumerate(CATEGORIES):
        cat_name = cat["name"]
        target = cat["target"]
        context = cat["context"]
        print(f"[{cat_idx + 1}/{len(CATEGORIES)}] Scraping kategori '{cat_name}' (target {target})...")

        try:
            docs = _fetch_openlibrary_docs(cat["query"], limit=40)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            print(f"  ! Gagal fetch '{cat_name}': {exc}")
            continue

        collected = 0
        for doc in docs:
            title = _clean_text(str(doc.get("title") or ""))
            authors = doc.get("author_name") or []
            cover_i = doc.get("cover_i")

            if not title or len(title) < 2 or len(title) > 120:
                continue
            if not authors:
                continue
            if not isinstance(cover_i, int) or cover_i <= 0:
                continue

            norm = _normalize_title(title)
            if not norm or norm in seen_titles:
                continue

            author = _clean_text(str(authors[0]))
            if not author or len(author) > 80:
                continue

            year = doc.get("first_publish_year")
            year_int = int(year) if isinstance(year, int) and 1400 <= year <= 2026 else None
            first_sentence = _extract_first_sentence(doc)
            subjects = _extract_subjects(doc)

            synopsis = _build_synopsis(
                title=title,
                author=author,
                category_name=cat_name,
                category_context=context,
                year=year_int,
                first_sentence=first_sentence,
                subjects=subjects,
            )

            # Deterministic stock between 2 and 10
            stock = ((len(books) * 7 + cat_idx * 3) % 9) + 2
            cover_url = f"https://covers.openlibrary.org/b/id/{cover_i}-M.jpg"

            books.append(
                {
                    "title": title,
                    "author": author,
                    "category": cat_name,
                    "synopsis": synopsis,
                    "stock": stock,
                    "cover_url": cover_url,
                }
            )
            seen_titles.add(norm)
            collected += 1
            if collected >= target:
                break

        print(f"  -> terkumpul {collected} buku untuk '{cat_name}' (total sementara: {len(books)})")
        time.sleep(0.25)

    return books


def main() -> None:
    books = scrape_catalog()
    if len(books) < 100:
        raise RuntimeError(f"Jumlah buku hasil scraping ({len(books)}) kurang dari 100.")
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(json.dumps(books, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Berhasil menyimpan {len(books)} buku ke {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
