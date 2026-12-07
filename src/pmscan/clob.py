import logging
from pathlib import Path

from pmscan.http import CLOB, Http, RequestFailed
from pmscan.rawio import append_jsonl

log = logging.getLogger(__name__)


def books_from_raw(lines: list[list[dict]]) -> dict[str, dict]:
    return {b["asset_id"]: b for line in lines for b in line if b.get("asset_id")}


async def _post(http: Http, ids: list[str], raw_path: Path) -> list[dict]:
    body = await http.post_json(CLOB + "/books", [{"token_id": t} for t in ids])
    append_jsonl(raw_path, body)
    return body


async def fetch_books(
    http: Http, token_ids: list[str], batch_size: int, raw_path: Path
) -> tuple[dict[str, dict], int]:
    """Sequential batched POST /books. Returns (books by asset_id, number of skipped tokens)."""
    books: dict[str, dict] = {}
    skipped = 0
    size = batch_size
    i = 0
    while i < len(token_ids):
        batch = token_ids[i : i + size]
        i += len(batch)
        try:
            books.update(books_from_raw([await _post(http, batch, raw_path)]))
            continue
        except RequestFailed as e:
            log.warning("/books batch of %d failed (%s), halving", len(batch), e)
        half = max(1, len(batch) // 2)
        any_ok = False
        for j in range(0, len(batch), half):
            chunk = batch[j : j + half]
            try:
                books.update(books_from_raw([await _post(http, chunk, raw_path)]))
                any_ok = True
            except RequestFailed as e:
                log.warning("/books chunk of %d skipped: %s", len(chunk), e)
                skipped += len(chunk)
        if any_ok:
            size = half
    return books, skipped
