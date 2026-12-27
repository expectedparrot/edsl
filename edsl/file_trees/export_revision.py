"""CLI document exports from one loaded FileTree revision."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir

from filelock import FileLock

from .document_export import DOCUMENT_FORMATS, prepare_document, write_document
from .documents import select_markdown
from .pdf import write_pdf


def _publish(staged, directory):
    # Coordinate CLI writers to this directory, including single-file exports.
    # The stable lock lives outside the deliverables and survives file replacement.
    key = sha256(str(directory.resolve()).encode()).hexdigest()
    with FileLock(str(Path(gettempdir()) / f"edsl-filetree-export-{key}.lock")):
        for target in staged:
            if target.exists() and not target.is_file():
                raise ValueError(f"Expected an output file at {target}")

        installed = []
        backups = {}
        try:
            for target, temporary in staged.items():
                if target.exists() or target.is_symlink():
                    backup = temporary.with_name(temporary.name + ".previous")
                    target.replace(backup)
                    backups[target] = backup
                temporary.replace(target)
                installed.append(target)
        except BaseException:
            for target in reversed(installed):
                target.unlink()
            for target, backup in backups.items():
                backup.replace(target)
            raise


def export_revision(tree, source, *, destination=None, output_dir=None, font=None):
    source = select_markdown(tree, source)
    if destination is not None:
        fmt = {**DOCUMENT_FORMATS, ".pdf": "pdf"}.get(destination.suffix.lower())
        if fmt is None:
            raise ValueError("Choose a Markdown, HTML, DOCX or PDF output filename.")
        outputs = {fmt: destination}
    else:
        stem = Path(source).stem
        outputs = {
            fmt: output_dir / f"{stem}.{ext}"
            for fmt, ext in (("markdown", "md"), ("html", "html"), ("pdf", "pdf"))
        }

    for target in outputs.values():
        if target.resolve() == tree.git.path.resolve():
            raise ValueError("Choose an output separate from the package.")
    # Preserve the existing single text export's symlink behavior.
    targets = {
        fmt: (
            path.resolve()
            if destination is not None and fmt in {"markdown", "html"}
            else path
        )
        for fmt, path in outputs.items()
    }
    directory = next(iter(targets.values())).parent
    doc, referenced = prepare_document(
        tree,
        source,
        embed_images=any(fmt != "pdf" for fmt in outputs),
        markdown_images_only="docx" in outputs,
    )
    directory.mkdir(parents=True, exist_ok=True)
    embedded = {}
    with TemporaryDirectory(dir=directory) as tmp:
        staged = {}
        for fmt, target in targets.items():
            temporary = Path(tmp).resolve() / f"document.{fmt}"
            if fmt == "pdf":
                embedded[fmt] = write_pdf(tree, source, temporary, font=font)
            else:
                write_document(doc, source, temporary, fmt)
                embedded[fmt] = referenced
            staged[target] = temporary
        _publish(staged, directory)
    receipt = {
        "source": source,
        "commit": tree.git.commit,
        "referenced_images": referenced,
        "outputs": {fmt: str(path) for fmt, path in outputs.items()},
        "embedded_images": embedded,
    }
    if destination is not None:
        receipt["path"] = str(destination)
    return receipt
