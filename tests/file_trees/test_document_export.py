import base64
import json
import shutil
import subprocess

import pytest
from click.testing import CliRunner

from edsl import FileTree
from edsl.__main__ import app

pytestmark = pytest.mark.skipif(not shutil.which("pandoc"), reason="requires pandoc")


@pytest.mark.parametrize("suffix", ["md", "html"])
def test_embedded_document(tmp_path, suffix):
    svg = '<svg xmlns="http://www.w3.org/2000/svg"><g id="chart"/></svg>'
    png = b"\x89PNG\r\n\x1a\n"
    md = """---
title: Example
---

![Plot][plot]

[plot]: ../assets/chart.svg#chart "A chart"

[Download the original](../assets/chart.svg)

<picture><source srcset="../assets/photo%201.png 1x, ../assets/chart.svg 2x"><img src="../assets/photo%201.png" alt="Photograph"></picture>

`![Not a figure](absent.png)`

![Inline](data:image/png;base64,AA==)
"""
    tree = FileTree(
        {
            "docs/report.MD": md.encode(),
            "assets/chart.svg": svg,
            "assets/photo 1.png": png,
        }
    )
    output = tmp_path / f"sub/post.{suffix}"
    assert tree.export_document(output) == output
    text = output.read_text()
    svg_uri = "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()
    png_uri = "data:image/png;base64," + base64.b64encode(png).decode()
    assert svg_uri + "#chart" in text
    assert f'src="{png_uri}"' in text
    assert f'srcset="{png_uri} 1x, {svg_uri} 2x"' in text
    assert "data:image/png;base64,AA==" in text
    assert "../assets/chart.svg" in text  # the ordinary hyperlink
    assert "absent.png" in text
    assert "Photograph" in text
    if suffix == "html":
        assert "<!DOCTYPE html>" in text or "<!doctype html>" in text
    else:
        assert "![Plot]" in text
        assert "title: Example" in text


@pytest.mark.parametrize(
    "target",
    ["../../absent.png", "https://example.invalid/img.png", "file:///tmp/img.png"],
)
def test_error_names_source_and_preserves_file(tmp_path, target):
    tree = FileTree({"docs/a.md": f'<img src="{target}">'})
    dest = tmp_path / "out.html"
    dest.write_text("previous")
    with pytest.raises(ValueError, match="docs/a.md: image"):
        tree.export_document(dest)
    assert dest.read_text() == "previous"


def test_cli_exports_selected_revision(tmp_path):
    package = tmp_path / "tree.ep"
    image = "plots/a.png"

    def save(value):
        return FileTree(
            {"draft.md": f"![Plot]({image})", "README.md": "Other", image: value}
        ).save(package)

    first = save(b"first")["commit"]
    save(b"second")
    dest = tmp_path / "first.md"
    args = ["file-trees", "export", str(package), "-o", str(dest)]
    runner = CliRunner()
    ambiguous = runner.invoke(app, args)
    assert ambiguous.exit_code != 0
    assert "README.md, draft.md" in json.loads(ambiguous.output)["error"]["message"]
    result = runner.invoke(app, [*args, "--source", "draft.md", "--ref", first])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["data"] == {
        "commit": first,
        "source": "draft.md",
        "path": str(dest),
        "outputs": {"markdown": str(dest)},
        "referenced_images": [image],
        "embedded_images": {"markdown": [image]},
    }
    assert "data:image/png;base64,Zmlyc3Q=" in dest.read_text()


@pytest.mark.skipif(
    not all(shutil.which(cmd) for cmd in ("xelatex", "pdftotext", "pdfimages")),
    reason="requires XeLaTeX and Poppler",
)
def test_cli_bundle_and_single_pdf(tmp_path):
    package = tmp_path / "tree.ep"
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC"
    )
    source = "notes/report.MD"
    first = FileTree(
        {
            source: '# Archived report\n\n![Plot](../a.png)\n\n<picture><source srcset="../b.png 2x"><img src="../a.png"></picture>',
            "a.png": png,
            "b.png": png,
            "unused.png": png,
        }
    ).save(package)["commit"]
    head = FileTree({source: "# Revised report"}).save(package)["commit"]
    runner = CliRunner()
    args = ["file-trees", "export", str(package)]
    folder = tmp_path / "exports"
    result = runner.invoke(app, [*args, "--ref", first, "--output-dir", str(folder)])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    assert (data["source"], data["commit"]) == (source, first)
    assert data["referenced_images"] == ["a.png", "b.png"]
    assert data["embedded_images"] == {
        "html": ["a.png", "b.png"],
        "markdown": ["a.png", "b.png"],
        "pdf": ["a.png"],
    }
    assert data["outputs"] == {
        fmt: str(folder / f"report.{ext}")
        for fmt, ext in (("markdown", "md"), ("html", "html"), ("pdf", "pdf"))
    }
    for ext in ("md", "html"):
        content = (folder / f"report.{ext}").read_text()
        assert "Archived report" in content and "data:image/png;base64," in content
    pdf = data["outputs"]["pdf"]
    assert "Archived report" in subprocess.check_output(
        ["pdftotext", pdf, "-"], text=True
    )
    rows = subprocess.check_output(["pdfimages", "-list", pdf], text=True).splitlines()[
        2:
    ]
    assert [row.split()[2] for row in rows] == ["image"]

    pdf = tmp_path / "latest.pdf"
    result = runner.invoke(app, [*args, "-o", str(pdf)])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    assert data["commit"] == head and data["outputs"] == {"pdf": str(pdf)}
    assert data["referenced_images"] == [] and data["embedded_images"] == {"pdf": []}
    assert "Revised report" in subprocess.check_output(
        ["pdftotext", pdf, "-"], text=True
    )


def test_failed_bundle_preserves_previous_outputs(tmp_path, monkeypatch):
    from edsl.file_trees import export_revision

    def failed_pdf(*args, **kwargs):
        raise RuntimeError("PDF renderer failed")

    monkeypatch.setattr(export_revision, "write_pdf", failed_pdf)
    package = tmp_path / "tree.ep"
    FileTree({"report.md": "# New version"}).save(package)
    folder = tmp_path / "exports"
    folder.mkdir()
    for ext in ("md", "html", "pdf"):
        (folder / f"report.{ext}").write_text(ext)
    result = CliRunner().invoke(
        app, ["file-trees", "export", str(package), "--output-dir", str(folder)]
    )
    assert result.exit_code != 0
    assert "PDF renderer failed" in json.loads(result.output)["error"]["message"]
    assert {p.name: p.read_text() for p in folder.iterdir()} == {
        "report.md": "md",
        "report.html": "html",
        "report.pdf": "pdf",
    }


def test_pdf_export_checks_raw_html_image_reference(tmp_path):
    package = tmp_path / "tree.ep"
    FileTree({"report.md": '<picture><img src="gone.png"></picture>'}).save(package)
    dest = tmp_path / "out.pdf"
    result = CliRunner().invoke(
        app, ["file-trees", "export", str(package), "-o", str(dest)]
    )
    assert result.exit_code != 0
    assert "gone.png" in json.loads(result.output)["error"]["message"]
    assert not dest.exists()


def test_bundle_restores_previous_files_after_publish_error(tmp_path, monkeypatch):
    from pathlib import Path
    from edsl.file_trees.export_revision import _publish

    staged = {}
    for name in ("one.md", "two.html"):
        target = tmp_path / name
        target.write_text("original")
        temporary = tmp_path / f"new-{name}"
        temporary.write_text("replacement")
        staged[target] = temporary
    replace = Path.replace

    def fail_on_second_install(path, destination):
        if path == staged[tmp_path / "two.html"]:
            raise OSError("failed replacement")
        return replace(path, destination)

    monkeypatch.setattr(Path, "replace", fail_on_second_install)
    with pytest.raises(OSError, match="failed replacement"):
        _publish(staged, tmp_path)
    assert all(target.read_text() == "original" for target in staged)


LONG = "word " * 30


@pytest.mark.parametrize(
    "rule, fitted", [("| --- | --- |", True), ("| -- | ------ |", False)]
)
def test_table_columns_fit_their_text_unless_the_source_sizes_them(rule, fitted):
    from edsl.file_trees.documents import nodes, read_document

    markdown = f"| # | Text |\n{rule}\n| 1 | {LONG} |\n"
    document = read_document(FileTree({"a.md": markdown}), "a.md")
    (table,) = [node["c"] for node in nodes(document) if node["t"] == "Table"]
    narrow, wide = [width["c"] for _, width in table[2]]
    assert narrow + wide == pytest.approx(1)
    assert (narrow < 0.15) if fitted else (narrow == pytest.approx(0.25))


def test_short_tables_keep_their_natural_width():
    from edsl.file_trees.documents import nodes, read_document

    tree = FileTree({"a.md": "| # | Text |\n| --- | --- |\n| 1 | Hi |\n"})
    document = read_document(tree, "a.md")
    (table,) = [node["c"] for node in nodes(document) if node["t"] == "Table"]
    assert [width["t"] for _, width in table[2]] == ["ColWidthDefault"] * 2


def test_column_sizes_allow_for_code_and_ignore_link_addresses():
    from edsl.file_trees.documents import _text

    code = {"t": "Code", "c": [["", [], []], "abcdefgh"]}
    link = {
        "t": "Link",
        "c": [["", [], []], [{"t": "Str", "c": "Hi"}], ["https://example.com", ""]],
    }
    assert len(_text(code)) == 10
    assert _text([link, {"t": "Space"}]) == "Hi "


def test_word_export_embeds_revision_images_and_editable_table(tmp_path):
    from zipfile import ZipFile

    image = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
        "+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    package = tmp_path / "report.ep"
    source = "docs/post.md"
    tree = FileTree(
        {
            source: "# Original\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n"
            "![Plot](../my%20plot.png)\n\n<img src='other.png'>",
            "my plot.png": image,
        }
    )
    first = tree.save(package)["commit"]
    FileTree({source: "Newer"}).save(package)
    path = tmp_path / "word.docx"
    assert tree.export_document(path) == path
    result = CliRunner().invoke(
        app, ["file-trees", "export", str(package), "--ref", first, "-o", str(path)]
    )
    assert result.exit_code == 0, result.output
    receipt = json.loads(result.output)["data"]
    assert receipt["embedded_images"] == {"docx": ["my plot.png"]}
    assert receipt["commit"] == first
    with ZipFile(path) as doc:
        body = doc.read("word/document.xml")
        assert b"Original" in body and b"<w:tbl>" in body
        assert [doc.read(n) for n in doc.namelist() if n.startswith("word/media/")] == [
            image
        ]
    with pytest.raises(ValueError, match="does not name a file"):
        FileTree({"post.md": "![bad](missing.png)"}).export_document(path)
    with ZipFile(path) as doc:
        assert b"Original" in doc.read("word/document.xml")
