"""Command-line interface for privategpt-rag-example."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from privategpt_rag.client import PrivateGPTAPIError, PrivateGPTClient
from privategpt_rag.config import ConfigError, Settings, load_settings
from privategpt_rag.files import UnsafePathError, collect_safe_files, resolve_safe_file
from privategpt_rag.mock_server import MockPrivateGPTServer


def _preview(text: str, limit: int = 120) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[:limit] + "..."


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="privategpt-rag",
        description="CLI for PrivateGPT v1.0.1 Air-Gapped Local RAG, Collections & Context-Expansion Primitives.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("health", help="Check PrivateGPT server health via GET /health.")

    p_ing = sub.add_parser("ingest", help="Ingest vault file(s) into a logical collection.")
    p_ing.add_argument("--collection", type=str, default=None)
    p_ing.add_argument("--vault-dir", type=Path, default=None)
    p_ing.add_argument("--file", type=Path, action="append", default=None)

    p_list = sub.add_parser("list", help="List artifacts in a collection via GET /v1/artifacts/list.")
    p_list.add_argument("--collection", type=str, default=None)

    p_del = sub.add_parser("delete", help="Delete an artifact from a collection via POST /v1/artifacts/delete.")
    p_del.add_argument("--collection", type=str, required=True)
    p_del.add_argument("--artifact", type=str, required=True)

    p_search = sub.add_parser("search", help="Run /v1/primitives/search with optional context-window expansion.")
    p_search.add_argument("query", type=str)
    p_search.add_argument("--collection", type=str, default=None)
    p_search.add_argument("--type", dest="search_type", choices=["semantic_search", "keywords_search", "hybrid_search"], default="semantic_search")
    p_search.add_argument("--limit", type=int, default=4)
    p_search.add_argument("--expand", action="store_true")

    p_ask = sub.add_parser("ask", help="Two-step composable RAG: /v1/primitives/search -> /v1/messages with citations.")
    p_ask.add_argument("question", type=str)
    p_ask.add_argument("--collection", type=str, default=None)
    p_ask.add_argument("--limit", type=int, default=3)
    p_ask.add_argument("--stream", action="store_true")

    p_demo = sub.add_parser("demo-offline", help="Run 7-step air-gapped multi-collection & window-expansion demo offline.")
    p_demo.add_argument("--vault-dir", type=Path, default=None)
    return parser


@contextmanager
def _record_connections() -> Iterator[list[Any]]:
    """Record the address of every socket this process connects while the context is open."""
    addresses: list[Any] = []
    active = True

    def hook(event: str, args: tuple[Any, ...]) -> None:
        if active and event == "socket.connect":
            addresses.append(args[1])

    sys.addaudithook(hook)  # audit hooks cannot be removed, so `active` switches this one off
    try:
        yield addresses
    finally:
        active = False


def _run_demo_offline(vault_dir: Path, max_bytes: int) -> int:
    files = collect_safe_files(vault_dir, max_bytes=max_bytes)
    with MockPrivateGPTServer() as srv, _record_connections() as connections:
        settings = Settings(base_url=srv.base_url, vault_dir=vault_dir, max_upload_bytes=max_bytes)
        with PrivateGPTClient(settings) as client:
            print(f"[1/7] Health ({srv.base_url}) -> status={client.health()}")

            clinical_files = [f for f in files if f.name != "pharmacy_formulary.md"]
            pharmacy_files = [f for f in files if f.name == "pharmacy_formulary.md"]
            for f in clinical_files:
                client.ingest_file("clinical_vault", f, base_dir=vault_dir)
            for f in pharmacy_files:
                client.ingest_file("pharmacy_vault", f, base_dir=vault_dir)

            c_list = client.list_artifacts("clinical_vault")
            p_list = client.list_artifacts("pharmacy_vault")
            print(f"[2/7] Logical Multi-Tenant Ingest -> clinical_vault={len(c_list)} artifact(s), pharmacy_vault={len(p_list)} artifact(s)")

            hits = client.search("HIPAA-SEC-04 idle lock", collection="clinical_vault", limit=2, expand=True)
            print(f"[3/7] Primitives Search + Context Window Expansion (expand=true) -> {len(hits)} hit(s):")
            if hits:
                h = hits[0]
                print(f"      Matched chunk ({h.artifact}, score={h.score:.2f}): {_preview(h.text, 90)}")
                print(f"      Expanded previous_texts={len(h.previous_texts)}, next_texts={len(h.next_texts)}")

            # Verify strict collection isolation: pharmacy FORM-2026 must NOT appear in clinical_vault
            cross_hits = client.search("FORM-2026 outpatient supply", collection="clinical_vault", limit=3)
            pharm_hits = client.search("FORM-2026 outpatient supply", collection="pharmacy_vault", limit=3)
            print(f"[4/7] Multi-Tenant Isolation -> 'FORM-2026' in clinical_vault: {len(cross_hits)} hit(s) | in pharmacy_vault: {len(pharm_hits)} hit(s)")

            print("[5/7] Composable Grounded RAG (/v1/messages SSE + citations) ->")
            print("      Answer: ", end="", flush=True)
            ans = client.stream_message(
                "What does HIPAA-SEC-04 require and how is PHI encrypted?",
                context_chunks=hits,
                citations=True,
                on_token=lambda tok: print(tok, end="", flush=True),
            )
            print()
            print(f"      Citations: {ans.citations}")

            client.delete_artifact("pharmacy_vault", "pharmacy_formulary.md")
            remaining = client.list_artifacts("pharmacy_vault")
            print(f"[6/7] Artifact Deletion -> deleted pharmacy_formulary.md; remaining in pharmacy_vault={len(remaining)}")
            external = [addr for addr in connections if addr != (srv.host, srv.port)]
            if external or not connections:
                print(f"[7/7] Zero-Egress Check -> FAILED: unexpected connections {external}", file=sys.stderr)
                return 1
            print(f"[7/7] Zero-Egress Check -> {len(connections)} connection(s) opened, all to the mock at {srv.host}:{srv.port}.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        settings = load_settings()
        if args.command == "demo-offline":
            return _run_demo_offline(args.vault_dir or settings.vault_dir, settings.max_upload_bytes)

        with PrivateGPTClient(settings) as client:
            if args.command == "health":
                print(f"status={client.health()}")
                return 0
            if args.command == "ingest":
                collection = (args.collection or settings.default_collection).strip()
                vault_dir = args.vault_dir or settings.vault_dir
                if args.file:
                    paths = [resolve_safe_file(p, vault_dir, max_bytes=settings.max_upload_bytes) for p in args.file]
                else:
                    paths = collect_safe_files(vault_dir, max_bytes=settings.max_upload_bytes)
                for p in paths:
                    docs = client.ingest_file(collection, p, base_dir=vault_dir)
                    for d in docs:
                        print(f"- ingested {d.artifact} into collection '{collection}'")
                return 0
            if args.command == "list":
                collection = (args.collection or settings.default_collection).strip()
                for art in client.list_artifacts(collection):
                    print(f"- {art.artifact} ({art.doc_metadata.get('file_name', 'unknown')})")
                return 0
            if args.command == "delete":
                client.delete_artifact(args.collection, args.artifact)
                print(f"Deleted artifact '{args.artifact}' from collection '{args.collection}'.")
                return 0
            if args.command == "search":
                collection = (args.collection or settings.default_collection).strip()
                hits = client.search(
                    args.query,
                    collection=collection,
                    search_type=args.search_type,
                    limit=args.limit,
                    expand=args.expand,
                )
                for idx, h in enumerate(hits, start=1):
                    print(f"[{idx}] {h.artifact} (score={h.score:.3f}): {_preview(h.text, 140)}")
                    if args.expand and (h.previous_texts or h.next_texts):
                        print(f"    context window: prev={len(h.previous_texts)} next={len(h.next_texts)}")
                return 0
            if args.command == "ask":
                collection = (args.collection or settings.default_collection).strip()
                hits = client.search(args.question, collection=collection, limit=args.limit, expand=True)
                if args.stream:
                    res = client.stream_message(
                        args.question,
                        context_chunks=hits,
                        citations=True,
                        on_token=lambda tok: print(tok, end="", flush=True),
                    )
                    print()
                else:
                    res = client.send_message(args.question, context_chunks=hits, citations=True)
                    print(res.text)
                if res.citations:
                    print(f"Citations: {res.citations}")
                return 0
    except (ConfigError, UnsafePathError, PrivateGPTAPIError, FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0
