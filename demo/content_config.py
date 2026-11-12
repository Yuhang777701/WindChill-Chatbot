from __future__ import annotations

from dataclasses import dataclass, field
import os


@dataclass(frozen=True)
class ContentPolicy:
    max_documents: int = 12
    max_children: int = 10
    format_bytes: dict[str, int] = field(default_factory=lambda: {
        ".doc": 20 * 1024 * 1024, ".docx": 20 * 1024 * 1024,
    })
    max_package_entries: int = 5000
    max_unpacked_bytes: int = 64 * 1024 * 1024
    max_changes: int = 40

    @classmethod
    def load(cls) -> ContentPolicy:
        def positive(name: str, default: int) -> int:
            raw = os.environ.get(name, str(default))
            try:
                value = int(raw)
            except ValueError as error:
                raise ValueError(f"{name} must be a positive integer.") from error
            if value <= 0:
                raise ValueError(f"{name} must be a positive integer.")
            return value

        defaults = cls()
        return cls(
            max_documents=positive("WC_MAX_CONTENT_DOCUMENTS", defaults.max_documents),
            max_children=positive("WC_MAX_IMPACT_CHILDREN", defaults.max_children),
            format_bytes={
                extension: positive("WC_MAX_" + extension[1:].upper() + "_BYTES", size)
                for extension, size in defaults.format_bytes.items()
            },
            max_package_entries=positive("WC_MAX_PACKAGE_ENTRIES", defaults.max_package_entries),
            max_unpacked_bytes=positive("WC_MAX_UNPACKED_BYTES", defaults.max_unpacked_bytes),
            max_changes=positive("WC_MAX_COMPARISON_CHANGES", defaults.max_changes),
        )


POLICY = ContentPolicy.load()
