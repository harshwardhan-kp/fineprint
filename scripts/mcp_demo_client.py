"""Demo MCP stdio client: lists Fine Print tools, calls describe_suite, and optionally review_package."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def _extract_json(call_result) -> object:
    texts = [
        block.text
        for block in (call_result.content or [])
        if getattr(block, "type", None) == "text"
    ]
    raw = "\n".join(texts).strip()
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"raw": raw}


async def run_client(package_dir: str | None, out_dir: str | None, offline: bool) -> int:
    repo = Path(__file__).resolve().parent.parent
    python_exe = str(sys.executable)

    server_params = StdioServerParameters(
        command=python_exe,
        args=["-m", "fineprint.server"],
        cwd=str(repo),
    )

    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            tools_resp = await session.list_tools()
            tool_names = [t.name for t in tools_resp.tools]
            print(f"Connected to Fine Print MCP server. Tools ({len(tool_names)}):")
            for t in tools_resp.tools:
                desc = (t.description or "").splitlines()[0] if t.description else ""
                print(f"  - {t.name}: {desc}")

            print("\nCalling describe_suite()...")
            suite_res = await session.call_tool("describe_suite", {})
            suite_data = _extract_json(suite_res)
            if isinstance(suite_data, dict):
                print(
                    f"  Suite: {suite_data.get('name')} v{suite_data.get('version')} "
                    f"| clauses={len(suite_data.get('clause_types', []))} "
                    f"| tools={len(suite_data.get('tools', []))}"
                )

            if package_dir:
                print(f"\nCalling review_package(package_dir={package_dir!r}, offline={offline})...")
                call_args: dict[str, object] = {"package_dir": package_dir, "offline": offline}
                if out_dir is not None:
                    call_args["out_dir"] = out_dir
                rev_res = await session.call_tool("review_package", call_args)
                rev_data = _extract_json(rev_res)
                if isinstance(rev_data, dict) and "level" in rev_data:
                    lvl = rev_data["level"]
                    print(
                        f"  Package: {rev_data.get('package_id')} | "
                        f"Verdict: {str(lvl.get('recommendation', '')).upper()} | "
                        f"Recommended: {lvl.get('recommended_bid')} | "
                        f"Flipped: {lvl.get('flipped')}"
                    )
                    for row in lvl.get("ranking", []):
                        print(
                            f"    #{row['rank']} {row['bid_id']}: "
                            f"base=${row['base_price']:,.0f} | "
                            f"P10=${row['adjusted_p10']:,.0f} | "
                            f"P50=${row['adjusted_p50']:,.0f} | "
                            f"P90=${row['adjusted_p90']:,.0f}"
                        )
                else:
                    print("  Unexpected response:", rev_data)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Fine Print MCP stdio demo client")
    parser.add_argument(
        "--package",
        default=None,
        help="Optional package dir (e.g. data/switchgear_480v) to invoke review_package over MCP",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="Optional output directory inside out/ for review_package",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Pass offline=True to review_package",
    )
    args = parser.parse_args()
    return asyncio.run(run_client(args.package, args.out, args.offline))


if __name__ == "__main__":
    raise SystemExit(main())
