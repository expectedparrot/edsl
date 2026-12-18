"""Base class for all classes in the package.

This module provides the foundation for all classes in the EDSL framework, implementing core
functionality such as serialization, persistence, rich representation, and object comparison.
The Base class combines several mixins that provide different aspects of functionality:
    - RepresentationMixin: Handles object display and visualization
    - PersistenceMixin: Manages saving/loading objects and cloud operations
    - DiffMethodsMixin: Enables object comparison and differencing
    - HashingMixin: Provides consistent hashing and equality operations

Classes inheriting from Base get a rich set of capabilities "for free" including
JSON/YAML serialization, file persistence, pretty printing, and object comparison.
"""

from abc import ABC, abstractmethod, ABCMeta
import gzip
import json
import os
from typing import Any, Optional, Union, TYPE_CHECKING, Callable
from uuid import UUID
import difflib
from typing import Dict, Literal, List, Tuple
from collections import UserList
import inspect

from .. import logger
from .coop_accessor import CoopDescriptor, remember_coop_object


if TYPE_CHECKING:
    from ..coop.coop_objects import CoopObjects

VisibilityType = Literal["private", "public", "unlisted"]
RemoteJobStatus = Literal[
    "queued",
    "running",
    "completed",
    "failed",
    "cancelled",
    "cancelling",
    "partial_failed",
]


class BaseException(Exception):
    """Base exception class for all EDSL exceptions.

    This class extends the standard Python Exception class to provide more helpful error messages
    by including links to relevant documentation and example notebooks when available.

    Attributes:
        relevant_doc: URL to documentation explaining this type of exception
        relevant_notebook: Optional URL to a notebook with usage examples
    """

    relevant_doc = "https://docs.expectedparrot.com/"

    def __init__(self, message, *, show_docs=True, log_level="error"):
        """Initialize a new BaseException with formatted error message.

        Args:
            message: The primary error message
            show_docs: If True, append documentation links to the error message
            log_level: The logging level to use ("debug", "info", "warning", "error", "critical")
        """
        # Format main error message
        formatted_message = [message.strip()]

        # Add documentation links if requested
        if show_docs:
            if hasattr(self, "relevant_doc"):
                formatted_message.append(
                    f"\nFor more information, see:\n{self.relevant_doc}"
                )
            if hasattr(self, "relevant_notebook"):
                formatted_message.append(
                    f"\nFor a usage example, see:\n{self.relevant_notebook}"
                )

        # Join with double newlines for clear separation
        final_message = "\n\n".join(formatted_message)
        super().__init__(final_message)

        # Log the exception
        if log_level == "debug":
            logger.debug(f"{self.__class__.__name__}: {message}")
        elif log_level == "info":
            logger.info(f"{self.__class__.__name__}: {message}")
        elif log_level == "warning":
            logger.warning(f"{self.__class__.__name__}: {message}")
        elif log_level == "error":
            logger.error(f"{self.__class__.__name__}: {message}")
        elif log_level == "critical":
            logger.critical(f"{self.__class__.__name__}: {message}")
        # Default to error if an invalid log level is provided


class DisplayJSON:
    """Display a dictionary as JSON."""

    def __init__(self, input_dict: dict):
        self.text = json.dumps(input_dict, indent=4)

    def __repr__(self):
        return self.text


class DisplayYAML:
    """Display a dictionary as YAML."""

    def __init__(self, input_dict: dict):
        import yaml

        self.text = yaml.dump(input_dict)

    def __repr__(self):
        return self.text


class PersistenceMixin:
    """Mixin for saving and loading objects to and from files.

    This mixin provides methods for serializing objects to various formats (JSON, YAML),
    saving to and loading from files, and interacting with cloud storage. It enables
    persistence operations like duplicating objects and uploading/downloading from the
    EDSL cooperative platform.
    """

    coop = CoopDescriptor()

    def duplicate(self, add_edsl_version=False):
        """Create and return a deep copy of the object.

        Args:
            add_edsl_version: Whether to include EDSL version information in the duplicated object

        Returns:
            A new instance of the same class with identical properties
        """
        return self.from_dict(self.to_dict(add_edsl_version=False))

    def push(
        self,
        description: Optional[str] = None,
        alias: Optional[str] = None,
        visibility: Optional[str] = "private",
        expected_parrot_url: Optional[str] = None,
        force: bool = False,
        git_repo: bool = False,
    ) -> "Scenario":
        """
        Upload this object to Coop (signed GCS URL + confirm).

        Args:
            description: Optional text description of the object
            alias: Optional human-readable identifier for the object
            visibility: Access level setting ("private", "unlisted", or "public")
            expected_parrot_url: Optional custom URL for the coop service
            force: If True, patch existing object instead of creating new one when alias conflicts occur.
            git_repo: True for an ``.ep`` package: Coop then returns its git repo's
                ``git_remote_url``, creating the repo the first time.

        Returns:
            Scenario: Coop metadata (uuid, url, alias, …) wrapped in a ``Scenario`` for
            Rich table display in terminals and notebooks; use ``response['uuid']`` or
            ``response.to_dict()`` as needed.

        Example:
            >>> from edsl.surveys import Survey
            >>> survey = Survey(...)
            >>> response = survey.push()
            >>> _ = response["uuid"]
        """
        from edsl.coop import Coop

        c = Coop(url=expected_parrot_url)
        result = c.push(self, description, alias, visibility, force, git_repo=git_repo)
        remember_coop_object(self, result.get("uuid"), expected_parrot_url)
        return result

    def to_yaml(self, add_edsl_version=False, filename: str = None) -> Union[str, None]:
        """Convert the object to YAML format.

        Serializes the object to YAML format and optionally writes it to a file.

        Args:
            add_edsl_version: Whether to include EDSL version information
            filename: If provided, write the YAML to this file path

        Returns:
            str: The YAML string representation if no filename is provided
            None: If written to file
        """
        import yaml

        output = yaml.dump(self.to_dict(add_edsl_version=add_edsl_version))
        if not filename:
            return output

        with open(filename, "w") as f:
            f.write(output)

    @classmethod
    def from_yaml(cls, yaml_str: Optional[str] = None, filename: Optional[str] = None):
        """Create an instance from YAML data.

        Deserializes a YAML string or file into a new instance of the class.

        Args:
            yaml_str: YAML string containing object data
            filename: Path to a YAML file containing object data

        Returns:
            A new instance of the class populated with the deserialized data

        Raises:
            BaseValueError: If neither yaml_str nor filename is provided
        """
        if yaml_str is None and filename is not None:
            with open(filename, "r") as f:
                yaml_str = f.read()
                return cls.from_yaml(yaml_str=yaml_str)
        elif yaml_str and filename is None:
            import yaml

            d = yaml.load(yaml_str, Loader=yaml.FullLoader)
            return cls.from_dict(d)
        else:
            from edsl.base.exceptions import BaseValueError

            raise BaseValueError("Either yaml_str or filename must be provided.")

    def create_download_link(self):
        """Generate a downloadable link for this object.

        Creates a temporary file containing the serialized object and generates
        a download link that can be shared with others.

        Returns:
            str: A URL that can be used to download the object
        """
        from tempfile import NamedTemporaryFile
        from edsl.scenarios import FileStore

        with NamedTemporaryFile(suffix=".json.gz") as f:
            self.save(f.name)
            print(f.name)
            fs = FileStore(path=f.name)
        return fs.create_link()

    @classmethod
    def old_pull(
        cls,
        url_or_uuid: Optional[Union[str, UUID]] = None,
    ):
        """Pull the object from coop.

        Args:
            url_or_uuid: Either a UUID string or a URL pointing to the object
        """
        from edsl.coop import Coop
        from edsl.coop import ObjectRegistry
        from edsl.jobs import Jobs

        coop = Coop()

        if issubclass(cls, Jobs):
            job_status = coop.remote_inference_get(
                job_uuid=str(url_or_uuid), include_json_string=True
            )
            job_dict = json.loads(job_status.get("job_json_string"))
            return cls.from_dict(job_dict)

        object_type = ObjectRegistry.get_object_type_by_edsl_class(cls)

        return coop.get(url_or_uuid, expected_object_type=object_type)

    @classmethod
    def pull(
        cls,
        url_or_uuid: Optional[Union[str, UUID]] = None,
        expected_parrot_url: Optional[str] = None,
    ) -> dict:
        """
        Get a signed URL for directly downloading an object from Google Cloud Storage.

        This method provides a more efficient way to download objects compared to the old pull() method,
        especially for large files, by generating a direct signed URL to the storage bucket.

        Args:
            url_or_uuid (Union[str, UUID], optional): Identifier for the object to retrieve.
                Can be one of:
                - UUID string (e.g., "123e4567-e89b-12d3-a456-426614174000")
                - Full URL (e.g., "https://expectedparrot.com/content/123e4567...")
                - Alias URL (e.g., "https://expectedparrot.com/content/username/my-survey")
                - Shorthand alias (e.g., "username/my-survey")
            expected_parrot_url (str, optional): Optional custom URL for the coop service

        Returns:
            dict: A response containing the signed_url for direct download

        Example:
            >>> response = SurveyClass.pull("123e4567-e89b-12d3-a456-426614174000")
            >>> response = SurveyClass.pull("https://expectedparrot.com/content/username/my-survey")
            >>> response = SurveyClass.pull("username/my-survey")
            >>> print(f"Download URL: {response['signed_url']}")
            >>> # Use the signed_url to download the object directly
        """
        from edsl.coop import Coop
        from edsl.coop import ObjectRegistry
        from edsl.jobs import Jobs
        from edsl.config import CONFIG

        # Convert shorthand syntax to full URL if needed
        if isinstance(url_or_uuid, str) and not url_or_uuid.startswith(
            ("http://", "https://")
        ):
            # Check if it looks like a UUID (basic check for UUID format)
            is_uuid = len(url_or_uuid) == 36 and url_or_uuid.count("-") == 4
            if not is_uuid and "/" in url_or_uuid:
                # Looks like shorthand format "username/alias"
                url_or_uuid = f"{CONFIG.EXPECTED_PARROT_URL}/content/{url_or_uuid}"

        coop = Coop(url=expected_parrot_url)

        if issubclass(cls, Jobs):
            job_data = coop.new_remote_inference_get(
                str(url_or_uuid), include_json_string=True
            )
            job_dict = json.loads(job_data.get("job_json_string"))
            return cls.from_dict(job_dict)

        object_type = ObjectRegistry.get_object_type_by_edsl_class(cls)

        return coop.pull(url_or_uuid, object_type)

    @classmethod
    def list(
        cls,
        visibility: Union[VisibilityType, List[VisibilityType], None] = None,
        job_status: Union[RemoteJobStatus, List[RemoteJobStatus], None] = None,
        search_query: Union[str, None] = None,
        page: int = 1,
        page_size: int = 10,
        sort_ascending: bool = False,
    ) -> "CoopObjects":
        """List objects from coop.

        Notes:
        - The visibility parameter is not supported for remote inference jobs.
        - The job_status parameter is not supported for objects.
        - search_query only works with the description field.
        - If sort_ascending is False, then the most recently created objects are returned first.
        """
        from edsl.coop import Coop
        from edsl.coop import ObjectRegistry
        from edsl.jobs import Jobs

        coop = Coop()
        if issubclass(cls, Jobs):
            if visibility is not None:
                from edsl.base.exceptions import BaseValueError

                raise BaseValueError(
                    "The visibility parameter is not supported for remote inference jobs."
                )
            return coop.remote_inference_list(
                job_status,
                search_query,
                page,
                page_size,
                sort_ascending,
            )

        if job_status is not None:
            from edsl.base.exceptions import BaseValueError

            raise BaseValueError(
                "The job_status parameter is not supported for objects."
            )

        object_type = ObjectRegistry.get_object_type_by_edsl_class(cls)

        return coop.list(
            object_type,
            visibility,
            search_query,
            page,
            page_size,
            sort_ascending,
        )

    @classmethod
    def delete(cls, url_or_uuid: Union[str, UUID]) -> None:
        """Delete the object from coop."""
        from edsl.coop import Coop

        coop = Coop()

        return coop.delete(url_or_uuid)

    @classmethod
    def patch_cls(
        cls,
        url_or_uuid: Union[str, UUID],
        description: Optional[str] = None,
        value: Optional[Any] = None,
        visibility: Optional[str] = None,
    ):
        """
        Patch an uploaded object's attributes (class method version).
        - `description` changes the description of the object on Coop
        - `value` changes the value of the object on Coop. **has to be an EDSL object**
        - `visibility` changes the visibility of the object on Coop
        """
        from edsl.coop import Coop

        coop = Coop()

        return coop.patch(
            url_or_uuid=url_or_uuid,
            description=description,
            value=value,
            visibility=visibility,
        )

    class ClassOrInstanceMethod:
        """Descriptor that allows a method to be called as both a class method and an instance method."""

        def __init__(self, func):
            self.func = func

        def __get__(self, obj, objtype=None):
            if obj is None:
                # Called as a class method
                def wrapper(*args, **kwargs):
                    return self.func(objtype, *args, **kwargs)

                return wrapper
            else:
                # Called as an instance method
                def wrapper(*args, **kwargs):
                    return self.func(obj, *args, **kwargs)

                return wrapper

    @ClassOrInstanceMethod
    def patch(
        self_or_cls,
        url_or_uuid: Union[str, UUID],
        description: Optional[str] = None,
        value: Optional[Any] = None,
        visibility: Optional[str] = None,
    ):
        """
        Patch an uploaded object's attributes.

        When called as a class method:
        - Requires explicit `value` parameter

        When called as an instance method:
        - Uses the instance itself as the `value` parameter

        Parameters:
        - `id_or_url`: ID or URL of the object to patch
        - `description`: changes the description of the object on Coop
        - `value`: changes the value of the object on Coop (required for class method)
        - `visibility`: changes the visibility of the object on Coop
        """

        # Check if this is being called as a class method
        if isinstance(self_or_cls, type):
            # This is a class method call
            cls = self_or_cls
            return cls.patch_cls(
                url_or_uuid=url_or_uuid,
                description=description,
                value=value,
                visibility=visibility,
            )
        else:
            # This is an instance method call
            instance = self_or_cls
            cls_type = instance.__class__

            # Use the instance as the value if not explicitly provided
            if value is None:
                value = instance
            else:
                pass

            return cls_type.patch_cls(
                url_or_uuid=url_or_uuid,
                description=description,
                value=value,
                visibility=visibility,
            )

    @classmethod
    def get_metadata(cls, url_or_uuid: Union[str, UUID]) -> dict:
        """Get an object's metadata from Coop without downloading its content.

        Args:
            url_or_uuid: The UUID or URL of the object on Coop.

        Returns:
            dict: Metadata including uuid, object_type, description, visibility, url, etc.

        Raises:
            NotImplementedError: If called on Jobs.
        """
        from edsl.coop import Coop
        from edsl.jobs import Jobs

        if issubclass(cls, Jobs):
            raise NotImplementedError(
                "get_metadata is not supported for Jobs. Use remote_inference_get instead."
            )

        return Coop().get_metadata(url_or_uuid)

    @classmethod
    def patch_metadata(
        cls,
        url_or_uuid: Union[str, UUID],
        description: Optional[str] = None,
        alias: Optional[str] = None,
        visibility: Optional[str] = None,
    ) -> dict:
        """Update an object's metadata (description, alias, visibility) without changing its content.

        Args:
            url_or_uuid: The UUID or URL of the object on Coop.
            description: New description for the object.
            alias: New alias for the object.
            visibility: New visibility setting ("private", "public", "unlisted").

        Raises:
            NotImplementedError: If called on Jobs (use remote_inference methods instead).
        """
        from edsl.coop import Coop
        from edsl.jobs import Jobs

        if issubclass(cls, Jobs):
            raise NotImplementedError(
                "patch_metadata is not supported for Jobs. Use remote inference methods instead."
            )

        return Coop().patch_metadata(
            url_or_uuid=url_or_uuid,
            description=description,
            alias=alias,
            visibility=visibility,
        )

    @classmethod
    def get_shared_users(cls, url_or_uuid: Union[str, UUID]) -> dict:
        """List all users an object is currently shared with.

        Args:
            url_or_uuid: The UUID or URL of the object on Coop.

        Returns:
            dict: A dict with "shared_with" and "unregistered_shared_with" lists.

        Raises:
            NotImplementedError: If called on Jobs.
        """
        from edsl.coop import Coop
        from edsl.jobs import Jobs

        if issubclass(cls, Jobs):
            raise NotImplementedError(
                "get_shared_users is not supported for Jobs."
            )

        return Coop().get_object_shared_users(url_or_uuid)

    @classmethod
    def share(
        cls,
        url_or_uuid: Union[str, UUID],
        username_or_email: str,
        role: str = "viewer",
    ) -> dict:
        """Share an object with another Expected Parrot user.

        Args:
            url_or_uuid: The UUID or URL of the object on Coop.
            username_or_email: The username or email of the recipient.
            role: viewer, commenter or editor (or view, comment, edit).

        Returns:
            dict: Confirmation with "message", "username", and "email" keys.

        Raises:
            NotImplementedError: If called on Jobs.
        """
        from edsl.coop import Coop
        from edsl.jobs import Jobs

        if issubclass(cls, Jobs):
            raise NotImplementedError(
                "share is not supported for Jobs."
            )

        return Coop().share_object(url_or_uuid, username_or_email, role)

    @classmethod
    def unshare(cls, url_or_uuid: Union[str, UUID], username_or_email: str) -> dict:
        """Remove a user's access to an object.

        Args:
            url_or_uuid: The UUID or URL of the object on Coop.
            username_or_email: The username or email of the user to remove.

        Returns:
            dict: Confirmation message.

        Raises:
            NotImplementedError: If called on Jobs.
        """
        from edsl.coop import Coop
        from edsl.jobs import Jobs

        if issubclass(cls, Jobs):
            raise NotImplementedError(
                "unshare is not supported for Jobs."
            )

        return Coop().unshare_object(url_or_uuid, username_or_email)

    @classmethod
    def search(cls, query):
        """Search for objects on coop."""
        from edsl.coop import Coop

        c = Coop()
        return c.search(cls, query)

    def clipboard(self):
        """Copy this object's representation to the system clipboard.

        This method first checks if the object has a custom clipboard_data() method.
        If it does, it uses that method's output. Otherwise, it serializes the object
        to a dictionary (without version info) and copies it to the system clipboard as JSON text.

        Returns:
            None, but prints a confirmation message
        """
        import subprocess
        import json
        import platform

        # Check if the object has a custom clipboard_data method
        if hasattr(self, "clipboard_data") and callable(
            getattr(self, "clipboard_data")
        ):
            clipboard_text = self.clipboard_data()
        else:
            # Default behavior: use to_dict and convert to JSON
            obj_dict = self.to_dict(add_edsl_version=False)
            clipboard_text = json.dumps(obj_dict, indent=2)

        # Determine the clipboard command based on the operating system
        system = platform.system()

        try:
            if system == "Darwin":  # macOS
                process = subprocess.Popen(["pbcopy"], stdin=subprocess.PIPE)
                process.communicate(clipboard_text.encode("utf-8"))
            elif system == "Linux":
                process = subprocess.Popen(
                    ["xclip", "-selection", "clipboard"], stdin=subprocess.PIPE
                )
                process.communicate(clipboard_text.encode("utf-8"))
            elif system == "Windows":
                process = subprocess.Popen(["clip"], stdin=subprocess.PIPE, shell=True)
                process.communicate(clipboard_text.encode("utf-8"))
            else:
                print(f"Clipboard not supported on {system}")
                return

            print("Object data copied to clipboard")
        except FileNotFoundError:
            print(
                "Clipboard command not found. Please install pbcopy (macOS), xclip (Linux), or use Windows."
            )
        except Exception as e:
            print(f"Failed to copy to clipboard: {e}")

    def save(
        self,
        filename: Optional[str] = None,
        compress: Optional[bool] = None,
        **kwargs,
    ):
        """Save the object, choosing the format from the filename.

        Objects with a Git-backed ``git`` accessor use the ``.ep`` package
        format by default. An explicit ``.json`` or ``.json.gz`` filename, or
        an explicit ``compress`` value, retains the legacy JSON behavior.
        Other :class:`Base` subclasses continue to use JSON.

        Use :meth:`save_json` when JSON persistence is required regardless of
        the object type.
        """
        filename_text = os.fspath(filename) if filename is not None else None
        has_git_accessor = hasattr(type(self), "git")
        json_requested = compress is not None or (
            filename_text is not None
            and (filename_text.endswith(".json") or filename_text.endswith(".json.gz"))
        )

        if has_git_accessor and not json_requested:
            return self.git.save(filename, **kwargs)
        if kwargs:
            unexpected = ", ".join(sorted(kwargs))
            raise TypeError(
                f"Unexpected keyword argument(s) for JSON save: {unexpected}"
            )
        json_compress = compress
        if json_compress is None:
            json_compress = not (
                filename_text is not None and filename_text.endswith(".json")
            )
        return self.save_json(filename, compress=json_compress)

    def save_json(self, filename: Optional[str] = None, compress: bool = True):
        """Save the object to legacy JSON with optional compression.

        Serializes the object to JSON and writes it to the specified file.
        By default, the file will be compressed using gzip. File extensions
        are handled automatically.

        Args:
            filename: Path where the file should be saved
            compress: If True, compress the file using gzip (default: True)

        Returns:
            None

        Examples:
            >>> obj.save("my_object.json.gz")  # Compressed
            >>> obj.save("my_object.json", compress=False)  # Uncompressed
        """

        if filename is None:
            filename = f"{self.__class__.__name__}_{str(hash(self))}.json"
        filename = os.fspath(filename)

        logger.debug(f"Saving {self.__class__.__name__} to file: {filename}")

        if filename.endswith("json.gz"):
            filename = filename[:-8]
        if filename.endswith("json"):
            filename = filename[:-5]

        try:
            if compress:
                full_file_name = filename + ".json.gz"
                with gzip.open(full_file_name, "wb") as f:
                    f.write(json.dumps(self.to_dict()).encode("utf-8"))
            else:
                full_file_name = filename + ".json"
                with open(filename + ".json", "w") as f:
                    f.write(json.dumps(self.to_dict()))

            logger.info(
                f"Successfully saved {self.__class__.__name__} to {full_file_name}"
            )
            print("Saved to", full_file_name)
        except Exception as e:
            logger.error(
                f"Failed to save {self.__class__.__name__} to {filename}: {str(e)}"
            )
            raise

    @staticmethod
    def open_compressed_file(filename):
        """Read and parse a compressed JSON file.

        Args:
            filename: Path to a gzipped JSON file

        Returns:
            dict: The parsed JSON content
        """
        with gzip.open(filename, "rb") as f:
            file_contents = f.read()
            file_contents_decoded = file_contents.decode("utf-8")
            d = json.loads(file_contents_decoded)
        return d

    @staticmethod
    def open_regular_file(filename):
        """Read and parse an uncompressed JSON file.

        Args:
            filename: Path to a JSON file

        Returns:
            dict: The parsed JSON content
        """
        with open(filename, "r") as f:
            d = json.loads(f.read())
        return d

    @classmethod
    def load(cls, filename):
        """Load an object, choosing the format from the filename.

        ``.ep`` packages are loaded through the class's Git accessor. For
        Git-backed classes an extensionless path prefers an existing ``.ep``
        package, then falls back to the legacy JSON filename lookup.
        """
        filename = os.fspath(filename)

        from edsl.base.git_package import ARCHIVE_PACKAGE_SUFFIX

        if hasattr(cls, "git"):
            if filename.endswith(ARCHIVE_PACKAGE_SUFFIX):
                return cls.git.load(filename)
            if not filename.endswith((".json", ".json.gz")):
                ep_path = filename + ARCHIVE_PACKAGE_SUFFIX
                if os.path.exists(ep_path):
                    return cls.git.load(ep_path)
        elif filename.endswith(ARCHIVE_PACKAGE_SUFFIX):
            raise ValueError(
                f"{filename!r} is an EDSL git package but {cls.__name__} has no "
                f"git accessor; it cannot be loaded with .load()."
            )

        return cls.load_json(filename)

    @classmethod
    def load_json(cls, filename):
        """Load an object from legacy JSON (compressed or uncompressed).

        This method deserializes an object from a file, automatically detecting
        whether the file is compressed with gzip or not.

        Args:
            filename: Path to the file to load

        Returns:
            An instance of the class populated with data from the file

        Raises:
            Various exceptions may be raised if the file doesn't exist or contains invalid data
        """
        filename = os.fspath(filename)
        logger.debug(f"Loading {cls.__name__} from JSON file: {filename}")

        try:
            if filename.endswith("json.gz"):
                d = cls.open_compressed_file(filename)
                logger.debug(f"Loaded compressed file {filename}")
            elif filename.endswith("json"):
                d = cls.open_regular_file(filename)
                logger.debug(f"Loaded regular file {filename}")
            else:
                try:
                    logger.debug(
                        f"Attempting to load as compressed file: {filename}.json.gz"
                    )
                    d = cls.open_compressed_file(filename + ".json.gz")
                except Exception as e:
                    logger.debug(
                        f"Failed to load as compressed file, trying regular: {e}"
                    )
                    d = cls.open_regular_file(filename + ".json")
                # finally:
                #    raise ValueError("File must be a json or json.gz file")

            logger.info(f"Successfully loaded {cls.__name__} from {filename}")
            return cls.from_dict(d)
        except Exception as e:
            logger.error(f"Failed to load {cls.__name__} from {filename}: {str(e)}")
            raise


class RegisterSubclassesMeta(ABCMeta):
    """Metaclass for automatically registering all subclasses.

    This metaclass maintains a registry of all classes that inherit from Base,
    allowing for dynamic discovery of available classes and capabilities like
    automatic deserialization. When a new class is defined with Base as its
    parent, this metaclass automatically adds it to the registry.
    """

    _registry = {}

    def __init__(cls, name, bases, nmspc):
        """Register the class in the registry upon creation.

        Args:
            name: The name of the class being created
            bases: The base classes of the class being created
            nmspc: The namespace of the class being created
        """
        super(RegisterSubclassesMeta, cls).__init__(name, bases, nmspc)
        if cls.__name__ != "Base":
            RegisterSubclassesMeta._registry[cls.__name__] = cls

    @staticmethod
    def get_registry(exclude_classes: Optional[list] = None):
        """Get the registry of all registered subclasses.

        Args:
            exclude_classes: Optional list of class names to exclude from the result

        Returns:
            dict: A dictionary mapping class names to class objects
        """
        if exclude_classes is None:
            exclude_classes = []
        return {
            k: v
            for k, v in dict(RegisterSubclassesMeta._registry).items()
            if k not in exclude_classes
        }


class DiffMethodsMixin:
    """Mixin that adds the ability to compute differences between objects.

    This mixin provides operator overloads that enable convenient comparison and
    differencing between objects of the same class.
    """

    def __sub__(self, other):
        """Calculate the difference between this object and another.

        This overloads the subtraction operator (-) to provide an intuitive way
        to compare objects and find their differences.

        Args:
            other: Another object to compare against this one

        Returns:
            BaseDiff: An object representing the differences between the two objects
        """
        from edsl.base import BaseDiff

        return BaseDiff(self, other)


def is_iterable(obj):
    """Check if an object is iterable.

    Args:
        obj: The object to check

    Returns:
        bool: True if the object is iterable, False otherwise
    """
    try:
        iter(obj)
    except TypeError:
        return False
    return True


class RepresentationMixin:
    """Mixin that provides rich display and representation capabilities.

    This mixin enhances objects with methods for displaying their contents in various
    formats including JSON, HTML tables, and rich terminal output. It improves the
    user experience when working with EDSL objects in notebooks and terminals.
    """

    def json(self):
        """Get a parsed JSON representation of this object.

        Returns:
            dict: The object's data as a Python dictionary
        """
        return json.loads(json.dumps(self.to_dict(add_edsl_version=False)))

    def to_dataset(self):
        """Convert this object to a Dataset for advanced data operations.

        Returns:
            Dataset: A Dataset object containing this object's data
        """
        from edsl.dataset import Dataset

        return Dataset.from_edsl_object(self)

    def view(self):
        """Display an interactive visualization of this object.

        Returns:
            The result of the dataset's view method
        """
        return self.to_dataset().view()

    # def print(self, format="rich"):
    #     return self.to_dataset().table()

    def display_dict(self):
        """Create a flattened dictionary representation for display purposes.

        This method creates a flattened view of nested structures using colon notation
        in keys to represent hierarchy.

        Returns:
            dict: A flattened dictionary suitable for display
        """
        display_dict = {}
        d = self.to_dict(add_edsl_version=False)
        for key, value in d.items():
            if isinstance(value, dict):
                for k, v in value.items():
                    display_dict[f"{key}:{k}"] = v
            elif isinstance(value, list):
                for i, v in enumerate(value):
                    display_dict[f"{key}:{i}"] = v
            else:
                display_dict[key] = value
        return display_dict

    def info(self) -> list:
        """Return display sections as a list of (title, Dataset) pairs.

        Override this method to control what is shown in both terminal and
        Jupyter representations.  The base implementation converts
        ``display_dict()`` into a single Key/Value Dataset section.
        """
        from edsl.dataset import Dataset

        d = self.display_dict()
        ds = Dataset([{"Key": list(d.keys())}, {"Value": list(d.values())}])
        return [(self.__class__.__name__, ds)]

    def print(self, format="rich"):
        """Print a formatted table representation of this object.

        Args:
            format: The output format (currently only 'rich' is supported)

        Returns:
            None, but prints a formatted table to the console
        """
        from rich.table import Table
        from rich.console import Console

        table = Table(title=self.__class__.__name__)
        table.add_column("Key", style="bold")
        table.add_column("Value", style="bold")

        for key, value in self.display_dict().items():
            table.add_row(key, str(value))

        console = Console(record=True)
        console.print(table)

    def _mime_(self):
        """Marimo display protocol — returns an interactive table.

        Marimo checks for ``_mime_()`` before ``_repr_html_()``, so when
        running inside a Marimo notebook the object renders as a live,
        interactive pandas table (sortable, searchable, downloadable).
        """
        import marimo as mo

        return mo.ui.table(
            self.to_dataset().to_pandas(), selection=None, pagination=True
        )._mime_()

    def _repr_html_(self):
        """Generate an HTML representation for Jupyter notebooks.

        Returns:
            str: HTML representation of the object
        """
        from edsl.dataset.display.table_display import TableDisplay

        return TableDisplay.from_dataset(self.to_dataset())._repr_html_()

    def _store_info_line(self) -> str:
        """Return store metadata for legacy display hooks."""
        return ""

    def __repr__(self):
        """Return a string representation of the object.

        Uses traditional repr format when running doctests, otherwise uses
        rich-based display for better readability. In Jupyter notebooks,
        returns a minimal string since _repr_html_ handles the display.

        Returns:
            str: String representation of the object
        """
        import os

        if os.environ.get("EDSL_RUNNING_DOCTESTS") == "True":
            return self._eval_repr_()

        try:
            from IPython import get_ipython

            ipy = get_ipython()
            if ipy is not None and "IPKernelApp" in ipy.config:
                return f"{self.__class__.__name__}(...)"
        except (NameError, ImportError):
            pass

        # Use info() when overridden, else legacy _summary_repr()
        if type(self).info is not RepresentationMixin.info:
            parts = []
            for title, ds in self.info():
                parts.append(ds._summary_repr())
            result = "\n".join(parts)
        else:
            result = self._summary_repr()

        info = self._store_info_line()
        if info:
            result = result.rstrip() + "\n" + info
        return result

    def __str__(self):
        """Return the string representation of the object.

        Returns:
            str: String representation of the object
        """
        return self._eval_repr_()


class HashingMixin:
    """Mixin that provides consistent hashing and equality operations.

    This mixin implements __hash__ and __eq__ methods to enable using EDSL objects
    in sets and as dictionary keys. The hash is based on the object's serialized content,
    so two objects with identical content will be considered equal.
    """

    def __hash__(self) -> int:
        """Generate a hash value for this object based on its content.

        The hash is computed from the serialized dictionary representation of the object,
        excluding any version information.

        Returns:
            int: A hash value for the object
        """
        from edsl.utilities.utilities import dict_hash

        d = self.to_dict(add_edsl_version=False)
        if "name" in d:
            d.pop("name")

        return dict_hash(d)

    def get_hash(self) -> str:
        """Get a string hash representation of this object based on its content.

        Returns:
            str: A string representation of the hash value
        """
        return str(self.__hash__())

    def __eq__(self, other):
        """Compare this object with another for equality.

        Two objects are considered equal if they have the same hash value,
        which means they have identical content.

        Args:
            other: Another object to compare with this one

        Returns:
            bool: True if the objects are equal, False otherwise
        """
        return hash(self) == hash(other)


class Base(
    RepresentationMixin,
    PersistenceMixin,
    DiffMethodsMixin,
    HashingMixin,
    ABC,
    metaclass=RegisterSubclassesMeta,
):
    """Base class for all classes in the EDSL package.

    This abstract base class combines several mixins to provide a rich set of functionality
    to all EDSL objects. It defines the core interface that all EDSL objects must implement,
    including serialization, deserialization, and code generation.

    All EDSL classes should inherit from this class to ensure consistent behavior
    and capabilities across the framework.
    """

    def get_uuid(self) -> str:
        """
        Get the UUID of this object from the Expected Parrot cloud service based on its hash.

        This method calculates the hash of the object and queries the cloud service
        to find if there's an uploaded version with the same content. If found,
        it returns the UUID of that object.

        Returns:
            str: The UUID of the object in the cloud service if found

        Raises:
            CoopServerResponseError: If the object is not found or there's an error
                                   communicating with the server
        """
        from edsl.coop import Coop

        # Calculate the hash of the object
        object_hash = self.get_hash()

        # Query the cloud service to get the UUID based on the hash
        coop = Coop()
        return coop.get_uuid_from_hash(object_hash)

    def apply_command(self, command_name, kwargs):
        if hasattr(self, command_name):
            method = getattr(self, command_name)
            result = method(**kwargs)
            # If method returns None (like append, shorten), return self
            # If method returns an object (like to_A, to_B), return that object
            return result if result is not None else self
        else:
            raise ValueError(
                f"Command method {command_name} not found on {type(self).__name__}"
            )

    @property
    def polly_commands(self):
        """Auto-generate commands list from methods decorated with @polly_command"""
        commands = []
        # Use dir() and getattr to avoid recursion issues with inspect.getmembers
        for name in dir(self):
            if not name.startswith("_"):  # Skip private methods
                try:
                    attr = getattr(self, name)
                    if callable(attr) and hasattr(attr, "_is_polly_command"):
                        # Get method signature to extract kwargs
                        sig = inspect.signature(attr)
                        kwargs = {}
                        for param_name, param in sig.parameters.items():
                            if param_name != "self":  # Skip 'self' parameter
                                # Use default value if available, otherwise use a placeholder
                                if param.default != inspect.Parameter.empty:
                                    kwargs[param_name] = param.default
                                else:
                                    # Create a placeholder based on type hint if available
                                    if param.annotation != inspect.Parameter.empty:
                                        if param.annotation == int:
                                            kwargs[param_name] = 1
                                        elif param.annotation == str:
                                            kwargs[param_name] = ""
                                        else:
                                            kwargs[param_name] = None
                                    else:
                                        kwargs[param_name] = None

                        commands.append({"command_name": name, "kwargs": kwargs})
                except:
                    # Skip any attributes that cause issues during introspection
                    continue
        return commands

    def keys(self):
        """Get the key names in the object's dictionary representation.

        This method returns all the keys in the serialized form of the object,
        excluding metadata keys like version information.

        Returns:
            list: A list of key names
        """
        _keys = list(self.to_dict().keys())
        if "edsl_version" in _keys:
            _keys.remove("edsl_version")
        if "edsl_class_name" in _keys:
            _keys.remove("edsl_class_name")
        return _keys

    def values(self):
        """Get the values in the object's dictionary representation.

        Returns:
            set: A set containing all the values in the object
        """
        data = self.to_dict()
        keys = self.keys()
        return {data[key] for key in keys}

    @abstractmethod
    def example():
        """Create an example instance of this class.

        This method should be implemented by all subclasses to provide
        a convenient way to create example objects for testing and demonstration.

        Returns:
            An instance of the class with sample data
        """
        from edsl.base.exceptions import BaseNotImplementedError

        raise BaseNotImplementedError("This method is not implemented yet.")

    def json(self):
        """Get a formatted JSON representation of this object.

        Returns:
            DisplayJSON: A displayable JSON representation
        """
        return DisplayJSON(self.to_dict(add_edsl_version=False))

    def yaml(self):
        """Get a formatted YAML representation of this object.

        Returns:
            DisplayYAML: A displayable YAML representation
        """
        return DisplayYAML(self.to_dict(add_edsl_version=False))

    @abstractmethod
    def to_dict():
        """Serialize this object to a dictionary.

        This method must be implemented by all subclasses to provide a
        standard way to serialize objects to dictionaries. The dictionary
        should contain all the data needed to reconstruct the object.

        Returns:
            dict: A dictionary representation of the object
        """
        from edsl.base.exceptions import BaseNotImplementedError

        raise BaseNotImplementedError("This method is not implemented yet.")

    def to_json(self):
        """Serialize this object to a JSON string.

        Returns:
            str: A JSON string representation of the object
        """
        return json.dumps(self.to_dict())

    def comment(
        self,
        comment: str,
        func: Optional[Callable] = None,
        log_format: Optional[str] = None,
    ):
        """Comment on this object.

        Args:
            comment: The comment to print
            func: The function to use to print the comment
            log_format: The format to use to print the comment
        """
        if func is None:
            func = print
        if log_format is None:
            log_format = "{comment}"
        comment = log_format.format(comment=comment)
        func(comment)
        return self

    @classmethod
    @abstractmethod
    def from_dict(cls, d: dict):
        """Create an instance from a dictionary.

        This class method must be implemented by all subclasses to provide a
        standard way to deserialize objects from dictionaries.

        Returns:
            An instance of the class populated with data from the dictionary
        """
        from edsl.base.exceptions import BaseNotImplementedError

        raise BaseNotImplementedError("This method is not implemented yet.")

    @abstractmethod
    def code():
        """Generate Python code that recreates this object.

        This method must be implemented by all subclasses to provide a way to
        generate executable Python code that can recreate the object.

        Returns:
            str: Python code that, when executed, creates an equivalent object
        """
        from edsl.base.exceptions import BaseNotImplementedError

        raise BaseNotImplementedError("This method is not implemented yet.")

    @abstractmethod
    def _eval_repr_(self) -> str:
        """Return an eval-able string representation of the object.

        This method must be implemented by all subclasses to provide a
        representation that can be used with eval() to recreate the object.
        Used primarily for doctests and debugging.

        Returns:
            str: An eval-able string representation of the object
        """
        from edsl.base.exceptions import BaseNotImplementedError

        raise BaseNotImplementedError("This method is not implemented yet.")

    @abstractmethod
    def _summary_repr(self) -> str:
        """Generate a summary representation of the object with Rich formatting.

        This method must be implemented by all subclasses to provide a
        human-readable summary representation suitable for display in terminals
        and notebooks. Should use Rich formatting for better readability.

        Returns:
            str: A formatted summary representation of the object
        """
        from edsl.base.exceptions import BaseNotImplementedError

        raise BaseNotImplementedError("This method is not implemented yet.")

    def show_methods(self, show_docstrings=True):
        """Display all public methods available on this object.

        This utility method helps explore the capabilities of an object by listing
        all its public methods and optionally their documentation.

        Args:
            show_docstrings: If True, print method names with docstrings;
                            if False, return the list of method names

        Returns:
            None or list: If show_docstrings is True, prints methods and returns None.
                         If show_docstrings is False, returns a list of method names.
        """
        public_methods_with_docstrings = [
            (method, getattr(self, method).__doc__)
            for method in dir(self)
            if callable(getattr(self, method)) and not method.startswith("_")
        ]
        if show_docstrings:
            for method, documentation in public_methods_with_docstrings:
                print(f"{method}: {documentation}")
        else:
            return [x[0] for x in public_methods_with_docstrings]

    def get_description(self) -> str:
        """Get the description of this object."""
        print("Getting description...")
        from ..questions import QuestionFreeText

        if self.__class__.__name__ == "Survey":
            content = "This is a survey with the following questions: " + ", ".join(
                [q.question_text for q in self.questions]
            )
        else:
            content = str(self.to_dict())

        q = QuestionFreeText(
            question_text=f"Write a one sentence description of this (less than 200 characters): {content}?",
            question_name="description",
        )
        results = q.run()
        return results.select("description").first()



class BaseDiffCollection(UserList):
    """A collection of difference objects that can be applied in sequence.

    This class represents a series of differences between objects that can be
    applied sequentially to transform one object into another through several steps.
    """

    def __init__(self, diffs=None):
        """Initialize a new BaseDiffCollection.

        Args:
            diffs: Optional list of BaseDiff objects to include in the collection
        """
        if diffs is None:
            diffs = []
        super().__init__(diffs)

    def apply(self, obj: Any):
        """Apply all diffs in the collection to an object in sequence.

        Args:
            obj: The object to transform

        Returns:
            The transformed object after applying all diffs
        """
        for diff in self:
            obj = diff.apply(obj)
        return obj

    def add_diff(self, diff) -> "BaseDiffCollection":
        """Add a new diff to the collection.

        Args:
            diff: The BaseDiff object to add

        Returns:
            BaseDiffCollection: self, for method chaining
        """
        self.append(diff)
        return self


class DummyObject:
    """A simple class that can be used to wrap a dictionary for diffing purposes.

    This utility class is used internally to compare dictionaries by adapting them
    to the same interface as EDSL objects.
    """

    def __init__(self, object_dict):
        """Initialize a new DummyObject.

        Args:
            object_dict: A dictionary to wrap
        """
        self.object_dict = object_dict

    def to_dict(self):
        """Get the wrapped dictionary.

        Returns:
            dict: The wrapped dictionary
        """
        return self.object_dict


class BaseDiff:
    """Represents the differences between two EDSL objects.

    This class computes and stores the differences between two objects in terms of:
    - Added keys/values (present in obj2 but not in obj1)
    - Removed keys/values (present in obj1 but not in obj2)
    - Modified keys/values (present in both but with different values)

    The differences can be displayed for inspection or applied to transform objects.
    """

    def __init__(
        self, obj1: Any, obj2: Any, added=None, removed=None, modified=None, level=0
    ):
        """Initialize a new BaseDiff between two objects.

        Args:
            obj1: The first object (considered the "from" object)
            obj2: The second object (considered the "to" object)
            added: Optional pre-computed dict of added keys/values
            removed: Optional pre-computed dict of removed keys/values
            modified: Optional pre-computed dict of modified keys/values
            level: Nesting level for diff display formatting
        """
        self.level = level

        self.obj1 = obj1
        self.obj2 = obj2

        if "sort" in inspect.signature(obj1.to_dict).parameters:
            self._dict1 = obj1.to_dict(sort=True)
            self._dict2 = obj2.to_dict(sort=True)
        else:
            self._dict1 = obj1.to_dict()
            self._dict2 = obj2.to_dict()
        self._obj_class = type(obj1)

        self.added = added
        self.removed = removed
        self.modified = modified

    def __bool__(self):
        """Determine if there are any differences between the objects.

        Returns:
            bool: True if there are differences, False if objects are identical
        """
        return bool(self.added or self.removed or self.modified)

    @property
    def added(self):
        """Get keys and values present in obj2 but not in obj1.

        Returns:
            dict: Keys and values that were added
        """
        if self._added is None:
            self._added = self._find_added()
        return self._added

    def __add__(self, other):
        """Apply this diff to another object.

        This overloads the + operator to allow applying diffs with a natural syntax.

        Args:
            other: The object to apply the diff to

        Returns:
            The transformed object
        """
        return self.apply(other)

    @added.setter
    def added(self, value):
        """Set the added keys/values.

        Args:
            value: Dict of added keys/values or None to compute automatically
        """
        self._added = value if value is not None else self._find_added()

    @property
    def removed(self):
        """Get keys and values present in obj1 but not in obj2.

        Returns:
            dict: Keys and values that were removed
        """
        if self._removed is None:
            self._removed = self._find_removed()
        return self._removed

    @removed.setter
    def removed(self, value):
        """Set the removed keys/values.

        Args:
            value: Dict of removed keys/values or None to compute automatically
        """
        self._removed = value if value is not None else self._find_removed()

    @property
    def modified(self):
        """Get keys present in both objects but with different values.

        Returns:
            dict: Keys and their old/new values that were modified
        """
        if self._modified is None:
            self._modified = self._find_modified()
        return self._modified

    @modified.setter
    def modified(self, value):
        """Set the modified keys/values.

        Args:
            value: Dict of modified keys/values or None to compute automatically
        """
        self._modified = value if value is not None else self._find_modified()

    def _find_added(self) -> Dict[Any, Any]:
        """Find keys that exist in obj2 but not in obj1.

        Returns:
            dict: Keys and values that were added
        """
        return {k: self._dict2[k] for k in self._dict2 if k not in self._dict1}

    def _find_removed(self) -> Dict[Any, Any]:
        """Find keys that exist in obj1 but not in obj2.

        Returns:
            dict: Keys and values that were removed
        """
        return {k: self._dict1[k] for k in self._dict1 if k not in self._dict2}

    def _find_modified(self) -> Dict[Any, Tuple[Any, Any, str]]:
        """Find keys that exist in both objects but have different values.

        The difference calculation is type-aware and handles strings, dictionaries,
        and lists specially to provide more detailed difference information.

        Returns:
            dict: Keys mapped to tuples of (old_value, new_value, diff_details)
        """
        modified = {}
        for k in self._dict1:
            if k in self._dict2 and self._dict1[k] != self._dict2[k]:
                if isinstance(self._dict1[k], str) and isinstance(self._dict2[k], str):
                    diff = self._diff_strings(self._dict1[k], self._dict2[k])
                    modified[k] = (self._dict1[k], self._dict2[k], diff)
                elif isinstance(self._dict1[k], dict) and isinstance(
                    self._dict2[k], dict
                ):
                    diff = self._diff_dicts(self._dict1[k], self._dict2[k])
                    modified[k] = (self._dict1[k], self._dict2[k], diff)
                elif isinstance(self._dict1[k], list) and isinstance(
                    self._dict2[k], list
                ):
                    d1 = dict(zip(range(len(self._dict1[k])), self._dict1[k]))
                    d2 = dict(zip(range(len(self._dict2[k])), self._dict2[k]))
                    diff = BaseDiff(
                        DummyObject(d1), DummyObject(d2), level=self.level + 1
                    )
                    modified[k] = (self._dict1[k], self._dict2[k], diff)
                else:
                    modified[k] = (self._dict1[k], self._dict2[k], "")
        return modified

    @staticmethod
    def is_json(string_that_could_be_json: str) -> bool:
        """Check if a string is valid JSON.

        Args:
            string_that_could_be_json: The string to check

        Returns:
            bool: True if the string is valid JSON, False otherwise
        """
        try:
            json.loads(string_that_could_be_json)
            return True
        except json.JSONDecodeError:
            return False

    def _diff_dicts(self, dict1: Dict[str, Any], dict2: Dict[str, Any]) -> "BaseDiff":
        """Calculate the differences between two dictionaries.

        Args:
            dict1: The first dictionary
            dict2: The second dictionary

        Returns:
            BaseDiff: A difference object between the dictionaries
        """
        diff = BaseDiff(DummyObject(dict1), DummyObject(dict2), level=self.level + 1)
        return diff

    def _diff_strings(self, str1: str, str2: str) -> str:
        """Calculate the differences between two strings.

        If both strings are valid JSON, they are compared as dictionaries.
        Otherwise, they are compared line by line.

        Args:
            str1: The first string
            str2: The second string

        Returns:
            Union[BaseDiff, Iterable[str]]: A diff object or line-by-line differences
        """
        if self.is_json(str1) and self.is_json(str2):
            diff = self._diff_dicts(json.loads(str1), json.loads(str2))
            return diff
        diff = difflib.ndiff(str1.splitlines(), str2.splitlines())
        return diff

    def apply(self, obj: Any):
        """Apply this diff to transform an object.

        This method applies the computed differences to an object, adding new keys,
        removing deleted keys, and updating modified values.

        Args:
            obj: The object to transform

        Returns:
            The transformed object
        """
        new_obj_dict = obj.to_dict()
        for k, v in self.added.items():
            new_obj_dict[k] = v
        for k in self.removed.keys():
            del new_obj_dict[k]
        for k, (v1, v2, diff) in self.modified.items():
            new_obj_dict[k] = v2

        return obj.from_dict(new_obj_dict)

    def to_dict(self) -> Dict[str, Any]:
        """Serialize this difference object to a dictionary.

        Returns:
            dict: A dictionary representation of the differences
        """
        return {
            "added": self.added,
            "removed": self.removed,
            "modified": self.modified,
            "obj1": self._dict1,
            "obj2": self._dict2,
            "obj_class": self._obj_class.__name__,
            "level": self.level,
        }

    @classmethod
    def from_dict(cls, diff_dict: Dict[str, Any], obj1: Any, obj2: Any):
        """Create a BaseDiff from a dictionary representation.

        Args:
            diff_dict: Dictionary containing the difference data
            obj1: The first object
            obj2: The second object

        Returns:
            BaseDiff: A new difference object
        """
        return cls(
            obj1=obj1,
            obj2=obj2,
            added=diff_dict["added"],
            removed=diff_dict["removed"],
            modified=diff_dict["modified"],
            level=diff_dict["level"],
        )

    class Results(UserList):
        """Helper class for storing and formatting difference results.

        This class extends UserList to provide indentation and formatting
        capabilities when displaying differences.
        """

        def __init__(self, prepend=" ", level=0):
            """Initialize a new Results collection.

            Args:
                prepend: The string to use for indentation
                level: The nesting level
            """
            super().__init__()
            self.prepend = prepend
            self.level = level

        def append(self, item):
            """Add an item to the results with proper indentation.

            Args:
                item: The string to add
            """
            super().append(self.prepend * self.level + item)

    def __str__(self):
        """Generate a human-readable string representation of the differences.

        Returns:
            str: A formatted string showing the differences
        """
        prepend = " "
        result = self.Results(level=self.level, prepend="\t")
        if self.added:
            result.append("Added keys and values:")
            for k, v in self.added.items():
                result.append(prepend + f"  {k}: {v}")
        if self.removed:
            result.append("Removed keys and values:")
            for k, v in self.removed.items():
                result.append(f"  {k}: {v}")
        if self.modified:
            result.append("Modified keys and values:")
            for k, (v1, v2, diff) in self.modified.items():
                result.append(f"Key: {k}:")
                result.append(f"    Old value: {v1}")
                result.append(f"    New value: {v2}")
                if diff:
                    result.append("    Diff:")
                    try:
                        for line in diff:
                            result.append(f"      {line}")
                    except (TypeError, ValueError):
                        result.append(f"      {diff}")
        return "\n".join(result)

    def pretty_print(self):  # noqa: D401
        """Pretty-print the diff to the terminal using Rich.

        This method relies on :pymod:`edsl.pretty_diff` which renders the diff
        as colourised tables.  It simply delegates to that helper so that
        calling code can do:

        >>> diff = obj1 - obj2
        >>> diff.pretty_print()
        """
        from .pretty_diff import (
            pretty_print,
        )  # Local import now that pretty_diff is inside edsl.base

        pretty_print(self)

    def __repr__(self):
        """Generate a developer-friendly string representation.

        Returns:
            str: A representation that can be used to recreate the object
        """
        return (
            f"BaseDiff(obj1={self.obj1!r}, obj2={self.obj2!r}, added={self.added!r}, "
            f"removed={self.removed!r}, modified={self.modified!r})"
        )

    def add_diff(self, diff) -> "BaseDiffCollection":
        """Combine this diff with another into a collection.

        Args:
            diff: Another BaseDiff object

        Returns:
            BaseDiffCollection: A collection containing both diffs
        """
        from edsl.base import BaseDiffCollection

        return BaseDiffCollection([self, diff])


if __name__ == "__main__":
    import doctest

    doctest.testmod()

    from edsl import Question

    q_ft = Question.example("free_text")
    q_mc = Question.example("multiple_choice")

    diff1 = q_ft - q_mc
    assert q_ft == q_mc + diff1
    assert q_ft == diff1.apply(q_mc)

    # ## Test chain of diffs
    q0 = Question.example("free_text")
    q1 = q0.copy()
    q1.question_text = "Why is Buzzard's Bay so named?"
    diff1 = q1 - q0
    q2 = q1.copy()
    q2.question_name = "buzzard_bay"
    diff2 = q2 - q1

    diff_chain = diff1.add_diff(diff2)

    new_q2 = diff_chain.apply(q0)
    assert new_q2 == q2

    new_q2 = diff_chain + q0
    assert new_q2 == q2
