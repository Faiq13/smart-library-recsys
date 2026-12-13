"""Automated unit, DS component, and integration tests for Smart Library RecSys."""

from datetime import date, timedelta
from pathlib import Path
import shutil
import sqlite3

from fastapi.testclient import TestClient
import pytest

import database
from main import app
from routers.circulation import FINE_PER_DAY, _ensure_circulation_schema
from services.recommender_engine import RecommenderEngine


@pytest.fixture()
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Copy library.db into an isolated temporary path so tests never mutate repo data."""
    test_db = tmp_path / "test_library.db"
    source_db = Path(__file__).resolve().parent.parent / "library.db"
    if source_db.exists():
        shutil.copy2(source_db, test_db)
    monkeypatch.setattr(database, "DATABASE_PATH", test_db)
    database.init_db()
    _ensure_circulation_schema()
    return test_db


@pytest.fixture()
def empty_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create a fresh empty SQLite database with schema initialized."""
    test_db = tmp_path / "empty_library.db"
    monkeypatch.setattr(database, "DATABASE_PATH", test_db)
    database.init_db()
    _ensure_circulation_schema()
    return test_db


# =====================================================================
# 1. Vercel Serverless Compatibility Test
# =====================================================================


def test_vercel_database_path_copies_to_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    source_db = tmp_path / "bundled.db"
    sqlite3.connect(source_db).close()
    fake_tmp_db = tmp_path / "tmp_library.db"

    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setattr(database, "_SOURCE_DATABASE_PATH", source_db)
    monkeypatch.setattr(database, "VERCEL_TMP_DATABASE_PATH", fake_tmp_db, raising=False)

    # Verify behavior via a clean copy helper when /tmp/library.db does not exist yet
    resolved = database.resolve_database_path(tmp_path_override=fake_tmp_db)
    assert resolved == fake_tmp_db
    assert fake_tmp_db.exists()


# =====================================================================
# 2. Unit & Data Science Component Tests (RecommenderEngine)
# =====================================================================


def test_recommender_history_based_user(isolated_db: Path):
    engine = RecommenderEngine()
    result = engine.user_recommendations(user_id=1, limit=5)

    assert result["mode"] == "history-based"
    assert result["user"]["user_id"] == 1
    assert result["history_count"] > 0
    assert 1 <= len(result["recommendations"]) <= 5

    with database.get_connection() as conn:
        seen_ids = {
            row["book_id"]
            for row in conn.execute(
                "SELECT book_id FROM borrowings WHERE user_id = ? AND status IN ('dipinjam', 'dikembalikan')",
                (1,),
            ).fetchall()
        }

    for item in result["recommendations"]:
        assert item["book_id"] not in seen_ids
        assert 0.0 <= item["score"] <= 1.0
        assert 0.0 <= item["score_percent"] <= 100.0


def test_recommender_cold_start_popular_fallback(isolated_db: Path):
    engine = RecommenderEngine()
    # User 7 (petugas) has no borrowing history in seed_data.py
    result = engine.user_recommendations(user_id=7, limit=5)

    assert result["mode"] == "popular-fallback"
    assert result["user"]["user_id"] == 7
    assert result["history_count"] == 0
    assert len(result["recommendations"]) == 5

    for item in result["recommendations"]:
        assert 0.0 <= item["score"] <= 1.0
        assert 0.0 <= item["score_percent"] <= 100.0


def test_recommender_popular_fallback_without_borrowings_has_no_nan(empty_db: Path):
    with database.get_connection() as conn:
        conn.execute(
            "INSERT INTO users (id, name, email, role) VALUES (1, 'User Baru', 'baru@example.com', 'anggota')"
        )
        conn.execute(
            "INSERT INTO books (id, title, author, category, synopsis, stock, total_stock) "
            "VALUES (1, 'Clean Code', 'Robert Martin', 'Teknologi', 'Panduan menulis kode bersih.', 3, 3)"
        )
        conn.commit()

    engine = RecommenderEngine()
    result = engine.user_recommendations(user_id=1, limit=5)

    assert result["mode"] == "popular-fallback"
    assert len(result["recommendations"]) == 1
    assert result["recommendations"][0]["score"] == 0.0


def test_recommender_content_based_similar_books_and_score_range(isolated_db: Path):
    engine = RecommenderEngine()
    # Book 40 is Clean Code (Teknologi)
    result = engine.similar_books(book_id=40, limit=5)

    assert result["mode"] == "content-based"
    assert result["source_book"]["book_id"] == 40
    assert len(result["recommendations"]) == 5

    returned_ids = [item["book_id"] for item in result["recommendations"]]
    assert 40 not in returned_ids

    for item in result["recommendations"]:
        assert 0.0 <= item["score"] <= 1.0
        assert 0.0 <= item["score_percent"] <= 100.0

    scores = [item["score"] for item in result["recommendations"]]
    assert scores == sorted(scores, reverse=True)


# =====================================================================
# 3. End-to-End Integration Tests
# =====================================================================


def test_full_end_to_end_user_journey_and_recsys_shift(isolated_db: Path):
    client = TestClient(app)

    # 1. Registrasi anggota baru
    reg_res = client.post(
        "/auth/register",
        data={
            "name": "Budi Integrasi",
            "email": "budi.integrasi@example.com",
            "password": "password123",
            "confirm_password": "password123",
        },
        follow_redirects=False,
    )
    assert reg_res.status_code == 303
    assert reg_res.headers["location"].startswith("/auth/login?success=")

    with database.get_connection() as conn:
        user_row = conn.execute(
            "SELECT id, role FROM users WHERE email = ?",
            ("budi.integrasi@example.com",),
        ).fetchone()
    assert user_row is not None
    assert user_row["role"] == "anggota"
    new_user_id = user_row["id"]

    # Verifikasi guest tidak bisa mengakses API rekomendasi sebelum login
    guest_rec_res = client.get(f"/api/recommendations/user/{new_user_id}")
    assert guest_rec_res.status_code == 401

    # 2. Login sebagai anggota
    login_res = client.post(
        "/auth/login",
        data={"email": "budi.integrasi@example.com", "password": "password123"},
        follow_redirects=False,
    )
    assert login_res.status_code == 303
    assert login_res.headers["location"] == "/rekomendasi"
    assert login_res.cookies.get("user_role") == "anggota"

    # Verifikasi user baru awalnya berada pada mode popular-fallback
    initial_rec_res = client.get(f"/api/recommendations/user/{new_user_id}")
    assert initial_rec_res.status_code == 200
    initial_rec = initial_rec_res.json()
    assert initial_rec["mode"] == "popular-fallback"
    assert initial_rec["history_count"] == 0

    # 3. Tambah buku baru ke katalog sebagai petugas (RBAC: hanya petugas/pengelola)
    staff_client = TestClient(app)
    staff_login = staff_client.post(
        "/auth/login",
        data={"email": "rifa@example.com", "password": "123456"},
        follow_redirects=False,
    )
    assert staff_login.status_code == 303
    assert staff_login.cookies.get("user_role") == "petugas"

    add_book_res = staff_client.post(
        "/katalog/tambah",
        data={
            "title": "Arsitektur Microservices Python",
            "author": "Faiq Engineer",
            "category": "Teknologi",
            "synopsis": "Panduan membangun layanan FastAPI terdistribusi, basis data SQLite, dan deployment cloud.",
            "stock": 2,
        },
        follow_redirects=False,
    )
    assert add_book_res.status_code == 303
    assert add_book_res.headers["location"].startswith("/katalog?success=")

    with database.get_connection() as conn:
        book_row = conn.execute(
            "SELECT id, stock FROM books WHERE title = ?",
            ("Arsitektur Microservices Python",),
        ).fetchone()
    assert book_row is not None
    assert book_row["stock"] == 2
    new_book_id = book_row["id"]

    # Pastikan /katalog/{book_id} aman memanggil similar_books dan menampilkannya
    detail_res = client.get(f"/katalog/{new_book_id}")
    assert detail_res.status_code == 200
    assert "Arsitektur Microservices Python" in detail_res.text
    assert "Buku Serupa" in detail_res.text

    # 4. Ajukan peminjaman -> status 'menunggu', stok masih 2
    borrow_res = client.post(
        "/sirkulasi/pinjam",
        data={"user_id": new_user_id, "book_id": new_book_id},
        follow_redirects=False,
    )
    assert borrow_res.status_code == 303

    with database.get_connection() as conn:
        borrowing = conn.execute(
            "SELECT id, status FROM borrowings WHERE user_id = ? AND book_id = ?",
            (new_user_id, new_book_id),
        ).fetchone()
        stock_before_approve = conn.execute(
            "SELECT stock FROM books WHERE id = ?",
            (new_book_id,),
        ).fetchone()["stock"]
    assert borrowing is not None
    assert borrowing["status"] == "menunggu"
    assert stock_before_approve == 2
    borrowing_id = borrowing["id"]

    # Verifikasi setujui -> status 'dipinjam', stok berkurang menjadi 1
    approve_res = client.post(
        f"/sirkulasi/verifikasi/{borrowing_id}",
        data={"action": "setujui"},
        follow_redirects=False,
    )
    assert approve_res.status_code == 303

    with database.get_connection() as conn:
        approved_borrowing = conn.execute(
            "SELECT status FROM borrowings WHERE id = ?",
            (borrowing_id,),
        ).fetchone()
        stock_after_approve = conn.execute(
            "SELECT stock FROM books WHERE id = ?",
            (new_book_id,),
        ).fetchone()["stock"]
    assert approved_borrowing["status"] == "dipinjam"
    assert stock_after_approve == 1

    # 5. Simulasikan keterlambatan 3 hari lalu proses pengembalian & denda
    overdue_days = 3
    past_due = date.today() - timedelta(days=overdue_days)
    past_borrowed = past_due - timedelta(days=7)
    with database.get_connection() as conn:
        conn.execute(
            "UPDATE borrowings SET borrowed_at = ?, due_date = ? WHERE id = ?",
            (past_borrowed.isoformat(), past_due.isoformat(), borrowing_id),
        )
        conn.commit()

    return_res = client.post(
        f"/sirkulasi/kembali/{borrowing_id}",
        follow_redirects=False,
    )
    assert return_res.status_code == 303
    assert "6.000" in return_res.headers["location"]

    with database.get_connection() as conn:
        returned_borrowing = conn.execute(
            "SELECT status, returned_at, fine FROM borrowings WHERE id = ?",
            (borrowing_id,),
        ).fetchone()
        stock_after_return = conn.execute(
            "SELECT stock FROM books WHERE id = ?",
            (new_book_id,),
        ).fetchone()["stock"]
    assert returned_borrowing["status"] == "dikembalikan"
    assert returned_borrowing["returned_at"] == date.today().isoformat()
    assert returned_borrowing["fine"] == overdue_days * FINE_PER_DAY
    assert stock_after_return == 2

    # 6. Verifikasi perubahan rekomendasi user setelah meminjam buku Teknologi
    updated_rec_res = client.get(f"/api/recommendations/user/{new_user_id}")
    assert updated_rec_res.status_code == 200
    updated_rec = updated_rec_res.json()
    assert updated_rec["mode"] == "history-based"
    assert updated_rec["history_count"] == 1

    recommended_ids = [item["book_id"] for item in updated_rec["recommendations"]]
    assert new_book_id not in recommended_ids
    assert any(item["category"] == "Teknologi" for item in updated_rec["recommendations"])
    for item in updated_rec["recommendations"]:
        assert 0.0 <= item["score"] <= 1.0

    # Verifikasi analitik & export CSV tetap berjalan mulus pasca transaksi (akses petugas)
    assert staff_client.get("/analytics/laporan").status_code == 200
    assert staff_client.get("/analytics/laporan/export-csv").status_code == 200


def test_petugas_login_shows_anggota_navigation(isolated_db: Path):
    client = TestClient(app)

    # Login sebagai petugas bawaan (seed_data.py: rifa@example.com, password fallback '123456')
    login_res = client.post(
        "/auth/login",
        data={"email": "rifa@example.com", "password": "123456"},
        follow_redirects=False,
    )
    assert login_res.status_code == 303
    assert login_res.headers["location"] == "/auth/anggota"

    # Akses halaman lain (mis. /katalog) dengan cookie petugas -> sidebar punya link /auth/anggota
    catalog_res = client.get("/katalog")
    assert catalog_res.status_code == 200
    assert 'href="/auth/anggota"' in catalog_res.text
    assert "Manajemen Anggota" in catalog_res.text

    # Akses /auth/anggota berhasil
    anggota_res = client.get("/auth/anggota")
    assert anggota_res.status_code == 200
    assert "Manajemen Data Anggota" in anggota_res.text


# =====================================================================
# 4. Cover URL, 100+ Catalog, Standalone Auth & Turso Adapter Tests
# =====================================================================


def test_catalog_has_100_plus_books_with_cover_url(isolated_db: Path):
    client = TestClient(app)

    with database.get_connection() as conn:
        count = conn.execute("SELECT COUNT(*) AS total FROM books").fetchone()["total"]
        covered = conn.execute(
            "SELECT COUNT(*) AS total FROM books WHERE cover_url IS NOT NULL AND cover_url != ''"
        ).fetchone()["total"]
    assert count >= 100
    assert covered >= 100

    # Katalog & detail menampilkan cover image dengan onerror fallback
    catalog_res = client.get("/katalog")
    assert catalog_res.status_code == 200
    assert 'onerror="spCoverFallback(this)"' in catalog_res.text
    assert "covers.openlibrary.org" in catalog_res.text

    detail_res = client.get("/katalog/1")
    assert detail_res.status_code == 200
    assert 'onerror="spCoverFallback(this)"' in detail_res.text

    # API rekomendasi mengembalikan 401 untuk guest, dan mengembalikan cover_url setelah login
    assert client.get("/api/recommendations/similar/1").status_code == 401
    client.post(
        "/auth/login",
        data={"email": "alya@example.com", "password": "123456"},
        follow_redirects=False,
    )
    sim_res = client.get("/api/recommendations/similar/1")
    assert sim_res.status_code == 200
    sim_data = sim_res.json()
    assert "cover_url" in sim_data["source_book"]
    assert all("cover_url" in item and item["cover_url"] for item in sim_data["recommendations"])


def test_standalone_login_and_register_pages_detached_from_dashboard(isolated_db: Path):
    client = TestClient(app)

    login_res = client.get("/auth/login")
    assert login_res.status_code == 200
    assert 'id="app-sidebar"' not in login_res.text
    assert 'class="sp-topbar' not in login_res.text
    assert 'action="/auth/login"' in login_res.text
    assert 'name="email"' in login_res.text
    assert 'name="password"' in login_res.text
    assert "INDX·SP" not in login_res.text
    assert "FR·01" not in login_res.text
    assert 'href="/"' in login_res.text
    assert 'href="/katalog"' in login_res.text

    reg_res = client.get("/auth/register")
    assert reg_res.status_code == 200
    assert 'id="app-sidebar"' not in reg_res.text
    assert 'class="sp-topbar' not in reg_res.text
    assert 'action="/auth/register"' in reg_res.text
    assert 'name="name"' in reg_res.text
    assert 'name="confirm_password"' in reg_res.text
    assert "INDX·SP" not in reg_res.text
    assert "FR·01" not in reg_res.text


def test_turso_row_and_pytest_fallback(isolated_db: Path):
    # Even if .env defines Turso vars, isolated_db overrides DATABASE_PATH -> local SQLite
    assert database.is_turso_enabled() is False

    row = database.TursoRow(["id", "title"], [42, "Clean Code"])
    assert row["id"] == 42
    assert row["title"] == "Clean Code"
    assert row[0] == 42
    assert row[1] == "Clean Code"
    assert dict(row) == {"id": 42, "title": "Clean Code"}
    assert row.values() == (42, "Clean Code")


# =====================================================================
# 5. Clean Login, Public Landing, RBAC Isolation & Instant AJAX Borrow
# =====================================================================


def test_login_hides_demo_credentials_and_guest_gets_public_landing(isolated_db: Path):
    client = TestClient(app)

    login_res = client.get("/auth/login")
    assert login_res.status_code == 200
    assert "Akun demo siap uji" not in login_res.text
    assert "alya@example.com" not in login_res.text
    assert "rifa@example.com" not in login_res.text
    assert "faiq@example.com" not in login_res.text
    assert "123456" not in login_res.text

    landing_res = client.get("/")
    assert landing_res.status_code == 200
    assert 'id="app-sidebar"' not in landing_res.text
    assert 'href="/auth/login"' in landing_res.text
    assert 'href="/auth/register"' in landing_res.text
    assert 'href="/katalog"' in landing_res.text


def test_rbac_anggota_isolation_and_analytics_redirect(isolated_db: Path):
    client = TestClient(app)

    login_res = client.post(
        "/auth/login",
        data={"email": "alya@example.com", "password": "123456"},
        follow_redirects=False,
    )
    assert login_res.status_code == 303
    assert login_res.cookies.get("user_role") == "anggota"

    # 1. Anggota dilarang mengakses /analytics/laporan -> 303 ke /?error=...
    analytics_res = client.get("/analytics/laporan", follow_redirects=False)
    assert analytics_res.status_code == 303
    assert analytics_res.headers["location"].startswith("/?error=")

    # 2. Sidebar anggota menyembunyikan /analytics/laporan & /auth/anggota, label menjadi Riwayat pinjaman saya
    home_res = client.get("/")
    assert home_res.status_code == 200
    assert 'id="app-sidebar"' in home_res.text
    assert "Riwayat pinjaman saya" in home_res.text
    assert 'href="/analytics/laporan"' not in home_res.text
    assert 'href="/auth/anggota"' not in home_res.text

    # 3. /sirkulasi versi anggota hanya menampilkan riwayat pribadi tanpa transaksi anggota lain
    sirkulasi_res = client.get("/sirkulasi")
    assert sirkulasi_res.status_code == 200
    assert "Riwayat Pinjaman Saya" in sirkulasi_res.text
    assert 'id="staff-borrow-form"' not in sirkulasi_res.text
    assert "bagas@example.com" not in sirkulasi_res.text
    assert "citra@example.com" not in sirkulasi_res.text

    # 4. Anggota dilarang meminjam atas nama user_id lain -> HTTP 403
    forged_res = client.post(
        "/sirkulasi/pinjam",
        data={"user_id": 2, "book_id": 1},
        headers={"Accept": "application/json"},
        follow_redirects=False,
    )
    assert forged_res.status_code == 403
    assert forged_res.json()["ok"] is False


def test_instant_ajax_borrow_returns_json_without_redirect(isolated_db: Path):
    client = TestClient(app)

    # Login sebagai anggota (Alya, user_id=1)
    login_res = client.post(
        "/auth/login",
        data={"email": "alya@example.com", "password": "123456"},
        follow_redirects=False,
    )
    assert login_res.status_code == 303

    # Cari buku dengan stock > 0 yang belum aktif dipinjam/menunggu oleh user 1
    with database.get_connection() as conn:
        book_row = conn.execute(
            """
            SELECT id FROM books
            WHERE stock > 0
              AND id NOT IN (
                  SELECT book_id FROM borrowings
                  WHERE user_id = 1 AND status IN ('menunggu', 'dipinjam')
              )
            ORDER BY id DESC
            LIMIT 1
            """
        ).fetchone()
    assert book_row is not None
    target_book_id = book_row["id"]

    res = client.post(
        "/sirkulasi/pinjam",
        data={"book_id": target_book_id},
        headers={"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"},
        follow_redirects=False,
    )
    assert res.status_code == 200
    payload = res.json()
    assert payload["ok"] is True
    assert payload["status"] == "menunggu"
    assert payload["book_id"] == target_book_id
    assert payload["borrowing_id"] is not None


def test_catalog_crud_hidden_and_blocked_for_anggota_and_guest(isolated_db: Path):
    # 1. Guest tidak melihat tombol/form CRUD dan ditolak 403 pada POST CRUD
    guest_client = TestClient(app)
    guest_catalog = guest_client.get("/katalog")
    assert guest_catalog.status_code == 200
    assert "Tambah buku baru" not in guest_catalog.text
    assert 'id="form-tambah"' not in guest_catalog.text
    assert 'action="/katalog/edit/' not in guest_catalog.text
    assert 'action="/katalog/hapus/' not in guest_catalog.text
    assert "spBorrowBook(this," not in guest_catalog.text
    assert "Masuk untuk Meminjam" in guest_catalog.text

    assert guest_client.post(
        "/katalog/tambah",
        data={"title": "X", "author": "Y", "category": "Z", "synopsis": "S", "stock": 1},
    ).status_code == 403
    assert guest_client.post(
        "/katalog/edit/1",
        data={"title": "X", "author": "Y", "category": "Z", "synopsis": "S", "stock": 1},
    ).status_code == 403
    assert guest_client.post("/katalog/hapus/1").status_code == 403

    # 2. Anggota tidak melihat tombol/form CRUD dan ditolak 403 pada POST CRUD
    member_client = TestClient(app)
    login_member = member_client.post(
        "/auth/login",
        data={"email": "alya@example.com", "password": "123456"},
        follow_redirects=False,
    )
    assert login_member.status_code == 303
    assert login_member.cookies.get("user_role") == "anggota"

    member_catalog = member_client.get("/katalog")
    assert member_catalog.status_code == 200
    assert "Tambah buku baru" not in member_catalog.text
    assert 'id="form-tambah"' not in member_catalog.text
    assert 'action="/katalog/edit/' not in member_catalog.text
    assert 'action="/katalog/hapus/' not in member_catalog.text
    assert "Pinjam Buku" in member_catalog.text

    assert member_client.post(
        "/katalog/tambah",
        data={"title": "X", "author": "Y", "category": "Z", "synopsis": "S", "stock": 1},
    ).status_code == 403
    assert member_client.post(
        "/katalog/edit/1",
        data={"title": "X", "author": "Y", "category": "Z", "synopsis": "S", "stock": 1},
    ).status_code == 403
    assert member_client.post("/katalog/hapus/1").status_code == 403

    # Detail buku & rekomendasi juga menyediakan tombol Pinjam Buku instan
    detail_res = member_client.get("/katalog/1")
    assert detail_res.status_code == 200
    assert "spBorrowBook(this," in detail_res.text

    rec_res = member_client.get("/rekomendasi")
    assert rec_res.status_code == 200
    assert "spBorrowBook(this," in rec_res.text

    # 3. Petugas melihat CRUD katalog & searchable book picker pada /sirkulasi
    staff_client = TestClient(app)
    login_staff = staff_client.post(
        "/auth/login",
        data={"email": "rifa@example.com", "password": "123456"},
        follow_redirects=False,
    )
    assert login_staff.status_code == 303
    staff_catalog = staff_client.get("/katalog")
    assert staff_catalog.status_code == 200
    assert "Tambah buku baru" in staff_catalog.text
    assert 'id="form-tambah"' in staff_catalog.text
    assert 'action="/katalog/edit/' in staff_catalog.text
    assert 'action="/katalog/hapus/' in staff_catalog.text

    staff_circ = staff_client.get("/sirkulasi")
    assert staff_circ.status_code == 200
    assert 'id="staff-borrow-form"' in staff_circ.text
    assert 'id="book-search-input"' in staff_circ.text


def test_member_circulation_qr_and_category_chart_with_empty_state(isolated_db: Path):
    # 1. Anggota dengan riwayat + pinjaman aktif melihat QR Bukti Pinjam & grafik kategori
    member_client = TestClient(app)
    member_client.post(
        "/auth/login",
        data={"email": "alya@example.com", "password": "123456"},
        follow_redirects=False,
    )
    # Pastikan minimal ada 1 transaksi status 'menunggu'
    with database.get_connection() as conn:
        book_row = conn.execute(
            """
            SELECT id FROM books
            WHERE stock > 0
              AND id NOT IN (SELECT book_id FROM borrowings WHERE user_id = 1 AND status IN ('menunggu', 'dipinjam'))
            LIMIT 1
            """
        ).fetchone()
    assert book_row is not None
    borrow_res = member_client.post(
        "/sirkulasi/pinjam",
        data={"book_id": book_row["id"]},
        headers={"Accept": "application/json"},
    )
    assert borrow_res.status_code == 200
    borrowing_id = borrow_res.json()["borrowing_id"]

    circ_res = member_client.get("/sirkulasi")
    assert circ_res.status_code == 200
    assert f"SP-TRX-{borrowing_id}" in circ_res.text
    assert "Lihat QR Bukti Pinjam" in circ_res.text
    assert 'id="memberCategoryChart"' in circ_res.text

    # 2. Anggota baru tanpa riwayat melihat empty state grafik kategori
    new_client = TestClient(app)
    new_client.post(
        "/auth/register",
        data={
            "name": "Anggota Baru Kosong",
            "email": "kosong@example.com",
            "password": "password123",
            "confirm_password": "password123",
        },
        follow_redirects=False,
    )
    new_client.post(
        "/auth/login",
        data={"email": "kosong@example.com", "password": "password123"},
        follow_redirects=False,
    )
    empty_circ = new_client.get("/sirkulasi")
    assert empty_circ.status_code == 200
    assert 'id="member-category-empty"' in empty_circ.text
    assert "Belum ada statistik kategori bacaan" in empty_circ.text


def test_turso_cache_invalidation_and_tfidf_matrix_caching(isolated_db: Path):
    assert database.TURSO_CACHE_TTL_SECONDS == 45.0
    assert database._is_cacheable_select("SELECT * FROM books") is True
    assert database._is_write_or_ddl("INSERT INTO books VALUES (1)") is True
    assert database._is_write_or_ddl("UPDATE books SET stock = 1") is True
    assert database._is_write_or_ddl("DELETE FROM books WHERE id = 1") is True

    # Verifikasi TF-IDF matrix di-cache pada panggilan berulang dengan fingerprint sama
    engine = RecommenderEngine()
    books_a, matrix_a, _ = engine._load_books_and_matrix()
    books_b, matrix_b, _ = engine._load_books_and_matrix()
    assert not books_a.empty
    assert matrix_a is matrix_b
    assert books_a is books_b


def test_recommendations_rbac_isolation_and_mode2_filters(isolated_db: Path):
    # 1. Login sebagai anggota (Alya, user_id=1)
    member_client = TestClient(app)
    login_res = member_client.post(
        "/auth/login",
        data={"email": "alya@example.com", "password": "123456"},
        follow_redirects=False,
    )
    assert login_res.status_code == 303
    assert login_res.cookies.get("user_role") == "anggota"

    # Akses API rekomendasi milik sendiri -> 200 OK
    own_api = member_client.get("/api/recommendations/user/1")
    assert own_api.status_code == 200
    assert own_api.json()["user"]["user_id"] == 1

    # Akses API rekomendasi milik anggota lain -> 403 Forbidden
    other_api = member_client.get("/api/recommendations/user/2")
    assert other_api.status_code == 403
    assert other_api.json()["detail"] == "Anggota hanya dapat mengakses rekomendasi untuk akunnya sendiri."

    # Halaman /rekomendasi untuk anggota: tanpa dropdown user lain, ada kartu identitas & filter Mode 02
    member_page = member_client.get("/rekomendasi")
    assert member_page.status_code == 200
    assert '<select id="user-id"' not in member_page.text
    assert "Bagas" not in member_page.text
    assert "Citra" not in member_page.text
    assert "Perbarui rekomendasi saya" in member_page.text
    assert 'id="ref-book-search"' in member_page.text
    assert 'id="ref-book-category"' in member_page.text
    assert 'id="ref-book-count"' in member_page.text

    # 2. Guest di /rekomendasi: wajib diarahkan (303) ke /auth/login
    guest_client = TestClient(app)
    guest_page = guest_client.get("/rekomendasi", follow_redirects=False)
    assert guest_page.status_code == 303
    assert guest_page.headers["location"] == "/auth/login"

    # 3. Petugas di /rekomendasi: tetap dapat memilih anggota lain
    staff_client = TestClient(app)
    staff_client.post(
        "/auth/login",
        data={"email": "rifa@example.com", "password": "123456"},
        follow_redirects=False,
    )
    staff_page = staff_client.get("/rekomendasi")
    assert staff_page.status_code == 200
    assert '<select id="user-id"' in staff_page.text
    assert staff_client.get("/api/recommendations/user/2").status_code == 200


def test_guest_access_locked_down_and_no_internal_spec_leaks(isolated_db: Path):
    guest = TestClient(app)

    # 1. Landing page publik mandiri tanpa sidebar dashboard atau menu sirkulasi
    landing = guest.get("/")
    assert landing.status_code == 200
    assert 'id="app-sidebar"' not in landing.text
    assert 'href="/sirkulasi"' not in landing.text
    assert 'href="/analytics/laporan"' not in landing.text
    assert 'href="/auth/anggota"' not in landing.text
    assert 'href="/auth/login"' in landing.text
    assert 'href="/auth/register"' in landing.text
    assert 'href="/katalog"' in landing.text

    # 2. /beranda & /dashboard redirect ke /auth/login
    for path in ("/beranda", "/dashboard"):
        res = guest.get(path, follow_redirects=False)
        assert res.status_code == 303
        assert res.headers["location"] == "/auth/login"

    # 3. Halaman terproteksi redirect 303 ke /auth/login untuk guest
    for path in (
        "/sirkulasi",
        "/rekomendasi",
        "/analytics/laporan",
        "/analytics/laporan/export-csv",
        "/auth/anggota",
    ):
        res = guest.get(path, follow_redirects=False)
        assert res.status_code == 303, f"Expected 303 on {path}, got {res.status_code}"
        assert res.headers["location"].startswith("/auth/login"), f"Unexpected location on {path}: {res.headers['location']}"

    # 4. Endpoint mutasi sirkulasi & API rekomendasi mengembalikan 401 untuk guest
    for method_path, payload in (
        ("/sirkulasi/pinjam", {"book_id": 1, "user_id": 1}),
        ("/sirkulasi/verifikasi/1", {"action": "setujui"}),
        ("/sirkulasi/kembali/1", {}),
        ("/sirkulasi/kembalikan/1", {}),
    ):
        res = guest.post(method_path, data=payload, follow_redirects=False)
        assert res.status_code == 401, f"Expected 401 on POST {method_path}, got {res.status_code}"
        assert res.json()["detail"] == "Silakan login terlebih dahulu."

    assert guest.get("/api/recommendations/user/1").status_code == 401
    assert guest.get("/api/recommendations/similar/1").status_code == 401

    # 5. Katalog publik baca-saja: tanpa menu dashboard di sidebar dan tanpa tombol Pinjam Buku
    cat_res = guest.get("/katalog")
    assert cat_res.status_code == 200
    assert 'href="/sirkulasi"' not in cat_res.text
    assert 'href="/rekomendasi"' not in cat_res.text
    assert 'href="/analytics/laporan"' not in cat_res.text
    assert 'href="/auth/anggota"' not in cat_res.text
    assert "Masuk untuk Meminjam" in cat_res.text
    assert "spBorrowBook(this," not in cat_res.text

    detail_res = guest.get("/katalog/1")
    assert detail_res.status_code == 200
    assert "Masuk untuk Meminjam" in detail_res.text
    assert "spBorrowBook(this," not in detail_res.text

    # 6. Anggota mengakses /auth/anggota diarahkan ke /
    member = TestClient(app)
    member.post(
        "/auth/login",
        data={"email": "alya@example.com", "password": "123456"},
        follow_redirects=False,
    )
    member_users = member.get("/auth/anggota", follow_redirects=False)
    assert member_users.status_code == 303
    assert member_users.headers["location"].startswith("/?error=")

    # 7. Pastikan tidak ada kebocoran teks spesifikasi internal (FR-0x, FR·0x, INDX)
    staff = TestClient(app)
    staff.post(
        "/auth/login",
        data={"email": "rifa@example.com", "password": "123456"},
        follow_redirects=False,
    )
    pages_to_check = [
        landing.text,
        cat_res.text,
        detail_res.text,
        guest.get("/auth/login").text,
        guest.get("/auth/register").text,
        staff.get("/").text,
        staff.get("/sirkulasi").text,
        staff.get("/rekomendasi").text,
        staff.get("/analytics/laporan").text,
        staff.get("/auth/anggota").text,
    ]
    for html in pages_to_check:
        for forbidden in ("FR-01", "FR-02", "FR-03", "FR-04", "FR-05", "FR·01", "FR·02", "FR·03", "FR·04", "FR·05", "INDX"):
            assert forbidden not in html, f"Forbidden internal spec token '{forbidden}' found in HTML"


