import base64
import hashlib
import io
import tempfile
import mimetypes
import asyncio
import os
from typing import Dict, IO, Optional
from typing import Union
from uuid import UUID
import time
from typing import List, Literal, TYPE_CHECKING

from .scenario import Scenario
from ..utilities import remove_edsl_version
from .file_methods import FileMethods

if TYPE_CHECKING:
    from .scenario_list import ScenarioList


class FileStore(Scenario):
    """
    A specialized Scenario subclass for managing file content and metadata.

    FileStore provides functionality for working with files in EDSL, handling various
    file formats with appropriate encoding, storage, and access methods. It extends
    Scenario to allow files to be included in surveys, questions, and other EDSL components.

    FileStore supports multiple file formats including text, PDF, Word documents, images,
    and more. It can load files from local paths or URLs, and provides methods for
    accessing file content, extracting text, and managing file operations.

    Key features:
    - Base64 encoding for portability and serialization
    - Lazy loading through temporary files when needed
    - Automatic MIME type detection
    - Text extraction from various file formats
    - Format-specific operations through specialized handlers

    Attributes:
        _path (str): The original file path.
        _temp_path (str): Path to any generated temporary file.
        suffix (str): File extension.
        binary (bool): Whether the file is binary.
        mime_type (str): The file's MIME type.
        base64_string (str): Base64-encoded file content.
        external_locations (dict): Dictionary of external locations.
        extracted_text (str): Text extracted from the file.

    Examples:
        >>> import tempfile
        >>> # Create a text file
        >>> with tempfile.NamedTemporaryFile(suffix=".txt", mode="w") as f:
        ...     _ = f.write("Hello World")
        ...     _ = f.flush()
        ...     fs = FileStore(f.name)

        # The following example works locally but is commented out for CI environments
        # where dependencies like pandoc may not be available:
        # >>> # FileStore supports various formats
        # >>> formats = ["txt", "pdf", "docx", "pptx", "md", "py", "json", "csv", "html", "png", "db"]
        # >>> _ = [FileStore.example(format) for format in formats]
    """

    __documentation__ = "https://docs.expectedparrot.com/en/latest/filestore"

    # Class-level client cache for Google API
    _cached_client = None
    _cached_api_key = None
    _client_lock = None

    def __init__(
        self,
        path: Optional[str] = None,
        mime_type: Optional[str] = None,
        binary: Optional[bool] = None,
        suffix: Optional[str] = None,
        base64_string: Optional[str] = None,
        external_locations: Optional[Dict[str, str]] = None,
        extracted_text: Optional[str] = None,
        display_name: Optional[str] = None,
        _from_serialization: bool = False,
        **kwargs,
    ):
        """
        Initialize a new FileStore object.

        This constructor creates a FileStore object from either a file path or a base64-encoded
        string representation of file content. It handles automatic detection of file properties
        like MIME type, extracts text content when possible, and manages file encoding.

        Args:
            path: Path to the file to load. Can be a local file path or URL.
            mime_type: MIME type of the file. If not provided, will be auto-detected.
            binary: Whether the file is binary. Defaults to False.
            suffix: File extension. If not provided, will be extracted from the path.
            base64_string: Base64-encoded file content. If provided, the file content
                          will be loaded from this string instead of the path.
            external_locations: Dictionary mapping location names to URLs or paths where
                              the file can also be accessed.
            extracted_text: Pre-extracted text content from the file. If not provided,
                          text will be extracted automatically if possible.
            display_name: A label for embedded bytes, independent of the local path.
            **kwargs: Additional keyword arguments. 'filename' can be used as an
                     alternative to 'path'.

        Note:
            If path is a URL (starts with http:// or https://), the file will be
            downloaded automatically.

            Security: when ``_from_serialization`` is True (set by
            :meth:`from_dict`), the constructor performs NO I/O -- it never reads
            ``path`` off disk and never fetches a URL ``path``. Deserializing an
            untrusted dict must not make the process read files or make network
            requests; a dict that merely *looks like* a FileStore (has both
            ``base64_string`` and ``path``) is attacker-controllable. All content
            (``base64_string``, ``extracted_text``) is taken verbatim from the
            dict; a dict that lacks inline content yields an inert, content-less
            FileStore rather than a server-side file read / SSRF.
        """
        # Initialize parent class first to ensure self.data exists.
        # This prevents "'FileStore' object has no attribute 'data'" errors
        # if any initialization code below fails.
        super().__init__({})

        if path is None and "filename" in kwargs:
            path = kwargs["filename"]

        # Check if path is a URL and handle download.
        # Never fetch during deserialization: a URL path in an untrusted dict
        # would otherwise be an SSRF primitive. The URL stays as inert metadata.
        if (
            not _from_serialization
            and path
            and (path.startswith("http://") or path.startswith("https://"))
        ):
            temp_filestore = self.from_url(path, mime_type=mime_type)
            path = temp_filestore._path
            mime_type = temp_filestore.mime_type

        if display_name is not None:
            # Adapters may use filename as an upload name or tempfile suffix.
            self.filename = os.path.basename(display_name)
            self.data["display_name"] = display_name

        self._path = path  # Store the original path privately
        self._temp_path = None  # Track any generated temporary file
        # Whether this object was reconstructed from a (possibly untrusted) dict.
        # When True, `self._path` is attacker-controllable metadata and must
        # never be opened off disk; content is served only from inline bytes.
        self._from_serialization = bool(_from_serialization)

        self.suffix = suffix or (path.split(".")[-1] if path else "")
        self.binary = binary or False
        # Python's mimetypes registry misses some common types (notably the
        # OOXML office formats, which .guess_type() returns None for on Windows),
        # which would otherwise fall back to application/octet-stream and make
        # downstream consumers treat the file as unsupported. Map those from the
        # suffix before giving up.
        _suffix_mime_types = {
            "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        }
        self.mime_type = (
            mime_type
            or (mimetypes.guess_type(path)[0] if path else None)
            or _suffix_mime_types.get((self.suffix or "").lower())
            or "application/octet-stream"
        )
        # Read the file off disk only when constructing from a real local path.
        # During deserialization we never touch the path: if there are no inline
        # bytes the FileStore is simply content-less (base64_string stays None),
        # which prevents a crafted dict (base64_string=None + a server path) from
        # turning from_dict into an arbitrary-file read.
        if base64_string is not None:
            self.base64_string = base64_string
        elif _from_serialization:
            self.base64_string = None
        else:
            self.base64_string = self.encode_file_to_base64_string(path or "")
        self.external_locations = external_locations or {}

        # extract_text() reads self.path off disk for handler-backed formats
        # (pdf/docx/...), so it is also suppressed during deserialization.
        if extracted_text is not None:
            self.extracted_text = extracted_text
        elif _from_serialization:
            self.extracted_text = None
        else:
            self.extracted_text = self.extract_text()

        # Update self.data with the initialized values
        self.data.update(
            {
                "path": path,
                "base64_string": self.base64_string,
                "binary": self.binary,
                "suffix": self.suffix,
                "mime_type": self.mime_type,
                "external_locations": self.external_locations,
                "extracted_text": self.extracted_text,
            }
        )

    def to_scenario(self, key_name: Optional[str] = None):
        if key_name is None:
            key_name = "file_store"
        return Scenario({key_name: self})

    @staticmethod
    def _compute_content_hash(base64_string: Optional[str]) -> Optional[str]:
        """Return a content-stable digest (md5 of the decoded bytes).

        This is the cache identity of a file's *content*, independent of where a
        given upload happened to store it (GCS ``file_uuid`` etc.). Returns None
        when no real content is available (e.g. an offloaded ``base64_string``),
        so callers can fall back to another identity.
        """
        if not base64_string or base64_string == "offloaded":
            return None
        try:
            raw = base64.b64decode(base64_string)
        except Exception:
            return None
        return hashlib.md5(raw).hexdigest()

    def _content_identity_hash(self) -> int:
        """Hash a file by *content*, never by per-upload storage metadata.

        Identity = (content digest, mime_type). The content digest is read from
        ``external_locations["gcs"]["content_hash"]`` when present (stamped at
        offload, so the byte-less read side can use it without downloading),
        otherwise computed live from the bytes. As a last resort — a legacy file
        that arrived offloaded with no stamped ``content_hash`` — we fall back to
        the per-upload ``file_uuid`` so that different files never collide onto a
        shared cache entry (correctness over reuse).
        """
        from ..utilities.utilities import dict_hash

        ext = self.get("external_locations") or {}
        gcs = ext.get("gcs", {}) if isinstance(ext, dict) else {}

        content_hash = gcs.get("content_hash")
        if not content_hash:
            content_hash = getattr(self, "_cached_content_hash", None)
            if content_hash is None:
                content_hash = self._compute_content_hash(self.get("base64_string"))
                try:
                    self._cached_content_hash = content_hash
                except Exception:
                    pass
        if not content_hash:
            # No content identity available (offloaded, unstamped): stay
            # collision-free by keying on the upload id even though it is not
            # content-stable.
            content_hash = gcs.get("file_uuid")

        identity = {"content_hash": content_hash, "mime_type": self.get("mime_type")}
        return dict_hash(identity)

    def __hash__(self) -> int:
        return self._content_identity_hash()

    def _restore_from_gcs(self) -> None:
        """
        Restore FileStore content from Google Cloud Storage.

        This method is called automatically when accessing an offloaded FileStore's
        path property. It downloads the file content from GCS using the file_uuid
        stored in external_locations["gcs"] and restores the base64_string.

        Raises:
            Exception: If GCS file_uuid is not found or download fails
        """
        from io import BytesIO

        # Check if GCS information is available
        gcs_info = self.external_locations.get("gcs")
        if not gcs_info or "file_uuid" not in gcs_info:
            raise ValueError(
                "Cannot restore offloaded FileStore: no GCS file_uuid found in external_locations"
            )

        file_uuid = gcs_info["file_uuid"]

        # Request download URL from backend
        try:
            from ..coop import Coop

            coop = Coop()

            response = coop._send_server_request(
                uri="api/v0/filestore/download-url",
                method="POST",
                payload={
                    "file_uuid": file_uuid,
                    "suffix": self.suffix,
                },
            )
            response_data = response.json()
            download_url = response_data.get("download_url")

            if not download_url:
                raise ValueError("Backend did not return a download URL")

            # Download file content from GCS
            with BytesIO() as buffer:
                self.download_from_signed_url(download_url, buffer, timeout=60)
                self.base64_string = base64.b64encode(buffer.getbuffer()).decode("utf-8")

            # Update the Scenario data dict as well
            self["base64_string"] = self.base64_string

            # Mark as restored in GCS info
            self.external_locations["gcs"]["offloaded"] = False

        except Exception as e:
            raise Exception(f"Failed to restore FileStore from GCS: {e}")

    @property
    def path(self) -> str:
        """
        Returns a valid path to the file content, creating a temporary file if needed.

        This property ensures that a valid file path is always available for the file
        content, even if the original file is no longer accessible or if the FileStore
        was created from a base64 string without a path. If the original path doesn't
        exist, it automatically generates a temporary file from the base64 content.

        For offloaded FileStores (uploaded to GCS during push), this property will
        automatically download the file content from GCS and restore the base64_string
        before creating the temporary file.

        Returns:
            A string containing a valid file path to access the file content.

        Examples:
            >>> import tempfile, os
            >>> with tempfile.NamedTemporaryFile(suffix=".txt", mode="w") as f:
            ...     _ = f.write("Hello World")
            ...     _ = f.flush()
            ...     fs = FileStore(f.name)
            ...     os.path.isfile(fs.path)
            True


        Notes:
            - The path may point to a temporary file that will be cleaned up when the
              Python process exits
            - Accessing this property may create a new temporary file if needed
            - This property provides a consistent interface regardless of how the
              FileStore was created (from file or from base64 string)
            - For offloaded FileStores, accessing this property will trigger a download
              from GCS, which may take time for large files
        """
        # Check if the FileStore is offloaded and needs to be restored from GCS
        if self.base64_string == "offloaded":
            # Check if we have GCS info before attempting restore
            gcs_info = self.external_locations.get("gcs", {})
            if not gcs_info or "file_uuid" not in gcs_info:
                raise ValueError(
                    f"FileStore content has been offloaded but GCS restoration info is missing. "
                    f"This FileStore cannot be used without the original file content. "
                    f"external_locations: {self.external_locations}"
                )
            self._restore_from_gcs()

        # A FileStore reconstructed from a dict must never open an arbitrary
        # pre-existing path carried in that dict: `self._path` is untrusted
        # metadata, not a file this process created. Serve such objects only
        # from their inline content (base64 -> temp file); do NOT fall back to
        # os.path.isfile(self._path), which would be an arbitrary-file read.
        # (Deferred read left open after the deserialization-time fix in #3006.)
        if self._from_serialization:
            if not self.base64_string or self.base64_string == "offloaded":
                raise ValueError(
                    "This FileStore was reconstructed without inline content, so "
                    "it has no readable file. Its stored `path` is untrusted "
                    "metadata and is not read from disk."
                )
            if self._temp_path and os.path.isfile(self._temp_path):
                return self._temp_path
            self._temp_path = self.to_tempfile(self.suffix)
            return self._temp_path

        # Locally constructed FileStore: the path was provided in-process and is
        # trusted. Check if the original path exists and is accessible.
        if self._path and os.path.isfile(self._path):
            return self._path

        # If we already have a valid temporary file, use it
        if self._temp_path and os.path.isfile(self._temp_path):
            return self._temp_path

        # Generate a new temporary file from base64 content
        self._temp_path = self.to_tempfile(self.suffix)
        return self._temp_path

    def __str__(self):
        return "FileStore: self.path"

    @classmethod
    def example(cls, example_type="txt", **kwargs):
        file_methods_class = FileMethods.get_handler(example_type)
        if file_methods_class:
            return cls(file_methods_class().example())
        else:
            print(f"Example for {example_type} is not supported.")

    @classmethod
    async def _async_screenshot(
        cls,
        url: str,
        full_page: bool = True,
        wait_until: Literal[
            "load", "domcontentloaded", "networkidle", "commit"
        ] = "networkidle",
        download_path: Optional[str] = None,
    ) -> "FileStore":
        """Async version of screenshot functionality"""
        try:
            from playwright.async_api import (
                async_playwright,
            )  # ty: ignore[unresolved-import]
        except ImportError as exc:
            from edsl.utilities.optional_packages import playwright_command

            raise ImportError(
                f"Taking screenshots needs Playwright. Install it with: {playwright_command()}"
            ) from exc

        if download_path is None:
            download_path = os.path.join(
                os.getcwd(), f"screenshot_{int(time.time())}.png"
            )

        async with async_playwright() as p:
            browser = await p.chromium.launch()
            page = await browser.new_page()
            await page.goto(url, wait_until=wait_until)
            await page.screenshot(path=download_path, full_page=full_page)
            await browser.close()

        return cls(download_path, mime_type="image/png")

    @classmethod
    def from_url_screenshot(cls, url: str, **kwargs) -> "FileStore":
        """Synchronous wrapper for screenshot functionality"""
        import asyncio

        try:
            # Try using get_event_loop first (works in regular Python)
            loop = asyncio.get_event_loop()
        except RuntimeError:
            # If we're in IPython/Jupyter, create a new loop
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)

        try:
            return loop.run_until_complete(cls._async_screenshot(url, **kwargs))
        finally:
            if not loop.is_running():
                loop.close()

    @classmethod
    def batch_screenshots(cls, urls: List[str], **kwargs) -> "ScenarioList":
        """
        Take screenshots of multiple URLs concurrently.
        Args:
            urls: List of URLs to screenshot
            **kwargs: Additional arguments passed to screenshot function (full_page, wait_until, etc.)
        Returns:
            ScenarioList containing FileStore objects with their corresponding URLs
        """
        # Import here to avoid circular imports
        from .scenario_list import ScenarioList

        try:
            # Try using get_event_loop first (works in regular Python)
            loop = asyncio.get_event_loop()
        except RuntimeError:
            # If we're in IPython/Jupyter, create a new loop
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)

        # Create tasks for all screenshots
        tasks = [cls._async_screenshot(url, **kwargs) for url in urls]

        try:
            # Run all screenshots concurrently
            results = loop.run_until_complete(
                asyncio.gather(*tasks, return_exceptions=True)
            )

            # Filter out any errors and log them
            successful_results = []
            for url, result in zip(urls, results):
                if isinstance(result, Exception):
                    print(f"Failed to screenshot {url}: {result}")
                else:
                    successful_results.append(
                        Scenario({"url": url, "screenshot": result})
                    )

            return ScenarioList(successful_results)
        finally:
            if not loop.is_running():
                loop.close()

    @property
    def size(self) -> int:
        if self.base64_string is not None:
            return int((len(self.base64_string) / 4.0) * 3)  # from base64 to char size
        return os.path.getsize(self.path)

    def upload_google(self, refresh: bool = False) -> None:
        from google import genai  # ty: ignore[unresolved-import]
        from google.genai.types import UploadFileConfig  # ty: ignore[unresolved-import]
        import time

        method_start = time.time()

        try:
            # Time client creation
            client_start = time.time()
            google_api_key = os.getenv("GOOGLE_API_KEY")
            if google_api_key is None:
                raise Exception("GOOGLE_API_KEY is not set.")
            client = genai.Client(api_key=google_api_key)
            _client_time = time.time() - client_start
            # print(
            #     f"Google client creation in FileStore took {_client_time:.3f}s",
            #     flush=True,
            # )

            # Time file upload
            upload_start = time.time()
            # print(f"Starting file upload for {self.name}", flush=True)
            google_file = client.files.upload(
                file=self.path, config=UploadFileConfig(mime_type=self.mime_type)
            )
            _upload_time = time.time() - upload_start
            # print(f"File upload completed in {_upload_time:.3f}s", flush=True)

            self.external_locations["google"] = google_file.model_dump(mode="json")

            # Time polling for activation
            polling_start = time.time()
            attempt = 0
            # print(f"File {self.name} uploaded, waiting for activation...", flush=True)
            while True:
                attempt += 1
                status_start = time.time()
                file_metadata = client.files.get(name=google_file.name)
                file_state = file_metadata.state
                _status_time = time.time() - status_start
                # print(
                #     f"Attempt {attempt}: File state={file_state} (check took {_status_time:.3f}s)",
                #     flush=True,
                # )

                if file_state == "ACTIVE":
                    _polling_time = time.time() - polling_start
                    _total_time = time.time() - method_start
                    # print(
                    #     f"File {self.name} activated after {attempt} attempts in {_polling_time:.3f}s (total: {_total_time:.3f}s)",
                    #     flush=True,
                    # )
                    break
                elif file_state == "FAILED":
                    break
                # Add a small delay to prevent busy-wait
                # print(f"Waiting 0.5s before next attempt...", flush=True)
                time.sleep(0.5)
        except Exception:
            _total_time = time.time() - method_start
            # print(f"Error uploading to Google after {_total_time:.3f}s: {e}", flush=True)
            raise

    async def async_upload_google(self, refresh: bool = False) -> dict:
        """
        Async version of upload_google that avoids blocking the event loop.

        This method uploads a file to Google's Generative AI service asynchronously,
        polls for activation status with exponential backoff, and returns the file info.

        Args:
            refresh: If True, force re-upload even if already uploaded

        Returns:
            Dictionary containing the Google file information

        Raises:
            Exception: If upload fails or file activation fails
        """
        from google import genai  # ty: ignore[unresolved-import]
        from google.genai.types import UploadFileConfig  # ty: ignore[unresolved-import]
        import asyncio

        # Check if already uploaded and refresh not requested
        if not refresh and "google" in self.external_locations:
            return self.external_locations["google"]

        import time

        method_start = time.time()

        try:
            # Get or create cached client (async method)
            client_start = time.time()
            google_api_key = os.getenv("GOOGLE_API_KEY")
            if google_api_key is None:
                raise Exception("GOOGLE_API_KEY is not set.")

            # Initialize client lock if needed
            if FileStore._client_lock is None:
                import asyncio

                FileStore._client_lock = asyncio.Lock()

            async with FileStore._client_lock:
                if (
                    FileStore._cached_client is None
                    or FileStore._cached_api_key != google_api_key
                ):
                    # print("Creating new Google client in FileStore...", flush=True)
                    creation_start = time.time()
                    FileStore._cached_client = genai.Client(api_key=google_api_key)
                    FileStore._cached_api_key = google_api_key
                    _creation_time = time.time() - creation_start
                    _client_time = time.time() - client_start
                    # print(
                    #     f"Google client creation took {_creation_time:.3f}s (total with lock: {_client_time:.3f}s)",
                    #     flush=True,
                    # )
                else:
                    _client_time = time.time() - client_start
                    # print(
                    #     f"Using cached Google client in FileStore (took {_client_time:.3f}s)",
                    #     flush=True,
                    # )

            client = FileStore._cached_client

            # Upload file using native async API
            upload_start = time.time()
            # print(f"Starting async file upload for {self.name}", flush=True)
            google_file = await client.aio.files.upload(
                file=self.path, config=UploadFileConfig(mime_type=self.mime_type)
            )
            _upload_time = time.time() - upload_start
            # print(f"Async file upload completed in {_upload_time:.3f}s", flush=True)

            google_file_dict = google_file.model_dump(mode="json")
            # print(f"File {self.name} uploaded, waiting for activation...", flush=True)

            # Poll for file activation with exponential backoff using native async API
            polling_start = time.time()
            max_attempts = 30
            for attempt in range(max_attempts):
                status_start = time.time()
                file_metadata = await client.aio.files.get(name=google_file.name)
                _status_time = time.time() - status_start
                file_state = file_metadata.state
                # print(
                #     f"Attempt {attempt+1}: File state={file_state} (check took {_status_time:.3f}s)",
                #     flush=True,
                # )

                if file_state == "ACTIVE":
                    _polling_time = time.time() - polling_start
                    _total_time = time.time() - method_start
                    # print(
                    #     f"File {self.name} activated after {attempt+1} attempts in {_polling_time:.3f}s (total: {_total_time:.3f}s)",
                    #     flush=True,
                    # )
                    self.external_locations["google"] = google_file_dict
                    return google_file_dict
                elif file_state == "FAILED":
                    raise Exception(f"File upload failed with state: {file_state}")

                # Exponential backoff: 0.5s, 1s, 2s, 4s, ..., max 10s
                wait_time = min(0.5 * (2**attempt), 10.0)
                # print(f"Waiting {wait_time:.1f}s before next attempt...", flush=True)
                await asyncio.sleep(wait_time)

            # If we've exhausted all attempts
            _total_time = time.time() - method_start
            # print(
            #     f"File upload timed out after {max_attempts} attempts (total time: {_total_time:.3f}s)",
            #     flush=True,
            # )
            raise Exception(f"File upload timed out after {max_attempts} attempts")

        except Exception:
            _total_time = time.time() - method_start
            # print(
            #     f"Error in async_upload_google after {_total_time:.3f}s: {e}", flush=True
            # )
            raise

    @classmethod
    @remove_edsl_version
    def from_dict(cls, d):
        # return cls(d["filename"], d["binary"], d["suffix"], d["base64_string"])
        # Deserialization must be side-effect-free: _from_serialization stops the
        # constructor from reading `path` off disk or fetching a URL `path`. A dict
        # that merely looks like a FileStore (base64_string + path keys) is
        # attacker-controllable, so from_dict never performs I/O on its contents.
        d = {k: v for k, v in d.items() if k != "_from_serialization"}
        return cls(**d, _from_serialization=True)

    def __repr__(self):
        import reprlib

        r = reprlib.Repr()
        r.maxstring = 20  # Limit strings to 20 chars
        r.maxother = 30  # Limit other types to 30 chars

        params = ", ".join(f"{key}={r.repr(value)}" for key, value in self.data.items())
        return f"{self.__class__.__name__}({params})"

    def _repr_html_(self):
        parent_html = super()._repr_html_()
        link = self._html_download_link(self.path)
        return f"{parent_html}<br>{link}"

    def download_link(self):
        return self._html_download_link(self.path)

    def encode_file_to_base64_string(self, file_path: str):
        with open(file_path, "rb") as stream:
            content = stream.read()
        if not self.binary:
            try:
                content.decode("utf-8")
            except UnicodeDecodeError:
                self.binary = True
        return base64.b64encode(content).decode("ascii")

    def open(self) -> "IO":
        if self.binary:
            return self.base64_to_file(self.base64_string, is_binary=True)
        else:
            return self.base64_to_text_file(self.base64_string)

    def write(self, filename: Optional[str] = None) -> str:
        """
        Write the file content to disk, either to a specified filename or a temporary file.

        Args:
            filename (Optional[str]): The destination filename. If None, creates a temporary file.

        Returns:
            str: The path to the written file.
        """
        # If no filename provided, create a temporary file
        if filename is None:
            from tempfile import NamedTemporaryFile

            with NamedTemporaryFile(delete=False, suffix="." + self.suffix) as f:
                filename = f.name

        with open(filename, "wb") as f:
            f.write(base64.b64decode(self.base64_string))

        return filename

    @staticmethod
    def base64_to_text_file(base64_string) -> "IO":
        # Decode the base64 string to bytes
        text_data_bytes = base64.b64decode(base64_string)

        # Convert bytes to string
        text_data = text_data_bytes.decode("utf-8")

        # Create a StringIO object from the text data
        text_file = io.StringIO(text_data)

        return text_file

    @staticmethod
    def base64_to_file(base64_string, is_binary=True):
        # Decode the base64 string to bytes
        file_data = base64.b64decode(base64_string)

        if is_binary:
            # Create a BytesIO object for binary data
            return io.BytesIO(file_data)
        else:
            # Convert bytes to string for text data
            text_data = file_data.decode("utf-8")
            # Create a StringIO object for text data
            return io.StringIO(text_data)

    @property
    def text(self):
        if self.binary:
            import warnings

            warnings.warn("This is a binary file.")
        else:
            return self.base64_to_text_file(self.base64_string).read()

    def to_tempfile(self, suffix=None):
        if suffix is None:
            suffix = self.suffix
        with tempfile.NamedTemporaryFile(delete=False, suffix="." + suffix) as temp_file:
            temp_file.write(base64.b64decode(self.base64_string))
        return temp_file.name

    def view(self) -> None:
        handler = FileMethods.get_handler(self.suffix)
        if handler:
            handler(self.path).view()
        else:
            print(f"Viewing of {self.suffix} files is not supported.")

    def extract_text(self) -> Optional[str]:
        handler = FileMethods.get_handler(self.suffix)
        if handler and hasattr(handler, "extract_text"):
            return handler(self.path).extract_text()

        if not self.binary:
            return self.text

        return None
        # raise TypeError("No text method found for this file type.")

    def to_scenario_list(self):
        handler = FileMethods.get_handler(self.suffix)
        if handler and hasattr(handler, "to_scenario_list"):
            return handler(self.path).to_scenario_list()
        raise TypeError("No scenario list method found for this file type.")

    def push(
        self,
        description: Optional[str] = None,
        alias: Optional[str] = None,
        visibility: Optional[str] = "private",
        expected_parrot_url: Optional[str] = None,
        force: bool = False,
    ) -> dict:
        """
        Push the object to Coop.
        :param description: The description of the object to push.
        :param visibility: The visibility of the object to push.
        """
        scenario_version = Scenario.from_dict(self.to_dict())

        if description is None:
            description = "File: " + self.path
        info = scenario_version.push(
            description=description,
            visibility=visibility,
            expected_parrot_url=expected_parrot_url,
            alias=alias,
        )
        return info

    def offload(self, inplace=False) -> "FileStore":
        """
        Offloads base64-encoded content from the FileStore by replacing 'base64_string'
        with 'offloaded'. This reduces memory usage.

        Args:
            inplace (bool): If True, modify the current FileStore. If False, return a new one.

        Returns:
            FileStore: The modified FileStore (either self or a new instance).
        """
        if inplace:
            if hasattr(self, "base64_string"):
                content_hash = self._compute_content_hash(self.base64_string)
                self.base64_string = "offloaded"
                if content_hash:
                    ext = self.get("external_locations") or {}
                    if not isinstance(ext, dict):
                        ext = {}
                    gcs = dict(ext.get("gcs") or {})
                    gcs["content_hash"] = content_hash
                    ext["gcs"] = gcs
                    self["external_locations"] = ext
                    self.external_locations = ext
            return self
        else:
            # Create a copy and offload it
            file_store_dict = self.to_dict()
            if "base64_string" in file_store_dict:
                content_hash = self._compute_content_hash(
                    file_store_dict["base64_string"]
                )
                file_store_dict["base64_string"] = "offloaded"
                if content_hash:
                    ext = file_store_dict.get("external_locations") or {}
                    if not isinstance(ext, dict):
                        ext = {}
                    gcs = dict(ext.get("gcs") or {})
                    gcs["content_hash"] = content_hash
                    ext["gcs"] = gcs
                    file_store_dict["external_locations"] = ext
            return self.__class__.from_dict(file_store_dict)

    @staticmethod
    def upload_to_signed_url(url, content, *, headers=None):
        """Upload bytes or an open binary stream using the signer's required headers."""
        import requests

        response = requests.put(url, data=content, headers=headers, timeout=120)
        response.raise_for_status()
        return response

    @staticmethod
    def download_from_signed_url(url, destination, *, timeout=120):
        """Stream a signed download to an open binary file."""
        import requests

        with requests.get(url, stream=True, timeout=timeout) as response:
            response.raise_for_status()
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                destination.write(chunk)

    def save_to_gcs_bucket(
        self, signed_url_or_dict: Union[str, Dict[str, str]]
    ) -> dict:
        """
        Saves the FileStore's file content to a Google Cloud Storage bucket using a signed URL.

        Args:
            signed_url (str): The signed URL for uploading to GCS bucket

        Returns:
            dict: Response from the GCS upload operation

        Raises:
            ValueError: If base64_string is offloaded or missing
            requests.RequestException: If the upload fails
        """
        import base64

        # Check if content is available
        if not hasattr(self, "base64_string") or self.base64_string == "offloaded":
            raise ValueError(
                "File content is not available (offloaded or missing). Cannot upload to GCS."
            )

        # Decode base64 content to bytes
        try:
            file_content = base64.b64decode(self.base64_string)
        except Exception as e:
            raise ValueError(f"Failed to decode base64 content: {e}")

        # Prepare headers with proper content type
        headers = {
            "Content-Type": self.mime_type or "application/octet-stream",
            "Content-Length": str(len(file_content)),
        }

        # Upload to GCS using the signed URL
        signed_url = (
            signed_url_or_dict
            if isinstance(signed_url_or_dict, str)
            else signed_url_or_dict.get("url", "")
        )
        response = self.upload_to_signed_url(signed_url, file_content, headers=headers)

        return {
            "status": "success",
            "status_code": response.status_code,
            "file_size": len(file_content),
            "mime_type": self.mime_type,
            "file_extension": self.suffix,
        }

    @classmethod
    def from_file_upload_answer(
        cls,
        file_info: dict,
        expected_parrot_url: Optional[str] = None,
        download_url: Optional[str] = None,
    ) -> "FileStore":
        """
        Create a FileStore from a single entry in a QuestionFileUpload answer.

        By default this calls the Coop endpoint to obtain a signed download URL,
        then fetches the file and wraps it in a FileStore. A caller that already
        has bucket access (e.g. the backend) can pass ``download_url`` to skip the
        Coop round-trip and fetch the file directly.

        Args:
            file_info: A dict with at minimum a 'gcs_path' key, as returned in
                       the answer list for a QuestionFileUpload question.
                       Optionally includes 'name', 'mime_type', and 'extension'.
            expected_parrot_url: Optional override for the Coop server URL.
            download_url: Optional pre-obtained download URL. When provided, the
                       Coop signed-URL request is skipped and the file is fetched
                       from this URL directly.

        Returns:
            FileStore: The downloaded file.

        Example::

            answer = results[0]['answer']['my_upload_question']
            for file_info in answer:
                fs = FileStore.from_file_upload_answer(file_info)
        """
        if download_url is None:
            from ..coop import Coop

            coop = Coop(url=expected_parrot_url) if expected_parrot_url else Coop()
            response = coop._send_server_request(
                uri="api/v0/human-survey-file-uploads/download-url",
                method="POST",
                payload={"gcs_path": file_info["gcs_path"]},
            )
            response.raise_for_status()
            response_data = response.json()
            download_url = response_data.get("url")
            if not download_url:
                raise ValueError(
                    f"Server did not return a download URL. Response: {response_data}"
                )

        # Save under the original filename in a fresh temp dir so the suffix is
        # correct and there's no collision if the same name appears in multiple uploads.

        name = os.path.basename(file_info.get("name") or "")
        if not name:
            extension = file_info.get("extension", "")
            name = f"file.{extension}" if extension else "file"
        download_path = os.path.join(tempfile.mkdtemp(), name)

        return cls.from_url(
            download_url,
            download_path=download_path,
            mime_type=file_info.get("mime_type"),
        )

    @classmethod
    def pull(
        cls,
        url_or_uuid: Optional[Union[str, UUID]] = None,
        expected_parrot_url: Optional[str] = None,
    ) -> "FileStore":
        """
        Pull a FileStore object from Coop.

        Args:
            url_or_uuid: Either a UUID string or a URL pointing to the object
            expected_parrot_url: Optional URL for the Parrot server

        Returns:
            FileStore: The pulled FileStore object
        """
        scenario_version = Scenario.pull(url_or_uuid, expected_parrot_url=expected_parrot_url)  # type: ignore[return-type]
        return cls.from_dict(scenario_version.to_dict())  # type: ignore[union-attr]

    @classmethod
    def from_url(
        cls,
        url: str,
        download_path: Optional[str] = None,
        mime_type: Optional[str] = None,
        field_name: Optional[str] = None,
        testing: bool = False,
        timeout: float = 30.0,
    ) -> "FileStore":
        """
        :param url: The URL of the file to download.
        :param download_path: The path to save the downloaded file.
        :param mime_type: The MIME type of the file. If None, it will be guessed from the file extension.
        """
        import requests
        from urllib.parse import urlparse
        from .network import validate_request_timeout

        timeout = validate_request_timeout(timeout)
        response = requests.get(url, stream=True, timeout=timeout)
        try:
            response.raise_for_status()  # Raises an HTTPError for bad responses

            # Get the filename from the URL if download_path is not provided
            if download_path is None:
                filename = os.path.basename(urlparse(url).path)
                if not filename:
                    filename = "downloaded_file"
                download_path = os.path.join(os.getcwd(), filename)

            # Ensure the directory exists
            os.makedirs(os.path.dirname(download_path), exist_ok=True)

            # Write the file
            with open(download_path, "wb") as file:
                for chunk in response.iter_content(chunk_size=8192):
                    file.write(chunk)
        finally:
            response.close()

        # Create and return a new File instance
        return cls(download_path, mime_type=mime_type)

    def create_link(self, custom_filename=None, style=None):
        try:
            from edsl.utilities.display_utils import HTML
        except ImportError:

            class HTML:
                def __init__(self, content):
                    self.content = content

                def _repr_html_(self):
                    return self.content

        return HTML(self._html_download_link(custom_filename or self.path, style))

    def _html_download_link(self, custom_filename=None, style=None):
        """Generate an HTML download link string for this FileStore."""
        import os as _os

        filename = _os.path.basename(custom_filename or self.path)
        b64_data = self.base64_string
        mime_type = self.mime_type
        default_style = {
            "background-color": "#4CAF50",
            "color": "white",
            "padding": "10px 20px",
            "text-decoration": "none",
            "border-radius": "4px",
            "display": "inline-block",
            "margin": "10px 0",
            "font-family": "sans-serif",
            "cursor": "pointer",
        }
        button_style = style or default_style
        style_str = "; ".join(f"{k}: {v}" for k, v in button_style.items())
        return (
            f'<a download="{filename}" '
            f'href="data:{mime_type};base64,{b64_data}" '
            f'style="{style_str}">Download {filename}</a>'
        )

    def to_pdf(self, output_path: Optional[str] = None, **options) -> "FileStore":
        """
        Convert a markdown FileStore to a PDF and return a new FileStore for the PDF.

        Args:
            output_path: Optional destination path for the generated PDF. If not provided,
                a temporary file will be created.
            **options: Additional conversion options forwarded to the converter, e.g.:
                - margin (str): Page margin (default: "1in")
                - font_size (str): Font size (default: "12pt")
                - font (str): Main font name (optional)
                - toc (bool): Include table of contents (default: False)
                - number_sections (bool): Number sections (default: False)
                - highlight_style (str): Code highlighting style (default: "tango")

        Returns:
            FileStore: A new FileStore referencing the generated PDF file.

        Raises:
            TypeError: If the current file is not a markdown file.
            RuntimeError: If conversion fails.
        """
        if self.suffix.lower() not in ("md", "markdown"):
            raise TypeError("to_pdf() is only supported for markdown FileStore objects")

        import os
        import tempfile
        from ..utilities.markdown_to_pdf import MarkdownToPDF

        # Determine output path
        if output_path is None:
            temp_dir = tempfile.mkdtemp()
            base_name = os.path.splitext(os.path.basename(self.path))[0] or "document"
            output_path = os.path.join(temp_dir, f"{base_name}.pdf")

        converter = MarkdownToPDF(
            self.text, filename=os.path.splitext(os.path.basename(output_path))[0]
        )
        success = converter.convert(output_path, **options)
        if not success:
            raise RuntimeError("Failed to convert markdown to PDF")

        return self.__class__(output_path)

    def to_docx(self, output_path: Optional[str] = None, **options) -> "FileStore":
        """
        Convert a markdown FileStore to a DOCX and return a new FileStore for the DOCX.

        Args:
            output_path: Optional destination path for the generated DOCX. If not provided,
                a temporary file will be created.
            **options: Additional conversion options forwarded to the converter, e.g.:
                - reference_doc (str): Path to reference docx for styling
                - toc (bool): Include table of contents (default: False)
                - number_sections (bool): Number sections (default: False)
                - highlight_style (str): Code highlighting style (default: "tango")

        Returns:
            FileStore: A new FileStore referencing the generated DOCX file.

        Raises:
            TypeError: If the current file is not a markdown file.
            RuntimeError: If conversion fails.
        """
        if self.suffix.lower() not in ("md", "markdown"):
            raise TypeError(
                "to_docx() is only supported for markdown FileStore objects"
            )

        import os
        import tempfile
        from ..utilities.markdown_to_docx import MarkdownToDocx

        # Determine output path
        if output_path is None:
            temp_dir = tempfile.mkdtemp()
            base_name = os.path.splitext(os.path.basename(self.path))[0] or "document"
            output_path = os.path.join(temp_dir, f"{base_name}.docx")

        converter = MarkdownToDocx(
            self.text, filename=os.path.splitext(os.path.basename(output_path))[0]
        )
        success = converter.convert(output_path, **options)
        if not success:
            raise RuntimeError("Failed to convert markdown to DOCX")

        return self.__class__(output_path)

    def to_pandas(self):
        """
        Convert the file content to a pandas DataFrame if supported by the file handler.

        Returns:
            pandas.DataFrame: The data from the file as a DataFrame

        Raises:
            AttributeError: If the file type's handler doesn't support pandas conversion
        """
        handler = FileMethods.get_handler(self.suffix)
        if handler and hasattr(handler, "to_pandas"):
            return handler(self.path).to_pandas()
        raise AttributeError(
            f"Converting {self.suffix} files to pandas DataFrame is not supported"
        )

    def is_image(self) -> bool:
        """
        Check if the file is an image by examining its MIME type.

        Returns:
            bool: True if the file is an image, False otherwise.

        Examples:
            >>> fs = FileStore.example("png")
            >>> fs.is_image()
            True
            >>> fs = FileStore.example("txt")
            >>> fs.is_image()
            False
        """
        # Check if the mime type starts with 'image/'
        return self.mime_type.startswith("image/")

    def is_video(self) -> bool:
        """
        Check if the file is a video by examining its MIME type.

        Returns:
            bool: True if the file is a video, False otherwise.

        Examples:
            >>> fs = FileStore.example("mp4")
            >>> fs.is_video()
            True
            >>> fs = FileStore.example("webm")
            >>> fs.is_video()
            True
            >>> fs = FileStore.example("txt")
            >>> fs.is_video()
            False
        """
        # Check if the mime type starts with 'video/'
        return self.mime_type.startswith("video/")

    def get_video_metadata(self) -> dict:
        """
        Get metadata about a video file such as duration, dimensions, codec, etc.
        Uses FFmpeg to extract the information if available.

        Returns:
            dict: A dictionary containing video metadata, or a dictionary with
                 error information if metadata extraction fails.

        Raises:
            ValueError: If the file is not a video.

        Example:
            >>> fs = FileStore.example("mp4")
            >>> metadata = fs.get_video_metadata()
            >>> isinstance(metadata, dict)
            True
        """
        if not self.is_video():
            raise ValueError("This file is not a video")

        # We'll try to use ffprobe (part of ffmpeg) to get metadata
        import subprocess
        import json

        try:
            # Run ffprobe to get video metadata in JSON format
            result = subprocess.run(
                [
                    "ffprobe",
                    "-v",
                    "quiet",
                    "-print_format",
                    "json",
                    "-show_format",
                    "-show_streams",
                    self.path,
                ],
                capture_output=True,
                text=True,
                check=True,
            )

            # Parse the JSON output
            metadata = json.loads(result.stdout)

            # Extract some common useful fields into a more user-friendly format
            simplified = {
                "format": metadata.get("format", {}).get("format_name", "unknown"),
                "duration_seconds": float(
                    metadata.get("format", {}).get("duration", 0)
                ),
                "size_bytes": int(metadata.get("format", {}).get("size", 0)),
                "bit_rate": int(metadata.get("format", {}).get("bit_rate", 0)),
                "streams": len(metadata.get("streams", [])),
            }

            # Add video stream info if available
            video_streams = [
                s for s in metadata.get("streams", []) if s.get("codec_type") == "video"
            ]
            if video_streams:
                video = video_streams[0]  # Get the first video stream
                simplified["video"] = {
                    "codec": video.get("codec_name", "unknown"),
                    "width": video.get("width", 0),
                    "height": video.get("height", 0),
                    "frame_rate": eval(
                        video.get("r_frame_rate", "0/1")
                    ),  # Convert "30/1" to 30.0
                    "pixel_format": video.get("pix_fmt", "unknown"),
                }

            # Add audio stream info if available
            audio_streams = [
                s for s in metadata.get("streams", []) if s.get("codec_type") == "audio"
            ]
            if audio_streams:
                audio = audio_streams[0]  # Get the first audio stream
                simplified["audio"] = {
                    "codec": audio.get("codec_name", "unknown"),
                    "channels": audio.get("channels", 0),
                    "sample_rate": audio.get("sample_rate", "unknown"),
                }

            # Return both the complete metadata and simplified version
            return {"simplified": simplified, "full": metadata}

        except (
            subprocess.SubprocessError,
            FileNotFoundError,
            json.JSONDecodeError,
        ) as e:
            # If ffprobe is not available or fails, return basic info
            return {
                "error": str(e),
                "format": self.suffix,
                "mime_type": self.mime_type,
                "size_bytes": self.size,
            }

    # Approx input-token cost of media when sent to an LLM. Video dominates a
    # per-minute token rate limit (Gemini bills ~295 tokens/sec of video+audio),
    # and an offloaded FileStore has no bytes, a bogus ``size`` and cannot run
    # ffprobe — so this is computed while content is still present and stamped
    # into ``external_locations`` at offload for the byte-less server to read.
    _VIDEO_TOKENS_PER_SECOND = 295
    # Fallback when ffprobe is unavailable: tokens-per-byte proxy derived from
    # _VIDEO_TOKENS_PER_SECOND at an assumed ~2 Mbps bitrate.
    _VIDEO_TOKENS_PER_BYTE_FALLBACK = 0.0012

    @staticmethod
    def _approx_image_tokens(width: int, height: int) -> int:
        """Approx Gemini image tokens: 258 per 768px tile, 258 for <=384px."""
        import math

        if width <= 0 or height <= 0:
            return 258
        if width <= 384 and height <= 384:
            return 258
        return math.ceil(width / 768) * math.ceil(height / 768) * 258

    def estimate_media_tokens(self) -> int:
        """Best-effort estimate of the input tokens this file costs an LLM.

        Must be called while the file still holds real content (e.g. just
        before offload); an offloaded FileStore has no bytes, a bogus ``size``
        and cannot run ffprobe, so the result is stamped into
        ``external_locations`` at offload for the server side to read.
        Model-agnostic. Returns 0 if nothing can be determined.
        """
        try:
            if self.is_video():
                dur = 0.0
                try:
                    meta = self.get_video_metadata()
                    dur = float(meta.get("simplified", {}).get("duration_seconds") or 0)
                except Exception:
                    dur = 0.0
                if dur > 0:
                    return int(dur * self._VIDEO_TOKENS_PER_SECOND)
                # ffprobe unavailable — fall back to a size-based proxy
                return int(self.size * self._VIDEO_TOKENS_PER_BYTE_FALLBACK)
            if self.is_image():
                try:
                    width, height = self.get_image_dimensions()
                    return int(self._approx_image_tokens(int(width), int(height)))
                except Exception:
                    return 1500
            # Non-media file: coarse size-based proxy
            return int(self.size * 0.25)
        except Exception:
            return 0

    def get_image_dimensions(self) -> tuple:
        """
        Get the dimensions (width, height) of an image file.

        Returns:
            tuple: A tuple containing the width and height of the image.

        Raises:
            ValueError: If the file is not an image or PIL is not installed.

        Examples:
            >>> fs = FileStore.example("png")  # doctest: +SKIP
            >>> width, height = fs.get_image_dimensions()  # doctest: +SKIP
            >>> isinstance(width, int) and isinstance(height, int)  # doctest: +SKIP
            True
        """
        if not self.is_image():
            raise ValueError("This file is not an image")

        try:
            from PIL import Image  # ty: ignore[unresolved-import]
        except ImportError as exc:
            from edsl.utilities.optional_packages import missing_package

            raise missing_package("Reading image dimensions", "pillow", exc) from exc

        with Image.open(self.path) as img:
            return img.size  # Returns (width, height)

    def _eval_repr_(self) -> str:
        """Return an eval-able string representation of the FileStore.

        This representation can be used with eval() to recreate the FileStore object.
        Used primarily for doctests and debugging.
        """
        class_name = self.__class__.__name__
        items = []

        # Include the most essential parameters for recreation
        if self._path:
            items.append(f"path={repr(self._path)}")
        if self.mime_type != "application/octet-stream":  # Only if not default
            items.append(f"mime_type={repr(self.mime_type)}")
        if self.binary:  # Only if True
            items.append(f"binary={self.binary}")
        if self.suffix:
            items.append(f"suffix={repr(self.suffix)}")
        if self.base64_string and self.base64_string != "offloaded":
            # Truncate very long base64 strings for readability
            b64_repr = repr(self.base64_string)
            if len(b64_repr) > 100:
                b64_repr = b64_repr[:47] + "..." + b64_repr[-47:]
            items.append(f"base64_string={b64_repr}")
        if self.external_locations:
            items.append(f"external_locations={repr(self.external_locations)}")
        if self.extracted_text:
            # Truncate long extracted text for readability
            text_repr = repr(self.extracted_text)
            if len(text_repr) > 100:
                text_repr = text_repr[:47] + "..." + text_repr[-47:]
            items.append(f"extracted_text={text_repr}")

        return f"{class_name}({', '.join(items)})"

    def _summary_repr(self, max_items: int = 500) -> str:
        """Generate a summary representation of the FileStore with Rich formatting.

        Returns:
            A Rich-formatted string showing key FileStore information.
        """
        from rich.console import Console
        from rich.text import Text
        import io
        from edsl.config import RICH_STYLES

        # Build the Rich text
        output = Text()
        class_name = self.__class__.__name__

        output.append(f"{class_name}(\n", style=RICH_STYLES["primary"])

        # File path
        if self._path:
            output.append("    path=", style=RICH_STYLES["default"])
            path_display = self._path
            if len(path_display) > 50:
                path_display = "..." + path_display[-47:]
            output.append(f'"{path_display}"', style=RICH_STYLES["key"])
            output.append(",\n", style=RICH_STYLES["default"])

        # File size (in human readable format)
        try:
            size_bytes = int(self.size)
            if size_bytes < 1024:
                size_str = f"{size_bytes} bytes"
            elif size_bytes < 1024 * 1024:
                size_str = f"{size_bytes / 1024:.1f} KB"
            elif size_bytes < 1024 * 1024 * 1024:
                size_str = f"{size_bytes / (1024 * 1024):.1f} MB"
            else:
                size_str = f"{size_bytes / (1024 * 1024 * 1024):.1f} GB"
            output.append("    size=", style=RICH_STYLES["default"])
            output.append(size_str, style=RICH_STYLES["secondary"])
            output.append(",\n", style=RICH_STYLES["default"])
        except (ValueError, TypeError):
            pass

        # MIME type
        output.append("    mime_type=", style=RICH_STYLES["default"])
        output.append(f'"{self.mime_type}"', style=RICH_STYLES["secondary"])
        output.append(",\n", style=RICH_STYLES["default"])

        # File extension
        output.append("    suffix=", style=RICH_STYLES["default"])
        output.append(f'"{self.suffix}"', style=RICH_STYLES["secondary"])

        # Binary flag
        if self.binary:
            output.append(",\n    binary=", style=RICH_STYLES["default"])
            output.append("True", style=RICH_STYLES["highlight"])

        # Extracted text availability
        if self.extracted_text:
            text_length = len(self.extracted_text)
            output.append(",\n    ", style=RICH_STYLES["default"])
            output.append(
                f"extracted_text_length={text_length}", style=RICH_STYLES["secondary"]
            )

        # External locations
        if self.external_locations:
            locations = list(self.external_locations.keys())
            output.append(",\n    external_locations=", style=RICH_STYLES["default"])
            output.append(f"{locations}", style=RICH_STYLES["key"])

        # Base64 status
        if self.base64_string == "offloaded":
            output.append(",\n    ", style=RICH_STYLES["default"])
            output.append("status=offloaded", style=RICH_STYLES["dim"])
        elif self.base64_string:
            b64_length = len(self.base64_string)
            output.append(",\n    ", style=RICH_STYLES["default"])
            output.append(f"base64_length={b64_length}", style=RICH_STYLES["dim"])

        output.append("\n)", style=RICH_STYLES["primary"])

        # Render to string
        string_io = io.StringIO()
        console = Console(file=string_io, force_terminal=True, width=120)
        console.print(output, end="")
        return string_io.getvalue()

    def __getattr__(self, name):
        """
        Delegate pandas DataFrame methods to the underlying DataFrame if this is a CSV file
        """
        # Special case for pickle protocol
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)

        # Check for _data directly in __dict__ to avoid recursion
        _data = self.__dict__.get("_data", None)
        if _data and _data.get("suffix") == "csv":
            df = self.to_pandas()
            if hasattr(df, name):
                return getattr(df, name)

        raise AttributeError(
            f"'{self.__class__.__name__}' object has no attribute '{name}'"
        )


if __name__ == "__main__":
    import doctest

    doctest.testmod()
