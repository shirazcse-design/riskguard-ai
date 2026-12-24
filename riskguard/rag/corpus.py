"""Corpus ingestion and chunking (PRD §8).

Only APPROVED documents whose content hash matches the manifest are indexed. Superseded, draft
and unconfirmed documents are never retrievable, so they can never be cited.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import date
from enum import StrEnum
from functools import lru_cache
from typing import Literal

from riskguard.config import REPO_ROOT
from riskguard.schemas.common import Identifier, Sha256Hex, StrictModel

CORPUS_DIR = REPO_ROOT / "data/corpus"
MANIFEST = CORPUS_DIR / "manifest.json"
NIST_FILE = CORPUS_DIR / "nist_ai_rmf.json"
SHARED_TENANT = "shared"
Strategy = Literal["section", "window-60", "window-120"]


class DocumentStatus(StrEnum):
    APPROVED = "APPROVED"
    SUPERSEDED = "SUPERSEDED"
    DRAFT = "DRAFT"
    PENDING_CONFIRMATION = "PENDING_CONFIRMATION"


class ManifestEntry(StrictModel):
    doc_id: Identifier
    title: str
    tenant_id: Identifier
    version: str
    effective_date: date
    status: DocumentStatus
    sha256: Sha256Hex


class Section(StrictModel):
    number: str
    heading: str
    text: str
    page: int | None = None


class Document(StrictModel):
    entry: ManifestEntry
    source_uri: str
    sections: list[Section]


class Chunk(StrictModel):
    chunk_id: Identifier
    doc_id: Identifier
    title: str
    tenant_id: Identifier
    version: str
    effective_date: date
    source_uri: str
    sections: list[str]
    page: int | None = None
    text: str  # exact source text: quotes are checked against this

    @property
    def indexed_text(self) -> str:
        return f"{self.title}\n{self.text}"


def _parse_markdown(text: str) -> list[Section]:
    parts = re.split(r"^## (\S+) (.+)$", text, flags=re.MULTILINE)
    return [
        Section(number=n, heading=h, text=f"{h}. {' '.join(body.split())}")
        for n, h, body in zip(parts[1::3], parts[2::3], parts[3::3], strict=True)
    ]


def load_documents() -> list[Document]:
    """Every document, with a hash check. Status filtering happens in `approved_documents`."""
    out = []
    for raw in json.loads(MANIFEST.read_text()):
        entry = ManifestEntry.model_validate(raw)
        path = CORPUS_DIR / "docs" / f"{entry.doc_id}.md"
        content = path.read_bytes()
        if hashlib.sha256(content).hexdigest() != entry.sha256:
            raise ValueError(f"{entry.doc_id}: content does not match the approved hash")
        out.append(
            Document(
                entry=entry,
                source_uri=f"policy:{entry.doc_id}@{entry.version}",
                sections=_parse_markdown(content.decode()),
            )
        )
    nist = json.loads(NIST_FILE.read_text())
    out.append(
        Document(
            entry=ManifestEntry(
                doc_id="nist-ai-rmf", title="NIST AI RMF 1.0", tenant_id=SHARED_TENANT,
                version=nist["version"], effective_date=nist["published"], status=nist["status"],
                sha256=nist["sha256"],
            ),
            source_uri=nist["uri"],
            sections=[
                Section(number=s["id"].replace(" ", "-"), heading=s["id"],
                        text=f"{s['id']}: {s['text']}", page=s["printed_page"])
                for s in nist["subcategories"]
            ],
        )
    )  # fmt: skip
    return out


def approved_documents() -> list[Document]:
    return [d for d in load_documents() if d.entry.status is DocumentStatus.APPROVED]


def _chunk(document: Document, suffix: str, sections: list[Section], text: str) -> Chunk:
    entry = document.entry
    return Chunk(
        chunk_id=f"{entry.doc_id}.{suffix}", doc_id=entry.doc_id, title=entry.title,
        tenant_id=entry.tenant_id, version=entry.version, effective_date=entry.effective_date,
        source_uri=document.source_uri, sections=[s.number for s in sections],
        page=sections[0].page, text=text,
    )  # fmt: skip


def chunk_document(document: Document, strategy: Strategy = "section") -> list[Chunk]:
    if strategy == "section":
        return [_chunk(document, f"s{s.number}", [s], s.text) for s in document.sections]
    size = int(strategy.split("-")[1])
    words = [(word, s) for s in document.sections for word in s.text.split()]
    chunks = []
    for n, start in enumerate(range(0, max(1, len(words) - size // 4), size * 3 // 4)):
        window = words[start : start + size]
        sections = list({s.number: s for _, s in window}.values())
        text = " ".join(word for word, _ in window)
        chunks.append(_chunk(document, f"w{size}.{n}", sections, text))
    return chunks


@lru_cache(maxsize=4)
def build_chunks(strategy: Strategy = "section") -> tuple[Chunk, ...]:
    return tuple(c for d in approved_documents() for c in chunk_document(d, strategy))


def confirm_nist(reviewer: str) -> None:
    """Record that a named person compared the staged text with the published PDF."""
    nist = json.loads(NIST_FILE.read_text())
    nist["status"], nist["confirmed_by"] = DocumentStatus.APPROVED.value, reviewer
    NIST_FILE.write_text(json.dumps(nist, indent=1, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Corpus status, or confirm the NIST extract.")
    parser.add_argument("--confirm-nist", metavar="YOUR_NAME")
    args = parser.parse_args()
    if args.confirm_nist:
        confirm_nist(args.confirm_nist)
    for d in load_documents():
        e = d.entry
        print(f"{e.status.value:22} {e.tenant_id:14} {e.doc_id} v{e.version}")
