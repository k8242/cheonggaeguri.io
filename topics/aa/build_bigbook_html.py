#!/usr/bin/env python3
# Run with:
# $ uv run --with pypdf --with cryptography --with pdfplumber python build_bigbook_html.py
"""
Build a self-contained, offline, responsive HTML reader for the AA Big Book (4th Edition)
from aa.org PDFs using pdfplumber coordinate-based paragraph detection.

Deduplication & Single-Chapter View Architecture:
- Automatically skips duplicate story PDFs: keeps individual story PDFs when present
  (so each story gets its own section in the TOC and Prev/Next navigation) and skips the
  redundant combined `personalstories_part1/2/3.pdf` bundles (falling back to the part
  bundles only if individual story files aren't present).
- Only ONE section/chapter is displayed at a time (`display: none` on inactive sections),
  so the scrollbar covers only the active chapter rather than the entire book.
- Previous / Next chapter navigation links at the top and bottom of each chapter.
- URL hash routing (`#sec-1`, `#sec-2`, ...) + localStorage resume + browser Back/Forward support.
- Collapsible Table of Contents drawer highlighting the active chapter.
- Header Disclaimer button & modal popup noting this is a personal reading tool and
  linking to https://www.aa.org/the-big-book for official PDFs and references.
- Day, Pure-Black AMOLED Night (#000000), and Auto theme switcher + A-/A+ font scaling.
"""

import argparse
import html
import os
import re
import sys
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

try:
    import pdfplumber
except ImportError:
    print("Missing dependency: pdfplumber. Install with: uv run --with pdfplumber ...", file=sys.stderr)
    sys.exit(1)

BIG_BOOK_URL = "https://www.aa.org/the-big-book"
USER_AGENT = "Mozilla/5.0 (compatible; BigBookLocalBuilder/1.0)"

CANONICAL_SECTIONS = [
    ("en_bigbook_titlepage", "Title Page & Copyright", "Front Matter"),
    ("en_bigbook_contents", "Contents", "Front Matter"),
    ("en_bigbook_preface", "Preface", "Front Matter"),
    ("en_bigbook_foreword_firstedition", "Foreword to First Edition", "Front Matter"),
    ("en_bigbook_foreword_secondedition", "Foreword to Second Edition", "Front Matter"),
    ("en_bigbook_foreword_thirdedition", "Foreword to Third Edition", "Front Matter"),
    ("en_bigbook_foreword_fourthedition", "Foreword to Fourth Edition", "Front Matter"),
    ("en_bigbook_thedoctorsopinion", "The Doctor's Opinion", "Front Matter"),
    ("en_bigbook_chapt1", "Chapter 1: Bill's Story", "Chapters 1–11"),
    ("en_bigbook_chapt2", "Chapter 2: There Is a Solution", "Chapters 1–11"),
    ("en_bigbook_chapt3", "Chapter 3: More About Alcoholism", "Chapters 1–11"),
    ("en_bigbook_chapt4", "Chapter 4: We Agnostics", "Chapters 1–11"),
    ("en_bigbook_chapt5", "Chapter 5: How It Works", "Chapters 1–11"),
    ("en_bigbook_chapt6", "Chapter 6: Into Action", "Chapters 1–11"),
    ("en_bigbook_chapt7", "Chapter 7: Working With Others", "Chapters 1–11"),
    ("en_bigbook_chapt8", "Chapter 8: To Wives", "Chapters 1–11"),
    ("en_bigbook_chapt9", "Chapter 9: The Family Afterward", "Chapters 1–11"),
    ("en_bigbook_chapt10", "Chapter 10: To Employers", "Chapters 1–11"),
    ("en_bigbook_chapt11", "Chapter 11: A Vision For You", "Chapters 1–11"),
    ("en_bigbook_personalstories_part1", "Personal Stories — Part I: Pioneers of A.A.", "Personal Stories"),
    ("en_bigbook_personalstories_part2", "Personal Stories — Part II: They Stopped in Time", "Personal Stories"),
    ("en_bigbook_personalstories_part3", "Personal Stories — Part III: They Lost Nearly All", "Personal Stories"),
    ("en_bigbook_appendicei", "Appendix I: The A.A. Tradition", "Appendices"),
    ("en_bigbook_appendiceii", "Appendix II: Spiritual Experience", "Appendices"),
    ("en_bigbook_appendiceiii", "Appendix III: The Medical View on A.A.", "Appendices"),
    ("en_bigbook_appendiceiv", "Appendix IV: The Lasker Award", "Appendices"),
    ("en_bigbook_appendicev", "Appendix V: The Religious View on A.A.", "Appendices"),
    ("en_bigbook_appendicevi", "Appendix VI: How to Get in Touch With A.A.", "Appendices"),
    ("en_bigbook_appendicevii", "Appendix VII: Twelve Concepts (Short Form)", "Appendices"),
]


def fetch_url(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def deduplicate_story_urls(urls: list[str]) -> list[str]:
    """
    aa.org hosts both compiled part PDFs (en_bigbook_personalstories_part1.pdf)
    and individual story PDFs (en_bigbook_personalstories_part1_story1.pdf).
    If individual story URLs exist for a part, drop the combined part URL so
    stories aren't duplicated and each story gets its own navigable chapter.
    """
    stems = {os.path.splitext(os.path.basename(urllib.parse.urlparse(u).path))[0].lower() for u in urls}
    parts_with_individual_stories = set()
    for s in stems:
        m = re.match(r"^(en_bigbook_personalstories_part\d+)_.+$", s)
        if m:
            parts_with_individual_stories.add(m.group(1))

    filtered = []
    for u in urls:
        stem = os.path.splitext(os.path.basename(urllib.parse.urlparse(u).path))[0].lower()
        if stem in parts_with_individual_stories:
            continue
        filtered.append(u)
    return filtered


def deduplicate_story_paths(pdf_paths: list[Path]) -> list[Path]:
    """Same deduplication for already-cached local PDF files."""
    stems = {p.stem.lower() for p in pdf_paths}
    parts_with_individual_stories = set()
    for s in stems:
        m = re.match(r"^(en_bigbook_personalstories_part\d+)_.+$", s)
        if m:
            parts_with_individual_stories.add(m.group(1))

    return [p for p in pdf_paths if p.stem.lower() not in parts_with_individual_stories]


def discover_and_download_pdfs(pdf_dir: Path) -> list[Path]:
    pdf_dir.mkdir(parents=True, exist_ok=True)
    print(f"Fetching PDF links from {BIG_BOOK_URL} ...")
    page_html = fetch_url(BIG_BOOK_URL).decode("utf-8", errors="replace")

    raw_links = re.findall(
        r"""href=["']([^"']+en_bigbook[^"']*\.pdf)["']""",
        page_html,
        flags=re.IGNORECASE,
    )
    seen = set()
    urls = []
    for link in raw_links:
        full_url = urllib.parse.urljoin(BIG_BOOK_URL, link)
        if full_url not in seen:
            seen.add(full_url)
            urls.append(full_url)

    if not urls:
        raise RuntimeError(
            "No en_bigbook*.pdf links found on aa.org. "
            "You can download the PDFs manually into a folder and run with --pdf-dir <folder>."
        )

    urls = deduplicate_story_urls(urls)

    downloaded = []
    for url in urls:
        fname = os.path.basename(urllib.parse.urlparse(url).path)
        dest = pdf_dir / fname
        if not dest.exists() or dest.stat().st_size == 0:
            print(f"  Downloading {fname} ...")
            dest.write_bytes(fetch_url(url))
        else:
            print(f"  Using cached {fname}")
        downloaded.append(dest)
    return downloaded


def extract_story_heading_from_pdf(pdf_path: Path) -> str | None:
    """Read the story's actual title from the top of page 1 for individual story PDFs."""
    try:
        with pdfplumber.open(str(pdf_path)) as pdf:
            if not pdf.pages:
                return None
            page = pdf.pages[0]
            page_h = page.height or 700
            words = page.extract_words(keep_blank_chars=False, use_text_flow=False)
            lines = group_words_into_lines(words)
            title_lines = []
            for ln in lines:
                if ln["top"] > page_h * 0.25:
                    break
                txt = re.sub(r"\s+", " ", ln["text"]).strip()
                if not txt or re.fullmatch(r"\d{1,3}", txt):
                    continue
                if txt.isupper() and len(txt) <= 65:
                    title_lines.append(txt.title())
            if title_lines:
                return " — ".join(title_lines)
    except Exception:
        pass
    return None


def natural_sort_key(s: str):
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", s)]


def sort_pdfs(pdf_paths: list[Path]) -> list[tuple[Path, str, str]]:
    pdf_paths = deduplicate_story_paths(pdf_paths)
    order_map = {
        stem: (idx, title, group)
        for idx, (stem, title, group) in enumerate(CANONICAL_SECTIONS)
    }
    items = []
    for p in pdf_paths:
        stem = p.stem.lower()
        matched_key = None
        for key in order_map:
            if stem == key or stem.startswith(key + "_"):
                matched_key = key
                break
        if matched_key:
            idx, base_title, group = order_map[matched_key]
            suffix = stem[len(matched_key):].lstrip("_")
            if suffix:
                part_label = base_title.replace("Personal Stories — ", "")
                story_title = extract_story_heading_from_pdf(p)
                if story_title:
                    title = f"{story_title} ({part_label})"
                else:
                    clean_suffix = suffix.replace("_", " ").title()
                    title = f"{part_label}: {clean_suffix}"
            else:
                title = base_title
            items.append((idx, natural_sort_key(p.name), p, title, group))
        else:
            clean_title = stem.replace("en_bigbook_", "").replace("_", " ").title()
            items.append((999, natural_sort_key(p.name), p, clean_title, "Other Sections"))

    items.sort(key=lambda x: (x[0], x[1]))
    return [(p, title, group) for _, _, p, title, group in items]


def group_words_into_lines(words: list[dict], y_tol: float = 3.0) -> list[dict]:
    """Group pdfplumber word dicts into visual lines with accurate x0, top, bottom, max_size, and text."""
    if not words:
        return []
    sorted_words = sorted(words, key=lambda w: (round(w["top"] / y_tol), w["x0"]))
    lines = []
    cur_words = [sorted_words[0]]
    cur_top = sorted_words[0]["top"]

    def build_line(wlist):
        wlist.sort(key=lambda item: item["x0"])
        return {
            "x0": wlist[0]["x0"],
            "x1": max(item["x1"] for item in wlist),
            "top": min(item["top"] for item in wlist),
            "bottom": max(item["bottom"] for item in wlist),
            "max_size": max(item.get("size", 10.0) for item in wlist),
            "text": " ".join(item["text"] for item in wlist),
        }

    for w in sorted_words[1:]:
        if abs(w["top"] - cur_top) <= y_tol:
            cur_words.append(w)
        else:
            lines.append(build_line(cur_words))
            cur_words = [w]
            cur_top = w["top"]

    if cur_words:
        lines.append(build_line(cur_words))
    return lines


def merge_drop_cap(words: list[dict]) -> list[dict]:
    """
    Merge oversized drop-cap initial on page 1 onto the opening word of the paragraph
    so the first letter and first paragraph render as normal body text.
    """
    if len(words) < 2:
        return words

    sizes = sorted(w.get("size", 10.0) for w in words)
    median_size = sizes[len(sizes) // 2]

    drop_idx = None
    for idx, w in enumerate(words[:15]):
        txt = w["text"].strip()
        sz = w.get("size", 10.0)
        if len(txt) == 1 and txt.isalpha() and sz >= median_size * 1.65:
            drop_idx = idx
            break

    if drop_idx is None:
        return words

    dc = words[drop_idx]
    candidates = [
        (i, w)
        for i, w in enumerate(words)
        if i != drop_idx
        and w["x0"] >= dc["x1"] - 2.0
        and w["top"] >= dc["top"] - 6.0
        and w["bottom"] <= dc["bottom"] + 4.0
    ]
    if not candidates:
        return words

    candidates.sort(key=lambda pair: (round(pair[1]["top"] / 3.0), pair[1]["x0"]))
    target_idx, target_word = candidates[0]

    rest = target_word["text"]
    if len(rest) > 1 and rest.isupper() and dc["text"] != "I":
        merged_text = dc["text"] + rest.lower()
    else:
        merged_text = dc["text"] + rest

    new_words = []
    for i, w in enumerate(words):
        if i == drop_idx:
            continue
        if i == target_idx:
            updated = dict(w)
            updated["text"] = merged_text
            updated["x0"] = dc["x0"]
            new_words.append(updated)
        else:
            new_words.append(w)
    return new_words


def is_running_header_or_footer(ln: dict, page_h: float, is_first_page: bool) -> bool:
    """Detect alternating running headers/footers and opening title banners."""
    txt = re.sub(r"\s+", " ", ln["text"]).strip()
    if not txt:
        return True

    if re.fullmatch(r"(?:\d{1,3}|[ivxlcdm]{1,8})", txt, flags=re.IGNORECASE):
        return True

    in_top_margin = ln["top"] < page_h * 0.14
    in_bottom_margin = ln["top"] > page_h * 0.84

    if in_top_margin or in_bottom_margin:
        if re.fullmatch(r"(?:\d{1,3}\s+)?ALCOHOLICS\s+ANONYMOUS(?:\s+\d{1,3})?", txt, flags=re.IGNORECASE):
            return True
        if re.fullmatch(r"[A-Z0-9'’.,:;?!&\- ]+\s+\d{1,3}", txt) and txt.isupper():
            return True
        if re.fullmatch(r"\d{1,3}\s+[A-Z0-9'’.,:;?!&\- ]+", txt) and txt.isupper():
            return True
        if len(txt) <= 60 and txt.isupper():
            return True

    if is_first_page and ln["top"] < page_h * 0.28:
        if re.match(
            r"^(Chapter\s+\d+|Appendix\s+[IVX]+|Foreword.*|Preface|The Doctor.s Opinion)$",
            txt,
            flags=re.IGNORECASE,
        ):
            return True
        if len(txt) <= 60 and txt.isupper():
            return True

    return False


def extract_section_html(pdf_path: Path) -> str:
    blocks = []
    cur_para_lines = []
    cur_kind = "p"

    def flush_para():
        nonlocal cur_para_lines, cur_kind
        if not cur_para_lines:
            return
        joined = ""
        for part in cur_para_lines:
            part = part.strip()
            if not part:
                continue
            if not joined:
                joined = part
            elif joined.endswith("-") and not joined.endswith("--"):
                if part[0].islower():
                    joined = joined[:-1] + part
                else:
                    joined = joined + part
            else:
                joined += " " + part
        if joined:
            blocks.append((cur_kind, joined))
        cur_para_lines = []
        cur_kind = "p"

    with pdfplumber.open(str(pdf_path)) as pdf:
        for page_idx, page in enumerate(pdf.pages):
            words = page.extract_words(
                keep_blank_chars=False,
                use_text_flow=False,
                extra_attrs=["size"],
            )
            if not words:
                continue

            if page_idx == 0:
                words = merge_drop_cap(words)

            lines = group_words_into_lines(words)
            page_h = page.height or 700
            body_lines = [
                ln for ln in lines
                if not is_running_header_or_footer(ln, page_h, is_first_page=(page_idx == 0))
            ]

            if not body_lines:
                continue

            x0_counts = Counter(round(ln["x0"], 0) for ln in body_lines)
            left_margin = x0_counts.most_common(1)[0][0]

            spacings = [
                round(body_lines[i]["top"] - body_lines[i - 1]["bottom"], 1)
                for i in range(1, len(body_lines))
                if 0 <= (body_lines[i]["top"] - body_lines[i - 1]["bottom"]) < 25
            ]
            normal_gap = Counter(spacings).most_common(1)[0][0] if spacings else 4.0

            prev_ln = None
            for line_idx, ln in enumerate(body_lines):
                txt = ln["text"].strip()
                indent = ln["x0"] - left_margin
                v_gap = (ln["top"] - prev_ln["bottom"]) if prev_ln else 0

                in_drop_cap_wrap = (page_idx == 0 and line_idx in (1, 2) and v_gap <= normal_gap + 4.5)

                is_story_heading = (
                    not in_drop_cap_wrap
                    and len(txt) <= 65
                    and txt.isupper()
                    and len(txt.split()) >= 2
                    and not txt.endswith(".")
                    and v_gap > normal_gap + 4
                )

                if is_story_heading:
                    flush_para()
                    blocks.append(("h3", txt.title()))
                    prev_ln = ln
                    continue

                is_numbered = bool(re.match(r"^\d{1,2}\.\s+", txt))

                is_new_para = (
                    not in_drop_cap_wrap
                    and (
                        indent >= 7.0
                        or (prev_ln is not None and v_gap > normal_gap + 4.5)
                        or is_numbered
                    )
                )

                if is_new_para and cur_para_lines:
                    flush_para()

                if not cur_para_lines:
                    if is_numbered:
                        cur_kind = "numbered"
                    elif indent >= 16.0 and not (page_idx == 0 and line_idx == 0):
                        cur_kind = "quote"
                    else:
                        cur_kind = "p"

                cur_para_lines.append(txt)
                prev_ln = ln

    flush_para()

    html_blocks = []
    for kind, text in blocks:
        escaped = html.escape(text)
        if kind == "h3":
            html_blocks.append(f"<h3>{escaped}</h3>")
        elif kind == "numbered":
            html_blocks.append(f'<p class="numbered-item">{escaped}</p>')
        elif kind == "quote":
            html_blocks.append(f"<blockquote>{escaped}</blockquote>")
        else:
            html_blocks.append(f"<p>{escaped}</p>")

    return "\n".join(html_blocks)


HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en" data-theme="auto">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Alcoholics Anonymous (Big Book — 4th Edition)</title>
<style>
  :root,
  html[data-theme="day"] {
    --bg: #ffffff;
    --surface: #f4f6f9;
    --surface-hover: #e9eef5;
    --border: #d8e0ea;
    --text: #181c20;
    --text-muted: #52606d;
    --accent: #1b365d;
    --accent-text: #ffffff;
    --bar-bg: rgba(255, 255, 255, 0.95);
    --shadow: 0 4px 20px rgba(0, 0, 0, 0.08);
  }

  html[data-theme="night"] {
    --bg: #000000;
    --surface: #0c0f14;
    --surface-hover: #161b22;
    --border: #222831;
    --text: #e6edf3;
    --text-muted: #9aa5b1;
    --accent: #79b8ff;
    --accent-text: #000000;
    --bar-bg: rgba(0, 0, 0, 0.95);
    --shadow: 0 4px 24px rgba(0, 0, 0, 0.75);
  }

  @media (prefers-color-scheme: dark) {
    html[data-theme="auto"] {
      --bg: #000000;
      --surface: #0c0f14;
      --surface-hover: #161b22;
      --border: #222831;
      --text: #e6edf3;
      --text-muted: #9aa5b1;
      --accent: #79b8ff;
      --accent-text: #000000;
      --bar-bg: rgba(0, 0, 0, 0.95);
      --shadow: 0 4px 24px rgba(0, 0, 0, 0.75);
    }
  }

  *, *::before, *::after {
    box-sizing: border-box;
  }

  html {
    -webkit-text-size-adjust: 100%;
  }

  body {
    margin: 0;
    padding: 0;
    background-color: var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
    font-size: var(--reader-font-size, clamp(1.02rem, 0.96rem + 0.35vw, 1.15rem));
    line-height: 1.68;
    overflow-wrap: break-word;
    word-wrap: break-word;
    transition: background-color 0.2s ease, color 0.2s ease;
  }

  .topbar {
    position: sticky;
    top: 0;
    z-index: 50;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.4rem;
    padding: 0.55rem clamp(0.65rem, 3vw, 1.5rem);
    background-color: var(--bar-bg);
    backdrop-filter: blur(8px);
    -webkit-backdrop-filter: blur(8px);
    border-bottom: 1px solid var(--border);
  }

  .topbar-left, .topbar-right {
    display: flex;
    align-items: center;
    gap: 0.35rem;
    min-width: 0;
  }

  .chapter-indicator {
    font-weight: 700;
    font-size: 0.88rem;
    color: var(--accent);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  button.ctrl-btn {
    appearance: none;
    border: 1px solid var(--border);
    background-color: var(--surface);
    color: var(--text);
    border-radius: 6px;
    padding: 0.38rem 0.6rem;
    font-size: 0.82rem;
    font-weight: 600;
    cursor: pointer;
    line-height: 1.2;
    flex-shrink: 0;
    transition: background-color 0.15s ease, border-color 0.15s ease;
  }

  button.ctrl-btn:hover {
    background-color: var(--surface-hover);
  }

  button.ctrl-btn.active {
    background-color: var(--accent);
    color: var(--accent-text);
    border-color: var(--accent);
  }

  .toc-backdrop {
    display: none;
    position: fixed;
    inset: 0;
    background: rgba(0, 0, 0, 0.55);
    z-index: 90;
  }

  .toc-backdrop.open {
    display: block;
  }

  .toc-drawer {
    position: fixed;
    top: 0;
    left: 0;
    bottom: 0;
    width: min(86vw, 340px);
    background-color: var(--bg);
    border-right: 1px solid var(--border);
    box-shadow: var(--shadow);
    z-index: 100;
    transform: translateX(-100%);
    transition: transform 0.22s ease;
    display: flex;
    flex-direction: column;
  }

  .toc-drawer.open {
    transform: translateX(0);
  }

  .toc-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 0.85rem 1rem;
    border-bottom: 1px solid var(--border);
    font-weight: 700;
    color: var(--accent);
  }

  .toc-scroll {
    overflow-y: auto;
    padding: 0.75rem 0.75rem 2.5rem;
    flex: 1;
  }

  .toc-group-label {
    font-size: 0.74rem;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    color: var(--text-muted);
    font-weight: 700;
    margin: 1rem 0.5rem 0.35rem;
  }

  .toc-group-label:first-child {
    margin-top: 0.2rem;
  }

  .toc-link {
    display: block;
    padding: 0.48rem 0.65rem;
    border-radius: 6px;
    color: var(--text);
    text-decoration: none;
    font-size: 0.92rem;
    line-height: 1.35;
  }

  .toc-link:hover {
    background-color: var(--surface-hover);
    color: var(--accent);
  }

  .toc-link.current {
    background-color: var(--surface);
    color: var(--accent);
    font-weight: 700;
    border-left: 3px solid var(--accent);
  }

  /* Disclaimer Modal Popup */
  .modal-backdrop {
    display: none;
    position: fixed;
    inset: 0;
    background: rgba(0, 0, 0, 0.6);
    z-index: 110;
    align-items: center;
    justify-content: center;
    padding: 1rem;
  }

  .modal-backdrop.open {
    display: flex;
  }

  .modal-card {
    width: min(92vw, 460px);
    background-color: var(--bg);
    color: var(--text);
    border: 1px solid var(--border);
    border-radius: 12px;
    box-shadow: var(--shadow);
    padding: 1.25rem 1.35rem;
  }

  .modal-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.5rem;
    padding-bottom: 0.65rem;
    margin-bottom: 0.85rem;
    border-bottom: 1px solid var(--border);
  }

  .modal-header h2 {
    margin: 0;
    font-size: 1.1rem;
    color: var(--accent);
  }

  .modal-body {
    font-size: 0.95rem;
    line-height: 1.58;
  }

  .modal-body p {
    margin: 0 0 0.85rem 0;
  }

  .modal-body p:last-child {
    margin-bottom: 0;
  }

  .modal-body a {
    color: var(--accent);
    font-weight: 600;
    text-decoration: underline;
    word-break: break-word;
  }

  .modal-footer {
    margin-top: 1.1rem;
    display: flex;
    justify-content: flex-end;
  }

  main {
    max-width: 66ch;
    margin: 0 auto;
    padding: clamp(1rem, 3.5vw, 1.75rem) clamp(1rem, 4vw, 1.5rem) 3.5rem;
  }

  article.book-section {
    display: none;
  }

  article.book-section.active {
    display: block;
  }

  .section-kicker {
    font-size: 0.75rem;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    color: var(--text-muted);
    font-weight: 700;
    margin-bottom: 0.25rem;
  }

  article.book-section h2 {
    font-size: clamp(1.35rem, 1.12rem + 0.95vw, 1.8rem);
    color: var(--accent);
    margin: 0 0 1.25rem 0;
    padding-bottom: 0.65rem;
    border-bottom: 1px solid var(--border);
    line-height: 1.28;
  }

  article.book-section h3 {
    font-size: clamp(1.1rem, 1rem + 0.45vw, 1.3rem);
    color: var(--accent);
    margin: 1.75rem 0 0.65rem 0;
    line-height: 1.35;
  }

  article.book-section p {
    margin: 0 0 1.05rem 0;
  }

  article.book-section p.numbered-item {
    padding-left: 1rem;
    border-left: 2px solid var(--border);
  }

  article.book-section blockquote {
    margin: 1.1rem 0;
    padding: 0.65rem 1rem;
    background-color: var(--surface);
    border-left: 3px solid var(--accent);
    border-radius: 0 6px 6px 0;
    font-style: italic;
  }

  .chapter-nav {
    display: flex;
    align-items: stretch;
    justify-content: space-between;
    gap: 0.75rem;
    margin-top: 2.25rem;
    padding-top: 1.25rem;
    border-top: 1px solid var(--border);
  }

  .chapter-nav.top-nav {
    margin-top: 0;
    margin-bottom: 1.25rem;
    padding-top: 0;
    padding-bottom: 0.85rem;
    border-top: none;
    border-bottom: 1px solid var(--border);
  }

  .nav-card {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    justify-content: center;
    padding: 0.65rem 0.85rem;
    background-color: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    text-decoration: none;
    color: var(--text);
    transition: background-color 0.15s ease, border-color 0.15s ease;
  }

  .nav-card:hover {
    background-color: var(--surface-hover);
    border-color: var(--accent);
  }

  .nav-card.next {
    text-align: right;
  }

  .nav-card.disabled {
    visibility: hidden;
    pointer-events: none;
  }

  .nav-dir {
    font-size: 0.72rem;
    text-transform: uppercase;
    letter-spacing: 0.07em;
    color: var(--text-muted);
    font-weight: 700;
    margin-bottom: 0.15rem;
  }

  .nav-title {
    font-size: 0.9rem;
    font-weight: 600;
    color: var(--accent);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  @media (max-width: 480px) {
    .btn-label-hide-xs {
      display: none;
    }
  }
</style>
</head>
<body>

<header class="topbar">
  <div class="topbar-left">
    <button class="ctrl-btn" id="tocToggle" aria-label="Open Table of Contents">&#9776;<span class="btn-label-hide-xs"> Chapters</span></button>
    <span class="chapter-indicator" id="topbarTitle">Alcoholics Anonymous</span>
  </div>
  <div class="topbar-right">
    <button class="ctrl-btn" id="disclaimerBtn" aria-haspopup="dialog" aria-controls="disclaimerModal" title="Disclaimer">Disclaimer</button>
    <button class="ctrl-btn" id="fontDec" aria-label="Decrease text size">A&minus;</button>
    <button class="ctrl-btn" id="fontInc" aria-label="Increase text size">A+</button>
    <button class="ctrl-btn" id="themeDay" title="Day Mode">Day</button>
    <button class="ctrl-btn" id="themeNight" title="Pure-Black AMOLED Night Mode">Night</button>
    <button class="ctrl-btn" id="themeAuto" title="Follow Device Theme">Auto</button>
  </div>
</header>

<div class="toc-backdrop" id="tocBackdrop"></div>
<nav class="toc-drawer" id="tocDrawer" aria-label="Table of Contents">
  <div class="toc-header">
    <span>Contents</span>
    <button class="ctrl-btn" id="tocClose" aria-label="Close Table of Contents">&times;</button>
  </div>
  <div class="toc-scroll" id="tocScroll">
    __DRAWER_TOC__
  </div>
</nav>

<div class="modal-backdrop" id="disclaimerModal" role="dialog" aria-modal="true" aria-labelledby="disclaimerHeading">
  <div class="modal-card">
    <div class="modal-header">
      <h2 id="disclaimerHeading">Disclaimer &amp; Official Source</h2>
      <button class="ctrl-btn" id="disclaimerCloseX" aria-label="Close Disclaimer">&times;</button>
    </div>
    <div class="modal-body">
      <p><strong>Personal Reading Tool:</strong> This document is an unofficial, personal offline reading tool formatted for responsive mobile and desktop viewing. Automated text extraction may contain minor formatting or typographical artifacts.</p>
      <p><strong>Official PDFs &amp; References:</strong> For the authoritative edition, official PDF downloads, page numbers, and copyright information, please refer directly to the Alcoholics Anonymous World Services website:</p>
      <p><a href="https://www.aa.org/the-big-book" target="_blank" rel="noopener noreferrer">https://www.aa.org/the-big-book</a></p>
    </div>
    <div class="modal-footer">
      <button class="ctrl-btn active" id="disclaimerCloseBtn">Close</button>
    </div>
  </div>
</div>

<main>
  __SECTIONS_HTML__
</main>

<script>
(function() {
  const root = document.documentElement;
  const drawer = document.getElementById("tocDrawer");
  const backdrop = document.getElementById("tocBackdrop");
  const topbarTitle = document.getElementById("topbarTitle");
  const sections = Array.from(document.querySelectorAll("article.book-section"));
  const tocLinks = Array.from(document.querySelectorAll("#tocScroll a.toc-link"));

  // Disclaimer modal controls
  const disclaimerModal = document.getElementById("disclaimerModal");
  const disclaimerBtn = document.getElementById("disclaimerBtn");

  function openDisclaimer() {
    closeDrawer();
    disclaimerModal.classList.add("open");
    document.getElementById("disclaimerCloseBtn").focus();
  }

  function closeDisclaimer() {
    disclaimerModal.classList.remove("open");
    disclaimerBtn.focus();
  }

  disclaimerBtn.addEventListener("click", openDisclaimer);
  document.getElementById("disclaimerCloseX").addEventListener("click", closeDisclaimer);
  document.getElementById("disclaimerCloseBtn").addEventListener("click", closeDisclaimer);
  disclaimerModal.addEventListener("click", function(e) {
    if (e.target === disclaimerModal) closeDisclaimer();
  });

  function openDrawer() {
    drawer.classList.add("open");
    backdrop.classList.add("open");
    const activeLink = drawer.querySelector(".toc-link.current");
    if (activeLink) {
      activeLink.scrollIntoView({ block: "nearest" });
    }
  }

  function closeDrawer() {
    drawer.classList.remove("open");
    backdrop.classList.remove("open");
  }

  document.getElementById("tocToggle").addEventListener("click", openDrawer);
  document.getElementById("tocClose").addEventListener("click", closeDrawer);
  backdrop.addEventListener("click", closeDrawer);

  function showSection(secId, pushHash) {
    let target = document.getElementById(secId);
    if (!target && sections.length > 0) {
      target = sections[0];
      secId = target.id;
    }
    if (!target) return;

    sections.forEach(sec => {
      sec.classList.toggle("active", sec.id === secId);
    });

    tocLinks.forEach(link => {
      link.classList.toggle("current", link.getAttribute("href") === "#" + secId);
    });

    const titleText = target.getAttribute("data-title") || "Alcoholics Anonymous";
    topbarTitle.textContent = titleText;
    document.title = titleText + " — Alcoholics Anonymous";
    localStorage.setItem("bb_last_section", secId);

    if (pushHash && window.location.hash !== "#" + secId) {
      history.pushState(null, "", "#" + secId);
    }

    window.scrollTo({ top: 0, behavior: "instant" });
    closeDrawer();
  }

  document.addEventListener("click", function(e) {
    const anchor = e.target.closest('a[href^="#sec-"]');
    if (!anchor) return;
    e.preventDefault();
    const secId = anchor.getAttribute("href").slice(1);
    showSection(secId, true);
  });

  window.addEventListener("hashchange", function() {
    const hashId = window.location.hash.slice(1);
    if (hashId) {
      showSection(hashId, false);
    }
  });

  document.addEventListener("keydown", function(e) {
    if (e.key === "Escape") {
      if (disclaimerModal.classList.contains("open")) {
        closeDisclaimer();
        return;
      }
      if (drawer.classList.contains("open")) {
        closeDrawer();
        return;
      }
    }
    if (disclaimerModal.classList.contains("open")) return;
    if (e.target.tagName === "INPUT" || e.target.tagName === "TEXTAREA") return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const activeSec = document.querySelector("article.book-section.active");
    if (!activeSec) return;
    if (e.key === "ArrowRight") {
      const nextId = activeSec.getAttribute("data-next");
      if (nextId) showSection(nextId, true);
    } else if (e.key === "ArrowLeft") {
      const prevId = activeSec.getAttribute("data-prev");
      if (prevId) showSection(prevId, true);
    }
  });

  const themeBtns = {
    day: document.getElementById("themeDay"),
    night: document.getElementById("themeNight"),
    auto: document.getElementById("themeAuto")
  };

  function applyTheme(mode) {
    root.setAttribute("data-theme", mode);
    localStorage.setItem("bb_theme", mode);
    Object.entries(themeBtns).forEach(([k, btn]) => {
      btn.classList.toggle("active", k === mode);
    });
  }

  themeBtns.day.addEventListener("click", () => applyTheme("day"));
  themeBtns.night.addEventListener("click", () => applyTheme("night"));
  themeBtns.auto.addEventListener("click", () => applyTheme("auto"));
  applyTheme(localStorage.getItem("bb_theme") || "auto");

  let scale = parseFloat(localStorage.getItem("bb_font_scale") || "1.0");
  function applyScale() {
    root.style.setProperty("--reader-font-size", `calc(clamp(1.02rem, 0.96rem + 0.35vw, 1.15rem) * ${scale.toFixed(2)})`);
    localStorage.setItem("bb_font_scale", scale.toFixed(2));
  }
  document.getElementById("fontDec").addEventListener("click", () => {
    scale = Math.max(0.8, scale - 0.08);
    applyScale();
  });
  document.getElementById("fontInc").addEventListener("click", () => {
    scale = Math.min(1.6, scale + 0.08);
    applyScale();
  });
  applyScale();

  const initialId = window.location.hash.slice(1) || localStorage.getItem("bb_last_section") || (sections[0] && sections[0].id);
  if (initialId) {
    showSection(initialId, false);
  }
})();
</script>
</body>
</html>
"""


def build_nav_bar(prev_item: tuple[str, str] | None, next_item: tuple[str, str] | None, extra_cls: str = "") -> str:
    if prev_item:
        prev_id, prev_title = prev_item
        prev_html = (
            f'<a class="nav-card prev" href="#{prev_id}">'
            f'<span class="nav-dir">&larr; Previous</span>'
            f'<span class="nav-title">{html.escape(prev_title)}</span>'
            f'</a>'
        )
    else:
        prev_html = '<span class="nav-card prev disabled" aria-hidden="true"></span>'

    if next_item:
        next_id, next_title = next_item
        next_html = (
            f'<a class="nav-card next" href="#{next_id}">'
            f'<span class="nav-dir">Next &rarr;</span>'
            f'<span class="nav-title">{html.escape(next_title)}</span>'
            f'</a>'
        )
    else:
        next_html = '<span class="nav-card next disabled" aria-hidden="true"></span>'

    cls = f"chapter-nav {extra_cls}".strip()
    return f'<nav class="{cls}" aria-label="Chapter navigation">\n    {prev_html}\n    {next_html}\n  </nav>'


def build_html(sections: list[tuple[Path, str, str]], output_path: Path) -> None:
    drawer_parts = []
    article_parts = []
    current_group = None
    total = len(sections)

    for idx, (pdf_path, title, group) in enumerate(sections, start=1):
        sec_id = f"sec-{idx}"
        safe_title = html.escape(title)
        safe_group = html.escape(group)

        if group != current_group:
            drawer_parts.append(f'<div class="toc-group-label">{safe_group}</div>')
            current_group = group

        drawer_parts.append(f'<a class="toc-link" href="#{sec_id}">{safe_title}</a>')

        prev_item = (f"sec-{idx - 1}", sections[idx - 2][1]) if idx > 1 else None
        next_item = (f"sec-{idx + 1}", sections[idx][1]) if idx < total else None

        prev_attr = f' data-prev="{prev_item[0]}"' if prev_item else ""
        next_attr = f' data-next="{next_item[0]}"' if next_item else ""

        top_nav = build_nav_bar(prev_item, next_item, extra_cls="top-nav")
        bottom_nav = build_nav_bar(prev_item, next_item)

        print(f"Extracting [{idx}/{total}]: {title} ({pdf_path.name})")
        body_html = extract_section_html(pdf_path)

        article_parts.append(
            f'<article class="book-section" id="{sec_id}" data-title="{safe_title}"{prev_attr}{next_attr}>\n'
            f'  {top_nav}\n'
            f'  <div class="section-kicker">{safe_group} ({idx} of {total})</div>\n'
            f'  <h2>{safe_title}</h2>\n'
            f'  {body_html}\n'
            f'  {bottom_nav}\n'
            f'</article>'
        )

    final_html = (
        HTML_TEMPLATE
        .replace("__DRAWER_TOC__", "\n    ".join(drawer_parts))
        .replace("__SECTIONS_HTML__", "\n\n  ".join(article_parts))
    )
    output_path.write_text(final_html, encoding="utf-8")
    size_kb = output_path.stat().st_size / 1024
    print(f"\nDone! Wrote {output_path.resolve()} ({size_kb:.1f} KB)")


def main():
    parser = argparse.ArgumentParser(description="Build a responsive HTML reader for the AA Big Book from aa.org PDFs.")
    parser.add_argument(
        "--pdf-dir",
        type=Path,
        default=Path("aa_bigbook_pdfs"),
        help="Directory to cache downloaded PDFs or read pre-downloaded en_bigbook_*.pdf files (default: ./aa_bigbook_pdfs)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("AA_Big_Book_Responsive.html"),
        help="Output HTML file path (default: ./AA_Big_Book_Responsive.html)",
    )
    parser.add_argument(
        "--local-only",
        action="store_true",
        help="Skip downloading from aa.org and use only PDFs already inside --pdf-dir",
    )
    args = parser.parse_args()

    if args.local_only:
        pdf_paths = sorted(args.pdf_dir.glob("*.pdf"))
        if not pdf_paths:
            print(f"No PDFs found in {args.pdf_dir.resolve()}", file=sys.stderr)
            sys.exit(1)
    else:
        pdf_paths = discover_and_download_pdfs(args.pdf_dir)

    ordered_sections = sort_pdfs(pdf_paths)
    build_html(ordered_sections, args.output)


if __name__ == "__main__":
    main()
