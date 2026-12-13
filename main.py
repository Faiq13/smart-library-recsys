"""FastAPI entry point for Smart Library RecSys."""

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from database import get_connection, init_db
from routers import analytics, auth, books, circulation, recommendations
from services.recommender_engine import RecommenderEngine

BASE_DIR = Path(__file__).resolve().parent
init_db()
app = FastAPI(
    title="SmartPustaka",
    version="1.0.0",
    description="Sistem perpustakaan digital, sirkulasi, dan rekomendasi buku",
)
VALID_ROLES = {"anggota", "petugas", "pengelola"}
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=BASE_DIR / "templates")

app.include_router(auth.router)
app.include_router(books.router)
app.include_router(circulation.router)
app.include_router(recommendations.router)
app.include_router(recommendations.page_router)
app.include_router(analytics.router)


def _load_home_snapshot() -> dict:
    """Build real workspace metrics and a live TF-IDF specimen from SQLite."""
    stats = {
        "total_books": 0,
        "available_stock": 0,
        "total_stock": 0,
        "active_loans": 0,
        "pending_loans": 0,
        "total_transactions": 0,
        "categories_count": 0,
    }
    featured_book = None
    specimen_matches = []
    preview_books = []

    try:
        with get_connection() as conn:
            book_agg = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_books,
                    COALESCE(SUM(stock), 0) AS available_stock,
                    COALESCE(SUM(total_stock), 0) AS total_stock,
                    COUNT(DISTINCT category) AS categories_count
                FROM books
                """
            ).fetchone()
            if book_agg:
                stats["total_books"] = int(book_agg["total_books"] or 0)
                stats["available_stock"] = int(book_agg["available_stock"] or 0)
                stats["total_stock"] = int(book_agg["total_stock"] or 0)
                stats["categories_count"] = int(book_agg["categories_count"] or 0)

            loan_agg = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_transactions,
                    COALESCE(SUM(CASE WHEN status = 'dipinjam' THEN 1 ELSE 0 END), 0) AS active_loans,
                    COALESCE(SUM(CASE WHEN status = 'menunggu' THEN 1 ELSE 0 END), 0) AS pending_loans
                FROM borrowings
                """
            ).fetchone()
            if loan_agg:
                stats["total_transactions"] = int(loan_agg["total_transactions"] or 0)
                stats["active_loans"] = int(loan_agg["active_loans"] or 0)
                stats["pending_loans"] = int(loan_agg["pending_loans"] or 0)

            top_rows = conn.execute(
                """
                SELECT b.id, b.title, b.author, b.category, b.cover_url, b.stock, b.total_stock, COUNT(br.id) AS loan_count
                FROM books b
                LEFT JOIN borrowings br ON br.book_id = b.id
                GROUP BY b.id
                ORDER BY loan_count DESC, b.id ASC
                LIMIT 5
                """
            ).fetchall()
            if top_rows:
                featured_book = dict(top_rows[0])
                preview_books = [dict(r) for r in top_rows[1:5]]

        if featured_book:
            rec_payload = RecommenderEngine().similar_books(book_id=int(featured_book["id"]), limit=3)
            specimen_matches = rec_payload.get("recommendations", [])
    except Exception:
        pass

    return {
        "home_stats": stats,
        "featured_book": featured_book,
        "specimen_matches": specimen_matches,
        "preview_books": preview_books,
    }


def _is_authenticated(request: Request) -> bool:
    session_role = (request.cookies.get("user_role") or "").strip().lower()
    session_user_id = (request.cookies.get("user_id") or "").strip()
    return bool(session_user_id.isdigit() and session_role in VALID_ROLES)


def _render_dashboard_home(request: Request):
    snapshot = _load_home_snapshot()
    context = {
        "active_page": "home",
        "page_title": "SmartPustaka · Ruang Kerja Perpustakaan Kampus",
        "content_only": False,
        "error": request.query_params.get("error"),
        **snapshot,
    }
    return templates.TemplateResponse(
        request=request,
        name="base.html",
        context=context,
    )


@app.get("/", include_in_schema=False)
def home(request: Request):
    if not _is_authenticated(request):
        snapshot = _load_home_snapshot()
        return templates.TemplateResponse(
            request=request,
            name="landing.html",
            context={
                "page_title": "SmartPustaka · Perpustakaan Digital Kampus",
                **snapshot,
            },
        )

    return _render_dashboard_home(request)


@app.get("/beranda", include_in_schema=False)
@app.get("/dashboard", include_in_schema=False)
def dashboard_alias(request: Request):
    if not _is_authenticated(request):
        return RedirectResponse(url="/auth/login", status_code=303)
    return _render_dashboard_home(request)


@app.get("/health", tags=["System"])
def health():
    return {"status": "ok", "service": "smart-library-recsys"}
