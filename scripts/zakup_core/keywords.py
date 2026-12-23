"""Keyword set YAML loading, selecting.md frontmatter linking, and tech-doc scanning."""

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

try:
    import yaml as _pyyaml
except ImportError:
    _pyyaml = None

from zakup_core.errors import (
    ExtractFailedError,
    KeywordSetNotFoundError,
    NotFoundError,
    WorkspaceConfigError,
)
from zakup_core.workspace import (
    ALMATY,
    discover_workspace,
    find_keywords_dir,
    find_selecting_rules,
    state_dirs_for_read,
)

SCRIPT_ROOT = Path(__file__).resolve().parent.parent
SCANNED_PDF_MIN_CHARS = 40
OCR_PREFERRED_LANGS = ("rus", "kaz", "eng")
TRU_CODE_RE = re.compile(r"\b\d{6}\.\d{3}\.\d{6}\b")


# ---------------------------------------------------------------------------
# YAML loader (uses PyYAML if available, otherwise clean pure-Python fallback)
# ---------------------------------------------------------------------------

def _parse_scalar(raw):
    val = raw.strip()
    if not val or val in ("null", "Null", "NULL", "~"):
        return None
    if val in ("true", "True", "TRUE"):
        return True
    if val in ("false", "False", "FALSE"):
        return False
    if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
        return val[1:-1]
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(part) for part in inner.split(",")]
    if val.startswith("{") and val.endswith("}"):
        inner = val[1:-1].strip()
        if not inner:
            return {}
        out = {}
        for part in inner.split(","):
            k, _, v = part.partition(":")
            if k.strip():
                out[k.strip()] = _parse_scalar(v)
        return out
    if re.fullmatch(r"-?[0-9]+", val):
        return int(val)
    if re.fullmatch(r"-?[0-9]+\.[0-9]+", val):
        return float(val)
    return val


def _strip_comment(line):
    in_single = False
    in_double = False
    for idx, ch in enumerate(line):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if idx == 0 or line[idx - 1].isspace():
                return line[:idx]
    return line


def _simple_yaml_load(text):
    """Minimal indentation-based YAML subset parser for keyword/frontmatter files."""
    lines = []
    for raw_line in text.splitlines():
        cleaned = _strip_comment(raw_line).rstrip()
        if not cleaned.strip() or cleaned.strip() in ("---", "..."):
            continue
        indent = len(cleaned) - len(cleaned.lstrip(" "))
        lines.append((indent, cleaned.lstrip(" ")))

    def parse_block(index, base_indent):
        if index >= len(lines):
            return {}, index
        first_indent, first_text = lines[index]
        if first_indent < base_indent:
            return {}, index
        is_list = first_text.startswith("- ") or first_text == "-"
        if is_list:
            result = []
            while index < len(lines):
                indent, content = lines[index]
                if indent < first_indent:
                    break
                if indent != first_indent or not (content.startswith("- ") or content == "-"):
                    break
                item_text = content[1:].strip()
                index += 1
                if not item_text:
                    nested, index = parse_block(index, first_indent + 1)
                    result.append(nested)
                elif ":" in item_text and not item_text.startswith(("'", '"')):
                    k, _, v = item_text.partition(":")
                    obj = {k.strip(): _parse_scalar(v) if v.strip() else None}
                    if index < len(lines) and lines[index][0] > first_indent:
                        extra, index = parse_block(index, first_indent + 1)
                        if isinstance(extra, dict):
                            obj.update(extra)
                    result.append(obj)
                else:
                    result.append(_parse_scalar(item_text))
            return result, index

        result = {}
        while index < len(lines):
            indent, content = lines[index]
            if indent < first_indent:
                break
            if indent > first_indent:
                break
            if ":" not in content:
                raise ValueError(f"Invalid YAML mapping line: {content!r}")
            key, _, rest = content.partition(":")
            key = key.strip().strip('"').strip("'")
            rest = rest.strip()
            index += 1
            if rest:
                result[key] = _parse_scalar(rest)
            else:
                if index < len(lines) and lines[index][0] > first_indent:
                    nested, index = parse_block(index, first_indent + 1)
                    result[key] = nested
                else:
                    result[key] = []
        return result, index

    parsed, _ = parse_block(0, 0)
    return parsed


def load_yaml_text(text, *, source="<memory>"):
    """Parse YAML text using PyYAML if available, else pure-Python fallback."""
    try:
        if _pyyaml is not None:
            data = _pyyaml.safe_load(text)
        else:
            data = _simple_yaml_load(text)
    except Exception as exc:
        raise WorkspaceConfigError(
            f"Invalid YAML in {source}: {exc}",
            hint="Check YAML syntax (indentation, colons, quotes).",
        ) from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise WorkspaceConfigError(f"Expected a YAML mapping in {source}.")
    return data


# ---------------------------------------------------------------------------
# Document text extraction helpers (shared with platforms/goszakup)
# ---------------------------------------------------------------------------

def detect_extension(content, filename=""):
    suffix = Path(filename).suffix.lower() if filename else ""
    safe_suffix = suffix if re.fullmatch(r"\.[a-z0-9]{1,8}", suffix) else ""
    if content.startswith(b"%PDF"):
        return ".pdf"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if content.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if content.startswith(b"{\\rtf"):
        return ".rtf"
    if content.startswith(b"\xd0\xcf\x11\xe0"):
        return safe_suffix if safe_suffix in {".doc", ".xls", ".ppt"} else ".doc"
    if content.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        try:
            with ZipFile(io.BytesIO(content)) as archive:
                names = set(archive.namelist())
            if "word/document.xml" in names:
                return ".docx"
            if "xl/workbook.xml" in names:
                return ".xlsx"
            if "ppt/presentation.xml" in names:
                return ".pptx"
        except BadZipFile:
            pass
        return safe_suffix or ".zip"
    return safe_suffix or ".bin"


def legacy_doc_text(content):
    for tool in (["antiword", "-"], ["catdoc", "-w", "-"]):
        try:
            proc = subprocess.run(tool, input=content, capture_output=True, timeout=30)
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout.decode("utf-8", "replace").strip()
        except FileNotFoundError:
            continue
    try:
        import olefile
    except ImportError as exc:
        raise ExtractFailedError(
            "Legacy .doc extraction needs antiword, catdoc or `pip install olefile`."
        ) from exc
    ole = olefile.OleFileIO(io.BytesIO(content))
    word = ole.openstream("WordDocument").read()
    fc_min, fc_mac = int.from_bytes(word[24:28], "little"), int.from_bytes(word[28:32], "little")
    body = word[fc_min:fc_mac] if fc_mac > fc_min else word
    for codec in ("utf-16-le", "cp1251"):
        text = body.decode(codec, "ignore")
        text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text).replace("\r", "\n")
        if len(re.findall(r"[А-Яа-яӘәҒғҚқҢңӨөҰұҮүІіЁё]", text)) > 50:
            keep = [
                line for line in text.split("\n")
                if line.strip()
                and len(re.findall(r"[\w\s.,;:()«»\"'%/+\-–№!?]", line)) >= 0.9 * len(line)
                and not re.search(r"[\u0900-\u0dff\u0e00-\u0fff\u1000-\u1fff\u3000-\ufaff\ufffd]", line)
            ]
            return "\n".join(keep).strip()
    return ""


def _available_ocr_langs():
    """Return available subset of ('rus', 'kaz', 'eng') from `tesseract --list-langs`, or None if missing."""
    try:
        proc = subprocess.run(
            ["tesseract", "--list-langs"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except FileNotFoundError:
        return None
    except subprocess.SubprocessError:
        return []
    if proc.returncode != 0:
        return []
    output = f"{proc.stdout}\n{proc.stderr}"
    installed = {
        line.strip().lower()
        for line in output.splitlines()
        if line.strip() and not line.lower().startswith("list of available")
    }
    return [lang for lang in OCR_PREFERRED_LANGS if lang in installed]


def _ocr_page_sort_key(path):
    """Sort rendered pdftoppm pages numerically (page-2.png before page-10.png)."""
    p = Path(path)
    match = re.search(r"(\d+)$", p.stem)
    return (int(match.group(1)) if match else 0, p.name)


def _ocr_pdf_bytes(content, *, max_pages=30):
    """Run pdftoppm + tesseract OCR on scanned PDF bytes. Never crashes on missing tools."""
    meta = {
        "scanned_pdf": True,
        "ocr_used": False,
        "ocr_skipped": False,
        "ocr_langs": None,
        "warning": None,
    }
    if shutil.which("pdftoppm") is None:
        meta["ocr_skipped"] = True
        meta["warning"] = "OCR skipped: pdftoppm is not installed."
        return "", meta
    langs = _available_ocr_langs()
    if langs is None:
        meta["ocr_skipped"] = True
        meta["warning"] = "OCR skipped: tesseract is not installed."
        return "", meta
    if not langs:
        meta["ocr_skipped"] = True
        meta["warning"] = "OCR skipped: tesseract has none of rus/kaz/eng language packs installed."
        return "", meta

    lang_arg = "+".join(langs)
    meta["ocr_langs"] = lang_arg
    try:
        with TemporaryDirectory(prefix="zakup-ocr-") as tmp:
            tmp_dir = Path(tmp)
            pdf_path = tmp_dir / "input.pdf"
            pdf_path.write_bytes(content)
            prefix = tmp_dir / "page"
            ppm = subprocess.run(
                ["pdftoppm", "-png", "-r", "200", "-f", "1", "-l", str(max_pages), str(pdf_path), str(prefix)],
                capture_output=True,
                text=True,
                timeout=60,
            )
            if ppm.returncode != 0:
                meta["ocr_skipped"] = True
                meta["warning"] = f"OCR skipped: pdftoppm failed ({ppm.stderr.strip() or ppm.returncode})."
                return "", meta
            pages = sorted(tmp_dir.glob("page-*.png"), key=_ocr_page_sort_key)
            if not pages:
                meta["ocr_skipped"] = True
                meta["warning"] = "OCR skipped: pdftoppm rendered no pages."
                return "", meta
            chunks = []
            for page_img in pages:
                tess = subprocess.run(
                    ["tesseract", str(page_img), "stdout", "-l", lang_arg],
                    capture_output=True,
                    timeout=60,
                )
                if tess.returncode == 0:
                    chunks.append(tess.stdout.decode("utf-8", errors="replace").strip())
            meta["ocr_used"] = True
            return "\n".join(c for c in chunks if c).strip(), meta
    except (FileNotFoundError, subprocess.SubprocessError, OSError) as exc:
        meta["ocr_skipped"] = True
        meta["warning"] = f"OCR skipped: {exc}"
        return "", meta


def extract_text_with_meta(content, filename="", *, enable_ocr=True):
    """Extract plain text from PDF, DOC, or DOCX bytes, returning (text, meta)."""
    meta = {
        "scanned_pdf": False,
        "ocr_used": False,
        "ocr_skipped": False,
        "ocr_langs": None,
        "warning": None,
    }
    if content.startswith(b"%PDF"):
        try:
            proc = subprocess.run(
                ["pdftotext", "-layout", "-", "-"],
                input=content,
                capture_output=True,
                check=True,
                timeout=20,
            )
        except FileNotFoundError as exc:
            raise ExtractFailedError("PDF extraction requires pdftotext.") from exc
        except subprocess.SubprocessError as exc:
            raise ExtractFailedError(f"PDF extraction failed: {exc}") from exc
        text = proc.stdout.decode("utf-8", errors="replace").strip()
        non_ws = len(re.sub(r"\s+", "", text))
        if non_ws < SCANNED_PDF_MIN_CHARS:
            meta["scanned_pdf"] = True
            if enable_ocr:
                ocr_text, ocr_meta = _ocr_pdf_bytes(content)
                meta.update(ocr_meta)
                if ocr_text:
                    text = ocr_text
        return text, meta
    if content.startswith(b"\xd0\xcf\x11\xe0"):
        ext = detect_extension(content, filename)
        if ext != ".doc":
            raise ValueError(
                f"Unsupported binary attachment format ({ext}); text extraction supports PDF, DOC, and DOCX only."
            )
        return legacy_doc_text(content), meta
    if content.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        try:
            with ZipFile(io.BytesIO(content)) as archive:
                if "word/document.xml" not in archive.namelist():
                    ext = detect_extension(content, filename)
                    raise ValueError(
                        f"Unsupported archive attachment format ({ext}); text extraction supports PDF, DOC, and DOCX only."
                    )
                root = ElementTree.fromstring(archive.read("word/document.xml"))
        except BadZipFile as error:
            raise ValueError(f"Corrupt ZIP/DOCX attachment: {error}") from error
        namespace = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        lines = (
            "".join(node.text or "" for node in paragraph.iter(namespace + "t")).strip()
            for paragraph in root.iter(namespace + "p")
        )
        return "\n".join(line for line in lines if line).strip(), meta
    ext = detect_extension(content, filename)
    raise ValueError(
        f"Unsupported attachment format ({ext}); text extraction supports PDF, DOC, and DOCX only."
    )


def extract_text(content, filename="", *, enable_ocr=False):
    """Extract plain text from PDF, DOC, or DOCX bytes."""
    text, _ = extract_text_with_meta(content, filename=filename, enable_ocr=enable_ocr)
    return text


# ---------------------------------------------------------------------------
# KeywordSet model and loading
# ---------------------------------------------------------------------------

def _as_str_list(value):
    if value is None:
        return []
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, (list, tuple)):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


@dataclass
class KeywordSet:
    id: str
    name: str = ""
    platforms: list = field(default_factory=list)
    tru_codes: list = field(default_factory=list)
    search_terms: dict = field(default_factory=lambda: {"ru": [], "kk": []})
    tech_doc_terms: dict = field(default_factory=lambda: {"must_any": [], "boost": [], "exclude": []})
    filters: dict = field(default_factory=dict)
    research_meta: dict = field(default_factory=dict)
    source_path: str = ""

    def all_search_terms(self, *, include_kk=True, include_tru=True):
        terms = []
        terms.extend(self.search_terms.get("ru") or [])
        if include_kk:
            terms.extend(self.search_terms.get("kk") or [])
        if include_tru:
            terms.extend(self.tru_codes or [])
        return list(dict.fromkeys(t for t in terms if t))

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "platforms": list(self.platforms),
            "tru_codes": list(self.tru_codes),
            "search_terms": {
                "ru": list(self.search_terms.get("ru") or []),
                "kk": list(self.search_terms.get("kk") or []),
            },
            "tech_doc_terms": {
                "must_any": list(self.tech_doc_terms.get("must_any") or []),
                "boost": list(self.tech_doc_terms.get("boost") or []),
                "exclude": list(self.tech_doc_terms.get("exclude") or []),
            },
            "filters": dict(self.filters),
            "research_meta": dict(self.research_meta),
            "source_path": self.source_path,
        }


def _keyword_set_from_dict(data, default_id, source_path=""):
    raw_search = data.get("search_terms")
    if isinstance(raw_search, dict):
        search_terms = {
            "ru": _as_str_list(raw_search.get("ru")),
            "kk": _as_str_list(raw_search.get("kk")),
        }
    else:
        search_terms = {"ru": _as_str_list(raw_search), "kk": []}

    raw_tech = data.get("tech_doc_terms") or {}
    if not isinstance(raw_tech, dict):
        raw_tech = {}
    tech_doc_terms = {
        "must_any": _as_str_list(raw_tech.get("must_any")),
        "boost": _as_str_list(raw_tech.get("boost")),
        "exclude": _as_str_list(raw_tech.get("exclude")),
    }

    return KeywordSet(
        id=str(data.get("id") or default_id).strip(),
        name=str(data.get("name") or default_id).strip(),
        platforms=_as_str_list(data.get("platforms")),
        tru_codes=_as_str_list(data.get("tru_codes")),
        search_terms=search_terms,
        tech_doc_terms=tech_doc_terms,
        filters=dict(data.get("filters") or {}) if isinstance(data.get("filters"), dict) else {},
        research_meta=dict(data.get("research_meta") or {}) if isinstance(data.get("research_meta"), dict) else {},
        source_path=str(source_path),
    )


def _legacy_profile_paths(name, workspace=None):
    paths = []
    if workspace is not None:
        ws = Path(workspace).expanduser().resolve()
        paths.extend([
            ws / "profiles" / f"{name}.txt",
            ws.parent / "profiles" / f"{name}.txt",
            ws.parent / "goszakup" / "profiles" / f"{name}.txt",
        ])
    paths.append(SCRIPT_ROOT / "profiles" / f"{name}.txt")
    return paths


def load_keyword_set(name, *, workspace=None):
    """Load a keyword set from keywords/<name>.yaml (or legacy profiles/<name>.txt)."""
    clean_name = Path(str(name)).stem if str(name).endswith((".yaml", ".yml", ".txt")) else str(name).strip()
    if not clean_name:
        raise KeywordSetNotFoundError("Keyword set name cannot be empty.")

    # Direct file path support
    direct = Path(str(name)).expanduser()
    if direct.is_file():
        if direct.suffix.lower() in (".yaml", ".yml"):
            data = load_yaml_text(direct.read_text(encoding="utf-8"), source=str(direct))
            return _keyword_set_from_dict(data, direct.stem, source_path=str(direct))
        lines = [
            line.strip() for line in direct.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        return KeywordSet(
            id=direct.stem,
            name=direct.stem,
            search_terms={"ru": lines, "kk": []},
            source_path=str(direct),
        )

    kw_dir = find_keywords_dir(workspace)
    if kw_dir is not None:
        for ext in (".yaml", ".yml"):
            candidate = kw_dir / f"{clean_name}{ext}"
            if candidate.is_file():
                data = load_yaml_text(candidate.read_text(encoding="utf-8"), source=str(candidate))
                return _keyword_set_from_dict(data, clean_name, source_path=str(candidate))

    for legacy in _legacy_profile_paths(clean_name, workspace=workspace):
        if legacy.is_file():
            lines = [
                line.strip() for line in legacy.read_text(encoding="utf-8").splitlines()
                if line.strip() and not line.lstrip().startswith("#")
            ]
            if not lines:
                raise WorkspaceConfigError(f"Empty keyword profile: {legacy}")
            return KeywordSet(
                id=clean_name,
                name=clean_name,
                search_terms={"ru": lines, "kk": []},
                source_path=str(legacy),
            )

    raise KeywordSetNotFoundError(
        f"Keyword set not found: {name!r}",
        hint="Create keywords/<name>.yaml in the workspace root or pass an existing set name.",
    )


def list_keyword_sets(workspace=None):
    """List all available keyword sets in keywords/*.yaml (and legacy profiles/*.txt)."""
    results = []
    seen = set()
    kw_dir = find_keywords_dir(workspace)
    if kw_dir is not None:
        for path in sorted(kw_dir.iterdir()):
            if path.is_file() and path.suffix.lower() in (".yaml", ".yml"):
                ks = load_keyword_set(path, workspace=workspace)
                seen.add(ks.id)
                results.append(ks)
    if workspace is not None:
        prof_dir = Path(workspace).expanduser().resolve() / "profiles"
        if prof_dir.is_dir():
            for path in sorted(prof_dir.glob("*.txt")):
                if path.stem not in seen:
                    ks = load_keyword_set(path, workspace=workspace)
                    seen.add(ks.id)
                    results.append(ks)
    return results


def validate_keyword_set(ks_or_path, *, workspace=None):
    """Validate a KeywordSet or path and return a list of validation error strings."""
    if isinstance(ks_or_path, KeywordSet):
        ks = ks_or_path
    else:
        ks = load_keyword_set(ks_or_path, workspace=workspace)
    issues = []
    if not ks.id:
        issues.append("Missing required field: id")
    if not ks.name:
        issues.append("Missing required field: name")
    if not ks.all_search_terms():
        issues.append("At least one search term (search_terms.ru/kk or tru_codes) is required")
    for num_key in ("min_budget", "max_budget", "min_days_left"):
        val = ks.filters.get(num_key)
        if val is not None and not isinstance(val, (int, float)):
            issues.append(f"filters.{num_key} must be a number")
    return issues


# ---------------------------------------------------------------------------
# Keyword YAML hard filters (#1)
# ---------------------------------------------------------------------------

def _to_float(val):
    if val is None or isinstance(val, bool):
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _merge_keyword_filters(keyword_sets):
    """Merge filters dicts from one or more KeywordSet instances.

    For allowlist filters (`regions`, `methods`), only enforce the merged allowlist
    when EVERY active keyword set specifies a restriction; if any linked set is
    unrestricted, do not restrict it with another set's allowlist.
    """
    min_budgets = []
    max_budgets = []
    min_days = []
    methods = []
    regions = []
    exclude_customers = []

    active_items = [
        item for item in (keyword_sets or ())
        if isinstance(item, (KeywordSet, dict))
    ]
    all_have_methods = bool(active_items)
    all_have_regions = bool(active_items)

    for item in active_items:
        flt = item.filters if isinstance(item, KeywordSet) else item.get("filters")
        if not isinstance(flt, dict):
            flt = {}
        mb = _to_float(flt.get("min_budget"))
        if mb is not None:
            min_budgets.append(mb)
        xb = _to_float(flt.get("max_budget"))
        if xb is not None:
            max_budgets.append(xb)
        md = _to_float(flt.get("min_days_left"))
        if md is not None:
            min_days.append(md)
        item_methods = _as_str_list(flt.get("methods"))
        if item_methods:
            methods.extend(item_methods)
        else:
            all_have_methods = False
        item_regions = _as_str_list(flt.get("regions"))
        if item_regions:
            regions.extend(item_regions)
        else:
            all_have_regions = False
        exclude_customers.extend(_as_str_list(flt.get("exclude_customers")))

    return {
        "min_budget": min(min_budgets) if min_budgets else None,
        "max_budget": max(max_budgets) if max_budgets else None,
        "methods": list(dict.fromkeys(methods)) if all_have_methods else [],
        "regions": list(dict.fromkeys(regions)) if all_have_regions else [],
        "exclude_customers": list(dict.fromkeys(exclude_customers)),
        "min_days_left": min(min_days) if min_days else None,
    }


def _parse_lot_deadline(lot):
    raw = lot.get("deadline_almaty") or lot.get("deadline") or lot.get("offer_end_date")
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw))
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ALMATY)
    return dt.astimezone(ALMATY)


def apply_keyword_filters(lots, keyword_sets, *, now=None):
    """Apply YAML `filters:` rules from keyword_sets to lot summary dicts.

    Supported filters:
      - min_budget (KZT)
      - max_budget (KZT)
      - methods (substring allowlist against lot['method'])
      - regions (substring allowlist against lot['location'])
      - exclude_customers (substring blocklist against lot['buyer'])
      - min_days_left (minimum remaining days before deadline)

    Returns (kept_lots, filtered_records) where each filtered record is
    {"lot": lot_dict, "reasons": [reason_key, ...]}.
    """
    merged = _merge_keyword_filters(keyword_sets)
    has_any = any(
        merged[k] is not None and merged[k] != []
        for k in ("min_budget", "max_budget", "methods", "regions", "exclude_customers", "min_days_left")
    )
    if not has_any:
        return list(lots), []

    now_dt = now or datetime.now(ALMATY)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=ALMATY)
    else:
        now_dt = now_dt.astimezone(ALMATY)

    kept = []
    filtered = []
    for lot in lots:
        reasons = []
        budget = _to_float(lot.get("budget_kzt") if "budget_kzt" in lot else lot.get("amount_kzt"))

        if merged["min_budget"] is not None:
            if budget is None or budget < merged["min_budget"]:
                reasons.append("min_budget")
        if merged["max_budget"] is not None:
            if budget is None or budget > merged["max_budget"]:
                reasons.append("max_budget")
        if merged["methods"]:
            method_text = str(lot.get("method") or "").casefold()
            if not any(m.casefold() in method_text for m in merged["methods"]):
                reasons.append("methods")
        if merged["regions"]:
            loc_text = str(lot.get("location") or "").casefold()
            if not any(r.casefold() in loc_text for r in merged["regions"]):
                reasons.append("regions")
        if merged["exclude_customers"]:
            buyer_text = str(lot.get("buyer") or "").casefold()
            if any(c.casefold() in buyer_text for c in merged["exclude_customers"]):
                reasons.append("exclude_customers")
        if merged["min_days_left"] is not None:
            deadline_dt = _parse_lot_deadline(lot)
            if deadline_dt is None:
                reasons.append("min_days_left")
            else:
                days_left = (deadline_dt - now_dt).total_seconds() / 86400.0
                if days_left < merged["min_days_left"]:
                    reasons.append("min_days_left")

        if reasons:
            filtered.append({"lot": lot, "reasons": reasons})
        else:
            kept.append(lot)

    return kept, filtered


def format_filter_summary(filtered):
    """Format a concise human-readable summary of filtered-out lots."""
    if not filtered:
        return ""
    counts = Counter(reason for entry in filtered for reason in entry["reasons"])
    breakdown = ", ".join(f"{reason}: {count}" for reason, count in counts.most_common())
    return f"Filtered out {len(filtered)} lot(s) by keyword filters ({breakdown})."


# ---------------------------------------------------------------------------
# selecting.md frontmatter parsing & keyword linking
# ---------------------------------------------------------------------------

def parse_selecting_frontmatter(workspace):
    """Parse YAML frontmatter from 1_selecting/selecting.md (or legacy selecting.md)."""
    rules = find_selecting_rules(workspace)
    if rules is None:
        raise WorkspaceConfigError(
            f"No selecting.md found in {workspace} or {Path(workspace) / '1_selecting'}",
            hint="Create 1_selecting/selecting.md with YAML frontmatter defining keyword_sets or keywords.",
        )
    content = rules.read_text(encoding="utf-8")
    if not content.startswith("---\n"):
        raise WorkspaceConfigError(
            f"{rules} must start with YAML frontmatter (---) defining keyword_sets or keywords."
        )
    settings, end, _ = content.removeprefix("---\n").partition("\n---")
    if not end:
        raise WorkspaceConfigError(f"{rules} must terminate YAML frontmatter with ---")
    return load_yaml_text(settings, source=str(rules))


def resolve_workspace_keywords(workspace, *, platform="goszakup", keyword_sets=None):
    """Resolve search terms from explicit keyword sets or 1_selecting/selecting.md."""
    terms = []
    loaded_sets = []

    if keyword_sets:
        for name in keyword_sets:
            ks = load_keyword_set(name, workspace=workspace)
            loaded_sets.append(ks)
            terms.extend(ks.all_search_terms())
        return list(dict.fromkeys(terms)), loaded_sets

    fm = parse_selecting_frontmatter(workspace)
    linked_names = _as_str_list(fm.get("keyword_sets"))
    for name in linked_names:
        ks = load_keyword_set(name, workspace=workspace)
        loaded_sets.append(ks)
        terms.extend(ks.all_search_terms())

    if platform == "samruk" and fm.get("samruk_keywords"):
        terms.extend(_as_str_list(fm.get("samruk_keywords")))
    elif fm.get("keywords"):
        terms.extend(_as_str_list(fm.get("keywords")))

    deduped = list(dict.fromkeys(terms))
    if not deduped:
        raise WorkspaceConfigError(
            f"selecting.md in {workspace} defines neither keyword_sets nor keywords."
        )
    return deduped, loaded_sets


# ---------------------------------------------------------------------------
# Tech-doc scanning, OCR fallback & key field extraction (#2)
# ---------------------------------------------------------------------------

KEY_FIELD_PATTERNS = {
    "delivery_terms": re.compile(
        r"(?:срок[иа]?\s+поставк[иа]|срок\s+оказания\s+услуг|срок\s+выполнения\s+работ|жеткізу\s+мерзімі)",
        re.IGNORECASE,
    ),
    "warranty": re.compile(
        r"(?:гаранти[йя]|гарантийный\s+срок|кепілдік)",
        re.IGNORECASE,
    ),
    "st_kz_or_local_cert": re.compile(
        r"(?:\b(?:CT|ST|СТ)[-\s]?KZ\b|индустриальн\w*\s+сертификат|местн\w*\s+содержани\w*|жергілікті\s+қамту)",
        re.IGNORECASE,
    ),
    "requires_labor_resources": re.compile(
        r"(?:трудов\w*\s+ресурс\w*|квалифицированн\w*|наличи\w*\s+специалист\w*|\bспециалист(?:ов|а|ы|ам)\b|еңбек\s+ресурстар)",
        re.IGNORECASE,
    ),
    "requires_material_resources": re.compile(
        r"(?:материальн\w*\s+ресурс\w*|собственн\w*[^\n]{0,40}техник\w*|наличи\w*\s+оборудовани\w*|материалдық\s+ресурстар)",
        re.IGNORECASE,
    ),
}


def extract_key_fields(text, *, max_matches=5):
    """Extract key procurement indicators from document text via regex."""
    delivery_terms = []
    warranty = []
    st_kz_hits = []
    labor_hits = []
    material_hits = []

    buckets = (
        ("delivery_terms", delivery_terms),
        ("warranty", warranty),
        ("st_kz_or_local_cert", st_kz_hits),
        ("requires_labor_resources", labor_hits),
        ("requires_material_resources", material_hits),
    )

    for line in text.splitlines():
        cleaned = " ".join(line.split())
        if not cleaned:
            continue
        snippet = cleaned[:240]
        for key, bucket in buckets:
            if len(bucket) >= max_matches:
                continue
            if KEY_FIELD_PATTERNS[key].search(cleaned):
                if snippet not in bucket:
                    bucket.append(snippet)

    return {
        "delivery_terms": delivery_terms,
        "warranty": warranty,
        "st_kz_or_local_cert": bool(st_kz_hits),
        "requires_labor_resources": bool(labor_hits),
        "requires_material_resources": bool(material_hits),
        "evidence": {
            "st_kz_or_local_cert": st_kz_hits,
            "requires_labor_resources": labor_hits,
            "requires_material_resources": material_hits,
        },
    }


def _collect_scannable_files(target_path):
    target = Path(target_path).expanduser().resolve()
    if not target.exists():
        raise NotFoundError(f"Scan target does not exist: {target}")
    if target.is_file():
        return [target]
    docs_dir = target / "docs" if (target / "docs").is_dir() else target
    txt_files = sorted(p for p in docs_dir.rglob("*.txt") if p.is_file())
    txt_stems = {(p.parent, p.stem) for p in txt_files}
    extra = []
    for ext in ("*.pdf", "*.docx", "*.doc"):
        for path in sorted(docs_dir.rglob(ext)):
            if path.is_file() and (path.parent, path.stem) not in txt_stems:
                extra.append(path)
    return txt_files + extra


def _read_scannable_text_with_meta(path):
    default_meta = {
        "scanned_pdf": False,
        "ocr_used": False,
        "ocr_skipped": False,
        "ocr_langs": None,
        "warning": None,
    }
    if path.suffix.lower() == ".txt":
        text = path.read_text(encoding="utf-8", errors="replace")
        # If .txt is nearly empty (e.g. saved from a scanned PDF), try sibling .pdf with OCR
        if len(re.sub(r"\s+", "", text)) < SCANNED_PDF_MIN_CHARS:
            sibling_pdf = path.with_suffix(".pdf")
            if sibling_pdf.is_file():
                pdf_text, pdf_meta = extract_text_with_meta(
                    sibling_pdf.read_bytes(), sibling_pdf.name, enable_ocr=True
                )
                return (pdf_text or text), pdf_meta
        return text, default_meta
    return extract_text_with_meta(path.read_bytes(), path.name, enable_ocr=True)


def scan_docs(target_path, keyword_sets=None, *, workspace=None, max_snippets=50):
    """Scan extracted .txt (and .pdf/.docx if needed) files for tech_doc_terms and key fields."""
    loaded = []
    for item in (keyword_sets or ()):
        if isinstance(item, KeywordSet):
            loaded.append(item)
        else:
            loaded.append(load_keyword_set(item, workspace=workspace))

    if not loaded and workspace is not None:
        # Try loading keyword_sets linked in selecting.md
        try:
            fm = parse_selecting_frontmatter(workspace)
            for name in _as_str_list(fm.get("keyword_sets")):
                loaded.append(load_keyword_set(name, workspace=workspace))
        except WorkspaceConfigError:
            pass

    must_any_terms = list(dict.fromkeys(
        t for ks in loaded for t in (ks.tech_doc_terms.get("must_any") or [])
    ))
    boost_terms = list(dict.fromkeys(
        t for ks in loaded for t in (ks.tech_doc_terms.get("boost") or [])
    ))
    exclude_terms = list(dict.fromkeys(
        t for ks in loaded for t in (ks.tech_doc_terms.get("exclude") or [])
    ))

    files = _collect_scannable_files(target_path)
    files_scanned = []
    extract_errors = []
    ocr_events = []
    ocr_warnings = []
    matched_must = set()
    matched_boost = set()
    matched_exclude = set()
    snippets = []
    all_texts = []

    categories = (
        ("must_any", must_any_terms, matched_must),
        ("boost", boost_terms, matched_boost),
        ("exclude", exclude_terms, matched_exclude),
    )

    for path in files:
        try:
            text, meta = _read_scannable_text_with_meta(path)
        except (ValueError, ExtractFailedError, OSError) as exc:
            extract_errors.append({"file": str(path), "error": str(exc)})
            continue
        files_scanned.append(str(path))
        if meta.get("scanned_pdf"):
            ocr_events.append({
                "file": str(path),
                "scanned_pdf": True,
                "ocr_used": bool(meta.get("ocr_used")),
                "ocr_skipped": bool(meta.get("ocr_skipped")),
                "ocr_langs": meta.get("ocr_langs"),
                "warning": meta.get("warning"),
            })
            if meta.get("warning"):
                ocr_warnings.append(f"{path.name}: {meta['warning']}")
        all_texts.append(text)
        for lineno, line in enumerate(text.splitlines(), 1):
            folded = line.casefold()
            if not folded.strip():
                continue
            for category, terms, bucket in categories:
                for term in terms:
                    if term.casefold() in folded:
                        bucket.add(term)
                        if len(snippets) < max_snippets:
                            snippets.append({
                                "file": path.name,
                                "line": lineno,
                                "category": category,
                                "term": term,
                                "text": line.strip()[:240],
                            })

    key_fields = extract_key_fields("\n".join(all_texts))

    disqualified = bool(matched_exclude)
    score = len(matched_must) * 10 + len(matched_boost) * 3 - len(matched_exclude) * 20
    if disqualified:
        verdict = "disqualified"
    elif must_any_terms:
        if matched_must and matched_boost:
            verdict = "strong_match"
        elif matched_must:
            verdict = "match"
        elif matched_boost:
            verdict = "weak_match"
        else:
            verdict = "no_match"
    else:
        verdict = "match" if matched_boost else "no_match"

    return {
        "target": str(Path(target_path).expanduser().resolve()),
        "keyword_sets": [ks.id for ks in loaded],
        "files_scanned": files_scanned,
        "extract_errors": extract_errors,
        "ocr_events": ocr_events,
        "ocr_warnings": ocr_warnings,
        "matched_must_any": sorted(matched_must),
        "matched_boost": sorted(matched_boost),
        "matched_exclude": sorted(matched_exclude),
        "disqualified": disqualified,
        "score": score,
        "verdict": verdict,
        "key_fields": key_fields,
        "snippets": snippets,
    }


def format_scan_docs_report(report):
    """Format a scan_docs() report for human-readable terminal output."""
    lines = [
        f"Target: {report['target']}",
        f"Verdict: {report['verdict']} (score={report['score']}, disqualified={report['disqualified']})",
        f"Matched must_any: {', '.join(report['matched_must_any']) or '—'}",
        f"Matched boost: {', '.join(report['matched_boost']) or '—'}",
        f"Matched exclude: {', '.join(report['matched_exclude']) or '—'}",
    ]
    kf = report.get("key_fields") or {}
    if kf:
        lines.append(f"Delivery terms: {'; '.join(kf.get('delivery_terms') or []) or '—'}")
        lines.append(f"Warranty: {'; '.join(kf.get('warranty') or []) or '—'}")
        lines.append(
            "Indicators: "
            f"ST-KZ/local={kf.get('st_kz_or_local_cert', False)}, "
            f"labor_resources={kf.get('requires_labor_resources', False)}, "
            f"material_resources={kf.get('requires_material_resources', False)}"
        )
    for event in report.get("ocr_events") or []:
        if event.get("ocr_used"):
            lines.append(f"OCR used: {Path(event['file']).name} (langs={event.get('ocr_langs')})")
        elif event.get("ocr_skipped"):
            lines.append(f"OCR skipped: {Path(event['file']).name} ({event.get('warning')})")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Feedback loop: learn keyword suggestions from workspace history (#3)
# ---------------------------------------------------------------------------

_LEARN_STOPWORDS = {
    "для", "при", "под", "над", "или", "без", "про", "через", "между", "после",
    "услуги", "услуг", "услуга", "работы", "работ", "работа", "товары", "товар",
    "товаров", "поставка", "поставки", "приобретение", "закупка", "закупки",
    "оказание", "выполнение", "согласно", "технической", "спецификации",
    "республики", "казахстан", "города", "области", "района", "года", "год",
    "тенге", "штук", "комплект", "прочие", "иные", "другие", "срок", "договор",
    "қызметтер", "қызмет", "тауарлар", "тауар", "жұмыстар", "жұмыс", "бойынша",
    "сатып", "алу", "жеткізу", "үшін", "және", "мен", "бен", "пен",
    "the", "and", "for", "with", "from", "this", "that", "scope", "through",
    "findings", "per", "month", "months", "year", "years", "day", "days",
    "not", "only", "into", "over", "under", "more", "less", "than", "are",
    "was", "were", "been", "have", "has", "had", "will", "can", "may",
    "also", "about", "between", "after", "before", "within", "without",
    "required", "requirement", "requirements", "tender", "lot", "lots",
    "budget", "kzt", "almaty", "time", "moved", "giveup",
}

_GIVEUP_META_PREFIX_RE = re.compile(
    r"^(?:lot|status|bid\s+deadline|sources?|scope|findings)\b",
    re.IGNORECASE,
)

_GIVEUP_BOILERPLATE_RE = re.compile(
    r"(?:auto-moved|bid deadline passed|not found on zakup\.gov\.kz|expired:|invalid:|"
    r"1_selecting|1_giveup|almaty time|decision\s*[—–-]|moved to)",
    re.IGNORECASE,
)

_GIVEUP_DECISION_RE = re.compile(
    r"moved\s+to\s+`?1_giveup/?`?\s+on\s+\d{4}-\d{2}-\d{2}(?:\s*\([^)]*\))?\s*:\s*(.+)",
    re.IGNORECASE,
)


def _discover_platform_workspaces(workspace):
    """Return list of platform workspace roots to scan (handles root or single platform dir)."""
    root = Path(workspace).expanduser().resolve()
    found = []
    # Check if root itself has any state directories
    if any(state_dirs_for_read(root, st) for st in ("1_selecting", "1_giveup", "3_won", "3_lost")):
        found.append(root)
    # Also check immediate subdirectories (e.g. goszakup/, samruk/, samruk-kazyna/, eurasiantech/)
    for child in sorted(root.iterdir()):
        if not child.is_dir() or child.name.startswith(".") or child.name == "keywords":
            continue
        if any(state_dirs_for_read(child, st) for st in ("1_selecting", "1_giveup", "3_won", "3_lost")):
            if child not in found:
                found.append(child)
    return found


def _extract_phrases(text):
    """Extract normalized unigrams and bigrams from title/reason text."""
    tokens = [
        tok.casefold()
        for tok in re.findall(r"[A-Za-zА-Яа-яЁёӘәҒғҚқҢңӨөҰұҮүІі0-9-]{3,}", text)
        if not re.fullmatch(r"[0-9-]+", tok)
    ]
    filtered = [t for t in tokens if t not in _LEARN_STOPWORDS and len(t) >= 3]
    phrases = list(filtered)
    for i in range(len(filtered) - 1):
        phrases.append(f"{filtered[i]} {filtered[i + 1]}")
    return phrases


def _read_lot_folder_info(lot_dir):
    """Extract titles, TRU codes, and giveup reasons from a single lot folder."""
    titles = []
    tru_codes = set()
    giveup_reasons = []

    lot_json = lot_dir / "lot.json"
    if lot_json.is_file():
        raw = lot_json.read_text(encoding="utf-8", errors="ignore")
        tru_codes.update(TRU_CODE_RE.findall(raw))
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                for key in ("title", "lot_title", "lot_title_kk"):
                    val = data.get(key)
                    if isinstance(val, str) and val.strip():
                        titles.append(val.strip())
                if data.get("tru_code"):
                    tru_codes.update(TRU_CODE_RE.findall(str(data["tru_code"])))
        except ValueError:
            pass

    for md_path in sorted(lot_dir.glob("*.md")):
        if not md_path.is_file():
            continue
        content = md_path.read_text(encoding="utf-8", errors="ignore")
        tru_codes.update(TRU_CODE_RE.findall(content))
        if md_path.name.lower() == "giveup.md":
            for line in content.splitlines():
                m = _GIVEUP_DECISION_RE.search(line)
                if m:
                    reason = m.group(1).strip().rstrip(".")
                    if reason and not _GIVEUP_BOILERPLATE_RE.search(reason):
                        giveup_reasons.append(reason)
                else:
                    stripped = line.strip().lstrip("-*• ").strip()
                    if (
                        stripped
                        and not stripped.startswith("#")
                        and not _GIVEUP_META_PREFIX_RE.match(stripped)
                        and not _GIVEUP_BOILERPLATE_RE.search(stripped)
                    ):
                        giveup_reasons.append(stripped.rstrip("."))

    docs_dir = lot_dir / "docs"
    if docs_dir.is_dir():
        for txt_path in sorted(docs_dir.glob("*.txt")):
            if txt_path.is_file():
                snippet = txt_path.read_text(encoding="utf-8", errors="ignore")[:50000]
                tru_codes.update(TRU_CODE_RE.findall(snippet))

    return titles, sorted(tru_codes), giveup_reasons


def learn_keywords(workspace=None, *, max_suggestions=20):
    """Analyze workspace lot folders (positive vs negative) to suggest new keywords and excludes.

    Read-only: scans 3_won/, 1_selecting/ (positive) and 1_giveup/, 3_lost/ (negative)
    across platform workspaces, comparing against existing keywords/*.yaml sets.
    """
    ws_root = Path(workspace).expanduser().resolve() if workspace is not None else discover_workspace()
    if ws_root is None or not ws_root.is_dir():
        raise WorkspaceConfigError(
            "No procurement workspace found for `keywords learn`.",
            hint="Pass --workspace DIR pointing to your procurement root or platform directory.",
        )

    platform_roots = _discover_platform_workspaces(ws_root)
    existing_sets = list_keyword_sets(workspace=ws_root)
    if not existing_sets and platform_roots:
        existing_sets = list_keyword_sets(workspace=platform_roots[0])

    existing_tru = {t.strip() for ks in existing_sets for t in (ks.tru_codes or [])}
    existing_terms = {
        t.casefold()
        for ks in existing_sets
        for t in (
            *(ks.search_terms.get("ru") or []),
            *(ks.search_terms.get("kk") or []),
            *(ks.tech_doc_terms.get("must_any") or []),
            *(ks.tech_doc_terms.get("boost") or []),
        )
    }
    existing_excludes = {
        t.casefold()
        for ks in existing_sets
        for t in (ks.tech_doc_terms.get("exclude") or [])
    }

    pos_tru_counts = Counter()
    pos_phrase_counts = Counter()
    neg_reason_counts = Counter()
    neg_phrase_counts = Counter()
    stats = {
        "workspaces_scanned": [str(p) for p in platform_roots],
        "positive_lots": 0,
        "negative_lots": 0,
        "by_state": {"3_won": 0, "1_selecting": 0, "1_giveup": 0, "3_lost": 0},
    }

    for p_root in platform_roots:
        for state in ("3_won", "1_selecting"):
            weight = 2 if state == "3_won" else 1
            for state_dir in state_dirs_for_read(p_root, state):
                for entry in sorted(state_dir.iterdir(), key=lambda p: p.name):
                    if entry.name.startswith(".") or not entry.is_dir():
                        continue
                    stats["positive_lots"] += 1
                    stats["by_state"][state] += 1
                    titles, trus, _ = _read_lot_folder_info(entry)
                    for tru in trus:
                        if tru not in existing_tru:
                            pos_tru_counts[tru] += weight
                    seen_phrases = set()
                    for title in titles:
                        for phrase in _extract_phrases(title):
                            if phrase not in existing_terms and phrase not in seen_phrases:
                                seen_phrases.add(phrase)
                                pos_phrase_counts[phrase] += weight

        for state in ("1_giveup", "3_lost"):
            for state_dir in state_dirs_for_read(p_root, state):
                for entry in sorted(state_dir.iterdir(), key=lambda p: p.name):
                    if entry.name.startswith(".") or not entry.is_dir():
                        continue
                    stats["negative_lots"] += 1
                    stats["by_state"][state] += 1
                    _, _, reasons = _read_lot_folder_info(entry)
                    seen_neg = set()
                    for reason in reasons:
                        norm_reason = " ".join(reason.split())
                        if norm_reason:
                            neg_reason_counts[norm_reason] += 1
                        for phrase in _extract_phrases(norm_reason):
                            if phrase not in existing_excludes and phrase not in seen_neg:
                                seen_neg.add(phrase)
                                neg_phrase_counts[phrase] += 1

    suggested_tru_codes = [
        {"tru_code": code, "score": count}
        for code, count in pos_tru_counts.most_common(max_suggestions)
    ]
    suggested_phrases = [
        {"phrase": phrase, "score": count}
        for phrase, count in pos_phrase_counts.most_common(max_suggestions)
    ]
    suggested_excludes = [
        {"term": phrase, "count": count}
        for phrase, count in neg_phrase_counts.most_common(max_suggestions)
    ]
    recurring_giveup_reasons = [
        {"reason": reason, "count": count}
        for reason, count in neg_reason_counts.most_common(max_suggestions)
    ]

    return {
        "workspace": str(ws_root),
        "existing_keyword_sets": [ks.id for ks in existing_sets],
        "stats": stats,
        "suggested_tru_codes": suggested_tru_codes,
        "suggested_phrases": suggested_phrases,
        "suggested_exclude_terms": suggested_excludes,
        "recurring_giveup_reasons": recurring_giveup_reasons,
    }


def format_learn_report(report):
    """Format learn_keywords() report for human-readable terminal output."""
    st = report["stats"]
    lines = [
        f"Workspace: {report['workspace']}",
        f"Existing keyword sets: {', '.join(report['existing_keyword_sets']) or '—'}",
        f"Scanned: {st['positive_lots']} positive lot(s) (3_won={st['by_state']['3_won']}, 1_selecting={st['by_state']['1_selecting']}), "
        f"{st['negative_lots']} negative lot(s) (1_giveup={st['by_state']['1_giveup']}, 3_lost={st['by_state']['3_lost']})",
        "",
        "Suggested ENS-TRU codes (not yet in keywords/*.yaml):",
    ]
    if report["suggested_tru_codes"]:
        for item in report["suggested_tru_codes"]:
            lines.append(f"  - {item['tru_code']} (score={item['score']})")
    else:
        lines.append("  —")

    lines.append("")
    lines.append("Suggested domain phrases (not yet in keywords/*.yaml):")
    if report["suggested_phrases"]:
        for item in report["suggested_phrases"]:
            lines.append(f"  - {item['phrase']} (score={item['score']})")
    else:
        lines.append("  —")

    lines.append("")
    lines.append("Suggested exclude terms (from 1_giveup/ & 3_lost/):")
    if report["suggested_exclude_terms"]:
        for item in report["suggested_exclude_terms"]:
            lines.append(f"  - {item['term']} (count={item['count']})")
    else:
        lines.append("  —")

    if report["recurring_giveup_reasons"]:
        lines.append("")
        lines.append("Recurring giveup reasons:")
        for item in report["recurring_giveup_reasons"]:
            lines.append(f"  - {item['reason']} (count={item['count']})")

    return "\n".join(lines)
