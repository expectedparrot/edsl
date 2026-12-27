"""Compile one Markdown document and its figures from a FileTree snapshot."""

from __future__ import annotations

import json
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from edsl.utilities.markdown_to_pdf import render_pdf
from edsl.utilities.optional_packages import browser_command, playwright_command
from edsl.utilities.pandoc import pandoc_missing
from .documents import image_path, nodes, read_document, select_markdown

_DOCUMENT_METADATA = {
    "title",
    "subtitle",
    "author",
    "date",
    "lang",
    "abstract",
    "keywords",
}


def _stage_images(tree, source, document, directory):
    # Stage only referenced assets. Unrelated scripts, TeX files, and job blobs
    # never enter the compiler's working directory.
    assets = {}
    for node in nodes(document):
        if node["t"] != "Image":
            continue
        target = node["c"][2]
        path = image_path(tree, source, target[0])
        if path is None:
            continue
        if path not in assets:
            dest = directory / f"image-{len(assets)}{Path(path).suffix}"
            content = tree[path]
            data = content.encode("utf-8") if isinstance(content, str) else content
            if dest.suffix.lower() == ".webp":
                # XeLaTeX accepts PNG. Keep the original WebP in the snapshot.
                try:
                    from PIL import Image
                except ImportError as exc:
                    raise RuntimeError(
                        "Install Pillow to compile WebP figures to PDF."
                    ) from exc
                dest = dest.with_suffix(".png")
                with Image.open(BytesIO(data), formats=["WEBP"]) as image:
                    image.save(dest, format="PNG")
            else:
                dest.write_bytes(data)
            assets[path] = dest.name
        target[0] = assets[path]
    return sorted(assets)


def _print_page(page_path, staged):
    from playwright.sync_api import Error, sync_playwright

    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except Error as exc:
            raise RuntimeError(
                "Could not start the browser that makes the PDF. Install it with: "
                + browser_command()
            ) from exc
        try:
            # The document may be someone else's: no scripts and no network.
            context = browser.new_context(java_script_enabled=False, offline=True)
            page = context.new_page()
            page.goto(page_path.as_uri())
            page.pdf(
                path=str(staged),
                format="Letter",
                margin=dict.fromkeys(("top", "right", "bottom", "left"), "0.8in"),
                print_background=True,
            )
        finally:
            browser.close()


def _print_pdf(tree, source, staged, *, font=None):
    """Print the exported HTML with Playwright's browser, for machines without LaTeX."""
    from .document_export import prepare_document, write_document

    try:
        import playwright.sync_api  # noqa: F401
    except ImportError as exc:
        raise RuntimeError(
            "PDF export needs a browser or XeLaTeX. Install the browser with: "
            + playwright_command()
        ) from exc

    doc, referenced = prepare_document(tree, source, embed_images=True)
    with TemporaryDirectory() as tmp:
        page_path = Path(tmp).resolve() / "document.html"
        write_document(doc, source, page_path, "html", font=font)
        # Playwright's sync API refuses to run where an event loop already does,
        # as in Jupyter, so give it a thread of its own.
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(_print_page, page_path, staged).result()
    return referenced


def write_pdf(tree, source, staged, *, font=None):
    """Render the PDF and return the tree-relative paths of the images it used."""
    if shutil.which("xelatex") is None:
        return _print_pdf(tree, source, staged, font=font)
    with TemporaryDirectory() as tmp:
        work = Path(tmp).resolve()
        try:
            doc = read_document(tree, source, reader="markdown-raw_tex-raw_attribute")
            # Only document metadata belongs in the fixed print template.
            doc["meta"] = {
                k: v for k, v in doc["meta"].items() if k in _DOCUMENT_METADATA
            }
            embedded = _stage_images(tree, source, doc, work)
            if any(node["t"] == "CodeBlock" for node in nodes(doc)):
                # Keep long lines of highlighted code within the text area.
                header = r"\IfFileExists{fvextra.sty}{\usepackage{fvextra}\fvset{breaklines,breakanywhere}}{}"
                doc["meta"]["header-includes"] = {
                    "t": "MetaBlocks",
                    "c": [{"t": "RawBlock", "c": ["latex", header]}],
                }
            render_pdf(
                json.dumps(doc),
                staged,
                cwd=work,
                input_format="json",
                strict=True,
                margin="1in",
                font_size="11pt",
                font=font,
                line_spacing=1.10,
                color_links=True,
                highlight_style="tango",
            )
        except FileNotFoundError as exc:
            raise RuntimeError(pandoc_missing("PDF export")) from exc
        except subprocess.CalledProcessError as exc:
            raise RuntimeError(
                f"Could not compile {source}: {exc.stderr.strip()}"
            ) from exc
        return embedded


def compile_pdf(tree, output_path, source, *, font=None):
    from edsl.scenarios import FileStore

    source = select_markdown(tree, source)
    destination = Path(output_path) if output_path is not None else None
    if destination is not None:
        if destination.suffix.lower() != ".pdf":
            raise ValueError("Use a .pdf output path.")
        destination.parent.mkdir(parents=True, exist_ok=True)

    # Build on the destination filesystem so a failed compile leaves an existing PDF intact.
    with TemporaryDirectory(
        dir=destination.parent if destination is not None else None
    ) as tmp:
        work = Path(tmp).resolve()
        staged = work / "document.pdf"
        write_pdf(tree, source, staged, font=font)
        # Capture the compiled bytes before publishing. A concurrent export can
        # replace the destination, but this FileStore still owns this revision.
        pdf = FileStore(
            str(staged),
            binary=True,
            extracted_text=None if find_spec("PyPDF2") is not None else "",
        )
        if destination is None:
            return pdf
        result = FileStore(
            str(destination.absolute()),
            binary=True,
            base64_string=pdf.base64_string,
            extracted_text=pdf.extracted_text,
        )
        staged.replace(destination)
        return result
