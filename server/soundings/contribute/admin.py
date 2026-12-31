"""Check people who want to contribute.

python -m soundings.contribute.admin list
python -m soundings.contribute.admin approve <request id>
python -m soundings.contribute.admin reject <request id>
"""

import argparse
import asyncio
import sys
from uuid import UUID

from soundings.contribute.access import AccessService
from soundings.contribute.auth import build_magic_links
from soundings.core.config import get_settings
from soundings.db.engine import get_engine


async def _run(command: str, request_id: UUID | None) -> int:
    links = build_magic_links(get_engine(), get_settings())
    access = AccessService(get_engine(), links)
    if command == "list":
        for r in await access.pending():
            where = r["organisation_id"] or f"new, {r['place_id']}"
            print(f"{r['id']}  {r['organisation_name']} ({where})  {r['email']}")
        return 0
    assert request_id is not None
    if command == "approve":
        if not links.can_send:
            print("Set RESEND_API_KEY and SOUNDINGS_EMAIL_FROM first.", file=sys.stderr)
            return 1
        done = await access.approve(request_id) is not None
    else:
        done = await access.reject(request_id)
    if not done:
        print("No waiting request with that id.", file=sys.stderr)
        return 1
    print("Approved. They have been emailed a link." if command == "approve" else "Rejected.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="soundings.contribute.admin")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list")
    for name in ("approve", "reject"):
        commands.add_parser(name).add_argument("request_id", type=UUID)
    args = parser.parse_args(argv)
    return asyncio.run(_run(args.command, getattr(args, "request_id", None)))


if __name__ == "__main__":
    sys.exit(main())
