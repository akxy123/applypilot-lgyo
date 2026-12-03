"""Per-posting identity for generated application packages.

Every generated file (tailored resume, cover letter, job snapshot, report)
is keyed by a posting ID derived from the posting's URL, the jobs table's
primary key. The title appears in the filename only for human readability
(Jobscan §3: "FirstName_LastName_JobTitle"); it never determines identity.

Two postings that share a title ("Account Executive" at two companies)
therefore always get different files.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

POSTING_ID_LEN = 16


def posting_id(job: dict) -> str:
    """Stable, filename-safe ID for one posting, from its unique URL."""
    url = (job.get("url") or "").strip()
    if not url:
        raise ValueError("job has no url; cannot derive a posting ID")
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:POSTING_ID_LEN]


def _safe(text: str, limit: int) -> str:
    return re.sub(r"[^\w\s-]", "", text or "")[:limit].strip().replace(" ", "_")


def package_prefix(job: dict, first: str = "", last: str = "") -> str:
    """Filename prefix for every file generated for ``job``.

    Shape: ``{First}_{Last}_{Title}_{posting_id}`` (name parts optional;
    ``{site}`` stands in when no name is known). The posting ID suffix is
    what makes the prefix unique.
    """
    title = _safe(job.get("title") or "untitled", 50) or "untitled"
    pid = posting_id(job)
    if first and last:
        return f"{first}_{last}_{title}_{pid}"
    if first:
        return f"{first}_{title}_{pid}"
    site = _safe(job.get("site") or "job", 20) or "job"
    return f"{site}_{title}_{pid}"


def path_owned_by_other_job(conn, url: str, path: str | Path | None) -> str | None:
    """Return the URL of another job whose resume or cover letter is ``path``.

    Used to refuse writing (or applying with) a package that is shared
    between postings. Compares on both the stored path and its stem so the
    .txt and rendered .docx/.pdf of the same package count as one.
    """
    if not path:
        return None
    target = _package_key(path)
    rows = conn.execute(
        """
        SELECT url, tailored_resume_path, cover_letter_path FROM jobs
        WHERE url != ?
          AND (tailored_resume_path IS NOT NULL OR cover_letter_path IS NOT NULL)
        """,
        (url,),
    ).fetchall()
    for other_url, resume_path, cl_path in rows:
        if target in (_package_key(resume_path), _package_key(cl_path)):
            return other_url
    return None


def _package_key(path: str | Path | None) -> str | None:
    """Normalized path without extension (.txt / .docx / .pdf are one package)."""
    if not path:
        return None
    p = Path(str(path))
    return str(p.with_suffix("")).replace("\\", "/").lower()
