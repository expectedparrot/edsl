import base64
from pathlib import Path
import shutil
import subprocess

import pytest

from edsl import FileStore, FileTree


@pytest.mark.parametrize(
    ("files", "source", "message"),
    [
        ({"notes.txt": ""}, None, "no Markdown files"),
        ({"a.md": "", "docs/B.MARKDOWN": ""}, None, "a.md, docs/B.MARKDOWN"),
        ({"a.md": "", "image.png": b""}, "image.png", "Unknown Markdown source"),
        ({"docs/a.md": ""}, "a.md", "docs/a.md"),
    ],
)
def test_source_selection(files, source, message):
    with pytest.raises(ValueError, match=message):
        FileTree(files).to_pdf(source=source)


@pytest.mark.skipif(not shutil.which("pandoc"), reason="requires pandoc")
def test_missing_figure_preserves_existing_pdf(tmp_path):
    output = tmp_path / "output.pdf"
    output.write_bytes(b"existing PDF")
    tree = FileTree(
        {"nested/report.md": "![Figure][chart]\n\n[chart]: ../assets/missing.png"}
    )
    with pytest.raises(ValueError, match=r"nested/report.md.*assets/missing.png"):
        tree.to_pdf(output)
    assert output.read_bytes() == b"existing PDF"


@pytest.mark.skipif(
    not all(
        shutil.which(cmd) for cmd in ("pandoc", "xelatex", "pdftotext", "pdfimages")
    ),
    reason="requires Pandoc, XeLaTeX and Poppler",
)
def test_pdf_from_saved_revisions(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    image = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC"
    )
    # A Markdown document saved as an opaque UTF-8 file also compiles.
    tree = FileTree(
        {
            "reports/Report.MD": b"# First revision\n\n![Figure][plot]\n\n[plot]: ../figures/my%20plot.png\n",
            "figures/my plot.png": image,
        }
    )
    package = tmp_path / "report.ep"
    first = tree.save(package)["commit"]
    FileTree(
        {"reports/Report.MD": "# Second revision", "README.markdown": "Other document"}
    ).save(package)
    old = FileTree.git.load(package, ref=first)
    pdf = old.to_pdf("exports/old.pdf")
    assert isinstance(pdf, FileStore)
    assert pdf.open().read() == Path("exports/old.pdf").read_bytes()
    assert pdf.mime_type == "application/pdf"
    assert "First revision" in subprocess.check_output(
        ["pdftotext", pdf.path, "-"], text=True
    )
    images = subprocess.check_output(["pdfimages", "-list", pdf.path], text=True)
    assert "image" in images.splitlines()[2]

    pdf = FileTree.load(package).to_pdf(source="reports/Report.MD")
    assert pdf.open().read().startswith(b"%PDF-")
    assert "Second revision" in subprocess.check_output(
        ["pdftotext", pdf.path, "-"], text=True
    )


def test_webp_figure_staged_losslessly_for_xelatex(tmp_path):
    from io import BytesIO

    from edsl.file_trees.pdf import _stage_images

    image_module = pytest.importorskip("PIL.Image")
    features = pytest.importorskip("PIL.features")
    if not features.check("webp"):
        pytest.skip("requires Pillow WebP support")
    with BytesIO() as data:
        image_module.new("RGBA", (3, 2), (27, 90, 60, 128)).save(
            data, "WEBP", lossless=True
        )
        original = data.getvalue()
    tree = FileTree({"post.md": "", "figures/chart.webp": original})
    target = ["figures/chart.webp", ""]
    doc = {"blocks": [{"t": "Image", "c": [["", [], []], [], target]}]}
    _stage_images(tree, "post.md", doc, tmp_path)
    with image_module.open(tmp_path / target[0]) as embedded:
        assert embedded.format == "PNG"
        assert embedded.size == (3, 2)
        assert embedded.getpixel((0, 0)) == (27, 90, 60, 128)
    assert tree["figures/chart.webp"] == original
