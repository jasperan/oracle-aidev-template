"""Oracle AI Dev Template - FastAPI Application.

Endpoints:
  GET  /              Health check
  GET  /docs          Interactive API docs (Swagger)
  POST /documents     Insert a document (auto-embeds)
  POST /documents/ingest  Ingest a large document (auto-chunks + embeds)
  GET  /documents     List documents
  POST /search        Semantic similarity search
  POST /rag           RAG: retrieve context + generate answer
  GET  /cache/stats   Semantic cache statistics
  DELETE /cache       Invalidate cache entries by similarity
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from app import __version__, cache, rag
from app.cache import CACHE_THRESHOLD
from app.chunking import chunk_text
from app.db import check_health, close_pool
from app.rag import RAG_TOP_K, RAG_USE_CACHE, RAGGenerationError
from app.vector_search import (
    insert_chunked_document,
    insert_document,
    list_documents,
    search_similar,
)


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    yield
    close_pool()


app = FastAPI(
    title="Oracle AI Dev Template",
    version=__version__,
    description="Starter API backed by Oracle 26ai Free with AI Vector Search, RAG, and caching.",
    lifespan=lifespan,
)


# --- Ingest bounds ---
# One request must not drive unbounded embedding work or row growth: the accepted
# body is capped and the resulting chunk count is rejected before any embedding.
MAX_CONTENT_CHARS = 1_000_000
MAX_INGEST_CHUNKS = 1_000


# --- Request/Response models ---


class DocumentCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=500)
    content: str = Field(..., min_length=1, max_length=MAX_CONTENT_CHARS)


class DocumentIngest(BaseModel):
    title: str = Field(..., min_length=1, max_length=500)
    content: str = Field(..., min_length=1, max_length=MAX_CONTENT_CHARS)
    chunk_size: int = Field(default=512, ge=100, le=4000)
    chunk_overlap: int = Field(default=64, ge=0, le=500)


class SearchQuery(BaseModel):
    query: str = Field(..., min_length=1)
    top_k: int = Field(default=5, ge=1, le=100)


class RAGQuery(BaseModel):
    question: str = Field(..., min_length=1)
    top_k: int = Field(default=RAG_TOP_K, ge=1, le=20)
    use_cache: bool = RAG_USE_CACHE


class CacheInvalidate(BaseModel):
    query: str = Field(..., min_length=1)
    threshold: float = CACHE_THRESHOLD


# --- Endpoints ---


@app.get("/")
def health() -> dict[str, Any]:
    """Database health check."""
    result = check_health()
    if result["status"] != "healthy":
        raise HTTPException(status_code=503, detail=result)
    return result


@app.post("/documents", status_code=201)
def create_document(doc: DocumentCreate) -> dict[str, Any]:
    """Insert a document. The content is automatically embedded for vector search."""
    doc_id = insert_document(doc.title, doc.content)
    return {"id": doc_id, "title": doc.title}


@app.post("/documents/ingest", status_code=201)
def ingest_document(doc: DocumentIngest) -> dict[str, Any]:
    """Ingest a large document: auto-chunks it and embeds each chunk separately."""
    chunks = chunk_text(doc.content, chunk_size=doc.chunk_size, chunk_overlap=doc.chunk_overlap)
    if len(chunks) > MAX_INGEST_CHUNKS:
        raise HTTPException(
            status_code=413,
            detail=(
                f"document produces {len(chunks)} chunks, exceeding the limit of "
                f"{MAX_INGEST_CHUNKS}; increase chunk_size or split the document"
            ),
        )

    # Parent row holds a short preview (no embedding); chunks are linked via parent_id.
    preview = doc.content[:200] + "..." if len(doc.content) > 200 else doc.content
    parent_id, chunk_ids = insert_chunked_document(
        doc.title, preview, [(c.index, c.text) for c in chunks]
    )

    return {
        "parent_id": parent_id,
        "chunks_created": len(chunk_ids),
        "chunk_ids": chunk_ids,
    }


@app.get("/documents")
def get_documents(limit: int = Query(default=50, ge=1, le=500)) -> list[dict[str, Any]]:
    """List stored documents."""
    return list_documents(limit=limit)


@app.post("/search")
def search(q: SearchQuery) -> dict[str, Any]:
    """Semantic similarity search across documents."""
    results = search_similar(q.query, top_k=q.top_k)
    return {"query": q.query, "results": results}


@app.post("/rag")
def rag_query(q: RAGQuery) -> dict[str, Any]:
    """RAG: retrieve relevant documents, generate an answer using an LLM.

    Checks the semantic cache first. If a similar question was already answered,
    returns the cached response (saving an LLM call).
    """
    try:
        response = rag.query(
            question=q.question,
            top_k=q.top_k,
            use_cache=q.use_cache,
        )
    except RAGGenerationError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return asdict(response)


@app.get("/cache/stats")
def cache_stats() -> dict[str, Any]:
    """Return semantic cache statistics (total entries, total hits)."""
    return cache.stats()


@app.delete("/cache")
def cache_invalidate(q: CacheInvalidate) -> dict[str, Any]:
    """Delete cache entries semantically similar to the given query."""
    deleted = cache.invalidate(q.query, threshold=q.threshold)
    return {"deleted": deleted, "query": q.query}
