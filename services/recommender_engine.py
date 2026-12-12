"""Hybrid recommendation engine for FR-04 with fingerprint-based TF-IDF matrix caching."""

from __future__ import annotations

import os
import threading
from typing import Any

import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

import database
from database import get_connection

_CACHE_LOCK = threading.Lock()
_MODEL_CACHE: dict[tuple[str, str], dict[str, Any]] = {}


def _db_cache_scope() -> tuple[str, str]:
    if database.is_turso_enabled():
        return ("turso", os.environ.get("TURSO_DATABASE_URL", "").strip())
    return ("sqlite", str(database.DATABASE_PATH))


def clear_recommender_cache() -> None:
    """Clear cached TF-IDF matrices (useful for manual resets)."""
    with _CACHE_LOCK:
        _MODEL_CACHE.clear()


class RecommenderEngine:
    """Content and borrowing-history recommender for library books."""

    def _get_fingerprint(self, connection: Any) -> tuple[int, int, int, int]:
        row = connection.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM books) AS total_books,
                (SELECT COALESCE(MAX(id), 0) FROM books) AS max_book_id,
                (SELECT COUNT(*) FROM borrowings) AS total_borrowings,
                (SELECT COALESCE(MAX(id), 0) FROM borrowings) AS max_borrowing_id
            """
        ).fetchone()
        if row is None:
            return (0, 0, 0, 0)
        return (
            int(row["total_books"] or 0),
            int(row["max_book_id"] or 0),
            int(row["total_borrowings"] or 0),
            int(row["max_borrowing_id"] or 0),
        )

    def _load_books_and_matrix(self) -> tuple[pd.DataFrame, Any, pd.DataFrame]:
        scope = _db_cache_scope()
        with get_connection() as connection:
            fingerprint = self._get_fingerprint(connection)
            with _CACHE_LOCK:
                entry = _MODEL_CACHE.get(scope)
                if entry is not None and entry["fingerprint"] == fingerprint:
                    return entry["books"], entry["matrix"], entry["popularity"]

            frame = pd.read_sql_query(
                "SELECT id, title, author, category, synopsis, cover_url, stock FROM books ORDER BY id",
                connection,
            )
            popularity = pd.read_sql_query(
                "SELECT book_id, COUNT(*) AS borrow_count FROM borrowings WHERE status IN ('dipinjam', 'dikembalikan') GROUP BY book_id",
                connection,
            )

        if frame.empty:
            matrix = None
        else:
            frame["features"] = (
                frame["category"].fillna("")
                + " "
                + frame["title"].fillna("")
                + " "
                + frame["synopsis"].fillna("")
            )
            vectorizer = TfidfVectorizer(lowercase=True, ngram_range=(1, 2), max_features=5000)
            matrix = vectorizer.fit_transform(frame["features"])

        with _CACHE_LOCK:
            _MODEL_CACHE[scope] = {
                "fingerprint": fingerprint,
                "books": frame,
                "matrix": matrix,
                "popularity": popularity,
            }
        return frame, matrix, popularity

    @staticmethod
    def _book_payload(row: pd.Series, score: float, reason: str) -> dict[str, Any]:
        raw_cover = row["cover_url"] if "cover_url" in row and pd.notna(row["cover_url"]) else ""
        return {
            "book_id": int(row["id"]),
            "title": str(row["title"]),
            "author": str(row["author"]),
            "category": str(row["category"]),
            "cover_url": str(raw_cover),
            "stock": int(row["stock"]),
            "score": round(float(score), 4),
            "score_percent": round(float(score) * 100, 2),
            "reason": reason,
        }

    def similar_books(self, book_id: int, limit: int = 5) -> dict[str, Any]:
        """Return books close to one selected book by TF-IDF cosine similarity."""
        books, matrix, _ = self._load_books_and_matrix()
        if books.empty or matrix is None:
            raise ValueError("Belum ada data buku")
        matches = books.index[books["id"] == book_id].tolist()
        if not matches:
            raise ValueError(f"Buku dengan id {book_id} tidak ditemukan")

        selected_index = matches[0]
        scores = cosine_similarity(matrix[selected_index], matrix).ravel()
        ranked = books.assign(_score=scores).drop(index=selected_index)
        ranked = ranked.sort_values(["_score", "id"], ascending=[False, True]).head(limit)
        selected = books.loc[selected_index]
        items = [
            self._book_payload(
                row,
                max(0.0, min(1.0, row["_score"])),
                f"Mirip dengan buku pilihan pada tema {selected['category']} dan konteks sinopsis.",
            )
            for _, row in ranked.iterrows()
        ]
        return {
            "mode": "content-based",
            "source_book": {
                "book_id": int(selected["id"]),
                "title": str(selected["title"]),
                "category": str(selected["category"]),
                "cover_url": str(selected["cover_url"]) if "cover_url" in selected and pd.notna(selected["cover_url"]) else "",
            },
            "recommendations": items,
        }

    def user_recommendations(self, user_id: int, limit: int = 5) -> dict[str, Any]:
        """Recommend unseen books from a user's history, with popularity fallback."""
        books, matrix, popularity = self._load_books_and_matrix()
        if books.empty or matrix is None:
            raise ValueError("Belum ada data buku")
        with get_connection() as connection:
            history = pd.read_sql_query(
                "SELECT book_id FROM borrowings WHERE user_id = ? AND status IN ('dipinjam', 'dikembalikan') ORDER BY borrowed_at",
                connection,
                params=(user_id,),
            )
            user = connection.execute("SELECT id, name, role FROM users WHERE id = ?", (user_id,)).fetchone()
        if user is None:
            raise ValueError(f"User dengan id {user_id} tidak ditemukan")

        seen_ids = set(history["book_id"].astype(int).tolist())
        candidates = books[~books["id"].isin(seen_ids)].copy()
        if candidates.empty:
            candidates = books.copy()

        if history.empty:
            ranked = candidates.merge(popularity, left_on="id", right_on="book_id", how="left")
            ranked["borrow_count"] = ranked["borrow_count"].fillna(0)
            ranked = ranked.sort_values(["borrow_count", "id"], ascending=[False, True]).head(limit)
            max_borrow = float(popularity["borrow_count"].max()) if not popularity.empty else 1.0
            if pd.isna(max_borrow) or max_borrow <= 0:
                max_borrow = 1.0
            items = [
                self._book_payload(
                    row,
                    max(0.0, min(1.0, float(row["borrow_count"]) / max_borrow)),
                    "Fallback buku populer karena user belum memiliki riwayat peminjaman.",
                )
                for _, row in ranked.iterrows()
            ]
            mode = "popular-fallback"
        else:
            history_indices = books.index[books["id"].isin(seen_ids)].tolist()
            candidate_indices = candidates.index.tolist()
            profile = matrix[history_indices].mean(axis=0)
            scores = cosine_similarity(getattr(profile, "A", profile), matrix[candidate_indices]).ravel()
            candidates["_score"] = scores
            ranked = candidates.sort_values(["_score", "id"], ascending=[False, True]).head(limit)
            items = [
                self._book_payload(
                    row,
                    max(0.0, min(1.0, float(row["_score"]))),
                    "Cocok dengan profil kategori dan topik dari riwayat pinjaman user.",
                )
                for _, row in ranked.iterrows()
            ]
            mode = "history-based"

        return {
            "mode": mode,
            "user": {"user_id": int(user["id"]), "name": str(user["name"]), "role": str(user["role"])},
            "history_count": int(len(history)),
            "recommendations": items,
        }
