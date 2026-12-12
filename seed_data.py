"""Create deterministic demonstration data (100+ books, 15 users, 160+ loans) for SQLite and Turso."""

from __future__ import annotations

from datetime import date, timedelta
import json
from pathlib import Path
import sys

from database import BASE_DIR, get_connection, init_db, is_turso_enabled

SCRAPED_BOOKS_PATH = BASE_DIR / "data" / "scraped_books.json"

FALLBACK_BOOKS = [
    {
        "title": "Clean Code",
        "author": "Robert C. Martin",
        "category": "Teknologi",
        "synopsis": "Prinsip praktis menulis kode yang mudah dibaca, diuji, dan dirawat pada pengembangan perangkat lunak modern.",
        "stock": 4,
        "cover_url": "https://covers.openlibrary.org/b/id/14625765-M.jpg",
    },
    {
        "title": "Designing Data-Intensive Applications",
        "author": "Martin Kleppmann",
        "category": "Teknologi",
        "synopsis": "Konsep arsitektur sistem data, penyimpanan, replikasi, basis data, dan pemrosesan terdistribusi.",
        "stock": 3,
        "cover_url": "https://covers.openlibrary.org/b/id/8231996-M.jpg",
    },
]

# 15 users: 11 anggota (IDs 1..6, 11..15), 2 petugas (7..8), 2 pengelola (9..10).
# User 7 (rifa@example.com) intentionally has 0 borrowing history for cold-start fallback testing.
USERS = [
    (1, "Alya Pratama", "alya@example.com", "anggota"),
    (2, "Bagas Saputra", "bagas@example.com", "anggota"),
    (3, "Citra Lestari", "citra@example.com", "anggota"),
    (4, "Dimas Ramadhan", "dimas@example.com", "anggota"),
    (5, "Eka Wulandari", "eka@example.com", "anggota"),
    (6, "Fajar Nugroho", "fajar@example.com", "anggota"),
    (7, "Rifa Aulia", "rifa@example.com", "petugas"),
    (8, "Wildan Hakim", "wildan@example.com", "petugas"),
    (9, "Azrur Maulana", "azrur@example.com", "pengelola"),
    (10, "Mohammad Rosyiqul Faiq", "faiq@example.com", "pengelola"),
    (11, "Gita Permata", "gita@example.com", "anggota"),
    (12, "Hendra Wijaya", "hendra@example.com", "anggota"),
    (13, "Indah Kusuma", "indah@example.com", "anggota"),
    (14, "Joko Santoso", "joko@example.com", "anggota"),
    (15, "Kirana Putri", "kirana@example.com", "anggota"),
]

ANGGOTA_IDS = [1, 2, 3, 4, 5, 6, 11, 12, 13, 14, 15]

# Thematic clusters per anggota so TF-IDF history-based profiles are realistic
USER_CATEGORY_PREFS: dict[int, tuple[str, ...]] = {
    1: ("Ilmu Komputer", "Data Science", "Teknologi"),
    2: ("Ekonomi", "Manajemen"),
    3: ("Psikologi", "Filsafat"),
    4: ("Matematika", "Teknik", "Ilmu Komputer"),
    5: ("Sejarah", "Sastra", "Filsafat"),
    6: ("Hukum", "Ekonomi", "Sejarah"),
    11: ("Kesehatan", "Psikologi"),
    12: ("Teknologi", "Teknik", "Data Science"),
    13: ("Sastra", "Sejarah"),
    14: ("Manajemen", "Ekonomi", "Hukum"),
    15: ("Data Science", "Matematika", "Ilmu Komputer"),
}


def load_books_catalog() -> list[dict]:
    """Load scraped books JSON deterministically, with fallback if file is absent."""
    if SCRAPED_BOOKS_PATH.exists():
        data = json.loads(SCRAPED_BOOKS_PATH.read_text(encoding="utf-8"))
        if isinstance(data, list) and data:
            return data
    return FALLBACK_BOOKS


def _build_transactions(books: list[dict]) -> list[tuple]:
    """Generate 165 realistic borrowing records across the 11 anggota accounts."""
    by_category: dict[str, list[int]] = {}
    for book_id, book in enumerate(books, start=1):
        by_category.setdefault(book["category"], []).append(book_id)

    total_books = len(books)
    transactions: list[tuple] = []
    seen_active_pairs: set[tuple[int, int]] = set()

    # 15 transactions per anggota (11 * 15 = 165 transactions)
    tx_id = 1
    for u_idx, user_id in enumerate(ANGGOTA_IDS):
        preferred_cats = USER_CATEGORY_PREFS.get(user_id, ())
        preferred_pool: list[int] = []
        for cat in preferred_cats:
            preferred_pool.extend(by_category.get(cat, []))

        for k in range(15):
            if preferred_pool and k % 5 != 4:
                book_id = preferred_pool[(u_idx * 3 + k * 2) % len(preferred_pool)]
            else:
                book_id = ((tx_id * 11 + u_idx * 5) % total_books) + 1

            borrowed = date(2025, 1, 5) + timedelta(days=(tx_id * 2) % 340)
            due_dt = borrowed + timedelta(days=7)

            # Mix of dikembalikan (~82%), dipinjam (~13%), menunggu (~5%)
            if k == 14 and u_idx % 2 == 0 and (user_id, book_id) not in seen_active_pairs:
                status = "menunggu"
                returned_str = None
                fine = 0
                seen_active_pairs.add((user_id, book_id))
            elif k >= 12 and (user_id, book_id) not in seen_active_pairs:
                status = "dipinjam"
                returned_str = None
                fine = 0
                seen_active_pairs.add((user_id, book_id))
            else:
                status = "dikembalikan"
                loan_days = 4 + (tx_id % 9)  # 4..12 days (some overdue)
                returned_dt = borrowed + timedelta(days=loan_days)
                returned_str = returned_dt.isoformat()
                overdue = max(0, (returned_dt - due_dt).days)
                fine = overdue * 2000

            transactions.append(
                (
                    tx_id,
                    user_id,
                    book_id,
                    borrowed.isoformat(),
                    due_dt.isoformat(),
                    returned_str,
                    status,
                    fine,
                )
            )
            tx_id += 1

    return transactions


def _seed_target(books: list[dict], transactions: list[tuple], *, force_local: bool) -> str:
    target_label = "SQLite lokal (library.db)" if force_local else "Turso Cloud (libSQL)"
    init_db(force_local=force_local)
    with get_connection(force_local=force_local) as connection:
        connection.execute("DELETE FROM borrowings")
        connection.execute("DELETE FROM books")
        connection.execute("DELETE FROM users")

        connection.executemany(
            "INSERT INTO users (id, name, email, role) VALUES (?, ?, ?, ?)",
            USERS,
        )

        book_rows = [
            (
                index,
                book["title"],
                book["author"],
                book["category"],
                book["synopsis"],
                book.get("cover_url") or "",
                int(book["stock"]),
                int(book["stock"]),
            )
            for index, book in enumerate(books, start=1)
        ]
        connection.executemany(
            """
            INSERT INTO books (id, title, author, category, synopsis, cover_url, stock, total_stock)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            book_rows,
        )

        connection.executemany(
            """
            INSERT INTO borrowings (id, user_id, book_id, borrowed_at, due_date, returned_at, status, fine)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            transactions,
        )
        connection.commit()

    print(
        f"Seed selesai: {len(books)} buku, {len(USERS)} user, "
        f"{len(transactions)} transaksi -> {target_label}"
    )
    return target_label


def seed_database(mode: str = "auto") -> None:
    """Seed local SQLite and (when active) Turso cloud database."""
    books = load_books_catalog()
    transactions = _build_transactions(books)

    if mode == "local":
        _seed_target(books, transactions, force_local=True)
    elif mode == "turso":
        if not is_turso_enabled():
            raise RuntimeError("TURSO_DATABASE_URL / TURSO_AUTH_TOKEN belum diset.")
        _seed_target(books, transactions, force_local=False)
    else:
        # Always keep local library.db updated for offline fallback & pytest fixtures
        _seed_target(books, transactions, force_local=True)
        if is_turso_enabled():
            _seed_target(books, transactions, force_local=False)


if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else "auto"
    selected_mode = arg.lstrip("-") if arg in ("--local", "--turso", "--auto") else "auto"
    seed_database(mode=selected_mode)
