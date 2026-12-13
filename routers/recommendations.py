"""Recommendation API and personalized book recommendation page."""

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from database import BASE_DIR, get_connection
from services.recommender_engine import RecommenderEngine

router = APIRouter(prefix="/api/recommendations", tags=["Recommendations"])
page_router = APIRouter(tags=["Recommendations Web"])
templates = Jinja2Templates(directory=BASE_DIR / "templates")
engine = RecommenderEngine()

VALID_ROLES = {"anggota", "petugas", "pengelola"}


def _get_authenticated_session(request: Request) -> tuple[int, str] | None:
    session_role = (request.cookies.get("user_role") or "").strip().lower()
    session_user_id_raw = (request.cookies.get("user_id") or "").strip()
    if not session_user_id_raw.isdigit() or session_role not in VALID_ROLES:
        return None
    return int(session_user_id_raw), session_role


@router.get("/user/{user_id}")
def recommend_for_user(request: Request, user_id: int, limit: int = 5):
    session = _get_authenticated_session(request)
    if session is None:
        raise HTTPException(status_code=401, detail="Silakan login terlebih dahulu.")

    session_uid, session_role = session
    if session_role == "anggota" and user_id != session_uid:
        raise HTTPException(
            status_code=403,
            detail="Anggota hanya dapat mengakses rekomendasi untuk akunnya sendiri.",
        )

    try:
        return engine.user_recommendations(user_id, limit=max(1, min(limit, 20)))
    except ValueError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.get("/similar/{book_id}")
def similar_to_book(request: Request, book_id: int, limit: int = 5):
    session = _get_authenticated_session(request)
    if session is None:
        raise HTTPException(status_code=401, detail="Silakan login terlebih dahulu.")

    try:
        return engine.similar_books(book_id, limit=max(1, min(limit, 20)))
    except ValueError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


def _load_page_options(user_role: str | None, user_id: int | None):
    with get_connection() as connection:
        if user_role in ("petugas", "pengelola"):
            users = connection.execute(
                "SELECT id, name, role FROM users ORDER BY id"
            ).fetchall()
        elif user_role == "anggota" and user_id is not None:
            users = connection.execute(
                "SELECT id, name, role FROM users WHERE id = ?",
                (user_id,),
            ).fetchall()
        else:
            users = []

        books = [
            dict(row)
            for row in connection.execute(
                "SELECT id, title, author, category FROM books ORDER BY id"
            ).fetchall()
        ]
        categories = [
            row["category"]
            for row in connection.execute(
                """
                SELECT DISTINCT category
                FROM books
                WHERE category IS NOT NULL AND category != ''
                ORDER BY category ASC
                """
            ).fetchall()
        ]
    return users, books, categories


@page_router.get("/rekomendasi", response_class=HTMLResponse)
def recommendations_page(request: Request):
    session = _get_authenticated_session(request)
    if session is None:
        return RedirectResponse(url="/auth/login", status_code=303)

    user_id, user_role = session
    user_nama = request.cookies.get("user_nama") or "Anggota"

    users, books, categories = _load_page_options(user_role, user_id)
    if user_role == "anggota" and users:
        user_nama = users[0]["name"]

    return templates.TemplateResponse(
        request=request,
        name="recommendations.html",
        context={
            "users": users,
            "books": books,
            "categories": categories,
            "user_role": user_role,
            "user_id": user_id,
            "user_nama": user_nama,
            "active_page": "recommendations",
            "page_title": "Rekomendasi Buku — SmartPustaka",
        },
    )
