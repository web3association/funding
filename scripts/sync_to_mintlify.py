#!/usr/bin/env python3
"""Deterministically sync GitBook Markdown in ./funding/ to Mintlify MDX at repo root.

Usage:
  python3 scripts/sync_to_mintlify.py          # write synced MDX, images, and docs.json
  python3 scripts/sync_to_mintlify.py --check  # exit 1 if any Mintlify file is out of sync
"""

from __future__ import annotations

import argparse
import difflib
import json
import posixpath
import re
import sys
from pathlib import Path
from urllib.parse import unquote

REPO_ROOT = Path(__file__).resolve().parent.parent
GITBOOK_DIR = REPO_ROOT / "funding"
ASSETS_SRC = GITBOOK_DIR / ".gitbook" / "assets"
IMAGES_DST = REPO_ROOT / "images"
DOCS_JSON = REPO_ROOT / "docs.json"

CENTER_IMG_STYLE = (
    'style={{ display: "block", height: "auto", maxWidth: "100%", '
    'marginInlineStart: "auto", marginInlineEnd: "auto" }}'
)

EMOJI_SHORTCODES = {
    ":family:": "👨‍👩‍👧‍👦",
    ":bird:": "🐦",
    ":briefcase:": "💼",
    r":man\_technologist:": "👨‍💻",
    ":man_technologist:": "👨‍💻",
    ":computer:": "💻",
    ":e-mail:": "📧",
    r":heavy\_multiplication\_x:": "✖️",
    ":heavy_multiplication_x:": "✖️",
    r":video\_camera:": "📹",
    ":video_camera:": "📹",
}

HINT_MAP = {
    "info": "Info",
    "warning": "Warning",
    "danger": "Warning",
    "success": "Tip",
    "tip": "Tip",
}


def normalize_shortcodes(text: str) -> str:
    for code, emoji in EMOJI_SHORTCODES.items():
        text = text.replace(code, emoji)
    return text


def strip_leading_emoji(text: str) -> str:
    s = text.strip()
    s = re.sub(r"^(?::[a-z0-9_+-]+:\s*)+", "", s)
    while s:
        cp = ord(s[0])
        if (
            cp > 0x2000
            and not (0x2010 <= cp <= 0x2027)
            and not s[0].isalnum()
        ) or cp in (0xFE0F, 0xFE0E, 0x200D):
            s = s[1:].lstrip()
        else:
            break
    return s.strip()


def slugify(text: str) -> str:
    s = strip_leading_emoji(text).lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s


def sanitize_asset_filename(name: str) -> str:
    stem, ext = posixpath.splitext(name)
    clean_stem = re.sub(r"[^A-Za-z0-9._-]+", "-", stem).strip("-")
    clean_stem = re.sub(r"-{2,}", "-", clean_stem)
    return f"{clean_stem}{ext.lower()}"


def build_summary_route_map(summary_text: str) -> dict[str, str]:
    """Derive Mintlify route IDs from SUMMARY.md hierarchy, matching GitBook URLs."""
    route_by_md: dict[str, str] = {}
    cur_group_id: str | None = None
    stack: list[tuple[int, str]] = []

    for line in summary_text.splitlines():
        h2 = re.match(r"^##\s+(.+?)\s*$", line)
        if h2:
            raw_heading = h2.group(1)
            m_id = re.search(r'id="([^"]+)"', raw_heading)
            cur_group_id = m_id.group(1) if m_id else slugify(strip_html_anchors(raw_heading))
            stack = []
            continue

        item = re.match(r"^(\s*)\*\s+\[([^\]]+)\]\(([^)]+)\)\s*$", line)
        if not item:
            continue

        indent = len(item.group(1))
        target = item.group(3).strip()
        if target.startswith("<") and target.endswith(">"):
            target = target[1:-1]
        if target.startswith(("http://", "https://")):
            continue

        norm = posixpath.normpath(target)
        if norm == "README.md":
            route_by_md[norm] = "readme"
            continue

        if norm.endswith("/README.md"):
            slug = norm.split("/")[-2]
        elif norm.endswith(".md"):
            slug = norm.split("/")[-1][:-3]
        else:
            continue

        while stack and stack[-1][0] >= indent:
            stack.pop()

        if stack:
            route = f"{stack[-1][1]}/{slug}"
        elif cur_group_id:
            route = f"{cur_group_id}/{slug}"
        else:
            route = slug

        route_by_md[norm] = route
        stack.append((indent, route))

    return route_by_md


def md_rel_to_mdx_rel(md_rel: str, route_by_md: dict[str, str]) -> str:
    """Map a path relative to funding/ to its Mintlify .mdx path at repo root."""
    norm = posixpath.normpath(md_rel)
    if norm in route_by_md:
        return route_by_md[norm] + ".mdx"
    if norm == "README.md":
        return "readme.mdx"
    if norm.endswith("/README.md"):
        return norm[: -len("/README.md")] + ".mdx"
    if norm.endswith(".md"):
        return norm[:-3] + ".mdx"
    raise ValueError(f"Unexpected markdown path: {md_rel}")


def mdx_rel_to_route(mdx_rel: str) -> str:
    return "/" + mdx_rel[:-4]


def parse_gitbook_frontmatter(raw: str) -> tuple[dict[str, str], str]:
    if not raw.startswith("---\n"):
        return {}, raw
    end = raw.find("\n---\n", 4)
    if end == -1:
        return {}, raw
    fm_block = raw[4:end]
    body = raw[end + 5 :]

    meta: dict[str, str] = {}
    lines = fm_block.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        m = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", line)
        if not m:
            i += 1
            continue
        key, val = m.group(1), m.group(2).strip()
        if val in (">-", ">", "|-", "|"):
            parts: list[str] = []
            i += 1
            while i < len(lines) and (lines[i].startswith("  ") or lines[i] == ""):
                parts.append(lines[i].strip())
                i += 1
            meta[key] = " ".join(p for p in parts if p)
            continue
        if (val.startswith('"') and val.endswith('"')) or (
            val.startswith("'") and val.endswith("'")
        ):
            val = val[1:-1]
        meta[key] = val
        i += 1
    return meta, body


def extract_title_and_body(
    md_text: str, summary_title: str | None, fallback_title: str
) -> tuple[str, str, str]:
    meta, body = parse_gitbook_frontmatter(md_text)
    description = meta.get("description", "").strip()

    body = body.lstrip("\n")
    h1_title = None
    m = re.match(r"^#\s+(.+?)\n+", body)
    if m:
        h1_title = normalize_shortcodes(m.group(1).strip())
        body = body[m.end() :]
    title = normalize_shortcodes((summary_title or h1_title or fallback_title).strip())
    return title, description, body


def resolve_internal_href(
    current_md_rel: str, target: str, route_by_md: dict[str, str]
) -> str | None:
    if not target or target.startswith(("#", "http://", "https://", "mailto:", "/")):
        return None
    target_path, sep, anchor = target.partition("#")
    target_path = target_path.strip()
    if not target_path:
        return None

    base_dir = posixpath.dirname(current_md_rel)
    joined = posixpath.normpath(posixpath.join(base_dir, target_path))

    candidates = [
        joined,
        joined.rstrip("/") + "/README.md",
        joined.rstrip("/") + ".md",
    ]
    for cand in candidates:
        cand_norm = posixpath.normpath(cand)
        if cand_norm.endswith(".md") and (GITBOOK_DIR / cand_norm).is_file():
            route = mdx_rel_to_route(md_rel_to_mdx_rel(cand_norm, route_by_md))
            return f"{route}#{anchor}" if sep else route
    return None


def yaml_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def default_alt_from_filename(asset_name: str) -> str:
    stem = posixpath.splitext(asset_name)[0]
    return re.sub(r"[-_]+", " ", stem).strip()


def render_mintlify_img(
    src: str,
    alt: str,
    width: str | None,
    align: str | None,
    caption: str,
    referenced_assets: dict[str, str],
) -> str:
    orig_name = unquote(posixpath.basename(src))
    clean_name = sanitize_asset_filename(orig_name)
    referenced_assets[orig_name] = clean_name
    alt_text = alt.strip() or default_alt_from_filename(clean_name)
    attrs = [f'src="/images/{clean_name}"', f'alt="{yaml_escape(alt_text)}"']
    if width:
        attrs.append(f'width="{width}"')
    if align == "left":
        w_part = f'width: "{width}px", ' if width else ""
        style = (
            'style={{ display: "block", height: "auto", maxWidth: "100%", '
            f'{w_part}marginInlineStart: "0", marginInlineEnd: "auto" }}}}'
        )
    elif align == "right":
        w_part = f'width: "{width}px", ' if width else ""
        style = (
            'style={{ display: "block", height: "auto", maxWidth: "100%", '
            f'{w_part}marginInlineStart: "auto", marginInlineEnd: "0" }}}}'
        )
    else:
        if width:
            style = (
                'style={{ display: "block", height: "auto", maxWidth: "100%", '
                f'width: "{width}px", marginInlineStart: "auto", marginInlineEnd: "auto" }}}}'
            )
        else:
            style = CENTER_IMG_STYLE
    attrs.append(style)
    img_tag = f"<img {' '.join(attrs)} />"
    if caption.strip():
        return f"{img_tag}\n\n*{caption.strip()}*"
    return img_tag


def convert_markdown_to_mdx(
    md_rel: str,
    md_text: str,
    title_by_route: dict[str, str],
    route_by_md: dict[str, str],
    summary_title: str | None,
    fallback_title: str,
    referenced_assets: dict[str, str],
) -> str:
    title, description, body = extract_title_and_body(
        md_text, summary_title, fallback_title
    )

    def repl_hint(match: re.Match[str]) -> str:
        style = match.group(1).lower()
        comp = HINT_MAP.get(style, "Note")
        inner = match.group(2).strip("\n")
        return f"<{comp}>\n\n{inner}\n\n</{comp}>"

    body = re.sub(
        r'\{%\s*hint\s+style="([^"]+)"\s*%\}\n?(.*?)\n?\{%\s*endhint\s*%\}',
        repl_hint,
        body,
        flags=re.S,
    )

    def repl_content_ref(match: re.Match[str]) -> str:
        url = match.group(1).strip()
        route = resolve_internal_href(md_rel, url, route_by_md)
        if route:
            card_title = title_by_route.get(route.split("#")[0], url)
            return f'<Card title="{yaml_escape(card_title)}" href="{route}" />'
        return f'<Card title="{yaml_escape(url)}" href="{url}" />'

    body = re.sub(
        r'\{%\s*content-ref\s+url="([^"]+)"\s*%\}.*?\{%\s*endcontent-ref\s*%\}',
        repl_content_ref,
        body,
        flags=re.S,
    )

    body = re.sub(
        r'\{%\s*embed\s+url="([^"]+)"\s*%\}',
        lambda m: f"[{m.group(1)}]({m.group(1)})",
        body,
    )

    def parse_img_attrs(attr_str: str) -> tuple[str, str, str | None]:
        src_m = re.search(r'src="([^"]*\.gitbook/assets/[^"]+)"', attr_str)
        alt_m = re.search(r'alt="([^"]*)"', attr_str)
        w_m = re.search(r'width="([^"]+)"', attr_str)
        return (
            src_m.group(1) if src_m else "",
            alt_m.group(1) if alt_m else "",
            w_m.group(1) if w_m else None,
        )

    def repl_aligned_figure(match: re.Match[str]) -> str:
        align = match.group(1).lower()
        src, alt, width = parse_img_attrs(match.group(2))
        if not src:
            return match.group(0)
        return render_mintlify_img(
            src, alt, width, align, match.group(3), referenced_assets
        )

    body = re.sub(
        r'<div\s+align="(left|right|center)">\s*<figure><img\s+([^>]+)/?><figcaption>(.*?)</figcaption></figure>\s*</div>',
        repl_aligned_figure,
        body,
        flags=re.S | re.I,
    )

    def repl_figure(match: re.Match[str]) -> str:
        src, alt, width = parse_img_attrs(match.group(1))
        if not src:
            return match.group(0)
        return render_mintlify_img(
            src, alt, width, None, match.group(2), referenced_assets
        )

    body = re.sub(
        r"<figure><img\s+([^>]+)/?><figcaption>(.*?)</figcaption></figure>",
        repl_figure,
        body,
        flags=re.S | re.I,
    )

    body = re.sub(r"<br\s*>", "<br />", body, flags=re.I)
    body = re.sub(r"<th\s+width=\"[^\"]*\">", "<th>", body)
    body = normalize_shortcodes(body)

    def repl_md_link(match: re.Match[str]) -> str:
        prefix, label, target = match.group(1), match.group(2), match.group(3)
        if prefix == "!":
            return match.group(0)
        clean_target = target.strip()
        if clean_target.startswith("<") and clean_target.endswith(">"):
            clean_target = clean_target[1:-1]
        route = resolve_internal_href(md_rel, clean_target, route_by_md)
        if route:
            return f"[{label}]({route})"
        return match.group(0)

    body = re.sub(r"(!?)\[([^\]]+)\]\(([^)]+)\)", repl_md_link, body)

    fm_lines = ["---", f'title: "{yaml_escape(title)}"']
    if description:
        fm_lines.append(f'description: "{yaml_escape(description)}"')
    fm_lines.append("---")

    result = "\n".join(fm_lines) + "\n\n" + body.lstrip("\n")
    if not result.endswith("\n"):
        result += "\n"
    return result


def strip_html_anchors(text: str) -> str:
    return re.sub(r"\s*<a\b[^>]*>.*?</a>\s*$", "", text).strip()


def parse_summary(
    summary_text: str,
    route_by_md: dict[str, str],
    default_top_group: str = "Funding",
) -> tuple[list[dict], list[tuple[str, str, str]]]:
    groups: list[dict] = []
    external_stubs: list[tuple[str, str, str]] = []

    current_group_name: str | None = None
    current_items: list[tuple[int, str, str]] = []

    def flush_group() -> None:
        nonlocal current_group_name, current_items
        if current_group_name is None or not current_items:
            current_group_name = None
            current_items = []
            return
        group_slug = slugify(current_group_name)
        pages = build_nav_tree(current_items, group_slug, route_by_md, external_stubs)
        groups.append({"group": current_group_name, "pages": pages})
        current_group_name = None
        current_items = []

    for line in summary_text.splitlines():
        h2 = re.match(r"^##\s+(.+?)\s*$", line)
        if h2:
            flush_group()
            current_group_name = normalize_shortcodes(strip_html_anchors(h2.group(1)))
            continue
        item = re.match(r"^(\s*)\*\s+\[([^\]]+)\]\(([^)]+)\)\s*$", line)
        if item:
            if current_group_name is None:
                current_group_name = default_top_group
            indent = len(item.group(1))
            label = normalize_shortcodes(item.group(2).strip())
            target = item.group(3).strip()
            if target.startswith("<") and target.endswith(">"):
                target = target[1:-1]
            current_items.append((indent, label, target))

    flush_group()
    return groups, external_stubs


def build_nav_tree(
    items: list[tuple[int, str, str]],
    group_slug: str,
    route_by_md: dict[str, str],
    external_stubs: list[tuple[str, str, str]],
) -> list:
    def resolve_nav_id(label: str, target: str) -> str:
        if target.startswith(("http://", "https://")):
            stub_rel = f"{group_slug}/{slugify(label)}.mdx"
            external_stubs.append((stub_rel, label, target))
            return stub_rel[:-4]
        return md_rel_to_mdx_rel(target, route_by_md)[:-4]

    def parse_level(idx: int, min_indent: int) -> tuple[list, int]:
        nodes: list = []
        while idx < len(items):
            indent, label, target = items[idx]
            if indent < min_indent:
                break
            nav_id = resolve_nav_id(label, target)
            if idx + 1 < len(items) and items[idx + 1][0] > indent:
                children, idx = parse_level(idx + 1, items[idx + 1][0])
                nodes.append({"group": label, "root": nav_id, "pages": children})
            else:
                nodes.append(nav_id)
                idx += 1
        return nodes, idx

    if not items:
        return []
    tree, _ = parse_level(0, items[0][0])
    return tree


def build_desired_outputs() -> tuple[dict[str, str], dict[str, bytes]]:
    summary_path = GITBOOK_DIR / "SUMMARY.md"
    summary_text = summary_path.read_text(encoding="utf-8")
    route_by_md = build_summary_route_map(summary_text)

    title_by_route: dict[str, str] = {}
    fallback_by_md: dict[str, str] = {}
    for line in summary_text.splitlines():
        m = re.match(r"^\s*\*\s+\[([^\]]+)\]\(([^)]+)\)\s*$", line)
        if not m:
            continue
        label = normalize_shortcodes(m.group(1).strip())
        target = m.group(2).strip()
        if target.startswith("<") and target.endswith(">"):
            target = target[1:-1]
        if target.startswith(("http://", "https://")):
            continue
        fallback_by_md[posixpath.normpath(target)] = label

    md_files = sorted(
        p.relative_to(GITBOOK_DIR).as_posix()
        for p in GITBOOK_DIR.rglob("*.md")
        if p.name != "SUMMARY.md"
    )

    for md_rel in md_files:
        raw = (GITBOOK_DIR / md_rel).read_text(encoding="utf-8")
        title, _, _ = extract_title_and_body(raw, fallback_by_md.get(md_rel), md_rel)
        route = mdx_rel_to_route(md_rel_to_mdx_rel(md_rel, route_by_md))
        title_by_route[route] = title

    referenced_assets: dict[str, str] = {}
    text_outputs: dict[str, str] = {}
    for md_rel in md_files:
        raw = (GITBOOK_DIR / md_rel).read_text(encoding="utf-8")
        mdx_rel = md_rel_to_mdx_rel(md_rel, route_by_md)
        text_outputs[mdx_rel] = convert_markdown_to_mdx(
            md_rel,
            raw,
            title_by_route,
            route_by_md,
            fallback_by_md.get(md_rel),
            md_rel,
            referenced_assets,
        )

    groups, external_stubs = parse_summary(summary_text, route_by_md)
    for stub_rel, label, url in external_stubs:
        text_outputs[stub_rel] = f'---\ntitle: "{yaml_escape(label)}"\nurl: {url}\n---\n'

    docs_cfg = json.loads(DOCS_JSON.read_text(encoding="utf-8"))
    docs_cfg["navigation"] = {"groups": groups}
    text_outputs["docs.json"] = json.dumps(docs_cfg, indent=2, ensure_ascii=False) + "\n"

    binary_outputs: dict[str, bytes] = {}
    for orig_name, clean_name in sorted(referenced_assets.items()):
        src_path = ASSETS_SRC / orig_name
        if src_path.is_file():
            binary_outputs[f"images/{clean_name}"] = src_path.read_bytes()

    return text_outputs, binary_outputs


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify Mintlify files match funding/ without writing.",
    )
    args = parser.parse_args()

    text_outputs, binary_outputs = build_desired_outputs()
    diffs: list[str] = []

    for rel, desired in sorted(text_outputs.items()):
        target = REPO_ROOT / rel
        current = target.read_text(encoding="utf-8") if target.exists() else None
        if current != desired:
            if args.check:
                diff = "".join(
                    difflib.unified_diff(
                        (current or "").splitlines(keepends=True),
                        desired.splitlines(keepends=True),
                        fromfile=f"a/{rel}",
                        tofile=f"b/{rel}",
                        n=2,
                    )
                )
                diffs.append(diff or f"Changed: {rel}\n")
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(desired, encoding="utf-8")
                print(f"updated {rel}")

    for rel, desired_bytes in sorted(binary_outputs.items()):
        target = REPO_ROOT / rel
        current_bytes = target.read_bytes() if target.exists() else None
        if current_bytes != desired_bytes:
            if args.check:
                diffs.append(f"Binary differs or missing: {rel}\n")
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(desired_bytes)
                print(f"updated {rel}")

    managed_roots = (
        "process",
        "approaches",
        "contributions",
        "incentives",
        "related-resources",
    )
    for root_name in managed_roots:
        root_dir = REPO_ROOT / root_name
        if not root_dir.is_dir():
            continue
        for existing in sorted(root_dir.rglob("*.mdx")):
            rel = existing.relative_to(REPO_ROOT).as_posix()
            if rel not in text_outputs:
                if args.check:
                    diffs.append(f"Stale file should be removed: {rel}\n")
                else:
                    existing.unlink()
                    print(f"removed {rel}")

    if IMAGES_DST.is_dir():
        for existing in sorted(IMAGES_DST.iterdir()):
            if not existing.is_file():
                continue
            rel = existing.relative_to(REPO_ROOT).as_posix()
            if rel not in binary_outputs:
                if args.check:
                    diffs.append(f"Stale image should be removed: {rel}\n")
                else:
                    existing.unlink()
                    print(f"removed {rel}")

    if args.check:
        if diffs:
            print("Mintlify files are out of sync with funding/:\n")
            for d in diffs:
                print(d)
            print("Run `python3 scripts/sync_to_mintlify.py` to update them.")
            return 1
        print(
            f"OK: {len(text_outputs)} text file(s) and {len(binary_outputs)} image(s) "
            "are in sync with funding/."
        )
        return 0

    print(
        f"Sync complete: {len(text_outputs)} text file(s) and {len(binary_outputs)} image(s)."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
