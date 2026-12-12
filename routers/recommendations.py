"""FR-04 recommendation API and interactive demonstration page."""

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from database import BASE_DIR, get_connection
from services.recommender_engine import RecommenderEngine

router = APIRouter(prefix="/api/recommendations", tags=["FR-04 Recommendations"])
page_router = APIRouter(tags=["FR-04 Web"])
templates = Jinja2Templates(directory=BASE_DIR / "templates")
engine = RecommenderEngine()


@router.get("/user/{user_id}")
def recommend_for_user(request: Request, user_id: int, limit: int = 5):
    session_role = (request.cookies.get("user_role") or "").strip().lower()
    session_user_id_raw = request.cookies.get("user_id")
    session_uid = (
        int(session_user_id_raw)
        if session_user_id_raw and session_user_id_raw.isdigit()
        else None
    )

    if session_role == "anggota" and (session_uid is None or user_id != session_uid):
        raise HTTPException(
            status_code=403,
            detail="Anggota hanya dapat mengakses rekomendasi untuk akunnya sendiri.",
        )

    try:
        return engine.user_recommendations(user_id, limit=max(1, min(limit, 20)))
    except ValueError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.get("/similar/{book_id}")
def similar_to_book(book_id: int, limit: int = 5):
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
    user_role = (request.cookies.get("user_role") or "").strip().lower() or None
    user_id_raw = request.cookies.get("user_id")
    user_id = int(user_id_raw) if user_id_raw and user_id_raw.isdigit() else None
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
