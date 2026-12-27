"""Mask directory matches locally, before sending free text to a model."""

from __future__ import annotations

import re
import unicodedata

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import Employee

_NAME_SEPARATOR = r"[\s.'_-]*"
_PHONE_SEPARATOR = r"[\s().-]*"
_PRIVATE = "{{private_detail}}"


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).replace("’", "'")


def mask_employee_fields(db: Session, employee: Employee, instructions: str, context: str) -> tuple[str, str]:
    """Use the selected employee's organization, including inactive records."""
    instructions, context = _normalize(instructions), _normalize(context)
    # Only build matchers for values that could occur in this request. Never cache a
    # directory or pass it to a provider. Match contacts before individual name parts.
    source = f"{instructions}\n{context}".casefold()
    joined = re.sub(r"[\s.'_-]+", "", source)
    digits = re.sub(r"\D", "", source)
    patterns: set[tuple[str, str]] = set()
    rows = (
        select(Employee.id, Employee.full_name, Employee.email, Employee.phone, Employee.employee_id, Employee.external_id)
        .where(Employee.organization_id == employee.organization_id)
        .execution_options(yield_per=500)
    )
    for row in db.execute(rows):
        for raw in (row.email, row.phone, row.employee_id, row.external_id, str(row.id)):
            value = _normalize(raw or "").strip()
            if value and value.casefold() in source:
                patterns.add((re.escape(value), _PRIVATE))
        phone = re.sub(r"\D", "", _normalize(row.phone or ""))
        if phone and phone in digits:
            patterns.add((r"\+?" + _PHONE_SEPARATOR.join(phone), _PRIVATE))

        name = _normalize(row.full_name).strip()
        parts = re.findall(r"[^\W\d_]+", name)
        placeholder = "{{first_name}}" if row.id == employee.id else _PRIVATE
        for part in (name, *parts):
            if part and part.casefold() in source:
                patterns.add((re.escape(part), placeholder))
        if len(parts) > 1 and "".join(parts).casefold() in joined:
            patterns.add((_NAME_SEPARATOR.join(map(re.escape, parts)), placeholder))

    def mask(text: str) -> str:
        # Match against the original field so replacing a first name cannot split
        # an email, or expose part of an overlapping name or identifier.
        matches = [
            (m.start(), m.end(), token)
            for pattern, token in patterns
            for m in re.finditer(r"(?<!\w)" + pattern + r"(?!\w)", text, flags=re.I)
        ]
        # Prefer the longest match at each offset, regardless of directory order.
        matches.sort(key=lambda hit: (hit[0], -hit[1], hit[2]))
        result = []
        end = 0
        for start, stop, token in matches:
            if start >= end:
                result.extend((text[end:start], token))
            end = max(end, stop)
        return "".join(result) + text[end:]

    return mask(instructions), mask(context)
