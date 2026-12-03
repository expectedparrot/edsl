"""An EDSL object that preserves the relative paths and contents of files."""

from __future__ import annotations

import base64
import os
from copy import deepcopy
import re
import stat
import unicodedata
from collections.abc import Mapping
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from typing import Iterable, TYPE_CHECKING

from edsl.base import Base
from edsl.utilities.object_markdown import MarkdownPreviewMixin
from .persistence import file_tree_git

if TYPE_CHECKING:
    from edsl.scenarios import FileStore


def validate_path(name: str) -> str:
    """Require an unambiguous relative path on both POSIX and Windows."""
    if not isinstance(name, str) or "\\" in name or "\0" in name:
        raise ValueError(f"Invalid FileTree path: {name!r}")
    for part in name.split("/"):
        if (
            part in ("", ".", "..")
            or part.casefold() == ".git"
            or part.endswith((" ", "."))
            or PureWindowsPath(part).is_reserved()
            or any(c in '<>:"|?*' or ord(c) < 32 for c in part)
        ):
            raise ValueError(f"Invalid FileTree path: {name!r}")
    return name


def classify(content: bytes) -> str | bytes:
    if re.search(rb"[\x00-\x08\x0b\x0e-\x1f]", content):
        return content
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        return content


def read_source(source: Path) -> str | bytes:
    if not stat.S_ISREG(source.lstat().st_mode):
        raise ValueError(f"Expected a regular file: {source}")
    return classify(source.read_bytes())


class FileTree(MarkdownPreviewMixin, Base, Mapping[str, str | bytes]):
    """A snapshot of named text files and opaque blobs, including empty directories.

    String values are literal UTF-8 text. Bytes are always opaque. Path and
    FileStore values capture the source contents when constructing the tree.
    """

    git = file_tree_git()
    keys = Mapping.keys
    values = Mapping.values

    def __init__(
        self,
        files: Mapping[str, str | bytes | Path | FileStore] | None = None,
        *,
        directories: Iterable[str] = (),
        executables: Iterable[str] = (),
    ):
        self._files = {}
        self._asset_sources = {}
        for name, value in (files if files is not None else {}).items():
            validate_path(name)
            if isinstance(value, Path):
                value = read_source(value)
            elif not isinstance(value, (str, bytes)):
                from edsl.scenarios import FileStore

                if not isinstance(value, FileStore):
                    raise TypeError(f"Unsupported file content for {name!r}")
                location = (value.external_locations or {}).get("gcs", {})
                if location.get("file_uuid"):
                    self._asset_sources[name] = {
                        "file_uuid": str(location["file_uuid"]),
                        "suffix": value.suffix,
                    }
                if value.base64_string == "offloaded":
                    value = deepcopy(value)
                else:
                    value = classify(
                        base64.b64decode(value.base64_string, validate=True)
                    )
            if isinstance(value, str):
                value.encode("utf-8")
            self._files[name] = value

        if isinstance(directories, (str, bytes)) or isinstance(
            executables, (str, bytes)
        ):
            raise TypeError("directories and executables must be sequences of paths")
        dirs = {validate_path(name) for name in directories}
        for name in dirs | self._files.keys():
            dirs.update(
                parent.as_posix() for parent in Path(name).parents if parent.parts
            )
        if dirs.intersection(self._files):
            raise ValueError("A FileTree path cannot be both a file and a directory")
        names = dirs | self._files.keys()
        if len({unicodedata.normalize("NFC", n).casefold() for n in names}) != len(
            names
        ):
            raise ValueError(
                "FileTree paths must be distinct on case-insensitive filesystems"
            )
        self._directories = tuple(sorted(dirs))
        self._executables = frozenset(executables)
        if not self.executables.issubset(self._files):
            raise ValueError("Every executable must name a file in the tree")

    @property
    def directories(self) -> tuple[str, ...]:
        return self._directories

    @property
    def executables(self) -> frozenset[str]:
        return self._executables

    def __iter__(self):
        return iter(sorted(self._files))

    def __getitem__(self, name: str) -> str | bytes:
        value = self._files[name]
        if not isinstance(value, (str, bytes)):
            value._restore_from_gcs()
            value = classify(base64.b64decode(value.base64_string, validate=True))
            self._files[name] = value
        return value

    def __len__(self):
        return len(self._files)

    @classmethod
    def from_directory(cls, directory, *, blob_paths: Iterable[str] = ()) -> FileTree:
        """Capture regular files recursively. Use blob_paths to keep UTF-8 data opaque."""
        root = Path(directory)
        if root.is_symlink() or not root.is_dir():
            raise ValueError(f"Expected a directory: {root}")
        blobs = {validate_path(name) for name in blob_paths}
        files, directories, executables = {}, [], []

        def raise_walk_error(exc):
            raise exc

        for current, dirs, names in os.walk(root, onerror=raise_walk_error):
            dirs[:] = [d for d in dirs if d.casefold() != ".git"]
            for dirname in dirs:
                path = Path(current, dirname)
                if path.is_symlink():
                    raise ValueError(f"Cannot capture a symbolic link: {path}")
                directories.append(path.relative_to(root).as_posix())
            for filename in names:
                if filename.casefold() == ".git":
                    continue
                path = Path(current, filename)
                name = path.relative_to(root).as_posix()
                mode = path.lstat().st_mode
                if not stat.S_ISREG(mode):
                    raise ValueError(f"Expected a regular file: {path}")
                content = path.read_bytes()
                files[name] = content if name in blobs else classify(content)
                if mode & 0o111:
                    executables.append(name)
        if blobs.difference(files):
            raise ValueError(f"Unknown blob paths: {sorted(blobs.difference(files))}")
        return cls(files, directories=directories, executables=executables)

    def materialize(self, directory) -> Path:
        """Write this revision into a new or empty directory."""
        target = Path(directory)
        if (
            target.is_symlink()
            or target.exists()
            and (not target.is_dir() or any(target.iterdir()))
        ):
            raise FileExistsError(f"Choose a new or empty directory: {target}")
        target.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=target.parent) as tmp:
            staged = Path(tmp) / "tree"
            staged.mkdir()
            for name in self.directories:
                (staged / name).mkdir()
            for name in self:
                value = self[name]
                path = staged / name
                with path.open("xb") as stream:
                    stream.write(
                        value.encode("utf-8") if isinstance(value, str) else value
                    )
                if name in self.executables:
                    path.chmod(path.stat().st_mode | 0o111)
            staged.replace(target)
        return target

    def skill_metadata(self) -> dict:
        """Read the YAML front matter of this revision's root SKILL.md."""
        import yaml

        if "SKILL.md" not in self:
            raise ValueError("Add SKILL.md at the root of the FileTree.")
        content = self["SKILL.md"]
        if isinstance(content, bytes):
            try:
                content = content.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError("Save SKILL.md as UTF-8 text.") from exc

        header = re.match(
            r"\A\ufeff?---[ \t]*\r?\n(.*?)^(?:---|\.\.\.)[ \t]*\r?$",
            content,
            re.MULTILINE | re.DOTALL,
        )
        if header is None:
            raise ValueError(
                "Start SKILL.md with YAML front matter enclosed by --- lines."
            )
        try:
            metadata = yaml.safe_load(header[1])
        except (yaml.YAMLError, ValueError) as exc:
            raise ValueError(f"Fix the YAML front matter in SKILL.md: {exc}") from exc
        if not isinstance(metadata, dict):
            raise ValueError(
                "Use a YAML mapping with name and description in SKILL.md."
            )
        for field in ("name", "description"):
            value = metadata.get(field)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"Set {field!r} to a non-empty string in SKILL.md.")
        return metadata

    def export_document(
        self, output_path: str | Path, *, source: str | None = None
    ) -> Path:
        """Write Markdown or standalone HTML with image references embedded as data URIs."""
        from .document_export import export_document

        return export_document(self, output_path, source)

    def to_pdf(
        self,
        output_path: str | Path | None = None,
        *,
        source: str | None = None,
        font: str | None = None,
    ) -> FileStore:
        """Compile a Markdown file from this revision with Pandoc and XeLaTeX.

        With several Markdown files, pass the tree-relative source path.
        Use font to select an installed body font for the document’s characters.
        The returned FileStore contains the PDF even when output_path is omitted.
        """
        from .pdf import compile_pdf

        return compile_pdf(self, output_path, source, font=font)

    def to_dict(self, add_edsl_version=True) -> dict:
        files = {}
        for name in self:
            value = self[name]
            files[name] = (
                {"text": value}
                if isinstance(value, str)
                else {"base64": base64.b64encode(value).decode("ascii")}
            )
        data = {
            "files": files,
            "directories": list(self.directories),
            "executables": sorted(self.executables),
        }
        if add_edsl_version:
            from edsl import __version__

            data.update(edsl_class_name="FileTree", edsl_version=__version__)
        return data

    @classmethod
    def from_dict(cls, data) -> FileTree:
        files = {}
        for name, entry in data["files"].items():
            if set(entry) == {"text"} and isinstance(entry["text"], str):
                files[name] = entry["text"]
            elif set(entry) == {"base64"} and isinstance(entry["base64"], str):
                files[name] = base64.b64decode(entry["base64"], validate=True)
            else:
                raise ValueError(f"Invalid FileTree entry: {name!r}")
        return cls(
            files,
            directories=data.get("directories", ()),
            executables=data.get("executables", ()),
        )

    @classmethod
    def example(cls):
        return cls(
            {
                "report.md": "![Figure](images/figure.svg)\n",
                "images/figure.svg": (
                    '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="40">'
                    '<path d="M0 35L30 20L60 25L90 5L120 12" '
                    'fill="none" stroke="#276354" stroke-width="3"/></svg>'
                ),
            }
        )

    def code(self):
        return f"FileTree.from_dict({self.to_dict(add_edsl_version=False)!r})"

    def _eval_repr_(self):
        return self.code()

    def _summary_repr(self):
        return f"FileTree({len(self)} files)"
