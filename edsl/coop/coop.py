import aiohttp
import base64
from contextlib import contextmanager
from contextvars import ContextVar
import json
import os
import requests
import sys
import time
from datetime import datetime

from typing import (
    Any,
    Dict,
    Iterator,
    Mapping,
    Optional,
    Sequence,
    Union,
    Literal,
    List,
    Tuple,
    TypedDict,
    TYPE_CHECKING,
)
from uuid import UUID

from .. import __version__

from ..config import CONFIG
from ..caching import CacheEntry
from ..logger import get_logger

if TYPE_CHECKING:
    from ..file_trees import FileTree
    from ..agents import AgentList
    from ..dataset import Dataset
    from ..jobs import Jobs
    from ..scenarios import Scenario, ScenarioList
    from ..scenarios.contrib.qr_code import QRCode
    from ..surveys import Survey
    from ..results import Results
    from ..tasks import TaskHistory
    from .coop_humanize_notifications import AnswerCondition
    from .coop_human_survey_assets import HumanSurveyAsset

from .exceptions import (
    CoopSearchFiltersUnsupported,
    CoopInvalidURLError,
    CoopNoUUIDError,
    CoopServerResponseError,
    CoopValueError,
    CoopObjectTypeError,
)
from .utils import (
    EDSLObject,
    ObjectRegistry,
    ObjectType,
    RemoteJobStatus,
    VisibilityType,
)

from ..jobs.data_structures import AlertOnCompletionConfig
from .coop_functions import CoopFunctionsMixin
from .coop_orgs import CoopOrgsMixin
from .coop_sharing import CoopSharingMixin, check_push_roles
from .coop_regular_objects import CoopRegularObjects
from .coop_jobs_objects import CoopJobsObjects
from .coop_prolific_filters import CoopProlificFilters
from .ep_key_handling import ExpectedParrotKeyHandler
from .coop_humanize_notifications import DeliveryMap

# from ..inference_services.data_structures import ServiceToModelsMapping


_interactive_prompts = ContextVar("coop_interactive_prompts", default=True)


@contextmanager
def noninteractive_requests():
    """Perform Coop requests without starting browser login or asking about upgrades."""
    token = _interactive_prompts.set(False)
    try:
        yield
    finally:
        _interactive_prompts.reset(token)


_requests_end_at = ContextVar("coop_requests_end_at", default=None)


@contextmanager
def request_deadline(seconds: float):
    """Give all Coop requests in the block one time limit together."""
    token = _requests_end_at.set(time.monotonic() + seconds)
    try:
        yield
    finally:
        _requests_end_at.reset(token)


def time_left() -> Optional[float]:
    """Seconds until the ``request_deadline``, never 0; None without one."""
    end = _requests_end_at.get()
    return None if end is None else max(end - time.monotonic(), 0.001)


class JobRunExpense(TypedDict):
    service: str
    model: str
    token_type: Literal["input", "output"]
    price_per_million_tokens: float
    tokens_count: int
    cost_credits: float
    cost_usd: float


class JobRunExceptionCounter(TypedDict):
    exception_type: str
    inference_service: str
    model: str
    question_name: str
    exception_count: int


class JobRunInterviewDetails(TypedDict):
    total_interviews: int
    completed_interviews: int
    interviews_with_exceptions: int
    exception_summary: List[JobRunExceptionCounter]


class LatestJobRunDetails(TypedDict):
    # For running, completed, and partially failed jobs
    interview_details: Optional[JobRunInterviewDetails] = None

    # For failed jobs only
    failure_reason: Optional[Literal["error", "insufficient funds"]] = None
    failure_description: Optional[str] = None

    # For partially failed jobs only
    error_report_uuid: Optional[UUID] = None

    # For completed and partially failed jobs
    cost_credits: Optional[float] = None
    cost_usd: Optional[float] = None
    expenses: Optional[list[JobRunExpense]] = None


class RemoteInferenceResponse(TypedDict):
    job_uuid: str
    results_uuid: str
    job_json_string: Optional[str]
    status: RemoteJobStatus
    latest_job_run_details: LatestJobRunDetails
    description: Optional[str]
    version: str
    visibility: VisibilityType
    results_url: str


class ErrorReportTaskHistory(TypedDict):
    # Bumped when the shape of this response changes
    schema_version: str
    job_uuid: str
    results_uuid: Optional[str]
    error_report_uuid: str

    # False when the error report was stored without a task history, in which
    # case task_history holds an empty one
    has_task_history: bool

    # A TaskHistory.to_dict() payload, deserializable with TaskHistory.from_dict
    task_history: dict


class RemoteInferenceCreationInfo(TypedDict):
    uuid: str
    description: str
    status: str
    iterations: int
    visibility: str
    version: str


def _git_remote(response) -> dict:
    """``{"git_remote_url": ...}`` when Coop returned one for an ``.ep`` package's
    push (``git_repo=True``), else {}."""
    url = response.get("git_remote_url") if isinstance(response, dict) else None
    return {"git_remote_url": url} if url else {}


class Coop(CoopFunctionsMixin, CoopSharingMixin, CoopOrgsMixin):
    """
    Client for the Expected Parrot API that provides cloud-based functionality for EDSL.

    The Coop class is the main interface for interacting with Expected Parrot's cloud services.
    It enables:

    1. Storing and retrieving EDSL objects (surveys, agents, models, results, etc.)
    2. Running inference jobs remotely for better performance and scalability
    3. Retrieving and caching interview results
    4. Managing API keys and authentication
    5. Accessing model availability and pricing information

    The client handles authentication, serialization/deserialization of EDSL objects,
    and communication with the Expected Parrot API endpoints. It also provides
    methods for tracking job status and managing results.

    When initialized without parameters, Coop will attempt to use an API key from:
    1. The EXPECTED_PARROT_API_KEY environment variable
    2. A stored key in the user's config directory
    3. Interactive login if needed

    Attributes:
        api_key (str): The API key used for authentication
        url (str): The base URL for the Expected Parrot API
        api_url (str): The URL for API endpoints (derived from base URL)
    """

    _logger = get_logger(__name__)

    # Class-level error cache shared across all instances
    _class_error_cache = {}  # {error_signature: last_reported_time}

    # Class-level API key - if set, this will be used as default for all instances
    _class_api_key: Optional[str] = None

    def __init__(
        self, api_key: Optional[str] = None, url: Optional[str] = None, *, interactive: bool = True
    ) -> None:
        """
        Initialize the Expected Parrot API client.

        This constructor sets up the connection to Expected Parrot's cloud services.
        If not provided explicitly, it will attempt to obtain an API key from:
        1. The api_key parameter
        2. The class-level _class_api_key (if set via Coop._class_api_key = "key")
        3. The project's .env, the environment, or the key saved by signing in

        Parameters:
            api_key (str, optional): API key for authentication with Expected Parrot.
                If not provided, will attempt to obtain from class-level setting,
                environment, or stored location.
            url (str, optional): Base URL for the Expected Parrot service.
                If not provided, uses the default from configuration.
            interactive (bool): Allow browser login on an invalid API key. Disable for automation.

        Notes:
            - A key saved by signing in is only used for the site it was saved for
            - The URL is determined based on whether it's a production, staging,
              or development environment
            - The api_url for actual API endpoints is derived from the base URL

        Example:
            >>> coop = Coop()  # Uses API key from environment or stored location
            >>> coop = Coop(api_key="your-api-key")  # Explicitly provide API key
            >>> Coop._class_api_key = "my-key"  # Set class-level default
            >>> coop = Coop()  # Will use "my-key"
        """
        self.interactive = interactive
        self.ep_key_handler = ExpectedParrotKeyHandler()
        self.url = url or CONFIG.EXPECTED_PARROT_URL
        # Priority: instance parameter > class-level setting > environment/stored
        self.api_key = (
            api_key
            or self._class_api_key
            or self.ep_key_handler.get_ep_api_key(self.url)
        )

        if self.url.endswith("/"):
            self.url = self.url[:-1]
        if "chickapi.expectedparrot" in self.url:
            self.api_url = "https://chickapi.expectedparrot.com"
        elif "chick.expectedparrot" in self.url:
            # Frontend URL for staging environment - convert to API URL
            self.api_url = "https://chickapi.expectedparrot.com"
        elif "expectedparrot" in self.url:
            self.api_url = "https://api.expectedparrot.com"
        elif "localhost:1234" in self.url:
            self.api_url = "http://localhost:8000"
        else:
            self.api_url = self.url
        self._edsl_version = __version__

    def get_progress_bar_url(self):
        return f"{CONFIG.EXPECTED_PARROT_URL}"

    ################
    # BASIC METHODS
    ################
    @property
    def has_api_key(self) -> bool:
        """True if a non-empty API key is set (constructor arg, class default, or env/config)."""
        return bool(self.api_key)

    @property
    def headers(self) -> dict:
        """
        Return the headers for the request.
        """
        headers = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        else:
            headers["Authorization"] = "Bearer None"
        return headers

    def _send_server_request(
        self,
        uri: str,
        method: str,
        payload: Optional[dict[str, Any]] = None,
        params: Optional[dict[str, Any]] = None,
        timeout: Optional[float] = 10,
    ) -> requests.Response:
        """
        Send a request to the server and return the response.
        """
        url = f"{self.api_url}/{uri}"
        method = method.upper()
        if payload is None:
            timeout = 40
        elif (
            method.upper() in ("POST", "PATCH", "PUT")
            and "json_string" in payload
            and payload.get("json_string") is not None
        ):
            timeout = max(
                60, 2 * (len(payload.get("json_string", "")) // (1024 * 1024))
            )
        if time_left() is not None:
            timeout = time_left()

        # Log the outgoing request
        self._logger.info(f"Sending {method} request to {url}")
        if params:
            self._logger.info(f"Request params: {params}")
        if payload:
            # Log payload but truncate large json_strings for readability
            log_payload = payload.copy() if payload else {}
            if "json_string" in log_payload and log_payload["json_string"]:
                json_str = log_payload["json_string"]
                if len(json_str) > 200:
                    log_payload["json_string"] = (
                        f"{json_str[:200]}... (truncated, total length: {len(json_str)})"
                    )
            self._logger.info(f"Request payload: {log_payload}")

        try:
            if method in ["GET", "DELETE"]:
                response = requests.request(
                    method, url, params=params, headers=self.headers, timeout=timeout
                )
            elif method in ["POST", "PATCH", "PUT"]:
                response = requests.request(
                    method,
                    url,
                    params=params,
                    json=payload,
                    headers=self.headers,
                    timeout=timeout,
                )
            else:
                from .exceptions import CoopInvalidMethodError

                error_msg = f"Invalid {method=}."
                self._logger.error(f"Invalid HTTP method: {error_msg}")
                raise CoopInvalidMethodError(error_msg)

            # Log successful response
            self._logger.info(
                f"Received response: {response.status_code} from {method} {url}"
            )

        except requests.ConnectionError as e:
            error_msg = f"Could not connect to the server at {url}."
            self._logger.error(f"Connection error: {error_msg} - {str(e)}")
            raise requests.ConnectionError(error_msg)
        except requests.Timeout as e:
            error_msg = f"Request to {url} timed out after {timeout} seconds."
            self._logger.error(f"Timeout error: {error_msg} - {str(e)}")
            raise
        except requests.RequestException as e:
            error_msg = f"Request to {url} failed."
            self._logger.error(f"Request error: {error_msg} - {str(e)}")
            raise
        except Exception as e:
            error_msg = f"Unexpected error during request to {url}."
            self._logger.error(f"Unexpected error: {error_msg} - {str(e)}")
            raise

        return response

    def _get_latest_stable_version(self, version: str) -> str:
        """
        Extract the latest stable PyPI version from a version string.

        Examples:
        - Decrement the patch number of a dev version: "0.1.38.dev1" -> "0.1.37"
        - Return a stable version as is: "0.1.37" -> "0.1.37"
        """
        if "dev" not in version:
            return version
        else:
            # For 0.1.38.dev1, split into ["0", "1", "38", "dev1"]
            major, minor, patch = version.split(".")[:3]

            current_patch = int(patch)
            latest_patch = current_patch - 1
            return f"{major}.{minor}.{latest_patch}"

    def _user_version_is_outdated(
        self, user_version_str: str, server_version_str: str
    ) -> bool:
        """
        Check if the user's EDSL version is outdated compared to the server's.
        """
        server_stable_version_str = self._get_latest_stable_version(server_version_str)
        user_stable_version_str = self._get_latest_stable_version(user_version_str)

        # Turn the version strings into tuples of ints for comparison
        user_stable_version = tuple(map(int, user_stable_version_str.split(".")))
        server_stable_version = tuple(map(int, server_stable_version_str.split(".")))

        return user_stable_version < server_stable_version

    def check_for_updates(self, silent: bool = False) -> Optional[dict]:
        """
        Check if there's a newer version of EDSL available.

        Args:
            silent: If True, don't print any messages to console

        Returns:
            dict with version info if update is available, None otherwise
        """
        try:
            # Use the new /version/updates endpoint
            response = self._send_server_request(
                uri="version/updates", method="GET", timeout=5
            )

            data = response.json()

            # Extract version information from the response
            current_version = data.get("current")  # Latest version in use
            guid_message = data.get("guid_message", "")  # Message about updates
            force_update = (
                "force update" in guid_message.lower() if guid_message else False
            )
            # Check if update is needed
            if current_version and self._user_version_is_outdated(
                user_version_str=self._edsl_version,
                server_version_str=current_version,
            ):
                update_data = {
                    "current_version": self._edsl_version,
                    "latest_version": current_version,
                    "guid_message": guid_message,
                    "force_update": force_update,
                    "update_command": "pip install --upgrade edsl",
                }

                if not silent:
                    print("\n" + "=" * 60)
                    print("📦 EDSL Update Available!")
                    print(f"Your version: {self._edsl_version}")
                    print(f"Latest version: {current_version}")

                    # Display the guid message if present
                    if guid_message:
                        print(f"\n{guid_message}")

                    # Prompt user for update
                    prompt_message = "\nDo you want to update now? [Y/n] "
                    if force_update:
                        prompt_message = "\n⚠️  FORCE UPDATE REQUIRED - Do you want to update now? [Y/n] "

                    print(prompt_message, end="")

                    try:
                        user_input = input().strip().lower()
                        if user_input in ["", "y", "yes"]:
                            # Actually run the update
                            print("\nUpdating EDSL...")
                            import subprocess
                            import sys

                            try:
                                # Run pip install --upgrade edsl
                                result = subprocess.run(
                                    [
                                        sys.executable,
                                        "-m",
                                        "pip",
                                        "install",
                                        "--upgrade",
                                        "edsl",
                                    ],
                                    capture_output=True,
                                    text=True,
                                )

                                if result.returncode == 0:
                                    print(
                                        "✅ Update successful! Please restart your application."
                                    )
                                else:
                                    print(f"❌ Update failed: {result.stderr}")
                                    print(
                                        "You can try updating manually with: pip install --upgrade edsl"
                                    )
                            except Exception as e:
                                print(f"❌ Update failed: {str(e)}")
                                print(
                                    "You can try updating manually with: pip install --upgrade edsl"
                                )
                        else:
                            print(
                                "\nUpdate skipped. You can update later with: pip install --upgrade edsl"
                            )

                        print("=" * 60 + "\n")

                    except (EOFError, KeyboardInterrupt):
                        print(
                            "\nUpdate skipped. You can update later with: pip install --upgrade edsl"
                        )
                        print("=" * 60 + "\n")

                return update_data

        except Exception:
            # Silently fail if we can't check for updates
            pass

        return None

    def _resolve_server_response(
        self, response: requests.Response, check_api_key: bool = True
    ) -> None:
        """
        Check the response from the server and raise errors as appropriate.
        """
        # Get EDSL version from header
        server_edsl_version = response.headers.get("X-EDSL-Version")

        if server_edsl_version and _interactive_prompts.get():
            if self._user_version_is_outdated(
                user_version_str=self._edsl_version,
                server_version_str=server_edsl_version,
            ):
                # Get additional info from server if available
                update_info = response.headers.get("X-EDSL-Update-Info", "")
                self._logger.info(
                    f"EDSL version update available: {self._edsl_version} -> {server_edsl_version}"
                )

                print("\n" + "=" * 60)
                print("📦 EDSL Update Available!")
                print(f"Your version: {self._edsl_version}")
                print(f"Latest version: {server_edsl_version}")
                if update_info:
                    print(f"Update info: {update_info}")
                print(
                    "\nYour version is out of date - can we update to latest version? [Y/n]"
                )

                try:
                    user_input = input().strip().lower()
                    if user_input in ["", "y", "yes"]:
                        print("To update, run: pip install --upgrade edsl")
                        print("=" * 60 + "\n")
                except (EOFError, KeyboardInterrupt):
                    # Handle non-interactive environments
                    print("To update, run: pip install --upgrade edsl")
                    print("=" * 60 + "\n")
        if response.status_code >= 400:
            error_msg = f"Server error: {response.status_code}"
            self._logger.error(f"{error_msg}: {response.text}")

            try:
                message = str(response.json().get("detail"))
            except json.JSONDecodeError:
                decode_error = (
                    f"Server returned status code {response.status_code}. "
                    f"JSON response could not be decoded. "
                    f"The server response was: {response.text}"
                )
                self._logger.error(
                    f"Failed to decode server error response: {decode_error}"
                )
                raise CoopServerResponseError(decode_error, status_code=response.status_code)
            # print(response.text)
            if "The API key you provided is invalid" in message and check_api_key and self.interactive and _interactive_prompts.get():
                import secrets

                self._logger.info("Invalid API key detected, starting login flow")
                edsl_auth_token = secrets.token_urlsafe(16)

                print("Your Expected Parrot API key is invalid.")
                self._display_login_url(
                    edsl_auth_token=edsl_auth_token,
                    link_description="\n🔗 Use the link below to log in to your account and automatically update your API key.",
                )
                api_key = self._poll_for_api_key(edsl_auth_token)

                if api_key is None:
                    self._logger.error("Timed out waiting for login")
                    print("\nTimed out waiting for login. Please try again.")
                    return

                print("\n✨ API key retrieved.")
                self._logger.info("API key successfully retrieved via login")

                saved_to = self.ep_key_handler.store_ep_api_key(api_key)
                print(f"\n✨ API key saved to {saved_to}")
                print("Rerun your code to try again with a valid API key.")
                return

            elif "Authorization" in message:
                self._logger.error(f"Authorization error: {message}")
                print(message, file=None if _interactive_prompts.get() else sys.stderr)
                message = "Please provide an Expected Parrot API key."

            self._logger.error(f"Server response error: {message}")
            raise CoopServerResponseError(message, status_code=response.status_code)

    def _resolve_gcs_response(self, response: requests.Response) -> None:
        """
        Check the response from uploading or downloading a file from Google Cloud Storage.
        Raise errors as appropriate.
        """
        if response.status_code >= 400:
            error_msg = f"GCS operation failed with status {response.status_code}"
            self._logger.error(f"{error_msg}: {response.text}")

            try:
                import xml.etree.ElementTree as ET

                # Extract elements from XML string
                root = ET.fromstring(response.text)

                code = root.find("Code").text
                message = root.find("Message").text
                details = root.find("Details").text

                detailed_error = f"An error occurred: {code} - {message} - {details}"
                self._logger.error(f"GCS error details: {detailed_error}")
            except Exception as parse_error:
                from .exceptions import CoopServerResponseError

                decode_error = (
                    f"Server returned status code {response.status_code}. "
                    f"XML response could not be decoded. "
                    f"The server response was: {response.text}"
                )
                self._logger.error(
                    f"Failed to parse GCS error response: {str(parse_error)}"
                )
                raise CoopServerResponseError(decode_error)

            from .exceptions import CoopServerResponseError

            raise CoopServerResponseError(detailed_error)
        else:
            self._logger.info(f"GCS operation successful: {response.status_code}")

    def _poll_for_api_key(
        self, edsl_auth_token: str, timeout: int = 120
    ) -> Union[str, None]:
        """
        Allows the user to retrieve their Expected Parrot API key by logging in with an EDSL auth token.

        :param edsl_auth_token: The EDSL auth token to use for login
        :param timeout: Maximum time to wait for login, in seconds (default: 120)
        """
        from datetime import datetime

        start_poll_time = time.time()
        waiting_for_login = True
        while waiting_for_login:
            elapsed_time = time.time() - start_poll_time
            if elapsed_time > timeout:
                # Timed out waiting for the user to log in
                print("\r" + " " * 80 + "\r", end="")
                return None

            api_key = self._get_api_key(edsl_auth_token)
            if api_key is not None:
                print("\r" + " " * 80 + "\r", end="")
                return api_key
            else:
                duration = 5
                time_checked = datetime.now().strftime("%Y-%m-%d %I:%M:%S %p")
                frames = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"]
                start_time = time.time()
                i = 0
                while time.time() - start_time < duration:
                    print(
                        f"\r{frames[i % len(frames)]} Waiting for login. Last checked: {time_checked}",
                        end="",
                        flush=True,
                    )
                    time.sleep(0.1)
                    i += 1

    def _json_handle_none(self, value: Any) -> Any:
        """
        Handle None values and problematic float values during JSON serialization.
        - Return "null" if the value is None
        - Handle out-of-range float values with detailed error messages
        """
        import math

        if value is None:
            return "null"

        # Handle problematic float values
        if isinstance(value, float):
            if math.isinf(value):
                raise ValueError(
                    f"Cannot serialize infinite float value: {value}. "
                    f"Location: {self._get_value_location(value)}"
                )
            elif math.isnan(value):
                raise ValueError(
                    f"Cannot serialize NaN float value: {value}. "
                    f"Location: {self._get_value_location(value)}"
                )
            elif abs(value) > 1.7976931348623157e308:  # sys.float_info.max
                raise ValueError(
                    f"Cannot serialize out-of-range float value: {value}. "
                    f"Location: {self._get_value_location(value)}"
                )

        # For other types, let the default JSON encoder handle them
        raise TypeError(f"Object of type {type(value)} is not JSON serializable")

    def _find_problematic_floats(
        self, obj: Any, path: str = ""
    ) -> List[Tuple[str, Any]]:
        """
        Recursively find all problematic float values in a nested data structure.

        Args:
            obj: The object to search
            path: Current path in the object hierarchy

        Returns:
            List of tuples containing (path, problematic_value)
        """
        import math

        problems = []

        if isinstance(obj, float):
            if math.isinf(obj) or math.isnan(obj):
                problems.append((path, obj))
        elif isinstance(obj, dict):
            for key, value in obj.items():
                new_path = f"{path}.{key}" if path else key
                problems.extend(self._find_problematic_floats(value, new_path))
        elif isinstance(obj, (list, tuple)):
            for i, value in enumerate(obj):
                new_path = f"{path}[{i}]" if path else f"[{i}]"
                problems.extend(self._find_problematic_floats(value, new_path))
        elif hasattr(obj, "__dict__"):
            for key, value in obj.__dict__.items():
                new_path = f"{path}.{key}" if path else key
                problems.extend(self._find_problematic_floats(value, new_path))

        return problems

    @staticmethod
    def _is_url(url_or_uuid: Union[str, UUID]) -> bool:
        return "http://" in str(url_or_uuid) or "https://" in str(url_or_uuid)

    def _resolve_uuid_or_alias(
        self, url_or_uuid: Union[str, UUID]
    ) -> tuple[Optional[str], Optional[str], Optional[str]]:
        """
        Resolve the uuid or alias information from a uuid or a url.
        Returns a tuple of (uuid, owner_username, alias)
        - For content/uuid URLs: returns (uuid, None, None)
        - For content/username/alias URLs: returns (None, username, alias)
        """
        if not url_or_uuid:
            raise CoopNoUUIDError("No uuid or url provided for the object.")

        if self._is_url(url_or_uuid):
            url = str(url_or_uuid)

            parts = (
                url.replace("http://", "")
                .replace("https://", "")
                .rstrip("/")
                .split("/")
            )

            # Remove domain
            parts = parts[1:]

            if len(parts) < 2 or parts[0] != "content":
                raise CoopInvalidURLError(
                    f"Invalid URL format. The URL must end with /content/<uuid> or /content/<username>/<alias>: {url}"
                )

            if len(parts) == 2:
                obj_uuid = parts[1]
                return obj_uuid, None, None
            elif len(parts) == 3:
                username, alias = parts[1], parts[2]
                return None, username, alias
            else:
                raise CoopInvalidURLError(
                    f"Invalid URL format. The URL must end with /content/<uuid> or /content/<username>/<alias>: {url}"
                )

        uuid = str(url_or_uuid)
        return uuid, None, None

    @property
    def edsl_settings(self) -> dict:
        """
        Retrieve and return the EDSL settings stored on Coop.
        If no response is received within 5 seconds, return an empty dict.
        """
        from requests.exceptions import Timeout

        try:
            response = self._send_server_request(
                uri="api/v0/edsl-settings", method="GET", timeout=20
            )
            self._resolve_server_response(response, check_api_key=False)
            return response.json()
        except Timeout:
            return {}

    @staticmethod
    def _is_widget_short_name_valid(short_name: str) -> tuple:
        """Check if a widget short name is valid (lowercase letters, digits, underscores, starts with letter)."""
        if not short_name:
            return False, "Widget short name cannot be empty."
        if not short_name[0].isalpha():
            return False, "Widget short name must start with a lowercase letter."
        for char in short_name:
            if not (char.islower() or char.isdigit() or char == "_"):
                return (
                    False,
                    f"Widget short name contains invalid character '{char}'. Only lowercase letters, digits, and underscores are allowed.",
                )
        return True, None

    def _get_widget_javascript(self, widget_name: str) -> str:
        """
        Fetches the javascript for a widget from the server using cached singleton.

        This method uses the CoopVisualization singleton to cache ESM and CSS content,
        ensuring they are only fetched once per session for improved performance.
        """
        from .coop_widgets import get_widget_javascript

        esm, css = get_widget_javascript(widget_name)
        return esm, css

    ################
    # Widgets
    ################
    def create_widget(
        self,
        short_name: str,
        display_name: str,
        esm_code: str,
        css_code: Optional[str] = None,
        description: Optional[str] = None,
    ) -> dict:
        """
        Create a new widget.

        Parameters:
            short_name (str): The short name identifier for the widget.
            Must start with a lowercase letter and contain only lowercase letters, digits, and underscores
            display_name (str): The display name of the widget
            description (str): A human-readable description of the widget
            esm_code (str): The ESM JavaScript code for the widget
            css_code (str): The CSS code for the widget

        Returns:
            dict: Information about the created widget including:
                - short_name: The widget's short name
                - display_name: The widget's display name
                - description: The widget's description

        Raises:
            CoopServerResponseError: If there's an error communicating with the server
        """
        short_name_is_valid, error_message = self._is_widget_short_name_valid(
            short_name
        )
        if not short_name_is_valid:
            raise CoopValueError(error_message)

        response = self._send_server_request(
            uri="api/v0/widgets",
            method="POST",
            payload={
                "short_name": short_name,
                "display_name": display_name,
                "description": description,
                "esm_code": esm_code,
                "css_code": css_code,
            },
        )
        self._resolve_server_response(response)
        content = response.json()
        return {
            "short_name": content.get("short_name"),
            "display_name": content.get("display_name"),
            "description": content.get("description"),
        }

    def list_widgets(
        self,
        search_query: Optional[str] = None,
        page: int = 1,
        page_size: int = 10,
    ) -> "ScenarioList":
        """
        Get metadata for all widgets.

        Parameters:
            page (int): Page number for pagination (default: 1)
            page_size (int): Number of widgets per page (default: 10, max: 100)

        Returns:
            List[Dict]: List of widget metadata

        Raises:
            CoopValueError: If page or page_size parameters are invalid
            CoopServerResponseError: If there's an error communicating with the server
        """
        from ..scenarios import Scenario, ScenarioList

        if page < 1:
            raise CoopValueError("The page must be greater than or equal to 1.")
        if page_size < 1:
            raise CoopValueError("The page size must be greater than or equal to 1.")
        if page_size > 100:
            raise CoopValueError("The page size must be less than or equal to 100.")

        params = {
            "page": page,
            "page_size": page_size,
        }
        if search_query:
            params["search_query"] = search_query

        response = self._send_server_request(
            uri="api/v0/widgets/list",
            method="GET",
            params=params,
        )
        self._resolve_server_response(response)
        content = response.json()
        widgets = []
        for widget in content.get("widgets", []):
            scenario = Scenario(
                {
                    "short_name": widget.get("short_name"),
                    "display_name": widget.get("display_name"),
                    "description": widget.get("description"),
                    "owner": widget.get("owner"),
                    "created_ts": widget.get("created_ts"),
                    "last_updated_ts": widget.get("last_updated_ts"),
                    "esm_code_size_bytes": widget.get("esm_code_size_bytes"),
                    "css_code_size_bytes": widget.get("css_code_size_bytes"),
                }
            )
            widgets.append(scenario)
        return ScenarioList(widgets)

    ## - App-related methods
    def list_apps(self) -> list[str]:
        """List all apps."""
        from ..app.client import EDSLAppClient

        return EDSLAppClient().list_apps()

    def get_widget_metadata(self, short_name: str) -> Dict:
        """
        Get metadata for a specific widget by short name.

        Parameters:
            short_name (str): The short name of the widget

        Returns:
            Dict: Widget metadata including size information

        Raises:
            CoopServerResponseError: If there's an error communicating with the server
        """
        response = self._send_server_request(
            uri=f"api/v0/widgets/{short_name}/metadata",
            method="GET",
        )
        self._resolve_server_response(response)
        content = response.json()
        return {
            "short_name": content.get("short_name"),
            "display_name": content.get("display_name"),
            "description": content.get("description"),
            "owner": content.get("owner"),
            "created_ts": content.get("created_ts"),
            "last_updated_ts": content.get("last_updated_ts"),
            "esm_code_size_bytes": content.get("esm_code_size_bytes"),
            "css_code_size_bytes": content.get("css_code_size_bytes"),
        }

    def get_widget(self, short_name: str) -> Dict:
        """
        Get a specific widget by short name.

        Parameters:
            short_name (str): The short name of the widget

        Returns:
            Dict: Complete widget data including ESM and CSS code

        Raises:
            CoopServerResponseError: If there's an error communicating with the server
        """
        response = self._send_server_request(
            uri=f"api/v0/widgets/{short_name}",
            method="GET",
        )
        self._resolve_server_response(response)
        content = response.json()
        return {
            "short_name": content.get("short_name"),
            "display_name": content.get("display_name"),
            "description": content.get("description"),
            "esm_code": content.get("esm_code"),
            # CSS code is optional, but should be coerced to the empty string if not present
            "css_code": content.get("css_code") or "",
            "esm_code_size_bytes": content.get("esm_code_size_bytes"),
            "css_code_size_bytes": content.get("css_code_size_bytes"),
        }

    def update_widget(
        self,
        existing_short_name: str,
        short_name: Optional[str] = None,
        display_name: Optional[str] = None,
        esm_code: Optional[str] = None,
        css_code: Optional[str] = None,
        description: Optional[str] = None,
    ) -> Dict:
        """
        Update a widget by short name.

        Parameters:
            existing_short_name (str): The current short name of the widget
            short_name (str, optional): New short name for the widget.
            Must start with a lowercase letter and contain only lowercase letters, digits, and underscores
            display_name (str, optional): New display name for the widget
            description (str, optional): New description for the widget
            esm_code (str, optional): New ESM JavaScript code for the widget
            css_code (str, optional): New CSS code for the widget

        Returns:
            dict: Success status

        Raises:
            CoopServerResponseError: If there's an error communicating with the server
        """
        payload = {}
        if short_name is not None:
            (
                short_name_is_valid,
                error_message,
            ) = self._is_widget_short_name_valid(short_name)
            if not short_name_is_valid:
                raise CoopValueError(error_message)
            payload["short_name"] = short_name
        if display_name is not None:
            payload["display_name"] = display_name
        if description is not None:
            payload["description"] = description
        if esm_code is not None:
            payload["esm_code"] = esm_code
        if css_code is not None:
            payload["css_code"] = css_code

        response = self._send_server_request(
            uri=f"api/v0/widgets/{existing_short_name}",
            method="PATCH",
            payload=payload,
        )
        self._resolve_server_response(response)
        return response.json()

    def delete_widget(self, short_name: str) -> dict:
        """
        Delete a widget by short name.

        Parameters:
            short_name (str): The short name of the widget to delete

        Returns:
            dict: Success status

        Raises:
            CoopServerResponseError: If there's an error communicating with the server
        """
        response = self._send_server_request(
            uri=f"api/v0/widgets/{short_name}",
            method="DELETE",
        )
        self._resolve_server_response(response)
        return response.json()

    ################
    # Objects
    ################
    def _get_alias_url(self, owner_username: str, alias: str) -> Union[str, None]:
        """
        Get the URL of an object by its owner username and alias.
        """
        if owner_username and alias:
            return f"{self.url}/content/{owner_username}/{alias}"
        else:
            return None

    @staticmethod
    def _get_preview_url(respondent_url: Optional[str]) -> Optional[str]:
        """
        Build a preview URL from a respondent URL.

        The preview URL lets users take the survey without saving any response
        data - it appends ``save_response=false`` to the respondent URL.
        """
        if not respondent_url:
            return None
        separator = "&" if "?" in respondent_url else "?"
        return f"{respondent_url}{separator}save_response=false"

    def _scenario_is_file_store(self, scenario_dict: dict) -> bool:
        """
        Check if the scenario object is a valid FileStore.

        Matches keys in the scenario dict against the expected keys for a FileStore.
        """
        file_store_keys = [
            "path",
            "base64_string",
            "binary",
            "suffix",
            "mime_type",
            "external_locations",
            "extracted_text",
        ]
        return all(key in scenario_dict.keys() for key in file_store_keys)

    def create(
        self,
        object: EDSLObject,
        description: Optional[str] = None,
        alias: Optional[str] = None,
        visibility: Optional[VisibilityType] = "private",
    ) -> dict:
        """
        Store an EDSL object in the Expected Parrot cloud service.

        This method uploads an EDSL object (like a Survey, Agent, or Results) to the
        Expected Parrot cloud service for storage, sharing, or further processing.

        Parameters:
            object (EDSLObject): The EDSL object to store (Survey, Agent, Results, etc.)
            description (str, optional): A human-readable description of the object
            alias (str, optional): A custom alias for easier reference later
            visibility (VisibilityType, optional): Access level for the object. One of:
                - "private": Only accessible by the owner
                - "public": Accessible by anyone
                - "unlisted": Accessible with the link, but not listed publicly

        Returns:
            dict: Information about the created object including:
                - url: The URL to access the object
                - alias_url: The URL with the custom alias (if provided)
                - uuid: The unique identifier for the object
                - visibility: The visibility setting
                - version: The EDSL version used to create the object

        Raises:
            CoopServerResponseError: If there's an error communicating with the server

        Example:
            >>> survey = Survey(questions=[QuestionFreeText(question_name="name")])
            >>> result = coop.create(survey, description="Basic survey", visibility="public")
            >>> print(result["url"])  # URL to access the survey
        """
        object_type = ObjectRegistry.get_object_type_by_edsl_class(object)
        object_dict = object.to_dict()

        # Get the object hash
        object_hash = object.get_hash() if hasattr(object, "get_hash") else None

        if object_type == "scenario" and self._scenario_is_file_store(object_dict):
            file_store_metadata = {
                "suffix": object_dict["suffix"],
                "mime_type": object_dict["mime_type"],
            }
        else:
            file_store_metadata = None
        response = self._send_server_request(
            uri="api/v0/object",
            method="POST",
            payload={
                "description": description,
                "alias": alias,
                "json_string": (
                    json.dumps(
                        object_dict,
                        default=self._json_handle_none,
                        allow_nan=False,
                    )
                    if object_type != "scenario"
                    else ""
                ),
                "object_type": object_type,
                "file_store_metadata": file_store_metadata,
                "visibility": visibility,
                "version": self._edsl_version,
                "object_hash": object_hash,  # Include the object hash in the payload
            },
        )
        self._resolve_server_response(response)
        response_json = response.json()

        if object_type == "scenario":
            json_data = json.dumps(
                object_dict,
                default=self._json_handle_none,
                allow_nan=False,
            )
            headers = {"Content-Type": "application/json"}
            if response_json.get("upload_signed_url"):
                signed_url = response_json.get("upload_signed_url")
            else:
                from .exceptions import CoopResponseError

                raise CoopResponseError("No signed url was provided.")

            response = requests.put(
                signed_url, data=json_data.encode(), headers=headers
            )
            self._resolve_gcs_response(response)

            file_store_upload_signed_url = response_json.get(
                "file_store_upload_signed_url"
            )
            if file_store_metadata and not file_store_upload_signed_url:
                from .exceptions import CoopResponseError

                raise CoopResponseError("No file store signed url provided.")
            elif file_store_metadata:
                headers = {"Content-Type": file_store_metadata["mime_type"]}
                # Lint json files prior to upload
                if file_store_metadata["suffix"] == "json":
                    file_store_bytes = base64.b64decode(object_dict["base64_string"])
                    pretty_json_string = json.dumps(
                        json.loads(file_store_bytes), indent=4
                    )
                    byte_data = pretty_json_string.encode("utf-8")
                # Lint python files prior to upload
                elif file_store_metadata["suffix"] == "py":
                    file_store_bytes = base64.b64decode(object_dict["base64_string"])
                    python_string = file_store_bytes.decode("utf-8")
                    try:
                        import black

                        formatted_python_string = black.format_str(
                            python_string, mode=black.Mode()
                        )
                    except ImportError:
                        formatted_python_string = python_string
                    byte_data = formatted_python_string.encode("utf-8")
                else:
                    byte_data = base64.b64decode(object_dict["base64_string"])
                response = requests.put(
                    file_store_upload_signed_url,
                    data=byte_data,
                    headers=headers,
                )
                self._resolve_gcs_response(response)

        owner_username = response_json.get("owner_username")
        object_alias = response_json.get("alias")

        return {
            "description": response_json.get("description"),
            "object_type": object_type,
            "url": f"{self.url}/content/{response_json.get('uuid')}",
            "alias_url": self._get_alias_url(owner_username, object_alias),
            "uuid": response_json.get("uuid"),
            "version": self._edsl_version,
            "visibility": response_json.get("visibility"),
        }

    def get(
        self,
        url_or_uuid: Union[str, UUID],
        expected_object_type: Optional[ObjectType] = None,
        raw: bool = False,
    ) -> Union[EDSLObject, dict]:
        """
        Retrieve an EDSL object from the Expected Parrot cloud service.

        This method downloads and deserializes an EDSL object from the cloud service
        using either its UUID, URL, or username/alias combination.

        Parameters:
            url_or_uuid (Union[str, UUID]): Identifier for the object to retrieve.
                Can be one of:
                - UUID string (e.g., "123e4567-e89b-12d3-a456-426614174000")
                - Full URL (e.g., "https://expectedparrot.com/content/123e4567...")
                - Alias URL (e.g., "https://expectedparrot.com/content/username/my-survey")
            expected_object_type (ObjectType, optional): If provided, validates that the
                retrieved object is of the expected type (e.g., "survey", "agent")
            raw (bool): Return the JSON as Coop stores it, without building an object

        Returns:
            EDSLObject: The retrieved object as its original EDSL class instance
            (e.g., Survey, Agent, Results)

        Raises:
            CoopNoUUIDError: If no UUID or URL is provided
            CoopInvalidURLError: If the URL format is invalid
            CoopServerResponseError: If the server returns an error (e.g., not found,
                unauthorized access)
            Exception: If the retrieved object doesn't match the expected type

        Notes:
            - If the object's visibility is set to "private", you must be the owner to access it
            - For objects stored with an alias, you can use either the UUID or the alias URL

        Example:
            >>> survey = coop.get("123e4567-e89b-12d3-a456-426614174000")
            >>> survey = coop.get("https://expectedparrot.com/content/username/my-survey")
            >>> survey = coop.get(url, expected_object_type="survey")  # Validates the type
        """
        obj_uuid, owner_username, alias = self._resolve_uuid_or_alias(url_or_uuid)

        # Handle alias-based retrieval with new/old format detection
        if not obj_uuid and owner_username and alias:
            # First, get object info to determine format and UUID
            info_response = self._send_server_request(
                uri="api/v0/object/alias/info",
                method="GET",
                params={"owner_username": owner_username, "alias": alias},
            )
            self._resolve_server_response(info_response)
            info_data = info_response.json()

            obj_uuid = info_data.get("uuid")
            is_new_format = info_data.get("is_new_format", False)

            # Validate object type if expected
            if expected_object_type:
                actual_object_type = info_data.get("object_type")
                if actual_object_type != expected_object_type:
                    from .exceptions import CoopObjectTypeError

                    raise CoopObjectTypeError(
                        f"Expected {expected_object_type=} but got {actual_object_type=}"
                    )

            # Use pull method for new format objects
            if is_new_format:
                return self.pull(obj_uuid, expected_object_type, raw)

        # Handle UUID-based retrieval or legacy alias objects
        if obj_uuid:
            response = self._send_server_request(
                uri="api/v0/object",
                method="GET",
                params={"uuid": obj_uuid},
            )
        else:
            response = self._send_server_request(
                uri="api/v0/object/alias",
                method="GET",
                params={"owner_username": owner_username, "alias": alias},
            )

        self._resolve_server_response(response)
        json_string = response.json().get("json_string")
        if "load_from:" in json_string[0:12]:
            load_link = json_string.split("load_from:")[1]
            object_data = requests.get(load_link, timeout=time_left())
            self._resolve_gcs_response(object_data)
            json_string = object_data.text
        object_type = response.json().get("object_type")
        if expected_object_type and object_type != expected_object_type:
            from .exceptions import CoopObjectTypeError

            raise CoopObjectTypeError(
                f"Expected {expected_object_type=} but got {object_type=}"
            )
        edsl_class = ObjectRegistry.get_edsl_class_by_object_type(object_type)
        content = json.loads(json_string)
        if raw:
            return content
        if object_type == "file_tree" and content.get("file_tree_format") == 2:
            from edsl.file_trees.asset_transport import receive
            return receive(content, self, obj_uuid or response.json()["uuid"])
        object = edsl_class.from_dict(content)
        if object_type == "results":
            object.initialize_cache_from_results()
        return object

    def _validate_object_types(
        self, object_type: Union[ObjectType, List[ObjectType]]
    ) -> List[ObjectType]:
        """
        Validate object types and return a list of valid types.

        Args:
            object_type: Single object type or list of object types to validate

        Returns:
            List of validated object types

        Raises:
            CoopValueError: If any object type is invalid
        """
        valid_object_types = [o["object_type"] for o in ObjectRegistry._get_objects()]
        if isinstance(object_type, list):
            invalid_types = [t for t in object_type if t not in valid_object_types]
            if invalid_types:
                raise CoopValueError(
                    f"Invalid object type(s): {invalid_types}. "
                    f"Valid types are: {list(valid_object_types)}"
                )
            return object_type
        else:
            if object_type not in valid_object_types:
                raise CoopValueError(
                    f"Invalid object type: {object_type}. "
                    f"Valid types are: {list(valid_object_types)}"
                )
            return [object_type]

    def _validate_alias(self, alias: Optional[str]) -> None:
        """
        Validate that an alias contains only letters, numbers, and hyphens.

        Args:
            alias: The alias string to validate

        Raises:
            CoopValueError: If the alias contains invalid characters

        Example:
            >>> coop = Coop()
            >>> coop._validate_alias("my-valid-alias123")  # OK
            >>> coop._validate_alias("invalid alias!")  # Raises CoopValueError
        """
        if alias is None:
            return

        import re

        # Check if alias contains only letters, numbers, and hyphens
        if not re.match(r"^[a-zA-Z0-9-]+$", alias):
            raise CoopValueError(
                f"Invalid alias: '{alias}'. "
                "Alias must contain only letters, numbers, and hyphens."
            )

    def _validate_visibility_types(
        self, visibility: Union[VisibilityType, List[VisibilityType]]
    ) -> List[VisibilityType]:
        """
        Validate visibility types and return a list of valid types.

        Args:
            visibility: Single visibility type or list of visibility types to validate

        Returns:
            List of validated visibility types

        Raises:
            CoopValueError: If any visibility type is invalid
        """
        valid_visibility_types = ["private", "public", "unlisted"]
        if isinstance(visibility, list):
            invalid_visibilities = [
                v for v in visibility if v not in valid_visibility_types
            ]
            if invalid_visibilities:
                raise CoopValueError(
                    f"Invalid visibility type(s): {invalid_visibilities}. "
                    f"Valid types are: {valid_visibility_types}"
                )
            return visibility
        else:
            if visibility not in valid_visibility_types:
                raise CoopValueError(
                    f"Invalid visibility type: {visibility}. "
                    f"Valid types are: {valid_visibility_types}"
                )
            return [visibility]

    def list(
        self,
        object_type: Union[ObjectType, List[ObjectType], None] = None,
        visibility: Union[VisibilityType, List[VisibilityType], None] = None,
        search_query: Union[str, None] = None,
        page: int = 1,
        page_size: int = 10,
        sort_ascending: bool = False,
        community: bool = False,
        *,
        sort_by: Optional[Literal["created", "updated", "stars", "downloads", "relevance"]] = None,
        starred_by_me: bool = False,
        min_stars: Optional[int] = None,
        min_downloads: Optional[int] = None,
        search_text: Optional[str] = None,
        ownership: Optional[Literal["mine", "shared"]] = None,
        created_since: Optional[str] = None,
        created_before: Optional[str] = None,
        updated_since: Optional[str] = None,
        updated_before: Optional[str] = None,
        include_chats: bool = False,
    ) -> "CoopRegularObjects":
        """
        Retrieve objects either owned by the user or shared with them.

        Notes:
        - search_query matches alias, description, or UUID substrings. search_text uses English
          full-text matching on aliases and descriptions (AND by default, quotes, OR, and minus).
        - ownership narrows the personal library. Date starts are inclusive and ends exclusive.
        - Structured filters require a server that acknowledges them in its response.
        - Text searches default to relevance on supporting servers. Select created, updated, stars, or downloads to override.
        - starred_by_me filters by the authenticated user's stars. Count minimums are inclusive.
        - If community is False, then only objects owned by the user or shared with the user are returned.
        - If community is True, then only public objects not owned by the user are returned.
        - With object_type "research_agent_session", include_chats adds your own Research Agent
          chats. Those rows have is_chat set and open at their url. They can't be pulled.
        """
        from ..scenarios import Scenario

        if page < 1:
            raise CoopValueError("The page must be greater than or equal to 1.")
        if page_size < 1:
            raise CoopValueError("The page size must be greater than or equal to 1.")
        if page_size > 100:
            raise CoopValueError("The page size must be less than or equal to 100.")

        params = {
            "page": page,
            "page_size": page_size,
            "sort_ascending": sort_ascending,
        }
        if search_text is not None and (search_query is not None or not search_text.strip()):
            raise CoopValueError("Supply either a nonblank search_text or search_query.")
        if ownership and community:
            raise CoopValueError("ownership applies to the personal library.")
        structured = {key: value for key, value in {
            "search_text": search_text, "ownership": ownership, "created_since": created_since,
            "created_before": created_before, "updated_since": updated_since, "updated_before": updated_before,
        }.items() if value is not None}
        params.update(structured)
        activity = {}
        if starred_by_me:
            activity["starred_by_me"] = True
        for name, value in (("min_stars", min_stars), ("min_downloads", min_downloads)):
            if value is not None:
                if type(value) is not int or not 0 <= value <= 2147483647:
                    raise CoopValueError(f"{name} must be a nonnegative 32-bit integer.")
                activity[name] = value
        params.update(activity)
        if sort_by == "relevance" and not (search_query or search_text):
            raise CoopValueError("Relevance sorting requires search_query or search_text.")
        if sort_by not in (None, "created", "updated", "stars", "downloads", "relevance"):
            raise CoopValueError("sort_by must be created, updated, stars, downloads, or relevance.")
        if sort_by is not None:
            params["sort_by"] = sort_by
        if object_type:
            params["type"] = self._validate_object_types(object_type)
        if visibility:
            params["visibility"] = self._validate_visibility_types(visibility)
        if search_query:
            params["search_query"] = search_query
        if community:
            params["community"] = True
        if include_chats:
            params["include_chats"] = True

        response = self._send_server_request(
            uri="api/v0/object/list",
            method="GET",
            params=params,
        )
        self._resolve_server_response(response)
        content = response.json()
        if activity and content.get("activity_filters") != activity:
            raise CoopSearchFiltersUnsupported("Coop did not confirm the star or download filters.")
        if sort_by not in (None, "created") and content.get("sort_by") != sort_by:
            raise CoopSearchFiltersUnsupported(f"Coop did not confirm sorting by {sort_by}.")
        if structured and content.get("search_filter_version") != 1:
            raise CoopSearchFiltersUnsupported("Coop did not confirm support for structured object filters.")
        objects = []
        for o in content.get("objects", []):
            object = Scenario(
                {
                    "uuid": o.get("uuid"),
                    "object_type": o.get("object_type"),
                    "alias": o.get("alias"),
                    "owner_username": o.get("owner_username"),
                    "description": o.get("description"),
                    "visibility": o.get("visibility"),
                    "version": o.get("version"),
                    "url": f"{self.url}/content/{o.get('uuid')}",
                    "alias_url": self._get_alias_url(
                        o.get("owner_username"), o.get("alias")
                    ),
                    "last_updated_ts": o.get("last_updated_ts"),
                    "created_ts": o.get("created_ts"),
                }
            )
            if o.get("is_chat"):
                object["url"] = f"{self.url}/research-agent/sessions/{o.get('uuid')}"
                object["alias_url"] = None
            if community:
                object["view_count"] = o.get("view_count")
            for field in ("star_count", "download_count", "match_rank", "is_chat"):
                if field in o:
                    object[field] = o[field]
            objects.append(object)

        current_page = content.get("current_page")
        total_pages = content.get("total_pages")
        page_size = content.get("page_size")
        total_count = content.get("total_count")

        found = CoopRegularObjects(
            objects,
            current_page=current_page,
            total_pages=total_pages,
            page_size=page_size,
            total_count=total_count,
        )
        if content.get("includes_chats"):
            # A merged list has no total, only whether another page follows.
            found.has_next = content.get("has_next")
        return found

    def get_metadata(self, url_or_uuid: Union[str, UUID]) -> dict:
        """
        Get an object's metadata from the server.

        :param url_or_uuid: The UUID or URL of the object.
            URLs can be in the form content/uuid or content/username/alias.
        """
        obj_uuid, owner_username, alias = self._resolve_uuid_or_alias(url_or_uuid)

        if obj_uuid:
            uri = "api/v0/object/metadata"
            params = {"uuid": obj_uuid}
        else:
            uri = "api/v0/object/alias/metadata"
            params = {"owner_username": owner_username, "alias": alias}

        response = self._send_server_request(
            uri=uri,
            method="GET",
            params=params,
        )

        self._resolve_server_response(response)
        content = response.json()
        return {
            "uuid": content.get("uuid"),
            "object_type": content.get("object_type"),
            "alias": content.get("alias"),
            "owner_username": content.get("owner_username"),
            "description": content.get("description"),
            "visibility": content.get("visibility"),
            "version": content.get("version"),
            "url": f"{self.url}/content/{content.get('uuid')}",
            "alias_url": self._get_alias_url(
                content.get("owner_username"), content.get("alias")
            ),
            "last_updated_ts": content.get("last_updated_ts"),
            "created_ts": content.get("created_ts"),
        }

    def delete(self, url_or_uuid: Union[str, UUID]) -> dict:
        """
        Delete an object from the server.

        :param url_or_uuid: The UUID or URL of the object.
            URLs can be in the form content/uuid or content/username/alias.
        """
        obj_uuid, owner_username, alias = self._resolve_uuid_or_alias(url_or_uuid)

        if obj_uuid:
            uri = "api/v0/object"
            params = {"uuid": obj_uuid}
        else:
            uri = "api/v0/object/alias"
            params = {"owner_username": owner_username, "alias": alias}

        response = self._send_server_request(
            uri=uri,
            method="DELETE",
            params=params,
        )

        self._resolve_server_response(response)
        return response.json()

    def patch(
        self,
        url_or_uuid: Union[str, UUID],
        description: Optional[str] = None,
        alias: Optional[str] = None,
        value: Optional[EDSLObject] = None,
        visibility: Optional[VisibilityType] = None,
        git_repo: bool = False,
    ) -> dict:
        """
        Change the attributes of an uploaded object

        :param url_or_uuid: The UUID or URL of the object.
            URLs can be in the form content/uuid or content/username/alias.
        :param description: Optional new description
        :param alias: Optional new alias
        :param value: Optional new object value
        :param visibility: Optional new visibility setting
        :param git_repo: True for an ``.ep`` package: Coop then returns its git
            repo's ``git_remote_url``, creating the repo the first time
        """
        from edsl.file_trees import FileTree
        from edsl.research_agent_sessions import ResearchAgentSession

        if isinstance(value, ResearchAgentSession) and description is None:
            description = value.search_description

        return self._patch_with_content(
            url_or_uuid=url_or_uuid,
            description=description,
            alias=alias,
            value=value if value is None or isinstance(value, FileTree) else value.to_dict(),
            visibility=visibility,
            git_repo=git_repo,
        )

    def _patch_with_content(
        self,
        url_or_uuid: Union[str, UUID],
        description: Optional[str],
        alias: Optional[str],
        value: Optional[Union[dict, "FileTree"]],
        visibility: Optional[VisibilityType],
        git_repo: bool,
    ) -> dict:
        # Validate alias before attempting to patch
        self._validate_alias(alias)

        if (
            description is None
            and visibility is None
            and value is None
            and alias is None
        ):
            from .exceptions import CoopPatchError

            raise CoopPatchError("Nothing to patch.")

        obj_uuid, owner_username, obj_alias = self._resolve_uuid_or_alias(url_or_uuid)

        # If we're updating the value, we need to check the storage format.
        # Compare with None: an empty Prompt is a valid value but falsy.
        if value is not None:
            # If we don't have a UUID but have an alias, get the UUID and format info first
            if not obj_uuid and owner_username and obj_alias:
                # Get object info including UUID and format
                info_response = self._send_server_request(
                    uri="api/v0/object/alias/info",
                    method="GET",
                    params={"owner_username": owner_username, "alias": obj_alias},
                )
                self._resolve_server_response(info_response)
                info_data = info_response.json()

                obj_uuid = info_data.get("uuid")
                is_new_format = info_data.get("is_new_format", False)
            else:
                # We have a UUID, check the format
                format_check_response = self._send_server_request(
                    uri="api/v0/object/check-format",
                    method="POST",
                    payload={"object_uuid": str(obj_uuid)},
                )
                self._resolve_server_response(format_check_response)
                format_data = format_check_response.json()
                is_new_format = format_data.get("is_new_format", False)

            if is_new_format:
                # Handle new format objects: update metadata first, then upload content
                return self._patch_new_format_object(
                    obj_uuid, description, alias, value, visibility, git_repo
                )

        from edsl.file_trees import FileTree

        # Handle traditional format objects or metadata-only updates
        if obj_uuid:
            uri = "api/v0/object"
            params = {"uuid": obj_uuid}
        else:
            uri = "api/v0/object/alias"
            params = {"owner_username": owner_username, "alias": obj_alias}

        response = self._send_server_request(
            uri=uri,
            method="PATCH",
            params=params,
            payload={
                "description": description,
                "alias": alias,
                "json_string": (
                    json.dumps(
                        value.to_dict() if isinstance(value, FileTree) else value,
                        default=self._json_handle_none,
                        allow_nan=False,
                    )
                    if value is not None
                    else None
                ),
                "visibility": visibility,
                **({"git_repo": True} if git_repo else {}),
            },
        )
        self._resolve_server_response(response)
        return response.json()

    def _patch_new_format_object(
        self,
        obj_uuid: UUID,
        description: Optional[str],
        alias: Optional[str],
        value: Union[dict, "FileTree"],
        visibility: Optional[VisibilityType],
        git_repo: bool = False,
    ) -> dict:
        """
        Handle patching of objects stored in the new format (GCS).
        """
        # Step 1: Update metadata only (no json_string)
        if description is not None or alias is not None or visibility is not None:
            metadata_response = self._send_server_request(
                uri="api/v0/object",
                method="PATCH",
                params={"uuid": obj_uuid},
                payload={
                    "description": description,
                    "alias": alias,
                    "json_string": None,  # Don't send content to traditional endpoint
                    "visibility": visibility,
                },
            )
            self._resolve_server_response(metadata_response)

        # Step 2: Get signed upload URL for content update
        upload_url_response = self._send_server_request(
            uri="api/v0/object/upload-url",
            method="POST",
            payload={"object_uuid": str(obj_uuid)},
        )
        self._resolve_server_response(upload_url_response)
        upload_data = upload_url_response.json()

        # Step 3: Upload the object content to GCS
        signed_url = upload_data.get("signed_url")
        if not signed_url:
            raise CoopServerResponseError("Failed to get signed upload URL")

        from edsl.file_trees import FileTree

        if isinstance(value, FileTree):
            from edsl.file_trees.asset_transport import publish
            content = publish(value, self, obj_uuid)
        else:
            content = value
        json_content = json.dumps(
            content,
            default=self._json_handle_none,
            allow_nan=False,
        )

        # Upload to GCS using signed URL
        gcs_response = requests.put(
            signed_url,
            data=json_content,
            headers={"Content-Type": "application/json", **(upload_data.get("headers") or {})},
        )

        if gcs_response.status_code != 200:
            raise CoopServerResponseError(
                f"Failed to upload object to GCS: {gcs_response.status_code}"
            )

        # Step 4: Confirm upload and trigger queue worker processing
        confirm_response = self._send_server_request(
            uri="api/v0/object/confirm-upload",
            method="POST",
            payload={"object_uuid": str(obj_uuid), **({"git_repo": True} if git_repo else {})},
        )
        self._resolve_server_response(confirm_response)
        confirm_data = confirm_response.json()

        return {
            "status": "success",
            "message": "Object updated successfully (new format - uploaded to GCS and processing triggered)",
            "object_uuid": str(obj_uuid),
            "processing_started": confirm_data.get("processing_started", False),
            **_git_remote(confirm_data),
        }

    def _resolve_to_uuid(self, url_or_uuid: Union[str, UUID]) -> str:
        """Resolve any supported identifier to a plain UUID string.

        If _resolve_uuid_or_alias returns a UUID directly, use it. If it
        returns an owner/alias pair (alias-style URL), resolve via
        api/v0/object/alias/info — a lightweight call that returns only the
        UUID without fetching the full object.
        """
        obj_uuid, owner_username, alias = self._resolve_uuid_or_alias(url_or_uuid)
        if obj_uuid:
            return str(obj_uuid)
        response = self._send_server_request(
            uri="api/v0/object/alias/info",
            method="GET",
            params={"owner_username": owner_username, "alias": alias},
        )
        self._resolve_server_response(response)
        return str(response.json()["uuid"])

    def list_human_surveys(
        self,
        page: int = 1,
        page_size: int = 10,
        search_query: Optional[str] = None,
        sort_ascending: bool = False,
    ) -> dict:
        """
        List human surveys owned by the authenticated user.

        Parameters:
            page (int): Page number (default: 1)
            page_size (int): Number of results per page, max 100 (default: 10)
            search_query (str, optional): Filter by name or UUID (partial matches supported)
            sort_ascending (bool): If True, sort oldest first (default: False)

        Returns:
            dict: A dict with:
                - human_surveys: list of dicts with uuid, name, visibility, created_ts,
                  is_active (False while response collection is paused), n_complete
                  (finished responses) and n_in_progress (responses still being taken)
                - current_page, page_size, total_pages, total_count

        Raises:
            CoopServerResponseError: If the server returns an error.
        """
        params = {
            "page": page,
            "page_size": page_size,
            "sort_ascending": sort_ascending,
        }
        if search_query is not None:
            params["search_query"] = search_query

        response = self._send_server_request(
            uri="api/v0/human-surveys",
            method="GET",
            params=params,
        )
        self._resolve_server_response(response)
        return response.json()

    def patch_metadata(
        self,
        url_or_uuid: Union[str, UUID],
        description: Optional[str] = None,
        alias: Optional[str] = None,
        visibility: Optional[VisibilityType] = None,
    ) -> dict:
        """
        Update an object's metadata without changing its content.

        This is a lighter alternative to patch() for when you only want to update
        description, alias, or visibility — no format detection or content upload needed.

        Parameters:
            url_or_uuid (Union[str, UUID]): The UUID or URL of the object.
            description (str, optional): New description for the object.
            alias (str, optional): New alias for the object.
            visibility (VisibilityType, optional): New visibility ("private", "public", "unlisted").

        Returns:
            dict: The server response.

        Raises:
            CoopPatchError: If no fields to update are provided.
            CoopServerResponseError: If the server returns an error.

        Example:
            >>> coop.patch_metadata("123e4567-...", description="Updated description", visibility="public")
        """
        self._validate_alias(alias)

        if description is None and alias is None and visibility is None:
            from .exceptions import CoopPatchError

            raise CoopPatchError("Nothing to patch.")

        obj_uuid, owner_username, obj_alias = self._resolve_uuid_or_alias(url_or_uuid)

        if obj_uuid:
            uri = "api/v0/object"
            params = {"uuid": obj_uuid}
        else:
            uri = "api/v0/object/alias"
            params = {"owner_username": owner_username, "alias": obj_alias}

        response = self._send_server_request(
            uri=uri,
            method="PATCH",
            params=params,
            payload={
                "description": description,
                "alias": alias,
                "visibility": visibility,
                "json_string": None,
            },
        )
        self._resolve_server_response(response)
        return response.json()

    ################
    # Remote Cache
    ################
    def remote_cache_get(
        self,
        job_uuid: Optional[Union[str, UUID]] = None,
    ) -> List[CacheEntry]:
        """
        Get all remote cache entries.

        :param optional select_keys: Only return CacheEntry objects with these keys.

        >>> coop.remote_cache_get(job_uuid="...")
        [CacheEntry(...), CacheEntry(...), ...]
        """
        if job_uuid is None:
            from .exceptions import CoopValueError

            raise CoopValueError("Must provide a job_uuid.")
        response = self._send_server_request(
            uri="api/v0/remote-cache/get-many-by-job",
            method="POST",
            payload={
                "job_uuid": str(job_uuid),
            },
            timeout=40,
        )
        self._resolve_server_response(response)
        return [
            CacheEntry.from_dict(json.loads(v.get("json_string")))
            for v in response.json()
        ]

    def remote_cache_get_by_key(
        self,
        select_keys: Optional[List[str]] = None,
    ) -> List[CacheEntry]:
        """
        Get all remote cache entries.

        :param optional select_keys: Only return CacheEntry objects with these keys.

        >>> coop.remote_cache_get_by_key(selected_keys=["..."])
        [CacheEntry(...), CacheEntry(...), ...]
        """
        if select_keys is None or len(select_keys) == 0:
            from .exceptions import CoopValueError

            raise CoopValueError("Must provide a non-empty list of select_keys.")
        response = self._send_server_request(
            uri="api/v0/remote-cache/get-many-by-key",
            method="POST",
            payload={
                "selected_keys": select_keys,
            },
            timeout=40,
        )
        self._resolve_server_response(response)
        return [
            CacheEntry.from_dict(json.loads(v.get("json_string")))
            for v in response.json()
        ]

    def remote_inference_create(
        self,
        job: "Jobs",
        description: Optional[str] = None,
        status: RemoteJobStatus = "queued",
        visibility: Optional[VisibilityType] = "private",
        initial_results_visibility: Optional[VisibilityType] = "private",
        initial_results_description: Optional[str] = None,
        iterations: Optional[int] = 1,
        fresh: Optional[bool] = False,
        alert_on_completion_config: Optional[Any] = None,
        task_timeout: Optional[int] = None,
    ) -> RemoteInferenceCreationInfo:
        """
        Create a remote inference job for execution in the Expected Parrot cloud.

        This method sends a job to be executed in the cloud, which can be more efficient
        for large jobs or when you want to run jobs in the background. The job execution
        is handled by Expected Parrot's infrastructure, and you can check the status
        and retrieve results later.

        Parameters:
            job (Jobs): The EDSL job to run in the cloud
            description (str, optional): A human-readable description of the job
            status (RemoteJobStatus): Initial status, should be "queued" for normal use
                Possible values: "queued", "running", "completed", "failed"
            visibility (VisibilityType): Access level for the job information. One of:
                - "private": Only accessible by the owner
                - "public": Accessible by anyone
                - "unlisted": Accessible with the link, but not listed publicly
            initial_results_visibility (VisibilityType): Access level for the job results
            iterations (int): Number of times to run each interview (default: 1)
            fresh (bool): If True, ignore existing cache entries and generate new results
            alert_on_completion_config (dict, optional): Config for job completion alerts
                (email and/or webhooks). Dict with "email" (bool), "webhooks" (list of {"url": str}, max 3),
                and optional "filters" ({"status": a terminal status or list of them}) to only alert on
                certain outcomes, e.g. {"email": True, "filters": {"status": ["failed", "partial_failed"]}}.
            task_timeout (int, optional): Maximum seconds allowed for each interview

        Returns:
            RemoteInferenceCreationInfo: Information about the created job including:
                - uuid: The unique identifier for the job
                - description: The job description
                - status: Current status of the job
                - iterations: Number of iterations for each interview
                - visibility: Access level for the job
                - version: EDSL version used to create the job

        Raises:
            CoopServerResponseError: If there's an error communicating with the server

        Notes:
            - Remote jobs run asynchronously and may take time to complete
            - Use remote_inference_get() with the returned UUID to check status
            - Credits are consumed based on the complexity of the job

        Example:
            >>> from edsl.jobs import Jobs
            >>> job = Jobs.example()
            >>> job_info = coop.remote_inference_create(job=job, description="My job")
            >>> print(f"Job created with UUID: {job_info['uuid']}")
        """
        self._logger.info(
            f"Creating remote inference job with description: {description}"
        )

        payload = {
            "json_string": "offloaded",
            "description": description,
            "status": status,
            "iterations": iterations,
            "visibility": visibility,
            "version": self._edsl_version,
            "initial_results_visibility": initial_results_visibility,
            "fresh": fresh,
        }
        if alert_on_completion_config is not None:
            validated = AlertOnCompletionConfig.model_validate(
                alert_on_completion_config
            )
            payload["alert_on_completion_config"] = validated.model_dump()
        response = self._send_server_request(
            uri="api/v0/new-remote-inference",
            method="POST",
            payload=payload,
        )
        self._resolve_server_response(response)
        response_json = response.json()
        upload_signed_url = response_json.get("upload_signed_url")
        if not upload_signed_url:
            from .exceptions import CoopResponseError

            raise CoopResponseError("No signed url was provided.")

        # Serialize job and offload any FileStores to GCS
        job_dict = job.to_dict()
        job_dict = self._process_filestores_for_push(job_dict, original_object=job)

        response = requests.put(
            upload_signed_url,
            data=json.dumps(
                job_dict,
                default=self._json_handle_none,
            ).encode(),
            headers={"Content-Type": "application/json"},
        )
        self._resolve_gcs_response(response)

        job_uuid = response_json.get("job_uuid")

        response = self._send_server_request(
            uri="api/v0/new-remote-inference/uploaded",
            method="POST",
            payload={
                "job_uuid": job_uuid,
                "message": "Job uploaded successfully",
                "nr_questions": job.nr_questions,
                "initial_results_description": initial_results_description,
                "task_timeout": task_timeout,
            },
        )
        response_json = response.json()

        job_uuid = response_json.get("job_uuid")
        self._logger.info(
            f"Successfully created remote inference job with UUID: {job_uuid}"
        )

        return RemoteInferenceCreationInfo(
            **{
                "uuid": job_uuid,
                "description": response_json.get("description", ""),
                "status": response_json.get("status"),
                "iterations": response_json.get("iterations", ""),
                "visibility": response_json.get("visibility", ""),
                "version": self._edsl_version,
            }
        )

    def cancel_remote_inference_job(self, job_uuid: str) -> None:
        """
        Request cancellation of a queued or running remote inference job.

        Calls the server to mark the job as cancelling. The job may not stop
        immediately; poll with new_remote_inference_get(job_uuid) to see status.

        Parameters:
            job_uuid (str): The UUID of the remote job to cancel.

        Raises:
            CoopServerResponseError: If the server returns an error (e.g. not found, forbidden).
        """
        response = self._send_server_request(
            uri="api/v0/remote-inference/update-status",
            method="POST",
            payload={"job_uuid": str(job_uuid), "status": "cancelling"},
        )
        self._resolve_server_response(response)
        return response.json()

    def old_remote_inference_create(
        self,
        job: "Jobs",
        description: Optional[str] = None,
        status: RemoteJobStatus = "queued",
        visibility: Optional[VisibilityType] = "private",
        initial_results_visibility: Optional[VisibilityType] = "private",
        iterations: Optional[int] = 1,
        fresh: Optional[bool] = False,
        task_timeout: Optional[int] = None,
    ) -> RemoteInferenceCreationInfo:
        """
        Create a remote inference job for execution in the Expected Parrot cloud.

        This method sends a job to be executed in the cloud, which can be more efficient
        for large jobs or when you want to run jobs in the background. The job execution
        is handled by Expected Parrot's infrastructure, and you can check the status
        and retrieve results later.

        Parameters:
            job (Jobs): The EDSL job to run in the cloud
            description (str, optional): A human-readable description of the job
            status (RemoteJobStatus): Initial status, should be "queued" for normal use
                Possible values: "queued", "running", "completed", "failed"
            visibility (VisibilityType): Access level for the job information. One of:
                - "private": Only accessible by the owner
                - "public": Accessible by anyone
                - "unlisted": Accessible with the link, but not listed publicly
            initial_results_visibility (VisibilityType): Access level for the job results
            iterations (int): Number of times to run each interview (default: 1)
            fresh (bool): If True, ignore existing cache entries and generate new results
            task_timeout (int, optional): Maximum seconds allowed for each interview

        Returns:
            RemoteInferenceCreationInfo: Information about the created job including:
                - uuid: The unique identifier for the job
                - description: The job description
                - status: Current status of the job
                - iterations: Number of iterations for each interview
                - visibility: Access level for the job
                - version: EDSL version used to create the job

        Raises:
            CoopServerResponseError: If there's an error communicating with the server

        Notes:
            - Remote jobs run asynchronously and may take time to complete
            - Use remote_inference_get() with the returned UUID to check status
            - Credits are consumed based on the complexity of the job

        Example:
            >>> from edsl.jobs import Jobs
            >>> job = Jobs.example()
            >>> job_info = coop.remote_inference_create(job=job, description="My job")
            >>> print(f"Job created with UUID: {job_info['uuid']}")
        """
        response = self._send_server_request(
            uri="api/v0/remote-inference",
            method="POST",
            payload={
                "json_string": json.dumps(
                    job.to_dict(),
                    default=self._json_handle_none,
                ),
                "description": description,
                "status": status,
                "iterations": iterations,
                "visibility": visibility,
                "version": self._edsl_version,
                "initial_results_visibility": initial_results_visibility,
                "fresh": fresh,
                "task_timeout": task_timeout,
            },
        )
        self._resolve_server_response(response)
        response_json = response.json()

        return RemoteInferenceCreationInfo(
            **{
                "uuid": response_json.get("job_uuid"),
                "description": response_json.get("description"),
                "status": response_json.get("status"),
                "iterations": response_json.get("iterations"),
                "visibility": response_json.get("visibility"),
                "version": self._edsl_version,
            }
        )

    def remote_inference_get(
        self,
        job_uuid: Optional[str] = None,
        results_uuid: Optional[str] = None,
        include_json_string: Optional[bool] = False,
    ) -> RemoteInferenceResponse:
        """
        Get the status and details of a remote inference job.

        This method retrieves the current status and information about a remote job,
        including links to results if the job has completed successfully.

        Parameters:
            job_uuid (str, optional): The UUID of the remote job to check
            results_uuid (str, optional): The UUID of the results associated with the job
                (can be used if you only have the results UUID)
            include_json_string (bool, optional): If True, include the json string for the job in the response

        Returns:
            RemoteInferenceResponse: Information about the job including:
                job_uuid: The unique identifier for the job
                results_uuid: The UUID of the results
                results_url: URL to access the results
                status: Current status ("queued", "running", "completed", "failed")
                version: EDSL version used for the job
                job_json_string: The json string for the job (if include_json_string is True)
                latest_job_run_details: Metadata about the job status
                    interview_details: Metadata about the job interview status (for jobs that have reached running status)
                        total_interviews: The total number of interviews in the job
                        completed_interviews: The number of completed interviews
                        interviews_with_exceptions: The number of completed interviews that have exceptions
                        exception_counters: A list of exception counts for the job
                            exception_type: The type of exception
                            inference_service: The inference service
                            model: The model
                            question_name: The name of the question
                            exception_count: The number of exceptions
                    failure_reason: The reason the job failed (failed jobs only)
                    failure_description: The description of the failure (failed jobs only)
                    error_report_uuid: The UUID of the error report (partially failed jobs only)
                    cost_credits: The cost of the job run in credits
                    cost_usd: The cost of the job run in USD
                    expenses: The expenses incurred by the job run
                        service: The service
                        model: The model
                        token_type: The type of token (input or output)
                        price_per_million_tokens: The price per million tokens
                        tokens_count: The number of tokens consumed
                        cost_credits: The cost of the service/model/token type combination in credits
                        cost_usd: The cost of the service/model/token type combination in USD

        Raises:
            ValueError: If neither job_uuid nor results_uuid is provided
            CoopServerResponseError: If there's an error communicating with the server

        Notes:
            - Either job_uuid or results_uuid must be provided
            - If both are provided, job_uuid takes precedence
            - For completed jobs, you can use the results_url to view or download results
            - For failed jobs, check the latest_error_report_url for debugging information

        Example:
            >>> job_status = coop.remote_inference_get("9f8484ee-b407-40e4-9652-4133a7236c9c")
            >>> print(f"Job status: {job_status['status']}")
            >>> if job_status['status'] == 'completed':
            ...     print(f"Results available at: {job_status['results_url']}")
        """
        if job_uuid is None and results_uuid is None:
            from .exceptions import CoopValueError

            raise CoopValueError("Either job_uuid or results_uuid must be provided.")
        elif job_uuid is not None:
            params = {"job_uuid": job_uuid}
        else:
            params = {"results_uuid": results_uuid}
        if include_json_string:
            params["include_json_string"] = include_json_string

        response = self._send_server_request(
            uri="api/v0/remote-inference",
            method="GET",
            params=params,
        )
        self._resolve_server_response(response)
        data = response.json()

        results_uuid = data.get("results_uuid")

        if results_uuid is None:
            results_url = None
        else:
            results_url = f"{self.url}/content/{results_uuid}"

        latest_job_run_details = data.get("latest_job_run_details", {})
        if data.get("status") == "partial_failed":
            latest_error_report_uuid = latest_job_run_details.get("error_report_uuid")
            if latest_error_report_uuid is None:
                latest_job_run_details["error_report_url"] = None
            else:
                latest_error_report_url = (
                    f"{self.url}/home/remote-inference/error/{latest_error_report_uuid}"
                )
                latest_job_run_details["error_report_url"] = latest_error_report_url

        return RemoteInferenceResponse(
            **{
                "job_uuid": data.get("job_uuid"),
                "results_uuid": results_uuid,
                "results_url": results_url,
                "status": data.get("status"),
                "version": data.get("version"),
                "job_json_string": data.get("job_json_string"),
                "latest_job_run_details": latest_job_run_details,
            }
        )

    def remote_inference_results_manifest(
        self,
        job_uuid: str,
        page_size: int = 100,
    ) -> dict:
        """
        Get the manifest for paginated results fetching from the runner.

        Returns:
            dict with keys: job_id, status, total_interviews, page_size,
            page_count, interview_ids
        """
        response = self._send_server_request(
            uri=f"api/v0/remote-inference/job/{job_uuid}/results/manifest",
            method="GET",
            params={"page_size": page_size},
        )
        self._resolve_server_response(response)
        return response.json()

    def remote_inference_results_page(
        self,
        job_uuid: str,
        page: int = 0,
        page_size: int = 100,
    ) -> dict:
        """
        Get a page of raw interview data from the runner.

        Each interview contains raw dicts (agent, scenario, model, answers)
        that the EDSL client uses to build Result objects locally.

        Returns:
            dict with keys: job_id, page, page_size, total_on_page,
            interviews (list of raw interview dicts), timing_ms
        """
        response = self._send_server_request(
            uri=f"api/v0/remote-inference/job/{job_uuid}/results/page",
            method="GET",
            params={"page": page, "page_size": page_size},
        )
        self._resolve_server_response(response)
        return response.json()

    def new_remote_inference_get(
        self,
        job_uuid: Optional[str] = None,
        results_uuid: Optional[str] = None,
        include_json_string: Optional[bool] = False,
    ) -> RemoteInferenceResponse:
        """
        Get the status and details of a remote inference job.

        This method retrieves the current status and information about a remote job,
        including links to results if the job has completed successfully.

        Parameters:
            job_uuid (str, optional): The UUID of the remote job to check
            results_uuid (str, optional): The UUID of the results associated with the job
                (can be used if you only have the results UUID)
            include_json_string (bool, optional): If True, include the json string for the job in the response

        Returns:
            RemoteInferenceResponse: Information about the job including:
                job_uuid: The unique identifier for the job
                results_uuid: The UUID of the results
                results_url: URL to access the results
                status: Current status ("queued", "running", "completed", "failed")
                version: EDSL version used for the job
                job_json_string: The json string for the job (if include_json_string is True)
                latest_job_run_details: Metadata about the job status
                    interview_details: Metadata about the job interview status (for jobs that have reached running status)
                        total_interviews: The total number of interviews in the job
                        completed_interviews: The number of completed interviews
                        interviews_with_exceptions: The number of completed interviews that have exceptions
                        exception_counters: A list of exception counts for the job
                            exception_type: The type of exception
                            inference_service: The inference service
                            model: The model
                            question_name: The name of the question
                            exception_count: The number of exceptions
                    failure_reason: The reason the job failed (failed jobs only)
                    failure_description: The description of the failure (failed jobs only)
                    error_report_uuid: The UUID of the error report (partially failed jobs only)
                    cost_credits: The cost of the job run in credits
                    cost_usd: The cost of the job run in USD
                    expenses: The expenses incurred by the job run
                        service: The service
                        model: The model
                        token_type: The type of token (input or output)
                        price_per_million_tokens: The price per million tokens
                        tokens_count: The number of tokens consumed
                        cost_credits: The cost of the service/model/token type combination in credits
                        cost_usd: The cost of the service/model/token type combination in USD

        Raises:
            ValueError: If neither job_uuid nor results_uuid is provided
            CoopServerResponseError: If there's an error communicating with the server

        Notes:
            - Either job_uuid or results_uuid must be provided
            - If both are provided, job_uuid takes precedence
            - For completed jobs, you can use the results_url to view or download results
            - For failed jobs, check the latest_error_report_url for debugging information

        Example:
            >>> job_status = coop.new_remote_inference_get("9f8484ee-b407-40e4-9652-4133a7236c9c")
            >>> print(f"Job status: {job_status['status']}")
            >>> if job_status['status'] == 'completed':
            ...     print(f"Results available at: {job_status['results_url']}")
        """
        if job_uuid is None and results_uuid is None:
            from .exceptions import CoopValueError

            raise CoopValueError("Either job_uuid or results_uuid must be provided.")
        elif job_uuid is not None:
            params = {"job_uuid": job_uuid}
        else:
            params = {"results_uuid": results_uuid}
        if include_json_string:
            params["include_json_string"] = include_json_string

        response = self._send_server_request(
            uri="api/v0/remote-inference",
            method="GET",
            params=params,
        )
        self._resolve_server_response(response)
        data = response.json()

        results_uuid = data.get("results_uuid")

        if results_uuid is None:
            results_url = None
        else:
            results_url = f"{self.url}/content/{results_uuid}"

        latest_job_run_details = data.get("latest_job_run_details", {})
        if data.get("status") == "partial_failed":
            latest_error_report_uuid = latest_job_run_details.get("error_report_uuid")
            if latest_error_report_uuid is None:
                latest_job_run_details["error_report_url"] = None
            else:
                latest_error_report_url = (
                    f"{self.url}/home/remote-inference/error/{latest_error_report_uuid}"
                )
                latest_job_run_details["error_report_url"] = latest_error_report_url

        json_string = data.get("job_json_string")

        # The job has been offloaded to GCS
        if include_json_string and json_string == "offloaded":
            # Attempt to fetch JSON string from GCS
            response = self._send_server_request(
                uri="api/v0/remote-inference/pull",
                method="POST",
                payload={"job_uuid": job_uuid},
            )
            # Handle any errors in the response
            self._resolve_server_response(response)
            if "signed_url" not in response.json():
                from .exceptions import CoopResponseError

                raise CoopResponseError("No signed url was provided.")
            signed_url = response.json().get("signed_url")

            if signed_url == "":  # The job is in legacy format
                job_json = json_string

            try:
                response = requests.get(signed_url)
                self._resolve_gcs_response(response)
                job_json = json.dumps(response.json())
            except Exception:
                job_json = json_string

        # If the job is in legacy format, we should already have the JSON string
        # from the first API call
        elif include_json_string and not json_string == "offloaded":
            job_json = json_string

        # If include_json_string is False, we don't need the JSON string at all
        else:
            job_json = None

        return RemoteInferenceResponse(
            **{
                "job_uuid": data.get("job_uuid"),
                "results_uuid": results_uuid,
                "results_url": results_url,
                "status": data.get("status"),
                "version": data.get("version"),
                "job_json_string": job_json,
                "latest_job_run_details": latest_job_run_details,
            }
        )

    def _validate_remote_job_status_types(
        self, status: Union[RemoteJobStatus, List[RemoteJobStatus]]
    ) -> List[RemoteJobStatus]:
        """
        Validate visibility types and return a list of valid types.

        Args:
            visibility: Single visibility type or list of visibility types to validate

        Returns:
            List of validated visibility types

        Raises:
            CoopValueError: If any visibility type is invalid
        """
        valid_status_types = [
            "queued",
            "running",
            "completed",
            "failed",
            "cancelled",
            "cancelling",
            "partial_failed",
        ]
        if isinstance(status, list):
            invalid_statuses = [s for s in status if s not in valid_status_types]
            if invalid_statuses:
                raise CoopValueError(
                    f"Invalid status type(s): {invalid_statuses}. "
                    f"Valid types are: {valid_status_types}"
                )
            return status
        else:
            if status not in valid_status_types:
                raise CoopValueError(
                    f"Invalid status type: {status}. "
                    f"Valid types are: {valid_status_types}"
                )
            return [status]

    def remote_inference_list(
        self,
        status: Union[RemoteJobStatus, List[RemoteJobStatus], None] = None,
        search_query: Union[str, None] = None,
        page: int = 1,
        page_size: int = 10,
        sort_ascending: bool = False,
    ) -> "CoopJobsObjects":
        """
        Retrieve jobs owned by the user.

        Notes:
        - search_query only works with the description field.
        - If sort_ascending is False, then the most recently created jobs are returned first.
        """
        from ..scenarios import Scenario

        if page < 1:
            raise CoopValueError("The page must be greater than or equal to 1.")
        if page_size < 1:
            raise CoopValueError("The page size must be greater than or equal to 1.")
        if page_size > 100:
            raise CoopValueError("The page size must be less than or equal to 100.")

        params = {
            "page": page,
            "page_size": page_size,
            "sort_ascending": sort_ascending,
        }
        if status:
            params["status"] = self._validate_remote_job_status_types(status)
        if search_query:
            params["search_query"] = search_query

        response = self._send_server_request(
            uri="api/v0/remote-inference/list",
            method="GET",
            params=params,
        )
        self._resolve_server_response(response)
        content = response.json()
        jobs = []
        for o in content:
            job = Scenario(
                {
                    "uuid": o.get("uuid"),
                    "description": o.get("description"),
                    "status": o.get("status"),
                    "cost_credits": o.get("cost_credits"),
                    "iterations": o.get("iterations"),
                    "results_uuid": o.get("results_uuid"),
                    "latest_error_report_uuid": o.get("latest_error_report_uuid"),
                    "latest_failure_reason": o.get("latest_failure_reason"),
                    "version": o.get("version"),
                    "created_ts": o.get("created_ts"),
                }
            )
            jobs.append(job)

        return CoopJobsObjects(jobs)

    def get_error_report_markdown(
        self, job_uuid: Union[str, UUID], save_path: Optional[str] = None
    ) -> str:
        """
        Retrieve the markdown-rendered exception report for the most recent error on a job.

        Parameters:
            job_uuid (Union[str, UUID]): The UUID of the remote inference job.
            save_path (str, optional): If provided, saves the markdown report to this file path.

        Returns:
            str: The error report rendered as a markdown string.

        Raises:
            CoopServerResponseError: If the server returns an error (e.g., not found
                or forbidden).

        Example:
            >>> print(coop.get_error_report_markdown(job_uuid))
            >>> coop.get_error_report_markdown(job_uuid, save_path="error_report.md")
        """
        response = self._send_server_request(
            uri=f"api/v0/remote-inference/job/{job_uuid}/error-report",
            method="GET",
        )
        self._resolve_server_response(response)
        report = response.json()["report"]
        if save_path is not None:
            with open(save_path, "w", encoding="utf-8") as f:
                f.write(report)
        return report

    def get_error_report_task_history(
        self,
        job_uuid: Union[str, UUID],
        as_object: bool = False,
    ) -> Union[ErrorReportTaskHistory, "TaskHistory"]:
        """
        Retrieve the raw task history for the most recent error report on a job.

        This is the structured counterpart to :meth:`get_error_report_markdown`,
        for callers that want to inspect exceptions programmatically instead of
        reading a rendered report.

        Parameters:
            job_uuid (Union[str, UUID]): The UUID of the remote inference job.
            as_object (bool): If True, return the task history deserialized into a
                TaskHistory object instead of the raw response.

        Returns:
            ErrorReportTaskHistory: The response envelope, containing the
                schema version, job/results/error report UUIDs and the task history.
            TaskHistory: If ``as_object`` is True.

        Raises:
            CoopServerResponseError: If the server returns an error (e.g., the job
                does not exist, has no error report, or belongs to another user).

        Notes:
            A task history can hold prompts, agent traits, scenarios, raw model
            responses and tracebacks, so treat it as sensitive.

            ``has_task_history`` is False when the error report was stored without
            one; ``task_history`` is then an empty task history rather than null.

        Example:
            >>> response = coop.get_error_report_task_history(job_uuid)
            >>> response["task_history"]["interviews"][0]["exceptions"].keys()
            >>> task_history = coop.get_error_report_task_history(job_uuid, as_object=True)
            >>> task_history.has_exceptions
        """
        response = self._send_server_request(
            uri=f"api/v0/remote-inference/job/{job_uuid}/error-report/task-history",
            method="GET",
        )
        self._resolve_server_response(response)
        content = response.json()

        if as_object:
            from ..tasks import TaskHistory

            return TaskHistory.from_dict(content.get("task_history"))

        return content

    def get_running_jobs(self) -> List[str]:
        """
        Get a list of currently running job IDs.

        Returns:
            list[str]: List of running job UUIDs
        """
        response = self._send_server_request(uri="jobs/status", method="GET")
        self._resolve_server_response(response)
        return response.json().get("running_jobs", [])

    def remote_inference_cost(
        self, input: Union["Jobs", "Survey"], iterations: int = 1
    ) -> int:
        """
        Get the estimated cost in credits of a remote inference job.

        :param input: The EDSL job to send to the server.

        >>> job = Jobs.example()
        >>> coop.remote_inference_cost(input=job)
        {'credits_hold': 0.77, 'usd': 0.0076950000000000005}
        """
        from ..jobs import Jobs
        from ..surveys import Survey

        if isinstance(input, Jobs):
            job = input
        elif isinstance(input, Survey):
            job = Jobs(survey=input)
        else:
            from .exceptions import CoopTypeError

            raise CoopTypeError("Input must be either a Job or a Survey.")

        response = self._send_server_request(
            uri="api/v0/remote-inference/cost",
            method="POST",
            payload={
                "json_string": json.dumps(
                    job.to_dict(),
                    default=self._json_handle_none,
                ),
                "iterations": iterations,
            },
        )
        self._resolve_server_response(response)
        response_json = response.json()
        from ..jobs.cost_estimate_contract import apply_cost_estimate_contract

        return apply_cost_estimate_contract(job, response_json)

    ################
    # HUMAN SURVEYS
    ################

    @staticmethod
    def _human_survey_datetime_must_be_tz_aware(dt: datetime, label: str) -> None:
        if dt.tzinfo is None:
            raise CoopValueError(
                f"{label} must be a timezone-aware datetime (naive datetimes are not "
                f"accepted). For example, use datetime.now(timezone.utc) or attach a "
                f"tzinfo such as ZoneInfo('America/New_York')."
            )

    def schedule_termination_payload(
        self,
        max_jobs: Optional[int],
        deadline: Optional[datetime],
        *,
        require_exactly_one: bool,
    ) -> Dict[str, Any]:
        """
        Build JSON fields for schedule termination (API: at most one of max_jobs, deadline).

        When ``require_exactly_one`` is True (recurring create), both may not be omitted.
        When False (recurring update), omitting both leaves termination unchanged on the server.
        """
        if max_jobs is not None and deadline is not None:
            raise CoopValueError("Specify at most one of max_jobs or deadline.")
        payload: Dict[str, Any] = {}
        if max_jobs is not None:
            payload["max_jobs"] = max_jobs
        elif deadline is not None:
            self._human_survey_datetime_must_be_tz_aware(deadline, "deadline")
            payload["deadline"] = deadline.isoformat()
        elif require_exactly_one:
            raise CoopValueError("Provide either max_jobs or deadline.")
        return payload

    def create_human_survey(
        self,
        survey: "Survey",
        scenario_list: Optional["ScenarioList"] = None,
        scenario_list_method: Optional[
            Literal["randomize", "loop", "single_scenario", "ordered"]
        ] = None,
        human_survey_name: str = "New survey",
        survey_description: Optional[str] = None,
        survey_alias: Optional[str] = None,
        survey_visibility: Optional[VisibilityType] = "private",
        scenario_list_description: Optional[str] = None,
        scenario_list_alias: Optional[str] = None,
        scenario_list_visibility: Optional[VisibilityType] = "private",
        humanize_schema: Optional[Dict[str, Any]] = None,
        agent_list: Optional["AgentList"] = None,
        agent_list_description: Optional[str] = None,
        agent_list_alias: Optional[str] = None,
        agent_list_visibility: Optional[VisibilityType] = "private",
        delivery_map: Optional[Union[DeliveryMap, Dict[str, Any]]] = None,
    ):
        """
        Create a human survey on Coop, first creating any linked agent list,
        then the survey and scenario list (if scenarios are used).
        """
        if scenario_list is None and scenario_list_method is not None:
            raise CoopValueError(
                "You must specify both a scenario list and a scenario list method to use scenarios with your survey."
            )
        if scenario_list is not None and scenario_list_method is None:
            raise CoopValueError(
                "You must specify both a scenario list and a scenario list method to use scenarios with your survey."
            )
        from .coop_humanize_schema import (
            refuse_rank_choice_fields,
            refuse_unsupported_state,
        )

        refuse_rank_choice_fields(survey)
        if humanize_schema is not None:
            self.validate_human_survey_humanize_schema(survey, humanize_schema)
        refuse_unsupported_state(survey, humanize_schema)
        if humanize_schema is not None:
            survey_entry = humanize_schema.get("survey") or {}
            custom_css = survey_entry.get("custom_css")
            if custom_css:
                css_response = self._send_server_request(
                    uri="api/v0/human-surveys/validate-css",
                    method="POST",
                    payload={"css": custom_css},
                )
                self._resolve_server_response(css_response)
                css_result = css_response.json()
                if not css_result.get("valid"):
                    raise CoopValueError(
                        f"Invalid custom CSS: {css_result.get('explanation')}"
                    )
        if delivery_map is not None:
            if isinstance(delivery_map, DeliveryMap):
                delivery_map_payload = delivery_map.model_dump(exclude_none=True)
            else:
                delivery_map_payload = DeliveryMap.model_validate(
                    delivery_map
                ).model_dump(exclude_none=True)
        else:
            delivery_map_payload = None
        if agent_list is not None:
            agent_list_details = self.push(
                object=agent_list,
                description=agent_list_description,
                alias=agent_list_alias,
                visibility=agent_list_visibility,
            )
            agent_list_uuid = agent_list_details.get("uuid")
        else:
            agent_list_uuid = None
        from .suggested_alias import suggested_alias

        survey_details = self.push(
            object=survey,
            description=survey_description,
            alias=(
                suggested_alias(human_survey_name)
                if survey_alias is None
                else survey_alias
            ),
            visibility=survey_visibility,
        )
        survey_uuid = survey_details.get("uuid")
        if scenario_list is not None:
            scenario_list_details = self.push(
                object=scenario_list,
                description=scenario_list_description,
                alias=scenario_list_alias,
                visibility=scenario_list_visibility,
            )
            scenario_list_uuid = scenario_list_details.get("uuid")
        else:
            scenario_list_uuid = None
        payload: Dict[str, Any] = {
            "human_survey_name": human_survey_name,
            "survey_uuid": str(survey_uuid),
            "agent_list_uuid": (
                str(agent_list_uuid) if agent_list_uuid is not None else None
            ),
            "scenario_list_uuid": (
                str(scenario_list_uuid) if scenario_list_uuid is not None else None
            ),
            "scenario_list_method": scenario_list_method,
            "delivery_map": delivery_map_payload,
        }
        if humanize_schema is not None:
            payload["humanize_schema"] = humanize_schema
        response = self._send_server_request(
            uri="api/v0/human-surveys",
            method="POST",
            payload=payload,
        )
        self._resolve_server_response(response)
        response_json = response.json()
        respondent_url = f"{self.url}/respond/human-surveys/{response_json.get('uuid')}"
        return {
            "name": response_json.get("name"),
            "uuid": response_json.get("uuid"),
            "admin_url": f"{self.url}/home/human-surveys/{response_json.get('uuid')}",
            "respondent_url": respondent_url,
            "preview_url": self._get_preview_url(respondent_url),
            "is_active": response_json.get("is_active"),
            "n_complete": response_json.get("n_complete"),
            "n_in_progress": response_json.get("n_in_progress"),
            "survey_uuid": response_json.get("survey_uuid"),
            "agent_list_uuid": response_json.get("agent_list_uuid"),
            "scenario_list_uuid": response_json.get("scenario_list_uuid"),
            # Old asset uuid -> new one, when the schema named assets that were
            # copied into your library. Empty when nothing was copied.
            "asset_substitutions": response_json.get("asset_substitutions") or {},
        }

    def get_human_survey(
        self,
        human_survey_uuid: str,
    ) -> dict:
        """
        Get a human survey from Coop.
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}",
            method="GET",
        )
        self._resolve_server_response(response)
        response_json = response.json()
        respondent_url = f"{self.url}/respond/human-surveys/{response_json.get('uuid')}"
        return {
            "name": response_json.get("name"),
            "uuid": response_json.get("uuid"),
            "admin_url": f"{self.url}/home/human-surveys/{response_json.get('uuid')}",
            "respondent_url": respondent_url,
            "preview_url": self._get_preview_url(respondent_url),
            "is_active": response_json.get("is_active"),
            "n_complete": response_json.get("n_complete"),
            "n_in_progress": response_json.get("n_in_progress"),
            "survey_uuid": response_json.get("survey_uuid"),
            "agent_list_uuid": response_json.get("agent_list_uuid"),
            "scenario_list_uuid": response_json.get("scenario_list_uuid"),
        }

    def create_human_survey_field_link(self, human_survey_uuid: Union[str, UUID]) -> dict:
        """Get the offline fieldworker link for the deployed questionnaire version."""
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/field-link", method="POST"
        )
        self._resolve_server_response(response)
        return response.json()

    def pause_human_survey(self, human_survey_uuid: Union[str, UUID]) -> dict:
        """
        Pause response collection for a human survey.

        New respondents who open the link are told the survey is closed. Anyone
        partway through can still finish. Pausing a survey that is already paused
        does nothing. Undo with ``resume_human_survey()``.

        Parameters:
            human_survey_uuid: UUID of the human survey.

        Returns:
            dict: ``uuid``, ``is_active`` (False), ``n_complete`` and
            ``n_in_progress`` (responses that can still be finished).

        Raises:
            CoopServerResponseError: If the survey doesn't exist or you don't own it.
        """
        return self._set_human_survey_active(human_survey_uuid, False)

    def resume_human_survey(self, human_survey_uuid: Union[str, UUID]) -> dict:
        """
        Resume response collection for a paused human survey.

        The link accepts new respondents again. Resuming a survey that isn't paused
        does nothing.

        Parameters:
            human_survey_uuid: UUID of the human survey.

        Returns:
            dict: ``uuid``, ``is_active`` (True), ``n_complete`` and
            ``n_in_progress``.

        Raises:
            CoopServerResponseError: If the survey doesn't exist or you don't own it.
        """
        return self._set_human_survey_active(human_survey_uuid, True)

    def _set_human_survey_active(
        self, human_survey_uuid: Union[str, UUID], is_active: bool
    ) -> dict:
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/active",
            method="PATCH",
            payload={"is_active": is_active},
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "uuid": data.get("uuid"),
            "is_active": data.get("is_active"),
            "n_complete": data.get("n_complete"),
            "n_in_progress": data.get("n_in_progress"),
        }

    def get_human_survey_qr_code(
        self,
        human_survey_uuid: Union[str, UUID],
    ) -> "QRCode":
        """
        Get a QR code for a human survey's respondent URL.

        Generates the QR code locally using the optional ``qrcode`` dependency
        (``pip install "qrcode[pil]"``).

        Parameters:
            human_survey_uuid: UUID of the human survey.

        Returns:
            QRCode: QR code for the survey respondent URL (displays in Jupyter).

        Example::

            coop = Coop()
            qr = coop.get_human_survey_qr_code("your-human-survey-uuid")
            qr.save("qr_code.png")
        """
        survey = self.get_human_survey(str(human_survey_uuid))

        try:
            import qrcode  # noqa: F401
            import PIL  # noqa: F401
        except ImportError as exc:
            from ..utilities.optional_packages import missing_package

            raise missing_package("Making a QR code", "qrcode[pil]", exc) from exc

        from ..scenarios.contrib.qr_code import QRCode

        return QRCode(survey["respondent_url"])

    @staticmethod
    def _parse_schedule_response(data: dict) -> dict:
        result = {
            "schedule_uuid": data.get("schedule_uuid"),
            "name": data.get("name"),
            "schedule_type": data.get("schedule_type"),
            "is_active": data.get("is_active"),
            "jobs_spawned": data.get("jobs_spawned"),
        }
        if data.get("schedule_type") == "one_time":
            result["run_at"] = data.get("run_at")
        else:
            result["next_run_at"] = data.get("next_run_at")
            result["cron_expression"] = data.get("cron_expression")
            result["timezone"] = data.get("timezone")
            result["termination"] = data.get("termination")
        if "routes" in data:
            result["routes"] = data.get("routes")
        return result

    def create_human_survey_delivery(
        self,
        human_survey_uuid: Union[str, UUID],
        name: str,
        routes: Optional[List] = None,
    ) -> dict:
        """
        Trigger a new email delivery job for a human survey's agent list.

        The survey must have an agent list with an email delivery channel configured.

        Args:
            name: Label for this delivery job on the server.
            routes: Optional list of RouteConfig objects controlling which channels
                are used. When omitted the server defaults to a single
                ``respondent_email`` route.

        Returns:
            dict: ``{"delivery_uuid": "<uuid>", "routes": [...]}``
        """
        from .coop_humanize_notifications import serialize_routes

        payload: Dict[str, Any] = {"name": name}
        if routes is not None:
            payload["routes"] = serialize_routes(routes)
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/deliveries",
            method="POST",
            payload=payload,
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "delivery_uuid": data.get("delivery_uuid"),
            "routes": data.get("routes", []),
        }

    def create_human_survey_one_time_schedule(
        self,
        human_survey_uuid: Union[str, UUID],
        name: str,
        run_at: Union[str, datetime],
        routes: Optional[List] = None,
    ) -> dict:
        """
        Create a one-time delivery schedule for a human survey's agent list.

        ``run_at`` may be a timezone-aware ``datetime`` or an ISO 8601 string. When a
        ``datetime`` is passed, it must include timezone information (not naive).

        Args:
            name: Label for this schedule on the server.
            routes: Optional list of RouteConfig objects. Defaults to
                ``respondent_email`` when omitted.

        Returns:
            dict: Metadata for the created schedule as returned by the server.
        """
        from .coop_humanize_notifications import serialize_routes

        if isinstance(run_at, datetime):
            self._human_survey_datetime_must_be_tz_aware(run_at, "run_at")
        run_at_serialized = (
            run_at.isoformat() if isinstance(run_at, datetime) else run_at
        )
        payload: Dict[str, Any] = {"name": name, "run_at": run_at_serialized}
        if routes is not None:
            payload["routes"] = serialize_routes(routes)
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/schedules/one-time",
            method="POST",
            payload=payload,
        )
        self._resolve_server_response(response)
        return self._parse_schedule_response(response.json())

    def create_human_survey_cron_schedule(
        self,
        human_survey_uuid: Union[str, UUID],
        name: str,
        cron_expression: str,
        timezone: str,
        *,
        max_jobs: Optional[int] = None,
        deadline: Optional[datetime] = None,
        start_at: Optional[Union[str, datetime]] = None,
        routes: Optional[List] = None,
    ) -> dict:
        """
        Create a cron delivery schedule for a human survey's agent list.

        The survey must have an agent list with an email delivery channel configured.

        Args:
            name: Label for this schedule on the server.

        ``cron_expression`` uses standard cron syntax (e.g. ``\"0 9 * * MON\"``).
        ``timezone`` is an IANA or server-supported timezone name for the cron.
        Provide exactly one of ``max_jobs`` (stop after that many delivery jobs) or
        ``deadline`` (timezone-aware datetime when the schedule ends).

        ``start_at`` is optional; if omitted, the server uses the current time as the
        reference to compute ``next_run_at``. When a ``datetime`` is passed, it must be
        timezone-aware, or use an ISO 8601 string.

        ``routes`` is an optional list of RouteConfig objects. Defaults to
        ``respondent_email`` when omitted.

        Returns:
            dict: Server fields such as ``schedule_uuid``, ``schedule_type``,
            ``next_run_at``, ``cron_expression``, ``timezone``, ``termination``,
            ``is_active``.
        """
        from .coop_humanize_notifications import serialize_routes

        term_payload = self.schedule_termination_payload(
            max_jobs,
            deadline,
            require_exactly_one=True,
        )
        payload: Dict[str, Any] = {
            "name": name,
            "cron_expression": cron_expression,
            "timezone": timezone,
            **term_payload,
        }
        if start_at is not None:
            if isinstance(start_at, datetime):
                self._human_survey_datetime_must_be_tz_aware(start_at, "start_at")
            payload["start_at"] = (
                start_at.isoformat() if isinstance(start_at, datetime) else start_at
            )
        if routes is not None:
            payload["routes"] = serialize_routes(routes)
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/schedules/cron",
            method="POST",
            payload=payload,
        )
        self._resolve_server_response(response)
        return self._parse_schedule_response(response.json())

    def get_human_survey_schedule(
        self,
        human_survey_uuid: Union[str, UUID],
        schedule_uuid: Union[str, UUID],
    ) -> dict:
        """
        Fetch a delivery schedule by UUID for a human survey.

        Returns:
            dict: Fields such as ``schedule_uuid``, ``schedule_type``, ``next_run_at``,
            ``cron_expression``, ``timezone``, ``termination``, ``is_active``,
            ``jobs_spawned``.
        """
        response = self._send_server_request(
            uri=(f"api/v0/human-surveys/{human_survey_uuid}/schedules/{schedule_uuid}"),
            method="GET",
        )
        self._resolve_server_response(response)
        return self._parse_schedule_response(response.json())

    def set_human_survey_schedule_active(
        self,
        human_survey_uuid: Union[str, UUID],
        schedule_uuid: Union[str, UUID],
        is_active: bool,
    ) -> dict:
        """
        Activate or deactivate a delivery schedule.

        For one-time schedules, reactivation may be rejected if ``run_at`` is in the
        past until you update ``run_at``. For recurring schedules, reactivation can
        advance ``next_run_at`` to the next future occurrence if it has passed.
        """
        response = self._send_server_request(
            uri=(
                f"api/v0/human-surveys/{human_survey_uuid}/schedules/"
                f"{schedule_uuid}/active"
            ),
            method="PATCH",
            payload={"is_active": is_active},
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "schedule_uuid": data.get("schedule_uuid"),
            "is_active": data.get("is_active"),
        }

    def update_human_survey_one_time_schedule(
        self,
        human_survey_uuid: Union[str, UUID],
        schedule_uuid: Union[str, UUID],
        run_at: Union[str, datetime],
    ) -> dict:
        """
        Update the ``run_at`` time of a one-time delivery schedule (ISO 8601 or
        timezone-aware datetime).
        """
        if isinstance(run_at, datetime):
            self._human_survey_datetime_must_be_tz_aware(run_at, "run_at")
        run_at_serialized = (
            run_at.isoformat() if isinstance(run_at, datetime) else run_at
        )
        response = self._send_server_request(
            uri=(
                f"api/v0/human-surveys/{human_survey_uuid}/schedules/"
                f"{schedule_uuid}/one-time"
            ),
            method="PATCH",
            payload={"run_at": run_at_serialized},
        )
        self._resolve_server_response(response)
        return self._parse_schedule_response(response.json())

    def update_human_survey_cron_schedule(
        self,
        human_survey_uuid: Union[str, UUID],
        schedule_uuid: Union[str, UUID],
        *,
        cron_expression: Optional[str] = None,
        timezone: Optional[str] = None,
        max_jobs: Optional[int] = None,
        deadline: Optional[datetime] = None,
        start_at: Optional[Union[str, datetime]] = None,
    ) -> dict:
        """
        Update a cron schedule's expression, timezone, termination, and/or anchor time.

        If ``cron_expression``, ``timezone``, or ``start_at`` is provided,
        ``next_run_at`` is recomputed on the server (with ``start_at`` defaulting to
        "now" when recomputing if omitted).

        At most one of ``max_jobs`` or ``deadline`` may be set in a single call; omit
        both to leave termination unchanged.
        """
        term_payload = self.schedule_termination_payload(
            max_jobs,
            deadline,
            require_exactly_one=False,
        )
        payload: Dict[str, Any] = {**term_payload}
        if cron_expression is not None:
            payload["cron_expression"] = cron_expression
        if timezone is not None:
            payload["timezone"] = timezone
        if start_at is not None:
            if isinstance(start_at, datetime):
                self._human_survey_datetime_must_be_tz_aware(start_at, "start_at")
            payload["start_at"] = (
                start_at.isoformat() if isinstance(start_at, datetime) else start_at
            )
        if not payload:
            raise CoopValueError(
                "Provide at least one of cron_expression, timezone, max_jobs, "
                "deadline, or start_at."
            )
        response = self._send_server_request(
            uri=(
                f"api/v0/human-surveys/{human_survey_uuid}/schedules/"
                f"{schedule_uuid}/cron"
            ),
            method="PATCH",
            payload=payload,
        )
        self._resolve_server_response(response)
        return self._parse_schedule_response(response.json())

    def patch_human_survey_schedule_respondent_email_route(
        self,
        human_survey_uuid: Union[str, UUID],
        schedule_uuid: Union[str, UUID],
        route_uuid: Union[str, UUID],
        *,
        delivery_template: Optional[str] = None,
        respondent_filter: Optional[Any] = None,
        subject: Optional[str] = None,
    ) -> dict:
        """
        Update the template, respondent filter, and/or subject on a respondent_email route.

        Fields omitted are left unchanged on the server.  Returns 400 if the
        route is not a ``respondent_email`` subtype.

        Args:
            human_survey_uuid: UUID of the human survey.
            schedule_uuid: UUID of the schedule the route belongs to.
            route_uuid: UUID of the route to patch.
            delivery_template: Optional new HTML template string.
            respondent_filter: Optional HumanizeRespondentFilter (or dict).
            subject: Optional email subject line (1–200 characters).
        """
        payload: Dict[str, Any] = {}
        if delivery_template is not None:
            payload["delivery_template"] = delivery_template
        if respondent_filter is not None:
            payload["respondent_filter"] = (
                respondent_filter.model_dump()
                if hasattr(respondent_filter, "model_dump")
                else respondent_filter
            )
        if subject is not None:
            payload["subject"] = subject
        if not payload:
            raise CoopValueError(
                "Provide at least one of: delivery_template, respondent_filter, subject."
            )
        response = self._send_server_request(
            uri=(
                f"api/v0/human-surveys/{human_survey_uuid}/schedules/"
                f"{schedule_uuid}/routes/{route_uuid}/respondent-email"
            ),
            method="PATCH",
            payload=payload,
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "route_uuid": data.get("route_uuid"),
            "delivery_template": data.get("delivery_template"),
            "respondent_filter": data.get("respondent_filter"),
            "subject": data.get("subject"),
        }

    def add_human_survey_schedule_route(
        self,
        human_survey_uuid: Union[str, UUID],
        schedule_uuid: Union[str, UUID],
        route_config: Any,
    ) -> dict:
        """
        Add a new route to an existing schedule.

        Args:
            human_survey_uuid: UUID of the human survey.
            schedule_uuid: UUID of the schedule to add the route to.
            route_config: A RouteConfig model instance (or dict) describing the
                channel, subtype, and config.

        Returns:
            dict: ``{"route_uuid": "<uuid>", "channel": "...", "subtype": "..."}``
        """
        payload = (
            route_config.model_dump(exclude_none=True)
            if hasattr(route_config, "model_dump")
            else route_config
        )
        response = self._send_server_request(
            uri=(
                f"api/v0/human-surveys/{human_survey_uuid}/schedules/"
                f"{schedule_uuid}/routes"
            ),
            method="POST",
            payload=payload,
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "route_uuid": data.get("route_uuid"),
            "channel": data.get("channel"),
            "subtype": data.get("subtype"),
        }

    def delete_human_survey_schedule_route(
        self,
        human_survey_uuid: Union[str, UUID],
        schedule_uuid: Union[str, UUID],
        route_uuid: Union[str, UUID],
    ) -> dict:
        """
        Delete a route from a schedule. The schedule itself is not affected.

        Args:
            human_survey_uuid: UUID of the human survey.
            schedule_uuid: UUID of the schedule the route belongs to.
            route_uuid: UUID of the route to delete.

        Returns:
            dict: ``{"deleted": "<route_uuid>"}``
        """
        response = self._send_server_request(
            uri=(
                f"api/v0/human-surveys/{human_survey_uuid}/schedules/"
                f"{schedule_uuid}/routes/{route_uuid}"
            ),
            method="DELETE",
        )
        self._resolve_server_response(response)
        data = response.json()
        return {"deleted": data.get("deleted")}

    def get_human_survey_delivery(
        self,
        human_survey_uuid: Union[str, UUID],
        delivery_uuid: Union[str, UUID],
    ) -> dict:
        """
        Fetch a delivery job by UUID for a human survey.

        Returns:
            dict: ``{"delivery_uuid", "status", "total_respondents",
            "processed_respondents", "sent_count", "failed_count",
            "started_at", "completed_at"}``
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/deliveries/{delivery_uuid}",
            method="GET",
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "delivery_uuid": data.get("delivery_uuid"),
            "status": data.get("status"),
            "total_respondents": data.get("total_respondents"),
            "processed_respondents": data.get("processed_respondents"),
            "sent_count": data.get("sent_count"),
            "failed_count": data.get("failed_count"),
            "started_at": data.get("started_at"),
            "completed_at": data.get("completed_at"),
        }

    def create_human_survey_callback(
        self,
        human_survey_uuid: Union[str, UUID],
        name: str,
        callback_type: str,
        routes: Optional[List] = None,
        max_fires: Optional[int] = None,
        answer_condition: Optional[Union[dict, "AnswerCondition"]] = None,
    ) -> dict:
        """
        Create an event-triggered callback for a human survey.

        human_survey.answer_matched requires an answer_condition, and
        human_survey.response_submitted accepts one (checked against the final
        answers). With a condition, the default route emails the survey owner,
        including for anonymous responses.

        Returns:
            dict: ``{"callback_uuid", "name", "callback_type", "event_config",
            "is_active", "fired_count", "max_fires", "routes": [...]}``
        """
        from .coop_humanize_notifications import AnswerCondition, serialize_routes

        payload: Dict[str, Any] = {"name": name, "callback_type": callback_type}
        if callback_type == "human_survey.answer_matched" and answer_condition is None:
            raise ValueError("human_survey.answer_matched requires an answer_condition.")
        if answer_condition is not None and callback_type not in (
            "human_survey.answer_matched", "human_survey.response_submitted"
        ):
            raise ValueError(
                "answer_condition is only supported for human_survey.answer_matched "
                "and human_survey.response_submitted."
            )
        if answer_condition is not None:
            payload["answer_condition"] = AnswerCondition.model_validate(answer_condition).model_dump()
        if routes is not None:
            payload["routes"] = serialize_routes(routes, callback=True)
        if max_fires is not None:
            payload["max_fires"] = max_fires
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/callbacks",
            method="POST",
            payload=payload,
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "callback_uuid": data.get("callback_uuid"),
            "name": data.get("name"),
            "callback_type": data.get("callback_type"),
            "event_config": data.get("event_config"),
            "is_active": data.get("is_active"),
            "fired_count": data.get("fired_count"),
            "max_fires": data.get("max_fires"),
            "routes": data.get("routes", []),
        }

    def get_human_survey_callback(
        self,
        human_survey_uuid: Union[str, UUID],
        callback_uuid: Union[str, UUID],
    ) -> dict:
        """
        Fetch a callback by UUID for a human survey.

        Returns:
            dict: ``{"callback_uuid", "name", "callback_type", "event_config",
            "is_active", "fired_count", "max_fires"}``
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/callbacks/{callback_uuid}",
            method="GET",
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "callback_uuid": data.get("callback_uuid"),
            "name": data.get("name"),
            "callback_type": data.get("callback_type"),
            "event_config": data.get("event_config"),
            "is_active": data.get("is_active"),
            "fired_count": data.get("fired_count"),
            "max_fires": data.get("max_fires"),
            "routes": data.get("routes", []),
        }

    def set_human_survey_callback_active(
        self,
        human_survey_uuid: Union[str, UUID],
        callback_uuid: Union[str, UUID],
        is_active: bool,
    ) -> dict:
        """Activate or deactivate a callback."""
        response = self._send_server_request(
            uri=(
                f"api/v0/human-surveys/{human_survey_uuid}/callbacks/"
                f"{callback_uuid}/active"
            ),
            method="PATCH",
            payload={"is_active": is_active},
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "callback_uuid": data.get("callback_uuid"),
            "is_active": data.get("is_active"),
        }

    def delete_human_survey_callback(
        self,
        human_survey_uuid: Union[str, UUID],
        callback_uuid: Union[str, UUID],
    ) -> dict:
        """
        Delete a callback (and its routes, via cascade).

        Returns:
            dict: ``{"deleted": "<callback_uuid>"}``
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/callbacks/{callback_uuid}",
            method="DELETE",
        )
        self._resolve_server_response(response)
        data = response.json()
        return {"deleted": data.get("deleted")}

    def get_human_survey_agent_list(
        self,
        human_survey_uuid: Union[str, UUID],
    ) -> dict:
        """
        Get the agent list config for a human survey.

        Returns:
            dict: ``{"agent_list_config": {"uuid", "description", "delivery_map",
            "anonymous", "allow_resubmit"}}`` — ``agent_list_config`` is ``None``
            when no agent list has been attached.
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/agent-list",
            method="GET",
        )
        self._resolve_server_response(response)
        data = response.json()
        raw = data.get("agent_list_config")
        agent_list_config = None
        if raw is not None:
            agent_list_config = {
                "uuid": raw.get("uuid"),
                "description": raw.get("description"),
                "delivery_map": raw.get("delivery_map"),
                "anonymous": raw.get("anonymous"),
                "allow_resubmit": raw.get("allow_resubmit"),
            }
        return {"agent_list_config": agent_list_config}

    def patch_human_survey_agent_list(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        delivery_map: Optional[Any] = None,
        anonymous: Optional[bool] = None,
        allow_resubmit: Optional[bool] = None,
    ) -> dict:
        """
        Update delivery_map, anonymous, and/or allow_resubmit on the agent list config.

        Fields omitted are left unchanged on the server.

        ``delivery_map`` may be a ``DeliveryMap`` model instance or a plain dict.

        Returns:
            dict: ``{"uuid", "description", "delivery_map", "anonymous",
            "allow_resubmit"}``
        """
        payload: Dict[str, Any] = {}
        if delivery_map is not None:
            payload["delivery_map"] = (
                delivery_map.model_dump(mode="json")
                if hasattr(delivery_map, "model_dump")
                else delivery_map
            )
        if anonymous is not None:
            payload["anonymous"] = anonymous
        if allow_resubmit is not None:
            payload["allow_resubmit"] = allow_resubmit
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/agent-list",
            method="PATCH",
            payload=payload,
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "uuid": data.get("uuid"),
            "description": data.get("description"),
            "delivery_map": data.get("delivery_map"),
            "anonymous": data.get("anonymous"),
            "allow_resubmit": data.get("allow_resubmit"),
        }

    def get_human_survey_agent_access(
        self,
        human_survey_uuid: Union[str, UUID],
    ) -> dict:
        """
        Get a human survey's agent-access config: whether AI agents may take it
        through its agent link, who produces the answers, and the guidance agents
        are given. Owner only.

        Parameters:
            human_survey_uuid: UUID of the human survey.

        Returns:
            dict: ``{"configured", "enabled", "participation_mode",
            "instructions", "question_settings"}``. ``configured`` is False when
            agent access has never been set; the other fields are then their
            defaults (disabled, ``"human_assisted"``, no guidance).

        Example:
            >>> access = coop.get_human_survey_agent_access("your-human-survey-uuid")  # doctest: +SKIP
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/agent-access",
            method="GET",
        )
        self._resolve_server_response(response)
        return response.json()

    def patch_human_survey_agent_access(
        self,
        human_survey_uuid: Union[str, UUID],
        partial_config: Dict[str, Any],
        survey: Optional["Survey"] = None,
    ) -> dict:
        """
        Partially update a human survey's agent-access config. Owner only.

        The ``partial_config`` is deep-merged into the stored config (the defaults,
        if it has never been set): nested dicts merge key-by-key, while scalars and
        explicit ``None`` replace the existing value, and fields left out are
        unchanged. A question set to ``None`` in ``question_settings`` has its
        settings removed. The merged result is validated as a whole, so unknown keys
        or invalid values are rejected.

        The config's fields: ``enabled`` (whether the agent link accepts new
        attempts), ``participation_mode`` (``"human_assisted"``,
        ``"authorized_context"`` or ``"autonomous"``), ``instructions`` (guidance
        for agents on the whole survey, at most 4,000 characters; in autonomous
        mode, how the agent should answer), and ``question_settings`` (per-question
        settings keyed by question name, e.g. ``{"improvements":
        {"instructions": "Name at least one specific change."}}``).

        The patch is validated before it's sent, and ``AgentAccessValidationError``
        is raised if a key or value isn't allowed. The server doesn't check question
        names, so pass ``survey`` to check that every question given settings is in
        it.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            partial_config: Partial agent-access config to deep-merge into the
                stored one.
            survey: The survey, to check question names in ``question_settings``
                against. Optional.

        Returns:
            dict: The stored config, as ``get_human_survey_agent_access`` returns it.

        Example:
            >>> coop.patch_human_survey_agent_access(  # doctest: +SKIP
            ...     "your-human-survey-uuid",
            ...     {"enabled": True, "participation_mode": "autonomous"},
            ... )
        """
        from .coop_agent_access import validate_agent_access_patch

        validate_agent_access_patch(partial_config, survey)
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/agent-access",
            method="PATCH",
            payload={"patch": partial_config},
        )
        self._resolve_server_response(response)
        return response.json()

    def get_human_survey_respondents(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        page: int = 1,
        page_size: int = 50,
        status: Optional[Union[str, List[str]]] = None,
        updated_since: Optional[Union[str, datetime]] = None,
        link_expired: Optional[bool] = None,
    ) -> dict:
        """
        Get the paginated respondent list for a human survey.

        Parameters:
            status: Keep respondents with these response statuses
                (``not_started``, ``in_progress``, ``completed``), as a list or a
                comma-separated string.
            updated_since: Keep respondents with response activity at or after this
                time, an aware datetime or ISO 8601 string (naive times are UTC).
                Pass the time of your previous read to get only what changed.
                Expiring or reopening a link is not response activity.
            link_expired: Keep respondents whose personal link is expired (True) or
                isn't (False).

        Returns:
            dict: ``{"respondents": [{"agent_index", "respondent_uuid", "url",
            "response_status", "started_at", "completed_at",
            "last_activity_at", "link_expired_at"}, ...], "total", "page",
            "page_size", "total_pages"}``. ``link_expired_at`` is when the link was
            expired. The other timestamps come from the respondent's responses
            (previews excluded). Each is None until it applies.
        """
        params: dict = {"page": page, "page_size": page_size}
        if status:
            params["status"] = status if isinstance(status, str) else ",".join(status)
        if updated_since is not None:
            params["updated_since"] = (
                updated_since.isoformat()
                if isinstance(updated_since, datetime)
                else updated_since
            )
        if link_expired is not None:
            params["link_expired"] = "true" if link_expired else "false"
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/respondents",
            method="GET",
            params=params,
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "respondents": data.get("respondents", []),
            "total": data.get("total"),
            "page": data.get("page"),
            "page_size": data.get("page_size"),
            "total_pages": data.get("total_pages"),
        }

    def _change_human_survey_respondent_links(
        self,
        action: str,
        human_survey_uuid: Union[str, UUID],
        respondent_uuids: Optional[Sequence[Union[str, UUID]]],
        agent_indexes: Optional[Sequence[int]],
    ) -> dict:
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/respondents/{action}",
            method="POST",
            payload={
                "respondent_uuids": [str(u) for u in respondent_uuids or []],
                "agent_indexes": [int(i) for i in agent_indexes or []],
            },
        )
        self._resolve_server_response(response)
        return response.json()

    def expire_human_survey_respondent_links(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        respondent_uuids: Optional[Sequence[Union[str, UUID]]] = None,
        agent_indexes: Optional[Sequence[int]] = None,
    ) -> dict:
        """
        Expire respondents' personal links, named by respondent uuid or agent index.

        A visit to an expired link shows the survey as closed. A respondent already
        partway through can still finish. Completed respondents are left unchanged.
        Nothing changes unless every named respondent belongs to the survey.

        Expiring a link doesn't change its respondent's ``response_status``.
        Survey emails skip a respondent whose link expired before they started.

        Returns:
            dict: ``{"changed": [...], "unchanged": [...]}``, each a list of
            ``{"agent_index", "respondent_uuid", "response_status",
            "link_expired_at"}``.
        """
        return self._change_human_survey_respondent_links(
            "expire", human_survey_uuid, respondent_uuids, agent_indexes
        )

    def reopen_human_survey_respondent_links(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        respondent_uuids: Optional[Sequence[Union[str, UUID]]] = None,
        agent_indexes: Optional[Sequence[int]] = None,
    ) -> dict:
        """
        Reopen expired personal links. Respondents whose links aren't expired are
        left unchanged.

        Returns:
            dict: ``{"changed": [...], "unchanged": [...]}`` as for
            :meth:`expire_human_survey_respondent_links`.
        """
        return self._change_human_survey_respondent_links(
            "reopen", human_survey_uuid, respondent_uuids, agent_indexes
        )

    def _get_all_human_survey_respondents(
        self,
        human_survey_uuid: Union[str, UUID],
        page_size: int = 100,
        status: Optional[Union[str, List[str]]] = None,
        updated_since: Optional[Union[str, datetime]] = None,
        link_expired: Optional[bool] = None,
    ) -> List[dict]:
        """Fetch every respondent record for a human survey, following pagination."""
        respondents: List[dict] = []
        page = 1
        while True:
            content = self.get_human_survey_respondents(
                human_survey_uuid=human_survey_uuid,
                page=page,
                page_size=page_size,
                status=status,
                updated_since=updated_since,
                link_expired=link_expired,
            )
            batch = content.get("respondents") or []
            respondents.extend(batch)
            total_pages = content.get("total_pages") or 1
            if not batch or page >= total_pages:
                break
            page += 1
        return respondents

    def get_human_survey_events(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        limit: int = 200,
        include_previews: bool = False,
    ) -> dict:
        """
        Get one batch of the events a human survey's custom JavaScript logged.

        Events are oldest first. Events from preview links are left out unless
        ``include_previews`` is true; each event says whether it came from one
        (``is_preview``).

        To continue, pass the returned ``next_cursor`` as ``after`` while
        ``has_more`` is true, with the same ``include_previews``. ``next_cursor``
        is returned even when nothing is left, so you can keep it and come back
        later for only the events that arrived since.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            after: Return only events after this one, given by its ``id``. Omit
                to start from the first event.
            limit: Events to return, at most 200.
            include_previews: Also return events from preview links, for checking
                a script while you build it.

        Returns:
            dict: ``{"events": [...], "next_cursor", "has_more"}``

        Example:
            >>> batch = coop.get_human_survey_events("your-human-survey-uuid")  # doctest: +SKIP
            >>> later = coop.get_human_survey_events(  # doctest: +SKIP
            ...     "your-human-survey-uuid", after=batch["next_cursor"]
            ... )
        """
        params: Dict[str, Any] = {
            "limit": limit,
            "include_previews": str(include_previews).lower(),
        }
        if after is not None:
            params["after"] = str(after)
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/events",
            method="GET",
            params=params,
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "events": data.get("events", []),
            "next_cursor": data.get("next_cursor"),
            "has_more": bool(data.get("has_more")),
        }

    def _iter_human_survey_event_batches(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        limit: int = 200,
        include_previews: bool = False,
    ) -> Iterator[dict]:
        """Yield batches from ``get_human_survey_events``, following the cursor to
        the end. Holds one batch at a time, so a caller writing each one out never
        has the whole log in memory."""
        while True:
            batch = self.get_human_survey_events(
                human_survey_uuid,
                after=after,
                limit=limit,
                include_previews=include_previews,
            )
            yield batch
            if not batch["has_more"]:
                return
            after = batch["next_cursor"]

    def get_all_human_survey_events(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        include_previews: bool = False,
    ) -> List[dict]:
        """
        Get every event a human survey's custom JavaScript logged, oldest first.

        Events that arrive while this runs are included, and none comes back twice.
        Events from preview links are left out unless ``include_previews`` is true.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            after: Return only events after this one, given by its ``id``. Pass
                the last event you already have to fetch just the new ones.
            include_previews: Also return events from preview links, each marked
                ``is_preview``.

        Returns:
            list[dict]: One dict per event.

        Example:
            >>> events = coop.get_all_human_survey_events("your-human-survey-uuid")  # doctest: +SKIP
        """
        return [
            event
            for batch in self._iter_human_survey_event_batches(
                human_survey_uuid, after=after, include_previews=include_previews
            )
            for event in batch["events"]
        ]

    def count_human_survey_events(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        include_previews: bool = False,
    ) -> int:
        """
        How many events a human survey's custom JavaScript has logged. Events from
        preview links are counted only if ``include_previews`` is true.

        The count is as of this call. On a survey still collecting, fetching the
        events afterwards can return more.

        Example:
            >>> coop.count_human_survey_events("your-human-survey-uuid")  # doctest: +SKIP
            48210
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/events/count",
            method="GET",
            params={"include_previews": str(include_previews).lower()},
        )
        self._resolve_server_response(response)
        return int(response.json().get("total", 0))

    def get_human_survey_state(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        scope: Optional[str] = None,
        preview: bool = False,
    ) -> dict:
        """
        Get what a human survey's shared state holds now.

        A scope is a group of respondents who share one copy of the state: all of
        them, or for example those from one country. The result covers one scope.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            scope: The ``key`` of the scope to return, from
                ``get_all_human_survey_state_scopes``. Omit for the one used last.
            preview: Return the state that the survey's previews share, instead of
                its respondents'.

        Returns:
            dict: ``scope`` (``key`` and ``value``, or None before the first
            response), ``machines`` (each one's ``name``, current ``values`` and
            whether it ``is_complete``) and ``summary`` (``results``, the number of
            writes that were ``applied``, ``noop`` or ``rejected``;
            ``responses_with_a_change``; ``last_changed_at``).

        Raises:
            CoopServerResponseError: If the survey doesn't use shared state, or
                nobody has used the scope.

        Example:
            >>> state = coop.get_human_survey_state("your-human-survey-uuid")  # doctest: +SKIP
            >>> {m["name"]: m["values"] for m in state["machines"]}  # doctest: +SKIP
        """
        params: Dict[str, Any] = {"preview": str(preview).lower()}
        if scope is not None:
            params["scope"] = scope
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/state",
            method="GET",
            params=params,
        )
        self._resolve_server_response(response)
        return response.json()

    def get_human_survey_state_scopes(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        limit: int = 200,
        preview: bool = False,
    ) -> dict:
        """
        Get one batch of the shared-state scopes respondents have used, in the order
        each was first used.

        To continue, pass the returned ``next_cursor`` as ``after`` while
        ``has_more`` is true, with the same ``preview``.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            after: Return only scopes after this one, given by its ``key``. Omit to
                start from the first.
            limit: Scopes to return, at most 200.
            preview: Return the scopes that previews have used, instead of
                respondents'.

        Returns:
            dict: ``{"scopes": [...], "next_cursor", "has_more"}``. A scope's
            ``value`` is what its respondents have in common, such as a country, and
            ``key`` is the text to pass as ``scope`` to the other methods.

        Example:
            >>> batch = coop.get_human_survey_state_scopes("your-human-survey-uuid")  # doctest: +SKIP
        """
        params: Dict[str, Any] = {"limit": limit, "preview": str(preview).lower()}
        if after is not None:
            params["after"] = after
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/state/scopes",
            method="GET",
            params=params,
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "scopes": data.get("scopes", []),
            "next_cursor": data.get("next_cursor"),
            "has_more": bool(data.get("has_more")),
        }

    def _iter_human_survey_state_scope_batches(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        **options: Any,
    ) -> Iterator[dict]:
        """Yield batches from ``get_human_survey_state_scopes``, following the cursor
        to the end."""
        while True:
            batch = self.get_human_survey_state_scopes(
                human_survey_uuid, after=after, **options
            )
            yield batch
            if not batch["has_more"]:
                return
            after = batch["next_cursor"]

    def get_all_human_survey_state_scopes(
        self, human_survey_uuid: Union[str, UUID], *, preview: bool = False
    ) -> List[dict]:
        """
        Get every shared-state scope respondents have used, in the order each was
        first used.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            preview: Return the scopes that previews have used, instead of
                respondents'.

        Returns:
            list[dict]: One dict per scope, with its ``key`` and ``value``.

        Example:
            >>> scopes = coop.get_all_human_survey_state_scopes("your-human-survey-uuid")  # doctest: +SKIP
        """
        return [
            scope
            for batch in self._iter_human_survey_state_scope_batches(
                human_survey_uuid, preview=preview
            )
            for scope in batch["scopes"]
        ]

    def get_human_survey_state_events(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        limit: int = 200,
        response_uuid: Optional[Union[str, UUID]] = None,
        machine: Optional[str] = None,
        scope: Optional[str] = None,
        result: Optional[Literal["applied", "noop", "rejected", "read"]] = None,
        preview: bool = False,
    ) -> dict:
        """
        Get one batch of a human survey's reads and writes of shared state, oldest
        first.

        To continue, pass the returned ``next_cursor`` as ``after`` while
        ``has_more`` is true, with the same filters. ``next_cursor`` is returned
        even when nothing is left, so you can keep it and come back later for only
        the events that happened since.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            after: Return only events after this one, given by its ``id``. Omit to
                start from the first.
            limit: Events to return, at most 200.
            response_uuid: Return only this response's events. It's the
                ``agent.response_uuid`` of the survey's results.
            machine: Return only events of the machine with this name.
            scope: Return only events in the scope with this ``key``, from
                ``get_all_human_survey_state_scopes``.
            result: Return only reads (``"read"``), or only writes that changed
                something (``"applied"``), changed nothing (``"noop"``) or were
                refused (``"rejected"``).
            preview: Return the previews' events, instead of respondents'.

        Returns:
            dict: ``{"events": [...], "next_cursor", "has_more"}``. Each event has
            its ``id``, time (``at``), ``response_uuid``, ``scope``, ``machine`` and
            ``result``, and the ``question`` it ran before or after (``position``).
            A write has its ``command``, ``inputs``, ``changes`` and, if refused, a
            ``reason_code``. A read has the ``value`` it gave the survey page.

        Example:
            >>> batch = coop.get_human_survey_state_events(  # doctest: +SKIP
            ...     "your-human-survey-uuid", result="rejected"
            ... )
        """
        params: Dict[str, Any] = {"limit": limit, "preview": str(preview).lower()}
        filters = {
            "after": after,
            "response_uuid": response_uuid,
            "machine": machine,
            "scope": scope,
            "result": result,
        }
        params.update(
            {name: str(value) for name, value in filters.items() if value is not None}
        )
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/state/events",
            method="GET",
            params=params,
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "events": data.get("events", []),
            "next_cursor": data.get("next_cursor"),
            "has_more": bool(data.get("has_more")),
        }

    def _iter_human_survey_state_event_batches(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        **options: Any,
    ) -> Iterator[dict]:
        """Yield batches from ``get_human_survey_state_events``, following the cursor
        to the end. Holds one batch at a time, so a caller writing each one out never
        has the whole log in memory."""
        while True:
            batch = self.get_human_survey_state_events(
                human_survey_uuid, after=after, **options
            )
            yield batch
            if not batch["has_more"]:
                return
            after = batch["next_cursor"]

    def get_all_human_survey_state_events(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        response_uuid: Optional[Union[str, UUID]] = None,
        machine: Optional[str] = None,
        scope: Optional[str] = None,
        result: Optional[Literal["applied", "noop", "rejected", "read"]] = None,
        preview: bool = False,
    ) -> List[dict]:
        """
        Get every read and write of a human survey's shared state, oldest first, with
        the filters of ``get_human_survey_state_events``.

        Events that happen while this runs are included, and none comes back twice.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            after: Return only events after this one, given by its ``id``. Pass the
                last event you already have to fetch just the new ones.
            response_uuid: Return only this response's events.
            machine: Return only events of the machine with this name.
            scope: Return only events in the scope with this ``key``.
            result: Return only events with this result.
            preview: Return the previews' events, instead of respondents'.

        Returns:
            list[dict]: One dict per event.

        Example:
            >>> reads = coop.get_all_human_survey_state_events(  # doctest: +SKIP
            ...     "your-human-survey-uuid", machine="balance", result="read"
            ... )
            >>> {e["response_uuid"]: e["value"] for e in reads}  # doctest: +SKIP
        """
        return [
            event
            for batch in self._iter_human_survey_state_event_batches(
                human_survey_uuid,
                after=after,
                response_uuid=response_uuid,
                machine=machine,
                scope=scope,
                result=result,
                preview=preview,
            )
            for event in batch["events"]
        ]

    def get_human_survey_interactions(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        limit: int = 100,
        response_uuid: Optional[Union[str, UUID]] = None,
        include_previews: bool = False,
    ) -> dict:
        """
        Get one batch of a human survey's interaction trace: what each respondent
        did on a survey with the AI assistant on.

        One row per recorded interaction: pages shown and submitted, answers
        edited, messages sent to the assistant and how their replies ended,
        whether the form took the assistant's edits, and events that could not be
        recorded, with why. Each row's ``type`` says which, and decides its other fields. Rows
        come in the order they were received, not the order they happened: sort a
        response's rows by ``session_started_at``, then ``seq``, for that. Rows from preview
        links are left out unless ``include_previews`` is
        true; each row says whether it came from one (``is_preview``).

        To continue, pass the returned ``next_cursor`` as ``after`` while
        ``has_more`` is true, with the same filters. ``next_cursor`` is returned
        even when nothing is left, so you can keep it and come back later for only
        the rows that arrived since.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            after: Return only rows after this one, given by its ``id``. Omit to
                start from the first.
            limit: Rows to return, at most 100.
            response_uuid: Return only this response's rows.
            include_previews: Also return rows from preview links.

        Returns:
            dict: ``{"interactions": [...], "next_cursor", "has_more"}``

        Example:
            >>> batch = coop.get_human_survey_interactions("your-human-survey-uuid")  # doctest: +SKIP
        """
        params: Dict[str, Any] = {
            "limit": limit,
            "include_previews": str(include_previews).lower(),
        }
        if after is not None:
            params["after"] = str(after)
        if response_uuid is not None:
            params["response_uuid"] = str(response_uuid)
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/interactions",
            method="GET",
            params=params,
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "interactions": data.get("interactions", []),
            "next_cursor": data.get("next_cursor"),
            "has_more": bool(data.get("has_more")),
        }

    def _iter_human_survey_interaction_batches(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        limit: int = 100,
        response_uuid: Optional[Union[str, UUID]] = None,
        include_previews: bool = False,
    ) -> Iterator[dict]:
        """Yield batches from ``get_human_survey_interactions``, following the cursor
        to the end. Holds one batch at a time, so a caller writing each one out never
        has the whole trace in memory."""
        while True:
            batch = self.get_human_survey_interactions(
                human_survey_uuid,
                after=after,
                limit=limit,
                response_uuid=response_uuid,
                include_previews=include_previews,
            )
            yield batch
            if not batch["has_more"]:
                return
            after = batch["next_cursor"]

    def get_all_human_survey_interactions(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        response_uuid: Optional[Union[str, UUID]] = None,
        include_previews: bool = False,
    ) -> List[dict]:
        """
        Get a human survey's whole interaction trace, in the order the rows were
        received. Sort a response's rows by ``session_started_at``, then ``seq``, for the order
        they happened.

        Rows that arrive while this runs are included, and none comes back twice.
        Rows from preview links are left out unless ``include_previews`` is true.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            after: Return only rows after this one, given by its ``id``. Pass the
                last row you already have to fetch just the new ones.
            response_uuid: Return only this response's rows.
            include_previews: Also return rows from preview links, each marked
                ``is_preview``.

        Returns:
            list[dict]: One dict per interaction.

        Example:
            >>> rows = coop.get_all_human_survey_interactions("your-human-survey-uuid")  # doctest: +SKIP
        """
        return [
            row
            for batch in self._iter_human_survey_interaction_batches(
                human_survey_uuid,
                after=after,
                response_uuid=response_uuid,
                include_previews=include_previews,
            )
            for row in batch["interactions"]
        ]

    def count_human_survey_interactions(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        response_uuid: Optional[Union[str, UUID]] = None,
        include_previews: bool = False,
    ) -> int:
        """
        How many interactions a human survey has recorded. Rows from preview links
        are counted only if ``include_previews`` is true.

        The count is as of this call. On a survey still collecting, fetching the
        rows afterwards can return more.

        Example:
            >>> coop.count_human_survey_interactions("your-human-survey-uuid")  # doctest: +SKIP
            1830
        """
        params: Dict[str, Any] = {"include_previews": str(include_previews).lower()}
        if response_uuid is not None:
            params["response_uuid"] = str(response_uuid)
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/interactions/count",
            method="GET",
            params=params,
        )
        self._resolve_server_response(response)
        return int(response.json().get("total", 0))

    def get_human_survey_assistant_summary(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        include_previews: bool = False,
    ) -> dict:
        """
        Get a human survey's AI assistant data in numbers: enough for a first look,
        and to decide what else to fetch.

        - ``respondents``: ``responses``, those ``offered`` the assistant, and those
          who ``chatted``.
        - ``turns``: ``listed`` (as the turns download lists them), ``pending``
          (still replying, or ended in the last few seconds), by ``status``, replies
          the respondent saw ``ended`` as ``stopped``, ``dropped`` or ``refused``,
          and ``respondents_with_failed``.
        - ``edits``: the assistant's edits ``sent`` to the form, by ``outcome``, and
          ``rejected``.
        - ``trace``: the interaction trace's ``rows``, ``sessions`` and
          ``truncated_sessions``.
        - ``settings_versions``: how many versions of the assistant's settings
          pages were served with, question overrides aside. More than one means the
          settings changed during fielding.
        - ``credits``: what the turns cost, for the survey's owner only.

        Also ``as_of`` and ``last_activity_at``. Previews are left out unless
        ``include_previews`` is true.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            include_previews: Also count preview links.

        Returns:
            dict: The summary.

        Example:
            >>> summary = coop.get_human_survey_assistant_summary("your-human-survey-uuid")  # doctest: +SKIP
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/assistant/summary",
            method="GET",
            params={"include_previews": str(include_previews).lower()},
        )
        self._resolve_server_response(response)
        return response.json()

    def get_human_survey_assistant_threads(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        limit: int = 100,
        response_uuid: Optional[Union[str, UUID]] = None,
        include_previews: bool = False,
    ) -> dict:
        """
        Get one batch of a human survey's AI assistant threads, in the order they
        began.

        One row per response the assistant was offered to, whether or not the
        respondent chatted: the response's status (``response_status``), when the
        assistant was first offered (``offered_at``), the response's last activity,
        how many turns are listed for it (``turns``; 0 if they never chatted), its
        trace state, and, for the survey's owner, ``credits``. Rows from preview
        links are left out unless ``include_previews`` is true.

        To continue, pass the returned ``next_cursor`` as ``after`` while
        ``has_more`` is true, with the same filters.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            after: Return only threads after this one, given by its ``thread``. Omit
                to start from the first.
            limit: Rows to return, at most 100.
            response_uuid: Return only this response's thread.
            include_previews: Also return threads from preview links.

        Returns:
            dict: ``{"threads": [...], "next_cursor", "has_more"}``

        Example:
            >>> batch = coop.get_human_survey_assistant_threads("your-human-survey-uuid")  # doctest: +SKIP
        """
        params: Dict[str, Any] = {
            "limit": limit,
            "include_previews": str(include_previews).lower(),
        }
        if after is not None:
            params["after"] = str(after)
        if response_uuid is not None:
            params["response_uuid"] = str(response_uuid)
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/assistant/threads",
            method="GET",
            params=params,
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "threads": data.get("threads", []),
            "next_cursor": data.get("next_cursor"),
            "has_more": bool(data.get("has_more")),
        }

    def _iter_human_survey_assistant_thread_batches(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        limit: int = 100,
        response_uuid: Optional[Union[str, UUID]] = None,
        include_previews: bool = False,
    ) -> Iterator[dict]:
        """Yield batches from ``get_human_survey_assistant_threads``, following the
        cursor to the end."""
        while True:
            batch = self.get_human_survey_assistant_threads(
                human_survey_uuid,
                after=after,
                limit=limit,
                response_uuid=response_uuid,
                include_previews=include_previews,
            )
            yield batch
            if not batch["has_more"]:
                return
            after = batch["next_cursor"]

    def get_all_human_survey_assistant_threads(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        response_uuid: Optional[Union[str, UUID]] = None,
        include_previews: bool = False,
    ) -> List[dict]:
        """
        Get every AI assistant thread of a human survey, in the order they began:
        one per response the assistant was offered to, whether or not the
        respondent chatted. Threads from preview links are left out unless
        ``include_previews`` is true.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            after: Return only threads after this one, given by its ``thread``.
            response_uuid: Return only this response's thread.
            include_previews: Also return threads from preview links, each marked
                ``is_preview``.

        Returns:
            list[dict]: One dict per thread.

        Example:
            >>> threads = coop.get_all_human_survey_assistant_threads("your-human-survey-uuid")  # doctest: +SKIP
        """
        return [
            row
            for batch in self._iter_human_survey_assistant_thread_batches(
                human_survey_uuid,
                after=after,
                response_uuid=response_uuid,
                include_previews=include_previews,
            )
            for row in batch["threads"]
        ]

    def get_human_survey_assistant_pages(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        limit: int = 100,
        response_uuid: Optional[Union[str, UUID]] = None,
        include_previews: bool = False,
    ) -> dict:
        """
        Get one batch of the pages a human survey served with the AI assistant on,
        in the order they were served.

        One row per page: its questions, status, when it was served and closed,
        the ``config`` its turns ran on, whether the chat was shown
        (``chat_shown``, and ``hidden_by`` when it wasn't), and which questions the
        assistant could fill (``fillable_questions``, and ``not_fillable`` with why
        not the rest). A page is named by ``response_uuid`` and ``page_id``
        together. Rows from preview links are left out unless
        ``include_previews`` is true.

        To continue, pass the returned ``next_cursor`` as ``after`` while
        ``has_more`` is true, with the same filters.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            after: Return only pages after this one, given as the last page's
                ``next_cursor``. Omit to start from the first.
            limit: Rows to return, at most 100.
            response_uuid: Return only this response's pages.
            include_previews: Also include preview links.

        Returns:
            dict: ``{"pages": [...], "next_cursor", "has_more"}``

        Example:
            >>> batch = coop.get_human_survey_assistant_pages("your-human-survey-uuid")  # doctest: +SKIP
        """
        params: Dict[str, Any] = {
            "limit": limit,
            "include_previews": str(include_previews).lower(),
        }
        if after is not None:
            params["after"] = str(after)
        if response_uuid is not None:
            params["response_uuid"] = str(response_uuid)
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/assistant/pages",
            method="GET",
            params=params,
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "pages": data.get("pages", []),
            "next_cursor": data.get("next_cursor"),
            "has_more": bool(data.get("has_more")),
        }

    def _iter_human_survey_assistant_page_batches(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        limit: int = 100,
        response_uuid: Optional[Union[str, UUID]] = None,
        include_previews: bool = False,
    ) -> Iterator[dict]:
        """Yield batches from ``get_human_survey_assistant_pages``, following the
        cursor to the end."""
        while True:
            batch = self.get_human_survey_assistant_pages(
                human_survey_uuid,
                after=after,
                limit=limit,
                response_uuid=response_uuid,
                include_previews=include_previews,
            )
            yield batch
            if not batch["has_more"]:
                return
            after = batch["next_cursor"]

    def get_all_human_survey_assistant_pages(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        response_uuid: Optional[Union[str, UUID]] = None,
        include_previews: bool = False,
    ) -> List[dict]:
        """
        Get every page a human survey served with the AI assistant on, in
        the order they were served. Pages from preview links are left out unless
        ``include_previews`` is true.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            after: Return only pages after this one, given as the last page's
                ``next_cursor``.
            response_uuid: Return only this response's pages.
            include_previews: Also include preview links; pages are marked
                ``is_preview``.

        Returns:
            list[dict]: One dict per page.

        Example:
            >>> pages = coop.get_all_human_survey_assistant_pages("your-human-survey-uuid")  # doctest: +SKIP
        """
        return [
            row
            for batch in self._iter_human_survey_assistant_page_batches(
                human_survey_uuid,
                after=after,
                response_uuid=response_uuid,
                include_previews=include_previews,
            )
            for row in batch["pages"]
        ]

    def get_human_survey_assistant_configs(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        limit: int = 20,
        response_uuid: Optional[Union[str, UUID]] = None,
        include_previews: bool = False,
    ) -> dict:
        """
        Get one batch of the AI assistant configs a human survey's pages were
        served with, in the order each was first served.

        One row per config: the survey's assistant settings with one page's
        question overrides, defaults filled in, as served (``settings``), when it
        was first served, and how many pages ran on it. Pages with the same
        settings and overrides share a config, so a survey with question
        overrides has several even when nothing changed during fielding. Only
        configs with a page within the filters are listed.

        To continue, pass the returned ``next_cursor`` as ``after`` while
        ``has_more`` is true, with the same filters.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            after: Return only configs after this one, given by its ``config``. Omit to start from the first.
            limit: Rows to return, at most 20.
            response_uuid: Return only the configs this response's pages ran on.
            include_previews: Also include preview links.

        Returns:
            dict: ``{"configs": [...], "next_cursor", "has_more"}``

        Example:
            >>> batch = coop.get_human_survey_assistant_configs("your-human-survey-uuid")  # doctest: +SKIP
        """
        params: Dict[str, Any] = {
            "limit": limit,
            "include_previews": str(include_previews).lower(),
        }
        if after is not None:
            params["after"] = str(after)
        if response_uuid is not None:
            params["response_uuid"] = str(response_uuid)
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/assistant/configs",
            method="GET",
            params=params,
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "configs": data.get("configs", []),
            "next_cursor": data.get("next_cursor"),
            "has_more": bool(data.get("has_more")),
        }

    def _iter_human_survey_assistant_config_batches(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        limit: int = 20,
        response_uuid: Optional[Union[str, UUID]] = None,
        include_previews: bool = False,
    ) -> Iterator[dict]:
        """Yield batches from ``get_human_survey_assistant_configs``, following the
        cursor to the end."""
        while True:
            batch = self.get_human_survey_assistant_configs(
                human_survey_uuid,
                after=after,
                limit=limit,
                response_uuid=response_uuid,
                include_previews=include_previews,
            )
            yield batch
            if not batch["has_more"]:
                return
            after = batch["next_cursor"]

    def get_all_human_survey_assistant_configs(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        response_uuid: Optional[Union[str, UUID]] = None,
        include_previews: bool = False,
    ) -> List[dict]:
        """
        Get every AI assistant config a human survey's pages were served
        with, in the order each was first served.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            after: Return only configs after this one, given by its ``config``.
            response_uuid: Return only the configs this response's pages ran on.
            include_previews: Also include preview links; pages are marked
                ``is_preview``.

        Returns:
            list[dict]: One dict per config.

        Example:
            >>> configs = coop.get_all_human_survey_assistant_configs("your-human-survey-uuid")  # doctest: +SKIP
        """
        return [
            row
            for batch in self._iter_human_survey_assistant_config_batches(
                human_survey_uuid,
                after=after,
                response_uuid=response_uuid,
                include_previews=include_previews,
            )
            for row in batch["configs"]
        ]

    def get_human_survey_assistant_turns(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        limit: int = 100,
        response_uuid: Optional[Union[str, UUID]] = None,
        include_previews: bool = False,
    ) -> dict:
        """
        Get one batch of a human survey's AI assistant turns, in the order they
        ended.

        One row per respondent message the assistant answered: how it ended
        (``status``, and ``ended`` as the respondent saw it), when it was sent,
        started replying and ended, its model, calls and tokens, how many edits it
        sent and how many were rejected, the error of a failed turn, and, for the
        survey's owner, ``credits``. No message text. A turn appears a few seconds
        after it ends. Rows from preview links are left out unless
        ``include_previews`` is true.

        To continue, pass the returned ``next_cursor`` as ``after`` while
        ``has_more`` is true, with the same filters.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            after: Return only turns after this one, given by its ``turn``. Omit to
                start from the first.
            limit: Rows to return, at most 100.
            response_uuid: Return only this response's turns.
            include_previews: Also return turns from preview links.

        Returns:
            dict: ``{"turns": [...], "next_cursor", "has_more"}``

        Example:
            >>> batch = coop.get_human_survey_assistant_turns("your-human-survey-uuid")  # doctest: +SKIP
        """
        params: Dict[str, Any] = {
            "limit": limit,
            "include_previews": str(include_previews).lower(),
        }
        if after is not None:
            params["after"] = str(after)
        if response_uuid is not None:
            params["response_uuid"] = str(response_uuid)
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/assistant/turns",
            method="GET",
            params=params,
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "turns": data.get("turns", []),
            "next_cursor": data.get("next_cursor"),
            "has_more": bool(data.get("has_more")),
        }

    def _iter_human_survey_assistant_turn_batches(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        limit: int = 100,
        response_uuid: Optional[Union[str, UUID]] = None,
        include_previews: bool = False,
    ) -> Iterator[dict]:
        """Yield batches from ``get_human_survey_assistant_turns``, following the
        cursor to the end."""
        while True:
            batch = self.get_human_survey_assistant_turns(
                human_survey_uuid,
                after=after,
                limit=limit,
                response_uuid=response_uuid,
                include_previews=include_previews,
            )
            yield batch
            if not batch["has_more"]:
                return
            after = batch["next_cursor"]

    def get_all_human_survey_assistant_turns(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        response_uuid: Optional[Union[str, UUID]] = None,
        include_previews: bool = False,
    ) -> List[dict]:
        """
        Get every ended AI assistant turn of a human survey, in the order they
        ended. Turns from preview links are left out unless ``include_previews`` is
        true.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            after: Return only turns after this one, given by its ``turn``. Pass the
                last turn you already have to fetch just the new ones.
            response_uuid: Return only this response's turns.
            include_previews: Also return turns from preview links, each marked
                ``is_preview``.

        Returns:
            list[dict]: One dict per turn.

        Example:
            >>> turns = coop.get_all_human_survey_assistant_turns("your-human-survey-uuid")  # doctest: +SKIP
        """
        return [
            row
            for batch in self._iter_human_survey_assistant_turn_batches(
                human_survey_uuid,
                after=after,
                response_uuid=response_uuid,
                include_previews=include_previews,
            )
            for row in batch["turns"]
        ]

    def get_human_survey_assistant_edits(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        limit: int = 100,
        response_uuid: Optional[Union[str, UUID]] = None,
        turn: Optional[Union[str, UUID]] = None,
        include_previews: bool = False,
    ) -> dict:
        """
        Get one batch of the answers a human survey's AI assistant asked to fill
        in, in the order their turns ended.

        One row per edit, including those that were rejected: the question and
        value, whether it was sent to the form (``server_outcome``) or rejected and
        why (``rejection``), and, for a sent edit, its latest ``outcome`` in the
        form: ``applied``, ``skipped`` (with ``reason``), ``undone``, or ``sent``
        while the respondent's browser hasn't reported one. An outcome can still
        change until the page is submitted. Edits appear a few seconds after their
        turn ends. Rows from preview links are left out unless ``include_previews``
        is true.

        To continue, pass the returned ``next_cursor`` as ``after`` while
        ``has_more`` is true, with the same filters.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            after: Return only edits after this one, given by its ``edit``. Omit to
                start from the first.
            limit: Rows to return, at most 100.
            response_uuid: Return only this response's edits.
            turn: Return only this turn's edits.
            include_previews: Also return edits from preview links.

        Returns:
            dict: ``{"edits": [...], "next_cursor", "has_more"}``

        Example:
            >>> batch = coop.get_human_survey_assistant_edits("your-human-survey-uuid")  # doctest: +SKIP
        """
        params: Dict[str, Any] = {
            "limit": limit,
            "include_previews": str(include_previews).lower(),
        }
        if after is not None:
            params["after"] = str(after)
        if response_uuid is not None:
            params["response_uuid"] = str(response_uuid)
        if turn is not None:
            params["turn"] = str(turn)
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/assistant/edits",
            method="GET",
            params=params,
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "edits": data.get("edits", []),
            "next_cursor": data.get("next_cursor"),
            "has_more": bool(data.get("has_more")),
        }

    def _iter_human_survey_assistant_edit_batches(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        limit: int = 100,
        response_uuid: Optional[Union[str, UUID]] = None,
        turn: Optional[Union[str, UUID]] = None,
        include_previews: bool = False,
    ) -> Iterator[dict]:
        """Yield batches from ``get_human_survey_assistant_edits``, following the
        cursor to the end."""
        while True:
            batch = self.get_human_survey_assistant_edits(
                human_survey_uuid,
                after=after,
                limit=limit,
                response_uuid=response_uuid,
                turn=turn,
                include_previews=include_previews,
            )
            yield batch
            if not batch["has_more"]:
                return
            after = batch["next_cursor"]

    def get_all_human_survey_assistant_edits(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        response_uuid: Optional[Union[str, UUID]] = None,
        turn: Optional[Union[str, UUID]] = None,
        include_previews: bool = False,
    ) -> List[dict]:
        """
        Get every answer a human survey's AI assistant asked to fill in, rejected
        ones included, in the order their turns ended. Edits from preview links
        are left out unless ``include_previews`` is true.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            after: Return only edits after this one, given by its ``edit``. Pass the
                last edit you already have to fetch just the new ones.
            response_uuid: Return only this response's edits.
            turn: Return only this turn's edits.
            include_previews: Also return edits from preview links, each marked
                ``is_preview``.

        Returns:
            list[dict]: One dict per edit.

        Example:
            >>> edits = coop.get_all_human_survey_assistant_edits("your-human-survey-uuid")  # doctest: +SKIP
        """
        return [
            row
            for batch in self._iter_human_survey_assistant_edit_batches(
                human_survey_uuid,
                after=after,
                response_uuid=response_uuid,
                turn=turn,
                include_previews=include_previews,
            )
            for row in batch["edits"]
        ]

    def get_human_survey_assistant_messages(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        limit: int = 100,
        response_uuid: Optional[Union[str, UUID]] = None,
        turn: Optional[Union[str, UUID]] = None,
        include_previews: bool = False,
    ) -> dict:
        """
        Get one batch of a human survey's AI assistant conversations: what the chat
        showed, one row per thing in it.

        Each turn's rows come together, in the order the chat showed them (``seq``):
        the respondent's message (``respondent_message``), the reply's text
        (``assistant_text``) and a receipt for each answer it filled
        (``edit_receipt``), in the order they came, then what the respondent was told
        if the reply failed (``notice``). Each row's ``kind`` says which, and decides
        its other fields. A turn appears a few seconds after it ends; one response's
        turns come in the order they were sent. Rows from preview links are left out
        unless ``include_previews`` is true.

        To continue, pass the returned ``next_cursor`` as ``after`` while
        ``has_more`` is true, with the same filters.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            after: Return only turns after this one, given by its ``turn``. Omit to
                start from the first.
            limit: Turns to return, at most 100. A turn is never split across
                batches.
            response_uuid: Return only this response's conversation.
            turn: Return only this turn's rows.
            include_previews: Also return rows from preview links.

        Returns:
            dict: ``{"messages": [...], "next_cursor", "has_more"}``

        Example:
            >>> batch = coop.get_human_survey_assistant_messages("your-human-survey-uuid")  # doctest: +SKIP
        """
        params: Dict[str, Any] = {
            "limit": limit,
            "include_previews": str(include_previews).lower(),
        }
        if after is not None:
            params["after"] = str(after)
        if response_uuid is not None:
            params["response_uuid"] = str(response_uuid)
        if turn is not None:
            params["turn"] = str(turn)
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/assistant/messages",
            method="GET",
            params=params,
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "messages": data.get("messages", []),
            "next_cursor": data.get("next_cursor"),
            "has_more": bool(data.get("has_more")),
        }

    def _iter_human_survey_assistant_message_batches(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        limit: int = 100,
        response_uuid: Optional[Union[str, UUID]] = None,
        turn: Optional[Union[str, UUID]] = None,
        include_previews: bool = False,
    ) -> Iterator[dict]:
        """Yield batches from ``get_human_survey_assistant_messages``, following the
        cursor to the end."""
        while True:
            batch = self.get_human_survey_assistant_messages(
                human_survey_uuid,
                after=after,
                limit=limit,
                response_uuid=response_uuid,
                turn=turn,
                include_previews=include_previews,
            )
            yield batch
            if not batch["has_more"]:
                return
            after = batch["next_cursor"]

    def get_all_human_survey_assistant_messages(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        response_uuid: Optional[Union[str, UUID]] = None,
        turn: Optional[Union[str, UUID]] = None,
        include_previews: bool = False,
    ) -> List[dict]:
        """
        Get every AI assistant conversation of a human survey, one row per thing the
        chat showed. Each turn's rows come together, in order; one response's turns
        come in the order they were sent. Rows from preview links are left out unless
        ``include_previews`` is true.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            after: Return only turns after this one, given by its ``turn``. Pass the
                last row's ``turn`` to fetch just the new ones.
            response_uuid: Return only this response's conversation.
            turn: Return only this turn's rows.
            include_previews: Also return rows from preview links, each marked
                ``is_preview``.

        Returns:
            list[dict]: One dict per row.

        Example:
            >>> rows = coop.get_all_human_survey_assistant_messages("your-human-survey-uuid")  # doctest: +SKIP
        """
        return [
            row
            for batch in self._iter_human_survey_assistant_message_batches(
                human_survey_uuid,
                after=after,
                response_uuid=response_uuid,
                turn=turn,
                include_previews=include_previews,
            )
            for row in batch["messages"]
        ]

    def get_all_human_survey_assistant_conversations(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        response_uuid: Optional[Union[str, UUID]] = None,
        include_previews: bool = False,
    ) -> List[dict]:
        """
        Get each respondent's survey with the AI assistant as the owner's page
        shows it: the chat, the assistant's edits and everything the respondent did,
        in one order, one row per thing that happened.

        Every row has ``response_uuid``, ``is_preview``, ``position`` (its place in
        the response's rows, from 0), ``kind``, ``at``, ``page_id``, ``turn``,
        ``session`` and ``seq`` (the trace row it came from) and ``placed``. Each
        ``kind`` adds its own fields:

        - ``page_shown``, ``page_submitted``: ``page_key``.
        - ``answer``: the respondent's own edit, each save of it: ``question``,
          ``value``, ``draft_type``, ``draft_version``, ``saved`` (what closed it),
          ``changes``, ``draft_write``, ``value_omitted``, ``chars``.
        - ``message``: ``text``. ``message_refused``: ``refused``.
        - ``assistant_edit``: an answer the assistant filled: ``edit``,
          ``question``, ``value``, ``draft_type``, ``draft_version``, ``outcome``
          (``applied``, ``skipped``, or ``sent`` when the browser never reported),
          ``reason``, ``draft_write``. ``edit_undone``: ``edit``, ``question``,
          ``value``.
        - ``edit_rejected``: one the server refused: ``edit``, ``question``,
          ``value``, ``draft_type``, ``draft_version``, ``rejection``.
        - ``reply``: ``text``, ``status`` (``complete``, ``interrupted``,
          ``failed``), ``ended`` (how the respondent saw it end), ``error_kind``,
          ``notice`` (what a failed reply told them).
        - ``not_recorded``: an event that couldn't be recorded: ``question``,
          ``rejected_type``, ``reason``, ``chars``.

        The interaction trace gives the order, by when each session began, then
        ``seq``. What it lacks is placed by its turn: ``placed`` is ``trace``, or
        ``after_message``, ``before_reply`` or ``end``. ``at`` is the respondent's
        clock on rows from the trace and Expected Parrot's on the rest. While a
        response is live, placed rows can move once the trace arrives.

        Responses come in the order their first session began. Rows from preview
        links are left out unless ``include_previews`` is true.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            response_uuid: Return only this response's rows.
            include_previews: Also return rows from preview links, each marked
                ``is_preview``.

        Returns:
            list[dict]: One dict per row.

        Example:
            >>> rows = coop.get_all_human_survey_assistant_conversations("your-human-survey-uuid")  # doctest: +SKIP
        """
        from .human_survey_conversations import AssistantConversations

        filters = {"response_uuid": response_uuid, "include_previews": include_previews}
        # The trace first, so every turn it names is listed in the others, or soon
        # will be.
        interactions = self.get_all_human_survey_interactions(
            human_survey_uuid, **filters
        )
        messages = self.get_all_human_survey_assistant_messages(
            human_survey_uuid, **filters
        )
        edits = self.get_all_human_survey_assistant_edits(human_survey_uuid, **filters)
        return AssistantConversations.build(interactions, messages, edits)

    def get_human_survey_assistant_url(
        self, human_survey_uuid: Union[str, UUID]
    ) -> str:
        """
        Get the page where a human survey's AI assistant conversations can be read
        in the browser: one per respondent offered the assistant, each with the
        answers it filled and how each ended, and a download as JSON.

        Parameters:
            human_survey_uuid: UUID of the human survey.

        Returns:
            str: The page's URL.

        Example:
            >>> url = coop.get_human_survey_assistant_url("your-human-survey-uuid")  # doctest: +SKIP
        """
        return f"{self.url}/home/human-surveys/{human_survey_uuid}/events/assistant"

    def get_human_survey_background_runs_summary(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        response_uuid: Optional[Union[str, UUID]] = None,
        question_name: Optional[str] = None,
        include_previews: bool = False,
    ) -> dict:
        """
        Get where a human survey's background questions (thinking and image
        generation questions) stand: the place to start when one isn't working.

        - ``runs``: how many times background questions were run, retries included.
        - ``by_status``: runs by status: ``queued``, ``running``, ``succeeded``,
          ``failed``, ``timed_out`` or ``abandoned``.
        - ``failures``: the runs that ended without an answer, by error kind.
        - ``retries``: how many runs were automatic second tries.
        - ``last_failure_at``: when the latest failure ended.
        - ``questions``: the same for each question, with its ``question_name``
          and ``run_type`` (``thinking`` or ``image_generation``).

        Runs from preview links are left out unless ``include_previews`` is true.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            response_uuid: Count only this response's runs.
            question_name: Count only this question's runs.
            include_previews: Also count runs from preview links.

        Returns:
            dict: The summary.

        Example:
            >>> summary = coop.get_human_survey_background_runs_summary("your-human-survey-uuid")  # doctest: +SKIP
        """
        params: Dict[str, Any] = {"include_previews": str(include_previews).lower()}
        if response_uuid is not None:
            params["response_uuid"] = str(response_uuid)
        if question_name is not None:
            params["question_name"] = question_name
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/background-runs/summary",
            method="GET",
            params=params,
        )
        self._resolve_server_response(response)
        return response.json()

    def get_human_survey_background_runs(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        limit: int = 100,
        response_uuid: Optional[Union[str, UUID]] = None,
        question_name: Optional[str] = None,
        status: Optional[List[str]] = None,
        failed_only: bool = False,
        include_previews: bool = False,
    ) -> dict:
        """
        Get one batch of a human survey's background-question runs, oldest first.

        One row per run of a thinking or image generation question, retries
        included: the question, the ``attempt`` (2 is the automatic retry), the
        ``status``, the model, when it was queued, started and finished, and the
        ``error`` of a run that failed: its ``kind``, the ``stage`` it failed at, a
        ``message``, and whether it was ``retryable``. For the survey's owner,
        ``credits``. What the model was sent and returned is on
        ``get_human_survey_background_run``.

        To continue, pass the returned ``next_cursor`` as ``after`` while
        ``has_more`` is true, with the same filters.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            after: Return only runs after this one, given by its ``uuid``. Omit to
                start from the first.
            limit: Rows to return, at most 200.
            response_uuid: Return only this response's runs.
            question_name: Return only this question's runs.
            status: Return only runs with these statuses: ``queued``, ``running``,
                ``succeeded``, ``failed``, ``timed_out``, ``abandoned``.
            failed_only: Return only runs that ended without an answer. Pass this
                or ``status``, not both.
            include_previews: Also return runs from preview links.

        Returns:
            dict: ``{"runs": [...], "next_cursor", "has_more"}``

        Example:
            >>> batch = coop.get_human_survey_background_runs("your-human-survey-uuid", failed_only=True)  # doctest: +SKIP
        """
        params: Dict[str, Any] = {
            "limit": limit,
            "failed_only": str(failed_only).lower(),
            "include_previews": str(include_previews).lower(),
        }
        if after is not None:
            params["after"] = str(after)
        if response_uuid is not None:
            params["response_uuid"] = str(response_uuid)
        if question_name is not None:
            params["question_name"] = question_name
        if status:
            params["status"] = list(status)
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/background-runs",
            method="GET",
            params=params,
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "runs": data.get("runs", []),
            "next_cursor": data.get("next_cursor"),
            "has_more": bool(data.get("has_more")),
        }

    def _iter_human_survey_background_run_batches(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        limit: int = 200,
        response_uuid: Optional[Union[str, UUID]] = None,
        question_name: Optional[str] = None,
        status: Optional[List[str]] = None,
        failed_only: bool = False,
        include_previews: bool = False,
    ) -> Iterator[dict]:
        """Yield batches from ``get_human_survey_background_runs``, following the
        cursor to the end."""
        while True:
            batch = self.get_human_survey_background_runs(
                human_survey_uuid,
                after=after,
                limit=limit,
                response_uuid=response_uuid,
                question_name=question_name,
                status=status,
                failed_only=failed_only,
                include_previews=include_previews,
            )
            yield batch
            if not batch["has_more"]:
                return
            after = batch["next_cursor"]

    def get_all_human_survey_background_runs(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        after: Optional[str] = None,
        response_uuid: Optional[Union[str, UUID]] = None,
        question_name: Optional[str] = None,
        status: Optional[List[str]] = None,
        failed_only: bool = False,
        include_previews: bool = False,
    ) -> List[dict]:
        """
        Get every background-question run of a human survey, oldest first, with
        the filters of ``get_human_survey_background_runs``.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            after: Return only runs after this one, given by its ``uuid``. Pass the
                last run you already have to fetch just the new ones.
            response_uuid: Return only this response's runs.
            question_name: Return only this question's runs.
            status: Return only runs with these statuses.
            failed_only: Return only runs that ended without an answer.
            include_previews: Also return runs from preview links, each marked
                ``is_preview`` under ``response``.

        Returns:
            list[dict]: One dict per run.

        Example:
            >>> failed = coop.get_all_human_survey_background_runs("your-human-survey-uuid", failed_only=True)  # doctest: +SKIP
        """
        return [
            row
            for batch in self._iter_human_survey_background_run_batches(
                human_survey_uuid,
                after=after,
                response_uuid=response_uuid,
                question_name=question_name,
                status=status,
                failed_only=failed_only,
                include_previews=include_previews,
            )
            for row in batch["runs"]
        ]

    def get_human_survey_background_run(
        self,
        human_survey_uuid: Union[str, UUID],
        run_uuid: Union[str, UUID],
    ) -> dict:
        """
        Get one background-question run in full: what the model was sent and what
        it returned.

        Besides the fields of ``get_human_survey_background_runs``: the prompts as
        sent, after piping (``system_prompt``, ``user_prompt``), the ``files``
        attached (name and type), the model's ``service`` and
        ``model_parameters``, the reply (``raw_output``, ``generated_tokens``,
        ``reasoning_summary``), the ``answer`` and ``comment`` recorded, and token
        ``usage``. An image generation run's ``raw_output`` is a reference to the
        stored image, not the image.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            run_uuid: The run's ``uuid``.

        Returns:
            dict: The run.

        Example:
            >>> run = coop.get_human_survey_background_run("your-human-survey-uuid", "run-uuid")  # doctest: +SKIP
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/background-runs/{run_uuid}",
            method="GET",
        )
        self._resolve_server_response(response)
        return response.json().get("run", {})

    def get_human_survey_background_runs_url(
        self, human_survey_uuid: Union[str, UUID]
    ) -> str:
        """
        Get the page where a human survey's background-question runs can be read
        in the browser: every run, failures filterable, and each run's prompts and
        reply.

        Parameters:
            human_survey_uuid: UUID of the human survey.

        Returns:
            str: The page's URL.

        Example:
            >>> url = coop.get_human_survey_background_runs_url("your-human-survey-uuid")  # doctest: +SKIP
        """
        return f"{self.url}/home/human-surveys/{human_survey_uuid}/events/background"

    def get_human_survey_respondent_links(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        save_path: Optional[str] = None,
        include_preview_urls: bool = False,
        strict: bool = True,
    ) -> "Dataset":
        """
        Merge a human survey's agent list with its respondent links.

        Pulls the agent list attached to the survey and joins it to the respondent
        records on ``agent_index``, giving one row per agent: that agent's traits
        alongside their personal survey link.

        Parameters:
            human_survey_uuid (Union[str, UUID]): The UUID of the human survey.
            save_path (str, optional): If provided, writes the merged table to this
                file path as CSV.
            include_preview_urls (bool): Add a ``preview_url`` column holding a link
                that opens the survey without saving a response (default: False).
            strict (bool): If True, raise when the agent list and the respondent
                records don't line up exactly - a respondent pointing at an agent
                that isn't in the list, two respondents sharing an agent, or an
                agent with no respondent. If False, those rows are kept with the
                missing columns left empty (default: True).

        Returns:
            Dataset: One row per agent, with ``agent_index``, ``respondent_uuid``,
            ``url``, and ``response_status`` followed by the agent's traits. An
            ``agent_name`` column is included when any agent is named. A trait
            sharing a name with one of those columns is suffixed with ``_trait``,
            repeated if needed until the column name is unique.

        Raises:
            CoopValueError: If the survey has no agent list attached, or if
                ``strict`` is True and the join doesn't line up.
            CoopServerResponseError: If the server returns an error.

        Example:
            >>> coop.get_human_survey_respondent_links(survey_uuid).table()
            >>> coop.get_human_survey_respondent_links(survey_uuid, save_path="links.csv")
        """
        from ..dataset import Dataset

        agent_list_config = self.get_human_survey_agent_list(
            human_survey_uuid=human_survey_uuid,
        )["agent_list_config"]
        if agent_list_config is None:
            raise CoopValueError(
                f"Human survey {human_survey_uuid} has no agent list attached, "
                "so it has no per-respondent links to export."
            )
        agent_list = self.pull(
            agent_list_config["uuid"], expected_object_type="agent_list"
        )
        respondents = self._get_all_human_survey_respondents(human_survey_uuid)

        # agent_index is 0-based and indexes into the attached agent list.
        by_index: Dict[Any, dict] = {}
        for respondent in respondents:
            index = respondent.get("agent_index")
            if strict and index in by_index:
                raise CoopValueError(
                    f"Two respondents share agent_index {index}. The agent list and "
                    "the respondent records for this survey are out of sync."
                )
            by_index[index] = respondent

        if strict:
            unmatched = sorted(
                (
                    index
                    for index in by_index
                    if not isinstance(index, int) or not 0 <= index < len(agent_list)
                ),
                key=str,
            )
            if unmatched:
                raise CoopValueError(
                    f"Respondents reference agent indices {unmatched}, which fall "
                    f"outside the attached agent list of {len(agent_list)} agents."
                )
            missing = [i for i in range(len(agent_list)) if i not in by_index]
            if missing:
                raise CoopValueError(
                    f"No respondent record for agent indices {missing}. Pass "
                    "strict=False to export those agents with empty link columns."
                )

        trait_keys: List[str] = []
        for agent in agent_list:
            for key in agent.traits:
                if key not in trait_keys:
                    trait_keys.append(key)

        include_names = any(agent.name is not None for agent in agent_list)
        base_columns = ["agent_index"]
        if include_names:
            base_columns.append("agent_name")
        base_columns += ["respondent_uuid", "url"]
        if include_preview_urls:
            base_columns.append("preview_url")
        base_columns.append("response_status")

        # A trait named e.g. "url" would otherwise overwrite the link column. Suffix
        # until the name is free, so a list holding both "url" and "url_trait" still
        # gets one column per trait.
        taken = set(base_columns)
        trait_columns: List[str] = []
        for key in trait_keys:
            column = key
            while column in taken:
                column = f"{column}_trait"
            taken.add(column)
            trait_columns.append(column)
        columns: Dict[str, list] = {name: [] for name in base_columns + trait_columns}

        def append_row(index: Any, agent: Optional[Any], respondent: dict) -> None:
            url = respondent.get("url")
            columns["agent_index"].append(index)
            if include_names:
                columns["agent_name"].append(agent.name if agent is not None else None)
            columns["respondent_uuid"].append(respondent.get("respondent_uuid"))
            columns["url"].append(url)
            if include_preview_urls:
                columns["preview_url"].append(self._get_preview_url(url))
            columns["response_status"].append(respondent.get("response_status"))
            traits = agent.traits if agent is not None else {}
            for trait_key, column in zip(trait_keys, trait_columns):
                columns[column].append(traits.get(trait_key))

        for index, agent in enumerate(agent_list):
            append_row(index, agent, by_index.pop(index, None) or {})

        # Only reachable with strict=False: respondents with no matching agent are
        # appended at the bottom, with their trait columns left empty.
        for index in sorted(by_index, key=str):
            append_row(index, None, by_index[index])

        dataset = Dataset([{name: values} for name, values in columns.items()])
        if save_path is not None:
            dataset.to_csv(filename=save_path)
        return dataset

    def delete_human_survey_schedule(
        self,
        human_survey_uuid: Union[str, UUID],
        schedule_uuid: Union[str, UUID],
    ) -> dict:
        """Delete a delivery schedule and all its routes.

        Returns:
            dict: ``{"deleted": "<schedule_uuid>"}``
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/schedules/{schedule_uuid}",
            method="DELETE",
        )
        self._resolve_server_response(response)
        data = response.json()
        return {"deleted": data.get("deleted")}

    def list_human_survey_schedules(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        page: int = 1,
        page_size: int = 50,
    ) -> dict:
        """List all delivery schedules (one-time and recurring) for a human survey.

        Returns:
            dict: ``{"schedules": [...], "total", "page", "page_size", "total_pages"}``
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/schedules",
            method="GET",
            params={"page": page, "page_size": page_size},
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "schedules": data.get("schedules", []),
            "total": data.get("total"),
            "page": data.get("page"),
            "page_size": data.get("page_size"),
            "total_pages": data.get("total_pages"),
        }

    def list_human_survey_callbacks(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        page: int = 1,
        page_size: int = 50,
    ) -> dict:
        """List all event-triggered callbacks for a human survey.

        Returns:
            dict: ``{"callbacks": [...], "total", "page", "page_size", "total_pages"}``
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/callbacks",
            method="GET",
            params={"page": page, "page_size": page_size},
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "callbacks": data.get("callbacks", []),
            "total": data.get("total"),
            "page": data.get("page"),
            "page_size": data.get("page_size"),
            "total_pages": data.get("total_pages"),
        }

    def patch_human_survey_callback(
        self,
        human_survey_uuid: Union[str, UUID],
        callback_uuid: Union[str, UUID],
        *,
        name: Optional[str] = None,
    ) -> dict:
        """Update patchable fields on a callback. Currently supports ``name``.

        Returns:
            dict: ``{"callback_uuid", "name"}``
        """
        payload: Dict[str, Any] = {}
        if name is not None:
            payload["name"] = name
        if not payload:
            raise CoopValueError("Provide at least one of: name.")
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/callbacks/{callback_uuid}",
            method="PATCH",
            payload=payload,
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "callback_uuid": data.get("callback_uuid"),
            "name": data.get("name"),
        }

    def add_human_survey_callback_route(
        self,
        human_survey_uuid: Union[str, UUID],
        callback_uuid: Union[str, UUID],
        route_config: Any,
    ) -> dict:
        """Add a new route to an existing callback.

        Returns:
            dict: ``{"route_uuid", "channel", "subtype"}``
        """
        payload = (
            route_config.model_dump(exclude_none=True)
            if hasattr(route_config, "model_dump")
            else route_config
        )
        response = self._send_server_request(
            uri=(
                f"api/v0/human-surveys/{human_survey_uuid}/callbacks/"
                f"{callback_uuid}/routes"
            ),
            method="POST",
            payload=payload,
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "route_uuid": data.get("route_uuid"),
            "channel": data.get("channel"),
            "subtype": data.get("subtype"),
        }

    def delete_human_survey_callback_route(
        self,
        human_survey_uuid: Union[str, UUID],
        callback_uuid: Union[str, UUID],
        route_uuid: Union[str, UUID],
    ) -> dict:
        """Delete a route from a callback. The callback itself is not affected.

        Returns:
            dict: ``{"deleted": "<route_uuid>"}``
        """
        response = self._send_server_request(
            uri=(
                f"api/v0/human-surveys/{human_survey_uuid}/callbacks/"
                f"{callback_uuid}/routes/{route_uuid}"
            ),
            method="DELETE",
        )
        self._resolve_server_response(response)
        data = response.json()
        return {"deleted": data.get("deleted")}

    def patch_human_survey_callback_respondent_email_route(
        self,
        human_survey_uuid: Union[str, UUID],
        callback_uuid: Union[str, UUID],
        route_uuid: Union[str, UUID],
        *,
        delivery_template: Optional[str] = None,
        respondent_filter: Optional[Any] = None,
        subject: Optional[str] = None,
    ) -> dict:
        """Update the template, respondent filter, and/or subject on a respondent_email route on a callback.

        Fields omitted are left unchanged on the server.

        Returns:
            dict: ``{"route_uuid", "delivery_template", "respondent_filter", "subject"}``
        """
        payload: Dict[str, Any] = {}
        if delivery_template is not None:
            payload["delivery_template"] = delivery_template
        if respondent_filter is not None:
            payload["respondent_filter"] = (
                respondent_filter.model_dump()
                if hasattr(respondent_filter, "model_dump")
                else respondent_filter
            )
        if subject is not None:
            payload["subject"] = subject
        if not payload:
            raise CoopValueError(
                "Provide at least one of: delivery_template, respondent_filter, subject."
            )
        response = self._send_server_request(
            uri=(
                f"api/v0/human-surveys/{human_survey_uuid}/callbacks/"
                f"{callback_uuid}/routes/{route_uuid}/respondent-email"
            ),
            method="PATCH",
            payload=payload,
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "route_uuid": data.get("route_uuid"),
            "delivery_template": data.get("delivery_template"),
            "respondent_filter": data.get("respondent_filter"),
            "subject": data.get("subject"),
        }

    def list_human_survey_deliveries(
        self,
        human_survey_uuid: Union[str, UUID],
        *,
        page: int = 1,
        page_size: int = 50,
    ) -> dict:
        """List all delivery jobs for a human survey, newest first.

        Returns:
            dict: ``{"deliveries": [{"delivery_uuid", "name", "status",
            "total_count", "sent_count", "failed_count", "started_at",
            "completed_at", "created_at"}, ...], "total", "page",
            "page_size", "total_pages"}``
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/deliveries",
            method="GET",
            params={"page": page, "page_size": page_size},
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "deliveries": data.get("deliveries", []),
            "total": data.get("total"),
            "page": data.get("page"),
            "page_size": data.get("page_size"),
            "total_pages": data.get("total_pages"),
        }

    def list_human_survey_delivery_tasks(
        self,
        human_survey_uuid: Union[str, UUID],
        delivery_uuid: Union[str, UUID],
        *,
        page: int = 1,
        page_size: int = 50,
    ) -> dict:
        """List all delivery tasks for a specific delivery job.

        Returns:
            dict: ``{"tasks": [{"task_uuid", "channel", "identifier",
            "dispatch_status", "delivery_status", "created_at"}, ...],
            "total", "page", "page_size", "total_pages"}``
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/deliveries/{delivery_uuid}/tasks",
            method="GET",
            params={"page": page, "page_size": page_size},
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "tasks": data.get("tasks", []),
            "total": data.get("total"),
            "page": data.get("page"),
            "page_size": data.get("page_size"),
            "total_pages": data.get("total_pages"),
        }

    def get_human_survey_delivery_task(
        self,
        human_survey_uuid: Union[str, UUID],
        task_uuid: Union[str, UUID],
    ) -> dict:
        """Get a single delivery task by UUID, including its full event log.

        Returns:
            dict: ``{"task_uuid", "job_uuid", "notification_subtype", "channel",
            "identifier", "dispatch_status", "delivery_status", "created_at",
            optional "respondent": {"respondent_uuid", "agent_index",
            "response_status"}}``
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/tasks/{task_uuid}",
            method="GET",
        )
        self._resolve_server_response(response)
        data = response.json()
        result = {
            "task_uuid": data.get("task_uuid"),
            "job_uuid": data.get("job_uuid"),
            "notification_subtype": data.get("notification_subtype"),
            "channel": data.get("channel"),
            "identifier": data.get("identifier"),
            "dispatch_status": data.get("dispatch_status"),
            "delivery_status": data.get("delivery_status"),
            "created_at": data.get("created_at"),
        }
        if data.get("respondent") is not None:
            result["respondent"] = data.get("respondent")
        return result

    def get_survey_preview_url(
        self,
        survey: "Survey",
        humanize_schema: Optional[Dict[str, Any]] = None,
    ) -> str:
        """
        Create or update the survey preview for the authenticated user and return its URL.

        Posts the survey JSON to the preview endpoint, then returns the URL where the
        preview can be viewed.
        """

        from ..surveys import Survey

        if not isinstance(survey, Survey):
            raise CoopObjectTypeError("This is not a survey.")
        from .coop_humanize_schema import refuse_rank_choice_fields

        refuse_rank_choice_fields(survey)
        if humanize_schema is not None:
            self.validate_human_survey_humanize_schema(survey, humanize_schema)
        survey_dict = survey.to_dict()
        payload: Dict[str, Any] = {"survey_json": survey_dict}
        if humanize_schema is not None:
            payload["humanize_schema"] = humanize_schema
        response = self._send_server_request(
            uri="api/v0/human-surveys/preview",
            method="POST",
            payload=payload,
        )
        self._resolve_server_response(response)
        response_json = response.json()
        preview_uuid = response_json.get("preview_uuid")
        return f"{self.url}/home/human-surveys/preview/{preview_uuid}"

    def validate_human_survey_humanize_schema(
        self,
        survey: "Survey",
        humanize_schema: Dict[str, Any],
    ) -> None:
        """
        Validate a humanize schema and its alignment with the survey's questions.

        Raises HumanizeSchemaValidationError if the schema is invalid or does
        not match the survey. Valid schemas complete without error.
        """
        from .coop_humanize_schema import validate_humanize_schema

        validate_humanize_schema(survey, humanize_schema)

    def get_custom_js_access(self) -> bool:
        """
        Whether your account may use custom JavaScript in a humanize schema.

        Custom JavaScript is available on approved accounts only. Access is per
        account: once yours is approved, the human surveys you create can
        include custom JavaScript.

        Returns:
            bool: True if your account may save surveys with custom JavaScript.

        Example:
            >>> coop.get_custom_js_access()  # doctest: +SKIP
            False
        """
        response = self._send_server_request(
            uri="api/v0/human-surveys/custom-js-access",
            method="GET",
        )
        self._resolve_server_response(response)
        return bool(response.json().get("custom_js_allowed"))

    def get_humanize_email_access(self) -> bool:
        """
        Whether your account may email respondents from human surveys.

        Emailing respondents, and any manual or scheduled send, is available on
        approved accounts only. Callbacks that only email you, the survey's
        owner, don't need approval, just a verified account email. Access
        follows the survey's owner, so this answers for the human surveys you
        create.

        Returns:
            bool: True if human surveys you own may email respondents.

        Example:
            >>> coop.get_humanize_email_access()  # doctest: +SKIP
            False
        """
        response = self._send_server_request(
            uri="api/v0/human-surveys/email-access",
            method="GET",
        )
        self._resolve_server_response(response)
        return bool(response.json().get("email_allowed"))

    def patch_human_survey_css(
        self,
        human_survey_uuid: Union[str, UUID],
        css: Optional[str],
    ) -> dict:
        """
        Set or clear the custom CSS in a human survey's humanize schema.

        Pass ``css=None`` to remove any existing custom CSS.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            css: CSS string to apply, or ``None`` to clear it.

        Returns:
            dict: ``{"message": str}``
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/humanize-schema/css",
            method="PATCH",
            payload={"css": css},
        )
        self._resolve_server_response(response)
        return response.json()

    def get_human_survey_humanize_schema(
        self,
        human_survey_uuid: Union[str, UUID],
    ) -> Optional[Dict[str, Any]]:
        """
        Get a deployed human survey's humanize schema.

        Parameters:
            human_survey_uuid: UUID of the human survey.

        Returns:
            The stored humanize schema, or None if the survey has none.

        Example:
            >>> schema = coop.get_human_survey_humanize_schema("your-human-survey-uuid")  # doctest: +SKIP
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/humanize-schema",
            method="GET",
        )
        self._resolve_server_response(response)
        return response.json().get("humanize_schema")

    def patch_human_survey_humanize_schema(
        self,
        human_survey_uuid: Union[str, UUID],
        partial_schema: Dict[str, Any],
    ) -> dict:
        """
        Partially update a human survey's humanize schema.

        The ``partial_schema`` is deep-merged into the stored schema: nested dicts
        merge key-by-key, while lists, scalars, and explicit ``None`` replace the
        existing value wholesale. For example, sending ``questions.q1.optional``
        flips that one field, but sending a ``checklist`` list replaces the whole
        array rather than appending to it. The merged result is validated as a
        whole, so unknown keys or invalid values are rejected.

        Parameters:
            human_survey_uuid: UUID of the human survey.
            partial_schema: Partial humanize schema to deep-merge into the stored one.

        Returns:
            dict: ``{"humanize_schema": <updated schema>}``
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/humanize-schema",
            method="PATCH",
            payload={"patch": partial_schema},
        )
        self._resolve_server_response(response)
        return response.json()

    def upload_human_survey_asset(
        self,
        file_path: Union[str, "os.PathLike"],
    ) -> "HumanSurveyAsset":
        """
        Upload an image to your human survey asset library.

        The uuid it returns is what a humanize schema references, e.g.
        ``{"survey": {"branding": {"logo": {"source": {"type": "asset",
        "asset_uuid": asset.uuid}, "alt": "Lab name"}}}}``.

        Uploading a file you have already uploaded returns the existing asset
        rather than a second copy, with ``deduplicated`` set to True, so
        re-running a script is safe.

        The asset is listed under the file's own name, which is also the default
        filename when you download it again.

        Parameters:
            file_path: PNG, JPEG, WebP, or static GIF, at most 2 MB.

        Returns:
            HumanSurveyAsset: metadata including ``uuid`` and ``deduplicated``.

        Example:
            >>> asset = coop.upload_human_survey_asset("lab_logo.png")  # doctest: +SKIP
        """
        from pathlib import Path

        from .coop_human_survey_assets import HumanSurveyAsset, validate_asset_file

        path = Path(file_path)
        validate_asset_file(path)

        # Multipart, not the signed-PUT flow FileStores use: logos are small, and
        # the server validates the image before any row or blob exists, so there
        # is no pending upload to clean up. _send_server_request sends JSON only.
        with path.open("rb") as file_object:
            response = requests.post(
                f"{self.api_url}/api/v0/human-surveys/assets",
                files={"file": (path.name, file_object)},
                headers=self.headers,
                timeout=120,
            )
        self._resolve_server_response(response)
        return HumanSurveyAsset(response.json())

    def list_human_survey_assets(
        self,
        page: int = 1,
        page_size: int = 10,
    ) -> dict:
        """
        List your human survey asset library, newest first.

        Includes copies made when you reused another author's survey schema,
        marked ``source: "copy"``. Deleted assets are not listed.

        Returns:
            dict: ``{"assets": [...], "current_page", "page_size",
            "total_pages", "total_count"}``
        """
        response = self._send_server_request(
            uri="api/v0/human-surveys/assets",
            method="GET",
            params={"page": page, "page_size": page_size},
        )
        self._resolve_server_response(response)
        return response.json()

    def get_human_survey_asset(
        self,
        asset_uuid: Union[str, UUID],
    ) -> "HumanSurveyAsset":
        """
        Get an asset's metadata and a signed download URL.

        Allowed for the owner, and for anyone who can view a human survey that
        uses the asset — which is how you fetch the logo of a survey shared with
        you. Call ``.download(path)`` on the result to save the image.

        Example:
            >>> coop.get_human_survey_asset(uuid).download("logo.png")  # doctest: +SKIP
        """
        from .coop_human_survey_assets import HumanSurveyAsset

        response = self._send_server_request(
            uri=f"api/v0/human-surveys/assets/{asset_uuid}",
            method="GET",
        )
        self._resolve_server_response(response)
        return HumanSurveyAsset(response.json())

    def delete_human_survey_asset(
        self,
        asset_uuid: Union[str, UUID],
    ) -> dict:
        """
        Remove an asset from your library.

        Surveys already using it keep showing it; ``used_by_human_surveys`` says
        how many do.

        Returns:
            dict: ``{"uuid", "deleted_ts", "used_by_human_surveys"}``
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/assets/{asset_uuid}",
            method="DELETE",
        )
        self._resolve_server_response(response)
        return response.json()

    def _turn_human_responses_into_results(
        self,
        human_responses: Sequence[Mapping[str, Any]],
        survey_uuid: str,
    ) -> Union["Results", "ScenarioList"]:
        """
        Turn a list of human responses into a Results object.

        human_responses are rows as the server sends them (see HumanResponseRow), with
        the respondent's agent-list traits already in each row's agent traits. Each is
        built from what was recorded, without running the survey (see
        Results.from_human_responses).

        If generating the Results object fails, a ScenarioList will be returned instead.
        """
        from ..results import Results
        from ..scenarios import Scenario, ScenarioList
        from ..surveys import Survey

        try:
            survey = Survey.pull(survey_uuid)
            return Results.from_human_responses(survey, human_responses)
        except Exception:
            human_response_scenarios = []
            for response in human_responses:
                response_uuid = response.get("response_uuid")
                if response_uuid is None:
                    raise RuntimeError(
                        "One of your responses is missing a unique identifier."
                    )

                response_dict = json.loads(response.get("response_json_string"))
                response_dict["agent_name"] = response_uuid
                scenario = Scenario(response_dict)
                human_response_scenarios.append(scenario)
            return ScenarioList(human_response_scenarios)

    def create_paper_form(
        self,
        human_survey_uuid: str,
        filename: Optional[str] = None,
        *,
        name: Optional[str] = None,
        collection_mode: Optional[str] = None,
        collection_instructions: Optional[str] = None,
        packets: Optional[int] = None,
        page_size: Optional[str] = None,
        transcribe_handwriting: Optional[bool] = None,
        variants: "Optional[list[dict]]" = None,
    ) -> dict:
        """Register a paper form and return its PDF, UUID, name and layout summary.

        name tells print runs apart on Collect and in the results. It can have
        up to 100 characters and must be unique within the survey. By default
        it's the paper size and date.
        collection_mode selects proctor, self_upload or either. Only proctor
        disables participant uploads. Organizer scans are always available.
        Pass variants for a mixed run of fixed question subsets. Each variant
        supplies its own label, packet count and ordered questions, so omit
        the top-level packets argument. All share one PDF and upload endpoint.
        Pass packets=N for N unique sets. By default one-page sheets can be
        photocopied. Longer forms, and forms that continue online, need one
        set per person, so packets is required for them. Opting into
        transcription prints a disclosure. An explicit upload or draft request
        can then use the survey owner's EP credits for transcription.
        """
        import base64
        import warnings

        from ..surveys.paper import pdf_file

        if collection_mode not in (None, "proctor", "self_upload", "either"):
            raise ValueError("Choose proctor, self_upload or either.")
        options = dict(
            name=name,
            collection_mode=collection_mode,
            collection_instructions=collection_instructions,
            packets=packets,
            page_size=page_size,
            transcribe_handwriting=transcribe_handwriting,
        )
        uri = f"api/v0/human-surveys/{human_survey_uuid}/paper-forms"
        if variants is not None:
            if not variants or packets is not None:
                raise ValueError("Specify a nonempty variants list and omit packets.")
            uri += "/variants"
            options["variants"] = variants
        response = self._send_server_request(
            uri=uri,
            method="POST",
            payload={k: v for k, v in options.items() if v is not None},
            timeout=180 if variants else 60,
        )
        self._resolve_server_response(response)
        form = response.json()
        for warning in form["warnings"]:
            warnings.warn(warning, UserWarning, stacklevel=2)
        form["pdf"] = pdf_file(base64.b64decode(form.pop("pdf_base64")), filename)
        return form

    def upload_paper_scan(
        self,
        human_survey_uuid: str,
        form_uuid: str,
        filename: str,
        *,
        idempotency_key: Optional[str] = None,
        transcribe: bool = False,
    ) -> dict:
        """Submit a stack or photo. Reuse idempotency_key when retrying the same file.

        Set transcribe=True to spend the owner's EP credits on pending drafts
        for a form printed with disclosure. All drafts require human review.
        """
        from uuid import uuid4

        url = f"{self.api_url}/api/v0/human-surveys/{human_survey_uuid}/paper-scans"
        headers = {k: v for k, v in self.headers.items() if k.lower() != "content-type"}
        with open(filename, "rb") as scan:
            response = requests.post(
                url,
                headers=headers,
                files={"file": scan},
                timeout=120,
                data={
                    "form_uuid": str(form_uuid),
                    "idempotency_key": idempotency_key or str(uuid4()),
                    **({"transcribe": "true"} if transcribe else {}),
                },
            )
        self._resolve_server_response(response)
        return response.json()

    def list_paper_forms(self, human_survey_uuid: str) -> "list[dict]":
        """Return registered forms and their printed field maps, newest first."""
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/paper-forms", method="GET"
        )
        self._resolve_server_response(response)
        return response.json()

    def rename_paper_form(
        self, human_survey_uuid: str, form_uuid: str, name: str
    ) -> dict:
        """Rename a print run. Its earlier responses show the new name in results too.

        The name can have up to 100 characters and must be unique within the survey.
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/paper-forms/{form_uuid}",
            method="PATCH",
            payload={"name": name},
        )
        self._resolve_server_response(response)
        return response.json()

    def create_conversation_link(
        self,
        human_survey_uuid: str,
        *,
        name: Optional[str] = None,
        live_calls: bool = False,
        limit: int = 1000,
        interviewer_model: Optional[str] = None,
        extractor_model: Optional[str] = None,
    ) -> dict:
        """Create a link where an AI interviewer asks the survey's questions.

        Share the returned "url". Anyone with it can start a conversation, and
        conversations use the survey owner's credits, up to limit credits in
        total for the link.

        name tells links apart on Collect and in the results. It can have up to
        100 characters and must be unique within the survey. By default it's
        based on today's date.
        Respondents can always type or dictate their replies. Set live_calls to
        also offer a hands-free call of up to five minutes.
        interviewer_model asks the questions in writing, and extractor_model
        turns replies into answers. Both take an Anthropic model name, such as
        "claude-sonnet-4-6".
        """
        payload = {"live_calls": live_calls, "limit": limit}
        if name is not None:
            payload["name"] = name
        for role, model in (
            ("interviewer", interviewer_model),
            ("extractor", extractor_model),
        ):
            if model is not None:
                payload[role] = {"service": "anthropic", "name": model}
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/conversation-links",
            method="POST",
            payload=payload,
        )
        self._resolve_server_response(response)
        return response.json()

    def list_conversation_links(self, human_survey_uuid: str) -> "list[dict]":
        """Return the survey's conversation links and their spending, oldest first."""
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/conversation-links",
            method="GET",
        )
        self._resolve_server_response(response)
        return response.json()

    def update_conversation_link(
        self,
        human_survey_uuid: str,
        link_uuid: str,
        *,
        name: Optional[str] = None,
        active: Optional[bool] = None,
        live_calls: Optional[bool] = None,
        limit: Optional[int] = None,
    ) -> dict:
        """Change a conversation link. Anything left out stays the same.

        Set active=False to pause the link and active=True to resume it. If the
        survey changed since the link was created, it can't be resumed: create a
        new one. limit can't go below what the link has already spent, plus what's
        held for conversations in progress.
        """
        options = dict(name=name, active=active, live_calls=live_calls, limit=limit)
        payload = {k: v for k, v in options.items() if v is not None}
        if not payload:
            raise ValueError("Specify a name, active, live_calls or limit to change.")
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/conversation-links/{link_uuid}",
            method="PATCH",
            payload=payload,
        )
        self._resolve_server_response(response)
        return response.json()

    def get_paper_preview(
        self, human_survey_uuid, form_uuid, upload_uuid, index, *, sheet=1
    ) -> bytes:
        """Get a JPEG review image for a one-based sheet of a pending submission."""
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/paper-forms/{form_uuid}/uploads/{upload_uuid}/{index}",
            method="GET",
            params={"sheet": sheet},
        )
        self._resolve_server_response(response)
        return response.content

    def request_paper_upload_drafts(
        self, human_survey_uuid: str, form_uuid: str, upload_uuid: str
    ) -> dict:
        """Queue remaining drafts using the owner's credits. Check get_paper_uploads."""
        response = self._send_server_request(
            uri=(
                f"api/v0/human-surveys/{human_survey_uuid}/paper-forms/"
                f"{form_uuid}/uploads/{upload_uuid}/transcribe"
            ),
            method="POST",
        )
        self._resolve_server_response(response)
        return response.json()

    def request_paper_draft(
        self, human_survey_uuid, form_uuid, upload_uuid, index, *, question_name: str
    ) -> dict:
        """Request a paid handwriting draft for one pending field, without accepting it.

        Only the first successful draft charges the survey owner's EP credits.
        The server chooses the image crop and payer. Check draft against the preview.
        """
        url = (
            f"{self.api_url}/api/v0/human-surveys/{human_survey_uuid}/paper-forms/"
            f"{form_uuid}/uploads/{upload_uuid}/{index}/transcribe"
        )
        response = requests.post(
            url, headers=self.headers, timeout=60, json={"question_name": question_name}
        )
        self._resolve_server_response(response)
        return response.json()

    def resolve_paper_review(
        self,
        human_survey_uuid,
        form_uuid,
        upload_uuid,
        index,
        *,
        answers=None,
        discard=False,
    ) -> dict:
        """Accept a complete typed answer mapping, or explicitly discard this scan."""
        if discard == (answers is not None):
            raise ValueError("Provide answers or discard the submission.")
        # Keep respondent text out of the generic request payload logger.
        url = f"{self.api_url}/api/v0/human-surveys/{human_survey_uuid}/paper-forms/{form_uuid}/uploads/{upload_uuid}/{index}"
        response = requests.post(
            url,
            headers=self.headers,
            timeout=60,
            json={"answers": answers or {}, "discard": discard},
        )
        self._resolve_server_response(response)
        return response.json()

    def get_paper_uploads(self, human_survey_uuid: str, form_uuid: str) -> "list[dict]":
        """List uploads, including page status and any outstanding review issues."""
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/paper-forms/{form_uuid}/uploads",
            method="GET",
        )
        self._resolve_server_response(response)
        return response.json()

    def get_human_survey_responses(
        self,
        human_survey_uuid: str,
        *,
        started_after: Optional[Union[str, datetime]] = None,
        started_before: Optional[Union[str, datetime]] = None,
        include_partial: bool = False,
    ) -> Union["Results", "ScenarioList"]:
        """
        Return a Results object with the responses for a human survey.

        By default this pulls every completed response. Pass ``started_after`` and/or
        ``started_before`` to narrow it to the responses started within a window - a
        response is "started" when the respondent opened the survey, not when they
        submitted it. Both bounds are inclusive.

        Pass ``include_partial=True`` to also get responses that are still being
        taken. Each holds the answers submitted so far; a question the respondent
        hasn't answered yet reads as None. Every result's ``agent.response_status`` is
        ``"complete"`` or ``"in_progress"``, and ``agent.last_activity_at`` is when the
        respondent last moved the response forward. A response that is in progress
        now may be complete, with more answers, the next time you fetch, so combine
        downloads by ``agent.response_uuid``.

        Parameters:
            human_survey_uuid (str): The UUID of the human survey.
            started_after: Only include responses started at or after this time.
                A timezone-aware datetime, or an ISO 8601 string.
            started_before: Only include responses started at or before this time.
                A timezone-aware datetime, or an ISO 8601 string.
            include_partial: Also include responses still in progress
                (default: False).

        If generating the Results object fails, a ScenarioList will be returned instead.

        Example:
            >>> from datetime import datetime, timezone
            >>> coop.get_human_survey_responses(
            ...     survey_uuid,
            ...     started_after=datetime(2026, 9, 1, tzinfo=timezone.utc),
            ... )
            >>> coop.get_human_survey_responses(survey_uuid, include_partial=True)
        """
        params: Dict[str, Any] = {}
        if include_partial:
            params["include_partial"] = True
        if started_after is not None:
            if isinstance(started_after, datetime):
                self._human_survey_datetime_must_be_tz_aware(
                    started_after, "started_after"
                )
                started_after = started_after.isoformat()
            params["started_after"] = started_after
        if started_before is not None:
            if isinstance(started_before, datetime):
                self._human_survey_datetime_must_be_tz_aware(
                    started_before, "started_before"
                )
                started_before = started_before.isoformat()
            params["started_before"] = started_before

        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/responses",
            method="GET",
            params=params or None,
        )
        self._resolve_server_response(response)
        response_json = response.json()
        responses = response_json.get("responses", [])
        survey_uuid = response_json.get("survey_uuid")

        return self._turn_human_responses_into_results(responses, survey_uuid)

    def test_scenario_sampling(self, human_survey_uuid: str) -> List[int]:
        """
        Get a sample for a human survey.
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/scenario-sampling/test",
            method="GET",
        )
        self._resolve_server_response(response)
        response_json = response.json()
        scenario_indices = response_json.get("scenario_indices")
        return scenario_indices

    def reset_scenario_sampling_state(self, human_survey_uuid: str) -> dict:
        """
        Reset the scenario sampling state for a human survey.

        This is useful if you have scenario_list_method="ordered" and you want to
        start over with the first scenario in the list.
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/scenario-sampling/reset",
            method="POST",
        )
        self._resolve_server_response(response)
        response_json = response.json()
        return response_json

    def list_prolific_filters(self) -> "CoopProlificFilters":
        """
        Get a ScenarioList of supported Prolific filters. This list has several methods
        that you can use to create valid filter dicts for use with Coop.create_prolific_study().

        Call find() to examine a specific filter by ID:
        >>> filters = coop.list_prolific_filters()
        >>> filters.find("age")
        Scenario(
            {
                "filter_id": "age",
                "type": "range",
                "range_filter_min": 18,
                "range_filter_max": 100,
                ...
            }
        )

        Call create_study_filter() to create a valid filter dict:
        >>> filters.create_study_filter("age", min=30, max=40)
        {
            "filter_id": "age",
            "selected_range": {
                "lower": 30,
                "upper": 40,
            },
        }
        """
        from ..scenarios import Scenario

        response = self._send_server_request(
            uri="api/v0/prolific-filters",
            method="GET",
        )
        self._resolve_server_response(response)
        response_json = response.json()
        filters = response_json.get("prolific_filters", [])
        filter_scenarios = []
        for filter in filters:
            filter_type = filter.get("type")
            question = filter.get("question")
            scenario = Scenario(
                {
                    "filter_id": filter.get("filter_id"),
                    "title": filter.get("title"),
                    "question": (
                        f"Participants were asked the following: {question}"
                        if question
                        else None
                    ),
                    "type": filter_type,
                    "range_filter_min": (
                        filter.get("min") if filter_type == "range" else None
                    ),
                    "range_filter_max": (
                        filter.get("max") if filter_type == "range" else None
                    ),
                    "select_filter_num_options": (
                        len(filter.get("choices", []))
                        if filter_type == "select"
                        else None
                    ),
                    "select_filter_options": (
                        filter.get("choices") if filter_type == "select" else None
                    ),
                }
            )
            filter_scenarios.append(scenario)
        return CoopProlificFilters(filter_scenarios)

    def calculate_prolific_study_cost(
        self,
        participant_payment_cents: int,
        num_participants: int,
        estimated_completion_time_minutes: int,
    ) -> dict:
        """
        Calculate the total cost of a Prolific study.

        Parameters:
            participant_payment_cents (int): Reward per participant in cents.
            num_participants (int): Number of participants.
            estimated_completion_time_minutes (int): Expected completion time in minutes,
                used to check that the effective hourly rate meets Prolific's minimum ($8/hr).

        Returns:
            dict: A dict with:
                - cost_cents: Total cost in cents.
                - cost_credits: Total cost in EP credits.
                - is_underpayment: True if the effective hourly rate is below Prolific's minimum ($8.00/hr).
                - underpayment_warning: A warning message if is_underpayment is True, otherwise None.

        Raises:
            CoopServerResponseError: If the server returns an error.
        """
        is_underpayment, cost_usd_per_hour = self._validate_prolific_study_cost(
            estimated_completion_time_minutes, participant_payment_cents
        )
        response = self._send_server_request(
            uri="api/v0/prolific-studies/calculate-cost",
            method="POST",
            payload={
                "reward": participant_payment_cents,
                "total_available_places": num_participants,
            },
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "cost_cents": data["cost_cents"],
            "cost_credits": data["cost_credits"],
            "is_underpayment": is_underpayment,
            "underpayment_warning": (
                (
                    f"The current participant payment of ${cost_usd_per_hour:.2f} USD per hour "
                    "is below the minimum payment for using Prolific ($8.00 USD per hour)."
                )
                if is_underpayment
                else None
            ),
        }

    def get_prolific_study_settings(self) -> dict:
        """
        Get the settings a new Prolific study of yours would run under.

        A study runs on your own Prolific key if you have one enabled, and otherwise on
        Expected Parrot's Prolific account. Studies on Expected Parrot's account are
        paid for in credits and limited to a number of participants each; on your own
        key, Prolific bills you directly and there is no participant limit.

        Returns:
            dict: A dict with:
                - key_source: "ep" for Expected Parrot's account, "user_key" for your own key.
                - charged_in_credits: True if recruitment is paid for in credits.
                - participant_limit: The most participants a study on Expected Parrot's
                  account may recruit.
                - participant_limit_applies: True if participant_limit applies to your
                  new studies.

        Raises:
            CoopServerResponseError: If the server returns an error.
        """
        response = self._send_server_request(
            uri="api/v0/prolific-studies/settings",
            method="GET",
        )
        self._resolve_server_response(response)
        data = response.json()
        return {
            "key_source": data["key_source"],
            "charged_in_credits": data["charged_in_credits"],
            "participant_limit": data["participant_limit"],
            "participant_limit_applies": data["participant_limit_applies"],
        }

    @staticmethod
    def _validate_prolific_study_cost(
        estimated_completion_time_minutes: int, participant_payment_cents: int
    ) -> tuple[bool, float]:
        """
        If the cost of a Prolific study is below the threshold, return True.
        Otherwise, return False.
        The second value in the tuple is the cost of the study in USD per hour.
        """
        if estimated_completion_time_minutes <= 0:
            raise CoopValueError("Estimated completion time must be greater than 0.")
        estimated_completion_time_hours = estimated_completion_time_minutes / 60
        participant_payment_usd = participant_payment_cents / 100
        cost_usd_per_hour = participant_payment_usd / estimated_completion_time_hours

        # $8.00 USD per hour is the minimum amount for using Prolific
        if cost_usd_per_hour < 8:
            return True, cost_usd_per_hour
        else:
            return False, cost_usd_per_hour

    def create_prolific_study(
        self,
        human_survey_uuid: str,
        name: str,
        description: str,
        num_participants: int,
        estimated_completion_time_minutes: int,
        participant_payment_cents: int,
        device_compatibility: Optional[
            List[Literal["desktop", "tablet", "mobile"]]
        ] = None,
        peripheral_requirements: Optional[
            List[Literal["audio", "camera", "download", "microphone"]]
        ] = None,
        filters: Optional[List[Dict]] = None,
        approval_mode: Optional[Literal["automatic", "manual"]] = None,
    ) -> dict:
        """
        Create a Prolific study for a human survey. Returns a dict with the study details.

        To add filters to your study, you should first pull the list of supported
        filters using Coop.list_prolific_filters().
        Then, you can use the create_study_filter method of the returned
        CoopProlificFilters object to create a valid filter dict.

        approval_mode sets how submissions are approved:
        - "automatic" (the default): a submission is approved and the participant
          is paid as soon as they enter the completion code.
        - "manual": participants are paid when you approve their submissions, or
          when Prolific automatically approves them 21 days after completion.
        It can be changed with update_prolific_study until the study is published.
        """
        is_underpayment, cost_usd_per_hour = self._validate_prolific_study_cost(
            estimated_completion_time_minutes, participant_payment_cents
        )
        if is_underpayment:
            raise CoopValueError(
                f"The current participant payment of ${cost_usd_per_hour:.2f} USD per hour is below the minimum payment for using Prolific ($8.00 USD per hour)."
            )

        payload = {
            "name": name,
            "description": description,
            "total_available_places": num_participants,
            "estimated_completion_time": estimated_completion_time_minutes,
            "reward": participant_payment_cents,
            "device_compatibility": (
                ["desktop", "tablet", "mobile"]
                if device_compatibility is None
                else device_compatibility
            ),
            "peripheral_requirements": (
                [] if peripheral_requirements is None else peripheral_requirements
            ),
            "filters": [] if filters is None else filters,
        }
        if approval_mode is not None:
            payload["approval_mode"] = approval_mode

        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/prolific-studies",
            method="POST",
            payload=payload,
        )
        self._resolve_server_response(response)
        response_json = response.json()
        return {
            "study_id": response_json.get("study_id"),
            "status": response_json.get("status"),
            "admin_url": response_json.get("admin_url"),
            "respondent_url": response_json.get("respondent_url"),
            "preview_url": self._get_preview_url(response_json.get("respondent_url")),
            "name": response_json.get("name"),
            "description": response_json.get("description"),
            "num_participants": response_json.get("total_available_places"),
            "estimated_completion_time_minutes": response_json.get(
                "estimated_completion_time"
            ),
            "participant_payment_cents": response_json.get("reward"),
            "total_cost_cents": response_json.get("total_cost"),
            "device_compatibility": response_json.get("device_compatibility"),
            "peripheral_requirements": response_json.get("peripheral_requirements"),
            "filters": response_json.get("filters"),
            # "automatic" or "manual"
            "approval_mode": response_json.get("approval_mode"),
        }

    def update_prolific_study(
        self,
        human_survey_uuid: str,
        study_id: str,
        name: Optional[str] = None,
        description: Optional[str] = None,
        num_participants: Optional[int] = None,
        estimated_completion_time_minutes: Optional[int] = None,
        participant_payment_cents: Optional[int] = None,
        device_compatibility: Optional[
            List[Literal["desktop", "tablet", "mobile"]]
        ] = None,
        peripheral_requirements: Optional[
            List[Literal["audio", "camera", "download", "microphone"]]
        ] = None,
        filters: Optional[List[Dict]] = None,
        approval_mode: Optional[Literal["automatic", "manual"]] = None,
    ) -> dict:
        """
        Update a Prolific study. Returns a dict with the study details.

        approval_mode ("automatic" or "manual", see create_prolific_study) can only
        be changed while the study is an unpublished draft. Leave it out to keep the
        study's current approval mode.
        """
        study = self.get_prolific_study(human_survey_uuid, study_id)

        current_completion_time = study.get("estimated_completion_time_minutes")
        current_payment = study.get("participant_payment_cents")

        updated_completion_time = (
            estimated_completion_time_minutes or current_completion_time
        )
        updated_payment = participant_payment_cents or current_payment

        is_underpayment, cost_usd_per_hour = self._validate_prolific_study_cost(
            updated_completion_time, updated_payment
        )
        if is_underpayment:
            raise CoopValueError(
                f"This update would result in a participant payment of ${cost_usd_per_hour:.2f} USD per hour, which is below the minimum payment for using Prolific ($8.00 USD per hour)."
            )

        payload = {}
        if name is not None:
            payload["name"] = name
        if description is not None:
            payload["description"] = description
        if num_participants is not None:
            payload["total_available_places"] = num_participants
        if estimated_completion_time_minutes is not None:
            payload["estimated_completion_time"] = estimated_completion_time_minutes
        if participant_payment_cents is not None:
            payload["reward"] = participant_payment_cents
        if device_compatibility is not None:
            payload["device_compatibility"] = device_compatibility
        if peripheral_requirements is not None:
            payload["peripheral_requirements"] = peripheral_requirements
        if filters is not None:
            payload["filters"] = filters
        if approval_mode is not None:
            payload["approval_mode"] = approval_mode

        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/prolific-studies/{study_id}",
            method="PATCH",
            payload=payload,
        )
        self._resolve_server_response(response)
        response_json = response.json()
        return {
            "study_id": response_json.get("study_id"),
            "status": response_json.get("status"),
            "admin_url": response_json.get("admin_url"),
            "respondent_url": response_json.get("respondent_url"),
            "preview_url": self._get_preview_url(response_json.get("respondent_url")),
            "name": response_json.get("name"),
            "description": response_json.get("description"),
            "num_participants": response_json.get("total_available_places"),
            "estimated_completion_time_minutes": response_json.get(
                "estimated_completion_time"
            ),
            "participant_payment_cents": response_json.get("reward"),
            "total_cost_cents": response_json.get("total_cost"),
            "device_compatibility": response_json.get("device_compatibility"),
            "peripheral_requirements": response_json.get("peripheral_requirements"),
            "filters": response_json.get("filters"),
            # "automatic" or "manual"
            "approval_mode": response_json.get("approval_mode"),
        }

    def preflight_prolific_study(
        self,
        human_survey_uuid: str,
        study_id: str,
        *,
        required_questions: Optional[List[str]] = None,
        expected_survey=None,
        required_credits: Optional[float] = None,
    ) -> dict:
        """Check the current draft, deployed survey and balance without publishing.

        Supply required question names (including any planned participant ID)
        and the expected Survey to detect missing questions or deployment drift.
        required_credits includes any AI/interview reserve; when omitted only
        recruitment is costed. On your own Prolific key, Prolific bills
        recruitment directly, so it isn't costed in credits. This check neither
        reserves funds nor proves live routing, identity capture, eligibility, or
        user authorization.
        """
        from .coop_prolific_preflight import preflight

        return preflight(
            self,
            human_survey_uuid,
            study_id,
            required_questions=required_questions,
            expected_survey=expected_survey,
            required_credits=required_credits,
        )

    def publish_prolific_study(
        self,
        human_survey_uuid: str,
        study_id: str,
        *,
        required_questions: Optional[List[str]] = None,
        expected_survey=None,
        required_credits: Optional[float] = None,
    ) -> dict:
        """
        Publish a Prolific study.

        Once your study is published, Prolific participants can start accepting and completing it.
        Rechecks the deployed survey and current recruitment balance before the
        publication POST. Supply an all-in required_credits estimate for AI work.
        A successful preflight is not spending authorization or a funds reservation.
        """
        check = self.preflight_prolific_study(
            human_survey_uuid,
            study_id,
            required_questions=required_questions,
            expected_survey=expected_survey,
            required_credits=required_credits,
        )
        if not check["ready"]:
            raise CoopValueError(
                "Prolific preflight failed: " + "; ".join(check["blockers"])
            )
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/prolific-studies/{study_id}/status",
            method="POST",
            payload={
                "action": "PUBLISH",
            },
        )
        self._resolve_server_response(response)
        return response.json()

    def pause_prolific_study(
        self,
        human_survey_uuid: str,
        study_id: str,
    ) -> dict:
        """
        Pause a Prolific study.

        Pausing a study will temporarily stop new participants from joining.
        Participants who have already started the study can still complete it.
        You can resume the study later by calling Coop.resume_prolific_study().
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/prolific-studies/{study_id}/status",
            method="POST",
            payload={
                "action": "PAUSE",
            },
        )
        self._resolve_server_response(response)
        return response.json()

    def resume_prolific_study(
        self,
        human_survey_uuid: str,
        study_id: str,
    ) -> dict:
        """
        Resume a paused Prolific study.

        Resuming a study will make it available to participants again.
        New participants will be able to join and complete your study.
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/prolific-studies/{study_id}/status",
            method="POST",
            payload={
                "action": "START",
            },
        )
        self._resolve_server_response(response)
        return response.json()

    def stop_prolific_study(
        self,
        human_survey_uuid: str,
        study_id: str,
    ) -> dict:
        """
        Stop a Prolific study.

        Stopping a study will permanently end it.
        No new participants will be able to join, and the study cannot be resumed.
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/prolific-studies/{study_id}/status",
            method="POST",
            payload={
                "action": "STOP",
            },
        )
        self._resolve_server_response(response)
        return response.json()

    def list_prolific_studies(self, human_survey_uuid: str) -> List[dict]:
        """
        List all Prolific studies linked to a human survey.

        Parameters:
            human_survey_uuid (str): The UUID of the human survey.

        Returns:
            List[dict]: One dict per study, with these keys:
                - study_id: The Prolific study ID
                - name: The study name
                - status: The study status (e.g. "UNPUBLISHED", "ACTIVE")
                - num_participants: The number of available places
                - participant_payment_cents: The reward per participant, in cents
                - estimated_completion_time_minutes: The estimated completion time
                - total_cost_cents: The total cost of the study, in cents

        Raises:
            CoopServerResponseError: If the server returns an error.

        Example:
            >>> coop.list_prolific_studies("123e4567-e89b-12d3-a456-426614174000")
            [{'study_id': '...', 'name': 'My study', 'status': 'ACTIVE', ...}]
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/prolific-studies",
            method="GET",
        )
        self._resolve_server_response(response)
        response_json = response.json()
        return [
            {
                "study_id": study.get("study_id"),
                "name": study.get("name"),
                "status": study.get("status"),
                "num_participants": study.get("total_available_places"),
                "estimated_completion_time_minutes": study.get(
                    "estimated_completion_time"
                ),
                "participant_payment_cents": study.get("reward"),
                "total_cost_cents": study.get("cost_cents"),
            }
            for study in response_json.get("studies", [])
        ]

    def get_prolific_study(self, human_survey_uuid: str, study_id: str) -> dict:
        """
        Get a Prolific study. Returns a dict with the study details, including
        key_source: whether the study runs on Expected Parrot's Prolific account
        ("ep") or your own key ("user_key").
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/prolific-studies/{study_id}",
            method="GET",
        )
        self._resolve_server_response(response)
        response_json = response.json()
        return {
            "study_id": response_json.get("study_id"),
            "status": response_json.get("status"),
            "admin_url": response_json.get("admin_url"),
            "respondent_url": response_json.get("respondent_url"),
            "preview_url": self._get_preview_url(response_json.get("respondent_url")),
            "name": response_json.get("name"),
            "description": response_json.get("description"),
            "num_participants": response_json.get("total_available_places"),
            "estimated_completion_time_minutes": response_json.get(
                "estimated_completion_time"
            ),
            "participant_payment_cents": response_json.get("reward"),
            "total_cost_cents": response_json.get("total_cost"),
            "device_compatibility": response_json.get("device_compatibility"),
            "peripheral_requirements": response_json.get("peripheral_requirements"),
            "filters": response_json.get("filters"),
            # "ep" (Expected Parrot's account) or "user_key" (your own key).
            "key_source": response_json.get("key_source"),
            # "automatic" or "manual"
            "approval_mode": response_json.get("approval_mode"),
        }

    def get_prolific_study_responses(
        self,
        human_survey_uuid: str,
        study_id: str,
    ) -> Union["Results", "ScenarioList"]:
        """
        Return a Results object with the human responses for a human survey.

        Each result's agent traits include Prolific's submission fields, such as
        ``prolific_submission_id`` and ``prolific_submission_status``. Participants'
        demographics are a separate download: see
        ``get_prolific_study_demographics``.

        If generating the Results object fails, a ScenarioList will be returned instead.
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/prolific-studies/{study_id}/responses",
            method="GET",
        )
        self._resolve_server_response(response)
        response_json = response.json()
        human_responses = response_json.get("human_responses", [])
        survey_uuid = response_json.get("survey_uuid")

        return self._turn_human_responses_into_results(human_responses, survey_uuid)

    def get_prolific_study_demographics(
        self,
        human_survey_uuid: str,
        study_id: str,
        save_path: Optional[str] = None,
    ) -> str:
        """
        Return the demographics of a Prolific study's participants, as Prolific's CSV.

        There is one row per submission. Join it to the study's responses on the
        "Submission id" column, which matches the ``prolific_submission_id`` trait
        on each result from ``get_prolific_study_responses``. The columns are
        Prolific's own, such as "Age", "Sex", "Ethnicity simplified",
        "Nationality" and "Employment status".

        Only the survey's owner can download a study's demographics.

        Parameters:
            human_survey_uuid (str): The UUID of the human survey.
            study_id (str): The ID of the Prolific study.
            save_path (str, optional): If provided, also saves the CSV to this file
                path.

        Returns:
            str: The CSV text.

        Example:
            >>> csv_text = coop.get_prolific_study_demographics(survey_uuid, study_id)
            >>> coop.get_prolific_study_demographics(
            ...     survey_uuid, study_id, save_path="demographics.csv"
            ... )
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/prolific-studies/{study_id}/demographics",
            method="GET",
        )
        self._resolve_server_response(response)
        csv_text = response.text
        if save_path is not None:
            # newline="" keeps the CSV's own line endings as they are
            with open(save_path, "w", encoding="utf-8", newline="") as f:
                f.write(csv_text)
        return csv_text

    def delete_prolific_study(
        self,
        human_survey_uuid: str,
        study_id: str,
    ) -> dict:
        """
        Deletes a Prolific study.

        Note: Only draft studies can be deleted. Once you publish a study, it cannot be deleted.
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/prolific-studies/{study_id}",
            method="DELETE",
        )
        self._resolve_server_response(response)
        return response.json()

    def approve_prolific_study_submission(
        self,
        human_survey_uuid: str,
        study_id: str,
        submission_id: str,
    ) -> dict:
        """
        Approve a Prolific study submission.
        """
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/prolific-studies/{study_id}/submissions/{submission_id}/approve",
            method="POST",
        )
        self._resolve_server_response(response)
        return response.json()

    def reject_prolific_study_submission(
        self,
        human_survey_uuid: str,
        study_id: str,
        submission_id: str,
        reason: Literal[
            "TOO_QUICKLY",
            "TOO_SLOWLY",
            "FAILED_INSTRUCTIONS",
            "INCOMP_LONGITUDINAL",
            "FAILED_CHECK",
            "LOW_EFFORT",
            "MALINGERING",
            "NO_CODE",
            "BAD_CODE",
            "NO_DATA",
            "UNSUPP_DEVICE",
            "OTHER",
        ],
        explanation: str,
    ) -> dict:
        """
        Reject a Prolific study submission.
        """
        valid_rejection_reasons = [
            "TOO_QUICKLY",
            "TOO_SLOWLY",
            "FAILED_INSTRUCTIONS",
            "INCOMP_LONGITUDINAL",
            "FAILED_CHECK",
            "LOW_EFFORT",
            "MALINGERING",
            "NO_CODE",
            "BAD_CODE",
            "NO_DATA",
            "UNSUPP_DEVICE",
            "OTHER",
        ]
        if reason not in valid_rejection_reasons:
            raise CoopValueError(
                f"Invalid rejection reason. Please use one of the following: {valid_rejection_reasons}."
            )
        if len(explanation) < 100:
            raise CoopValueError(
                "Rejection explanation must be at least 100 characters."
            )
        response = self._send_server_request(
            uri=f"api/v0/human-surveys/{human_survey_uuid}/prolific-studies/{study_id}/submissions/{submission_id}/reject",
            method="POST",
            payload={
                "reason": reason,
                "explanation": explanation,
            },
        )
        self._resolve_server_response(response)
        return response.json()

    def __repr__(self):
        """Return a string representation of the client."""
        return f"Client(api_key='{self.api_key}', url='{self.url}')"

    async def remote_async_execute_model_call(
        self, model_dict: dict, user_prompt: str, system_prompt: str
    ) -> dict:
        url = self.api_url + "/inference/"
        # print("Now using url: ", url)
        data = {
            "model_dict": model_dict,
            "user_prompt": user_prompt,
            "system_prompt": system_prompt,
        }
        # Use aiohttp to send a POST request asynchronously
        async with aiohttp.ClientSession() as session:
            async with session.post(url, json=data) as response:
                response_data = await response.json()
        return response_data

    async def remote_async_embed(self, model_dict: dict, inputs: List[str]) -> dict:
        url = self.api_url + "/embeddings/"
        data = {
            "model_dict": model_dict,
            "input": inputs,
        }
        async with aiohttp.ClientSession() as session:
            async with session.post(url, json=data, headers=self.headers) as response:
                response.raise_for_status()
                return await response.json()

    def web(
        self,
        survey: dict,
        platform: Literal[
            "google_forms", "lime_survey", "survey_monkey"
        ] = "lime_survey",
        email=None,
    ):
        url = f"{self.api_url}/api/v0/export_to_{platform}"
        if email:
            data = {"json_string": json.dumps({"survey": survey, "email": email})}
        else:
            data = {"json_string": json.dumps({"survey": survey, "email": ""})}

        response_json = requests.post(url, headers=self.headers, data=json.dumps(data))

        return response_json

    def fetch_prices(self) -> dict:
        """
        Fetch the current pricing information for language models.

        This method retrieves the latest pricing information for all supported language models
        from the Expected Parrot API. The pricing data is used to estimate costs for jobs
        and to optimize model selection based on budget constraints.

        Returns:
            dict: A dictionary mapping (service, model) tuples to pricing information.
                Each entry contains token pricing for input and output tokens.
                Example structure:
                {
                    ('openai', 'gpt-4'): {
                        'input': {'usd_per_1M_tokens': 30.0, ...},
                        'output': {'usd_per_1M_tokens': 60.0, ...}
                    }
                }

        Raises:
            ValueError: If the EDSL_FETCH_TOKEN_PRICES configuration setting is invalid

        Notes:
            - Returns an empty dict if EDSL_FETCH_TOKEN_PRICES is set to "False"
            - The pricing data is cached to minimize API calls
            - Pricing may vary based on the model, provider, and token type (input/output)
            - All prices are in USD per million tokens

        Example:
            >>> prices = coop.fetch_prices()
            >>> gpt4_price = prices.get(('openai', 'gpt-4'), {})
            >>> print(f"GPT-4 input price: ${gpt4_price.get('input', {}).get('usd_per_1M_tokens')}")
        """
        from .price_fetcher import PriceFetcher
        from ..config import CONFIG

        if CONFIG.get("EDSL_FETCH_TOKEN_PRICES") == "True":
            price_fetcher = PriceFetcher()
            return price_fetcher.fetch_prices()
        elif CONFIG.get("EDSL_FETCH_TOKEN_PRICES") == "False":
            return {}
        else:
            from .exceptions import CoopValueError

            raise CoopValueError(
                "Invalid EDSL_FETCH_TOKEN_PRICES value---should be 'True' or 'False'."
            )

    def fetch_models(self) -> Dict[str, List[str]]:
        """
        Fetch information about available language models from Expected Parrot.

        This method retrieves the current list of available language models grouped
        by service provider (e.g., OpenAI, Anthropic, etc.). This information is
        useful for programmatically selecting models based on availability and
        for ensuring that jobs only use supported models.

        Returns:
            ServiceToModelsMapping: A mapping of service providers to their available models.
                Example structure:
                {
                    "openai": ["gpt-4", "gpt-3.5-turbo", ...],
                    "anthropic": ["claude-3-opus", "claude-3-sonnet", ...],
                    ...
                }

        Raises:
            CoopServerResponseError: If there's an error communicating with the server

        Notes:
            - The availability of models may change over time
            - Not all models may be accessible with your current API keys
            - Use this method to check for model availability before creating jobs
            - Models may have different capabilities (text-only, multimodal, etc.)

        Example:
            >>> models = coop.fetch_models()
            >>> if "gpt-4" in models.get("openai", []):
            ...     print("GPT-4 is available")
            >>> available_services = list(models.keys())
            >>> print(f"Available services: {available_services}")
        """
        response = self._send_server_request(uri="api/v0/models", method="GET")
        self._resolve_server_response(response)
        data = response.json()
        # return ServiceToModelsMapping(data)
        return data

    def fetch_working_models(self) -> List[dict]:
        """
        Fetch a list of working models from Coop.

        Example output:

        [
            {
                "service": "openai",
                "model": "gpt-4o",
                "works_with_text": True,
                "works_with_images": True,
                "usd_per_1M_input_tokens": 2.5,
                "usd_per_1M_output_tokens": 10.0,
            }
        ]
        """
        response = self._send_server_request(uri="api/v0/working-models", method="GET")
        self._resolve_server_response(response)
        data = response.json()
        return [
            {
                "service": record.get("service"),
                "model": record.get("model"),
                "works_with_text": record.get("works_with_text"),
                "works_with_images": record.get("works_with_images"),
                "usd_per_1M_input_tokens": record.get("input_price_per_1M_tokens"),
                "usd_per_1M_output_tokens": record.get("output_price_per_1M_tokens"),
            }
            for record in data
        ]

    def fetch_rate_limit_config_vars(self) -> dict:
        """
        Fetch a dict of rate limit config vars from Coop.

        The dict keys are RPM and TPM variables like EDSL_SERVICE_RPM_OPENAI.
        """
        response = self._send_server_request(
            uri="api/v0/config-vars",
            method="GET",
        )
        self._resolve_server_response(response)
        data = response.json()
        return data

    def get_uuid_from_hash(self, hash_value: str) -> str:
        """
        Retrieve the UUID for an object based on its hash.

        This method calls the remote endpoint to get the UUID associated with an object hash.

        Args:
            hash_value (str): The hash value of the object to look up

        Returns:
            str: The UUID of the object if found

        Raises:
            CoopServerResponseError: If the object is not found or there's an error
                                   communicating with the server
        """
        response = self._send_server_request(
            uri=f"api/v0/object/hash/{hash_value}", method="GET"
        )
        self._resolve_server_response(response)
        return response.json().get("uuid")

    def pull(
        self,
        url_or_uuid: Optional[Union[str, UUID]] = None,
        expected_object_type: Optional[ObjectType] = None,
        raw: bool = False,
    ) -> dict:
        """
        Generate a signed URL for pulling an object directly from Google Cloud Storage.

        This method gets a signed URL that allows direct download access to the object from
        Google Cloud Storage, which is more efficient for large files.

        Parameters:
            url_or_uuid (Union[str, UUID], optional): Identifier for the object to retrieve.
                Can be one of:
                - UUID string (e.g., "123e4567-e89b-12d3-a456-426614174000")
                - Full URL (e.g., "https://expectedparrot.com/content/123e4567...")
                - Alias URL (e.g., "https://expectedparrot.com/content/username/my-survey")
            expected_object_type (ObjectType, optional): If provided, validates that the
                retrieved object is of the expected type (e.g., "survey", "agent")
            raw (bool): Return the JSON as Coop stores it, without building an object

        Returns:
            dict: A response containing the signed_url for direct download

        Raises:
            CoopNoUUIDError: If no UUID or URL is provided
            CoopInvalidURLError: If the URL format is invalid
            CoopServerResponseError: If there's an error communicating with the server
            HTTPException: If the object or object files are not found

        Example:
            >>> response = coop.pull("123e4567-e89b-12d3-a456-426614174000")
            >>> response = coop.pull("https://expectedparrot.com/content/username/my-survey")
            >>> print(f"Download URL: {response['signed_url']}")
            >>> # Use the signed_url to download the object directly
        """
        obj_uuid, owner_username, alias = self._resolve_uuid_or_alias(url_or_uuid)

        # Handle alias-based retrieval with new/old format detection
        if not obj_uuid and owner_username and alias:
            # First, get object info to determine format and UUID
            info_response = self._send_server_request(
                uri="api/v0/object/alias/info",
                method="GET",
                params={"owner_username": owner_username, "alias": alias},
            )
            self._resolve_server_response(info_response)
            info_data = info_response.json()

            obj_uuid = info_data.get("uuid")
            is_new_format = info_data.get("is_new_format", False)

            # Validate object type if expected
            if expected_object_type:
                actual_object_type = info_data.get("object_type")
                if actual_object_type != expected_object_type:
                    from .exceptions import CoopObjectTypeError

                    raise CoopObjectTypeError(
                        f"Expected {expected_object_type=} but got {actual_object_type=}"
                    )

            # Use get method for old format objects
            if not is_new_format:
                return self.get(url_or_uuid, expected_object_type, raw)

        # Send the request to the API endpoint with the resolved UUID
        response = self._send_server_request(
            uri="api/v0/object/pull",
            method="POST",
            payload={"object_uuid": obj_uuid},
        )
        # Handle any errors in the response
        self._resolve_server_response(response)
        pull_data = response.json()
        if "signed_url" not in pull_data:
            from .exceptions import CoopResponseError

            raise CoopResponseError("No signed url was provided.")
        signed_url = pull_data.get("signed_url")

        # Servers that report the object's type let a UUID pull be checked the
        # same way an alias pull is above. Older servers omit it.
        server_object_type = pull_data.get("object_type")
        if (
            expected_object_type
            and server_object_type
            and server_object_type != expected_object_type
        ):
            from .exceptions import CoopObjectTypeError

            raise CoopObjectTypeError(
                f"Expected {expected_object_type=} but got {server_object_type=}"
            )

        if signed_url == "":  # it is in old format
            return self.get(url_or_uuid, expected_object_type, raw)

        try:
            response = requests.get(signed_url, timeout=time_left())

            self._resolve_gcs_response(response)

        except Exception:
            return self.get(url_or_uuid, expected_object_type, raw)

        object_dict = response.json()
        if raw:
            return object_dict
        resolved_type = expected_object_type or server_object_type or object_dict.get("edsl_class_name")
        if resolved_type in ("file_tree", "FileTree") and object_dict.get("file_tree_format") == 2:
            from edsl.file_trees.asset_transport import receive
            return receive(object_dict, self, obj_uuid)
        if expected_object_type is not None:
            edsl_class = ObjectRegistry.get_edsl_class_by_object_type(
                expected_object_type
            )
            edsl_object = edsl_class.from_dict(object_dict)
            return edsl_object
        else:
            likely_object_type = object_dict.get("edsl_class_name")
            edsl_class = (
                ObjectRegistry.get_registry().get(likely_object_type)
                if likely_object_type is not None
                else None
            )
            if edsl_class is None and server_object_type:
                edsl_class = ObjectRegistry.get_edsl_class_by_object_type(
                    server_object_type
                )
            if edsl_class is not None:
                return edsl_class.from_dict(object_dict)
            if likely_object_type is not None:
                # The payload names a class this client does not know. Guessing
                # would hand back the wrong type: Agent.from_dict accepts any dict.
                from .exceptions import CoopResponseError

                raise CoopResponseError(
                    f"This object is a {likely_object_type}, which this version of "
                    f"EDSL cannot load. Upgrade EDSL and try again."
                )
            # Only payloads without an edsl_class_name reach here.
            for edsl_class in ObjectRegistry.get_registry().values():
                try:
                    return edsl_class.from_dict(object_dict)
                except Exception:
                    continue

        from .exceptions import CoopResponseError

        raise CoopResponseError(f"No EDSL class found for {likely_object_type=}")

    def get_upload_url(self, object_uuid: str) -> dict:
        """
        Get a signed upload URL for updating the content of an existing object.

        This method gets a signed URL that allows direct upload to Google Cloud Storage
        for objects stored in the new format, while preserving the existing UUID.

        Parameters:
            object_uuid (str): The UUID of the object to get an upload URL for

        Returns:
            dict: A response containing:
                - signed_url: The signed URL for uploading new content
                - object_uuid: The UUID of the object
                - message: Success message

        Raises:
            CoopServerResponseError: If there's an error communicating with the server
            HTTPException: If the object is not found, not owned by user, or not in new format

        Notes:
            - Only works with objects stored in the new format (transition table)
            - User must be the owner of the object
            - The signed URL expires after 60 minutes

        Example:
            >>> response = coop.get_upload_url("123e4567-e89b-12d3-a456-426614174000")
            >>> upload_url = response['signed_url']
            >>> # Use the upload_url to PUT new content directly to GCS
        """
        response = self._send_server_request(
            uri="api/v0/object/upload-url",
            method="POST",
            payload={"object_uuid": object_uuid},
        )
        self._resolve_server_response(response)
        return response.json()

    def _process_filestores_for_push(
        self, object_dict: dict, original_object=None
    ) -> dict:
        """
        Detect FileStore objects in the serialized object, upload them to GCS,
        and offload them by replacing base64_string with "offloaded" marker.

        This method:
        1. Recursively searches for FileStore objects in the object_dict
        2. For each FileStore, requests upload URL from backend
        3. Uploads file content to GCS
        4. Adds file_uuid to external_locations["gcs"]
        5. Replaces base64_string with "offloaded"
        6. Updates the original FileStore objects in the original_object

        Args:
            object_dict: The serialized object dictionary
            original_object: The original EDSLObject (optional, for updating FileStores)

        Returns:
            dict: The modified object_dict with offloaded FileStores
        """
        import base64
        from concurrent.futures import ThreadPoolExecutor, as_completed
        from copy import deepcopy
        from threading import Lock

        # Create a deep copy to avoid modifying the original dict structure
        modified_dict = deepcopy(object_dict)

        # Phase 1: Collect all FileStore dicts that need uploading
        pending_uploads: list[tuple[dict, str]] = []  # (filestore_dict, path)

        def _collect_filestores(d: dict, path: str = ""):
            if self._scenario_is_file_store(d):
                b64 = d.get("base64_string", "")
                if isinstance(b64, str) and b64 != "offloaded" and (b64 or not path):
                    pending_uploads.append((d, path))
            else:
                for key, value in d.items():
                    if isinstance(value, dict):
                        _collect_filestores(value, f"{path}.{key}" if path else key)
                    elif isinstance(value, list):
                        for i, item in enumerate(value):
                            if isinstance(item, dict):
                                _collect_filestores(item, f"{path}.{key}[{i}]")

        _collect_filestores(modified_dict)

        if not pending_uploads:
            return modified_dict

        _total = len(pending_uploads)
        _done = [0]
        _lock = Lock()

        # Phase 2: Upload a single FileStore (runs in thread pool)
        def _upload_one(d: dict) -> dict | None:
            """Upload one FileStore to GCS. Returns {file_uuid, ...} on success."""
            file_name = d.get("path", "unknown")
            mime_type = d.get("mime_type", "application/octet-stream")
            suffix = d.get("suffix", "bin")

            response = self._send_server_request(
                uri="api/v0/filestore/upload-url",
                method="POST",
                payload={
                    "file_name": file_name,
                    "mime_type": mime_type,
                    "suffix": suffix,
                },
            )
            response_data = response.json()
            file_uuid = response_data.get("file_uuid")
            upload_url = response_data.get("upload_url")

            if not file_uuid or not upload_url:
                return None

            file_content = base64.b64decode(d["base64_string"])

            upload_response = requests.put(
                upload_url,
                data=file_content,
                headers={
                    "Content-Type": mime_type,
                    "Content-Length": str(len(file_content)),
                },
            )

            if upload_response.status_code in (200, 201):
                with _lock:
                    _done[0] += 1
                    print(
                        f"\rUploading files to GCS: {_done[0]}/{_total}",
                        end="",
                        flush=True,
                    )
                return {"file_uuid": file_uuid}

            return None

        # Phase 3: Run uploads concurrently
        max_workers = min(10, _total)
        results_map: dict[int, dict | None] = {}

        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            future_to_idx = {
                pool.submit(_upload_one, d): idx
                for idx, (d, _path) in enumerate(pending_uploads)
            }
            for future in as_completed(future_to_idx):
                idx = future_to_idx[future]
                try:
                    results_map[idx] = future.result()
                except Exception as e:
                    print(f"\nWarning: FileStore upload failed: {e}")
                    results_map[idx] = None

        if _done[0] > 0:
            print(flush=True)  # newline after progress

        # Phase 4: Patch the dict and original objects with upload results
        from ..scenarios.file_store import FileStore

        for idx, (d, path) in enumerate(pending_uploads):
            upload_result = results_map.get(idx)
            if upload_result is None:
                if not path:
                    raise CoopServerResponseError(
                        "FileStore upload failed before the object could be published."
                    )
                continue

            file_uuid = upload_result["file_uuid"]

            # Content-stable digest, computed while we still hold the bytes, so
            # the byte-less read side (and re-uploads under a new file_uuid) can
            # key the cache on content rather than on this upload's identity.
            content_hash = FileStore._compute_content_hash(d.get("base64_string"))
            gcs_info = {
                "file_uuid": file_uuid,
                "uploaded": True,
                "offloaded": True,
            }
            if content_hash:
                gcs_info["content_hash"] = content_hash

            # Stamp an input-token estimate while raw bytes are still present, so
            # the byte-less server side can charge its rate limiter correctly for
            # videos/images (duration/dimensions are unrecoverable once offloaded).
            try:
                token_estimate = FileStore.from_dict(d).estimate_media_tokens()
                if token_estimate:
                    gcs_info["token_estimate"] = int(token_estimate)
            except Exception:
                pass

            # Update the serialized dict
            d["base64_string"] = "offloaded"
            if "external_locations" not in d:
                d["external_locations"] = {}
            d["external_locations"]["gcs"] = dict(gcs_info)

            # Update the original in-memory FileStore object
            if original_object is not None and path:
                try:
                    clean_path = path.lstrip(".")
                    keys = clean_path.split(".") if "." in clean_path else [clean_path]
                    keys = [k for k in keys if k]
                    current_obj = original_object

                    if keys and "[" in keys[0]:
                        first_key_name = keys[0].split("[")[0]
                        if (
                            first_key_name
                            and hasattr(original_object, "__iter__")
                            and not hasattr(original_object, first_key_name)
                        ):
                            bracket_part = "[" + keys[0].split("[", 1)[1]
                            keys[0] = bracket_part

                    for key in keys:
                        if "[" in key:
                            key_name, idx_str = key.split("[")
                            idx_val = int(idx_str.rstrip("]"))
                            if key_name:
                                if hasattr(current_obj, key_name):
                                    current_obj = getattr(current_obj, key_name)[
                                        idx_val
                                    ]
                                else:
                                    current_obj = current_obj[key_name][idx_val]
                            else:
                                current_obj = current_obj[idx_val]
                        elif key.isdigit():
                            current_obj = current_obj[int(key)]
                        else:
                            if hasattr(current_obj, key):
                                current_obj = getattr(current_obj, key)
                            else:
                                current_obj = current_obj[key]

                    if isinstance(current_obj, FileStore):
                        current_obj.base64_string = "offloaded"
                        current_obj["base64_string"] = "offloaded"
                        if "external_locations" not in current_obj:
                            current_obj["external_locations"] = {}
                        current_obj["external_locations"]["gcs"] = dict(gcs_info)
                        current_obj.external_locations = current_obj[
                            "external_locations"
                        ]
                except Exception as update_error:
                    print(
                        f"Warning: Could not update original FileStore at path '{path}': {update_error}"
                    )

        return modified_dict

    def _upload_filestore(self, filestore: "FileStore") -> None:
        """
        Upload a FileStore object to GCS and update its external_locations.

        This method:
        1. Requests an upload URL from the backend
        2. Uploads the file content to GCS
        3. Updates the FileStore's external_locations with file_uuid
        4. Sets base64_string to "offloaded"

        Args:
            filestore: The FileStore object to upload

        Raises:
            Exception: If upload fails
        """
        import base64

        # Skip if already offloaded
        if filestore.base64_string == "offloaded":
            gcs_info = getattr(filestore, "external_locations", {}).get("gcs", {})
            if gcs_info.get("uploaded") and gcs_info.get("file_uuid"):
                return

        # Skip if no content to upload
        if not filestore.base64_string or not isinstance(filestore.base64_string, str):
            return

        # Get FileStore metadata
        file_name = filestore.path if hasattr(filestore, "path") else "unknown"
        mime_type = (
            filestore.mime_type
            if hasattr(filestore, "mime_type")
            else "application/octet-stream"
        )
        suffix = filestore.suffix if hasattr(filestore, "suffix") else "bin"

        # Request upload URL from backend
        response = self._send_server_request(
            uri="api/v0/filestore/upload-url",
            method="POST",
            payload={
                "file_name": file_name,
                "mime_type": mime_type,
                "suffix": suffix,
            },
        )
        response_data = response.json()
        file_uuid = response_data.get("file_uuid")
        upload_url = response_data.get("upload_url")

        if not file_uuid or not upload_url:
            raise Exception("Backend did not return file_uuid or upload_url")

        # Decode base64 content and upload to GCS
        file_content = base64.b64decode(filestore.base64_string)

        upload_response = requests.put(
            upload_url,
            data=file_content,
            headers={
                "Content-Type": mime_type,
                "Content-Length": str(len(file_content)),
            },
        )

        if upload_response.status_code not in (200, 201):
            raise Exception(
                f"GCS upload failed with status {upload_response.status_code}"
            )

        # Upload successful, update the FileStore object
        filestore.base64_string = "offloaded"

        if (
            not hasattr(filestore, "external_locations")
            or filestore.external_locations is None
        ):
            filestore.external_locations = {}

        filestore.external_locations["gcs"] = {
            "file_uuid": file_uuid,
            "uploaded": True,
            "offloaded": True,
        }

        if hasattr(filestore, "__setitem__"):
            filestore["base64_string"] = "offloaded"
            filestore["external_locations"] = filestore.external_locations

    def push(
        self,
        object: EDSLObject,
        description: Optional[str] = None,
        alias: Optional[str] = None,
        visibility: Optional[VisibilityType] = "private",
        force: bool = False,
        git_repo: bool = False,
        share_with: Optional[Mapping[str, str]] = None,
        org_role: Optional[str] = None,
        owner_email: Optional[str] = None,
    ) -> "Scenario":
        """
        Upload an EDSL object to Coop via a signed GCS URL (PUT), then confirm the upload.

        Parameters:
            object: The EDSL object to upload (e.g. Survey, Scenario).
            share_with: ``{username_or_email: role}`` to share it with; roles
                are viewer, commenter and editor (or view, comment, edit).
            org_role: The role everyone in your org gets.
            owner_email: Make this Expected Parrot user the owner once it is
                uploaded; you keep editor access. Not for jobs.

        Returns:
            Scenario: Coop upload metadata as a ``Scenario`` so notebooks/terminals keep
            Rich table formatting; it is dict-like (``response["uuid"]``, ``response.get("url")``, …).

        Raises:
            CoopServerResponseError: If there's an error communicating with the server

        Example:
            >>> # coop.push(some_survey)  # doctest: +SKIP
            >>> # Scenario({'uuid': ..., 'url': ..., ...})
        """
        from ..scenarios import Scenario

        # Validate alias before attempting to push
        self._validate_alias(alias)
        check_push_roles(share_with, org_role)
        owner_payload = {"owner_email": owner_email} if owner_email else {}

        object_type = ObjectRegistry.get_object_type_by_edsl_class(object)
        if object_type == "research_agent_session" and description is None:
            description = object.search_description
        object_dict = object_hash = None
        if object_type != "file_tree":
            object_dict = object.to_dict()
            object_hash = object.get_hash() if hasattr(object, "get_hash") else None
            object_dict = self._process_filestores_for_push(object_dict, original_object=object)

        # Send the request to the API endpoint
        response = self._send_server_request(
            uri="api/v0/object/push",
            method="POST",
            payload={
                "object_type": object_type,
                "description": description,
                "alias": alias,
                "visibility": visibility,
                "object_hash": object_hash,
                "version": self._edsl_version,
                **owner_payload,
            },
        )
        response_json = response.json()
        if response_json.get("signed_url") is not None:
            signed_url = response_json.get("signed_url")
        else:
            from .exceptions import CoopResponseError

            url = f"{self.api_url}/api/v0/object/push"
            error_message = response.text

            # Check if this is an alias conflict error and force is enabled
            if (
                force
                and alias
                and "already have an object with the alias" in error_message
            ):
                # Get username to construct the alias URL
                profile = self.get_profile()
                username = profile["username"]

                alias_url = f"{self.url}/content/{username}/{alias}"
                # Reuse the same payload as a new push, including uploaded file references.
                patch_result = self._patch_with_content(
                    url_or_uuid=alias_url,
                    description=description,
                    alias=alias,
                    value=object if object_type == "file_tree" else object_dict,
                    visibility=visibility,
                    git_repo=git_repo,
                )

                # Get complete metadata after the patch
                metadata = self.get_metadata(alias_url)
                self._share_on_push(metadata["uuid"], share_with, org_role)
                if owner_email:
                    self.transfer_ownership(metadata["uuid"], owner_email, drop_alias=True)
                    metadata = self.get_metadata(metadata["uuid"])

                # Return as Scenario for Rich table repr (dict alone loses notebook formatting).
                return Scenario(
                    {
                        "object_type": object_type,
                        "url": metadata.get("url"),
                        "alias": metadata.get("alias"),
                        "alias_url": metadata.get("alias_url"),
                        "uuid": metadata.get("uuid"),
                        "description": metadata.get("description"),
                        "version": self._edsl_version,
                        "visibility": metadata.get("visibility"),
                        **_git_remote(patch_result),
                    }
                )

            raise CoopResponseError(f"Request to {url} failed: {error_message}")

        if object_type == "file_tree":
            from edsl.file_trees.asset_transport import publish
            if git_repo and object.git.path:
                # Persist the allocated UUID before transferring assets. Retrying
                # an interrupted first push updates the same pending object.
                object.git._record_pending_publication(
                    response_json["object_uuid"], self.url
                )
            object_dict = publish(object, self, response_json["object_uuid"])

        try:
            json_data = json.dumps(
                object_dict,
                default=self._json_handle_none,
                allow_nan=False,
            )
        except (ValueError, TypeError) as e:
            from .exceptions import CoopSerializationError
            import math

            # Find specific problematic values
            problems = self._find_problematic_floats(object_dict)

            if problems:
                # Create detailed error message with specific locations
                error_msg = f"Cannot serialize object to JSON due to {len(problems)} problematic float value(s):\n"
                for path, value in problems[
                    :10
                ]:  # Limit to first 10 to avoid overwhelming output
                    value_type = (
                        "inf"
                        if math.isinf(value)
                        else "nan" if math.isnan(value) else "invalid"
                    )
                    error_msg += f"  • {path}: {value} ({value_type})\n"

                if len(problems) > 10:
                    error_msg += (
                        f"  ... and {len(problems) - 10} more problematic values\n"
                    )

                error_msg += "\nTo fix this issue:\n"
                error_msg += "1. Replace NaN values with None or a default value\n"
                error_msg += (
                    "2. Replace inf/-inf values with large finite numbers or None\n"
                )
                error_msg += (
                    "3. Filter out rows/records with problematic values before pushing"
                )

                raise CoopSerializationError(error_msg) from e
            else:
                # Generic serialization error
                error_msg = f"Failed to serialize object to JSON: {str(e)}"
                if "not JSON serializable" in str(e):
                    error_msg += f"\nObject type: {type(object_dict)}"
                    error_msg += f"\nObject class: {object.__class__.__name__}"
                raise CoopSerializationError(error_msg) from e
        response = requests.put(
            signed_url,
            data=json_data.encode(),
            headers={"Content-Type": "application/json", **(response_json.get("headers") or {})},
        )
        self._resolve_gcs_response(response)

        # Send confirmation that upload was completed
        object_uuid = response_json.get("object_uuid", None)
        owner_username = response_json.get("owner_username", None)
        object_alias = response_json.get("alias", None)

        if object_uuid is None:
            from .exceptions import CoopResponseError

            raise CoopResponseError("No object_uuid was returned from the push request")

        # The pusher still owns it until confirm, so it can share it now.
        self._share_on_push(object_uuid, share_with, org_role)

        # Confirm the upload completion
        confirm_response = self._send_server_request(
            uri="api/v0/object/confirm-upload",
            method="POST",
            payload={
                "object_uuid": object_uuid,
                **({"git_repo": True} if git_repo else {}),
                **owner_payload,
            },
        )
        self._resolve_server_response(confirm_response)
        if owner_email:
            owner_username = self._pushed_owner(object_uuid, owner_email).get("username")

        return Scenario(
            {
                "object_type": object_type,
                "url": f"{self.url}/content/{object_uuid}",
                "alias": object_alias,
                "alias_url": self._get_alias_url(owner_username, object_alias),
                "uuid": object_uuid,
                "description": response_json.get("description"),
                "version": self._edsl_version,
                "visibility": response_json.get("visibility"),
                **_git_remote(confirm_response.json()),
            }
        )

    def _display_login_url(
        self, edsl_auth_token: str, link_description: Optional[str] = None
    ):
        """
        Uses rich.print to display a login URL.

        - We need this function because URL detection with print() does not work alongside animations in VSCode.
        """
        import sys
        from rich import print as rich_print
        from rich.console import Console

        console = Console()

        url = f"{CONFIG.EXPECTED_PARROT_URL}/login?edsl_auth_token={edsl_auth_token}"

        # Check if we're in marimo by checking sys.modules
        in_marimo = "marimo" in sys.modules
        mo = None
        if in_marimo:
            try:
                import marimo as mo
            except ImportError:
                in_marimo = False

        description = (
            link_description
            if link_description
            else "🔗 Use the link below to log in to Expected Parrot so we can automatically update your API key."
        )
        html_content = f"""
        <div style="margin: 15px 0; padding: 10px; border-left: 3px solid #38bdf8; background-color: #f8fafc;">
            <p style="margin: 0 0 10px 0; color: #334155;">{description}</p>
            <a href="{url}" target="_blank"
               style="color: #38bdf8; text-decoration: none; font-weight: 500; font-size: 14px;">
                🔗 Log in and automatically store key
            </a>
        </div>
        """

        if console.is_terminal:
            # Running in a standard terminal, show the full URL
            if link_description:
                rich_print(
                    f"{link_description}\n[#38bdf8][link={url}]{url}[/link][/#38bdf8]"
                )
            else:
                rich_print(f"[#38bdf8][link={url}]{url}[/link][/#38bdf8]")
        elif in_marimo and mo is not None:
            # marimo notebook (not terminal): use mo.callout with markdown link
            callout = mo.callout(
                mo.md(
                    f"{description}\n\n"
                    f"[🔗 Log in and automatically store key]({url})"
                ),
                kind="info",
            )
            return callout
        else:
            # Running in an interactive environment — only use HTML display in notebooks
            from ..utilities.is_notebook import is_notebook

            if is_notebook():
                try:
                    from IPython.display import HTML, display

                    display(HTML(html_content))
                except ImportError:
                    if link_description:
                        print(f"{link_description}\n{url}")
                    else:
                        print(url)
            else:
                if link_description:
                    print(f"{link_description}\n{url}")
                else:
                    print(url)

        print("Logging in will activate the following features:")
        print("  - Remote inference: Runs jobs remotely on the Expected Parrot server.")
        print("  - Remote logging: Sends error messages to the Expected Parrot server.")
        print("\n")

    def _get_api_key(self, edsl_auth_token: str):
        """
        Given an EDSL auth token, find the corresponding user's API key.
        """

        response = self._send_server_request(
            uri="api/v0/get-api-key",
            method="POST",
            payload={
                "edsl_auth_token": edsl_auth_token,
            },
        )
        data = response.json()
        api_key = data.get("api_key")
        return api_key

    def login(self):
        """
        Starts the EDSL auth token login flow.
        """
        import secrets
        from dotenv import load_dotenv

        edsl_auth_token = secrets.token_urlsafe(16)

        html_obj = self._display_login_url(
            edsl_auth_token=edsl_auth_token,
            link_description="\n🔗 Use the link below to log in to Expected Parrot so we can automatically update your API key.",
        )

        # If in marimo, print the HTML object so it displays
        if html_obj is not None:
            print(html_obj)

        api_key = self._poll_for_api_key(edsl_auth_token)

        if api_key is None:
            from .exceptions import CoopTimeoutError

            raise CoopTimeoutError("Timed out waiting for login. Please try again.")

        from .ep_key_handling import ExpectedParrotKeyHandler

        saved_to = ExpectedParrotKeyHandler().store_ep_api_key(api_key)
        load_dotenv()
        print(f"\n✨ API key retrieved and saved to {saved_to}")

    def login_streamlit(self, timeout: int = 120):
        """
        Start the EDSL auth token login flow inside a Streamlit application.

        This helper is functionally equivalent to ``Coop.login`` but renders the
        login link and status updates directly in the Streamlit UI.  The method
        will automatically poll the Expected Parrot server for the API-key
        associated with the generated auth-token and, once received, store it
        via ``ExpectedParrotKeyHandler`` so subsequent sessions pick it up
        automatically.

        Parameters
        ----------
        timeout : int, default 120
            How many seconds to wait for the user to complete the login before
            giving up and showing an error in the Streamlit app.

        Returns
        -------
        str | None
            The API-key if the user logged-in successfully, otherwise ``None``.
        """
        try:
            import streamlit as st
            from streamlit.runtime.scriptrunner import get_script_run_ctx
        except ModuleNotFoundError as exc:
            from ..utilities.optional_packages import missing_package

            raise missing_package("`login_streamlit`", "streamlit", exc) from exc

        # Ensure we are actually running inside a Streamlit script. If not, give a
        # clear error message instead of crashing when `st.experimental_rerun` is
        # invoked outside the Streamlit runtime.
        if get_script_run_ctx() is None:
            raise RuntimeError(
                "`login_streamlit` must be invoked from within a running Streamlit "
                "app (use `streamlit run your_script.py`). If you need to obtain an "
                "API-key in a regular Python script or notebook, use `Coop.login()` "
                "instead."
            )

        import secrets
        from dotenv import load_dotenv
        from .ep_key_handling import ExpectedParrotKeyHandler

        # ------------------------------------------------------------------
        # 1. Prepare auth-token and store state across reruns
        # ------------------------------------------------------------------
        if "edsl_auth_token" not in st.session_state:
            st.session_state.edsl_auth_token = secrets.token_urlsafe(16)
            st.session_state.login_start_time = time.time()

        edsl_auth_token: str = st.session_state.edsl_auth_token
        login_url = (
            f"{CONFIG.EXPECTED_PARROT_URL}/login?edsl_auth_token={edsl_auth_token}"
        )

        # ------------------------------------------------------------------
        # 2. Render clickable login link
        # ------------------------------------------------------------------
        st.markdown(
            f"🔗 **Log in to Expected Parrot** → [click here]({login_url})",
            unsafe_allow_html=True,
        )

        # ------------------------------------------------------------------
        # 3. Poll server for API-key (runs once per Streamlit execution)
        # ------------------------------------------------------------------
        api_key = self._get_api_key(edsl_auth_token)
        if api_key is None:
            elapsed = time.time() - st.session_state.login_start_time
            if elapsed > timeout:
                st.error(
                    "Timed-out waiting for login. Please rerun the app to try again."
                )
                return None

            remaining = int(timeout - elapsed)
            st.info(f"Waiting for login… ({remaining}s left)")
            # Trigger a rerun after a short delay to continue polling
            time.sleep(1)

            # Attempt a rerun in a version-agnostic way. Different Streamlit
            # releases expose the helper under different names.
            def _safe_rerun():
                if hasattr(st, "experimental_rerun"):
                    st.experimental_rerun()
                elif hasattr(st, "rerun"):
                    st.rerun()  # introduced in newer versions
                else:
                    # Fallback – advise the user to update Streamlit for automatic polling.
                    st.warning(
                        "Please refresh the page to continue the login flow. "
                        "(Consider upgrading Streamlit to enable automatic refresh.)"
                    )

            try:
                _safe_rerun()
            except Exception:
                # The Streamlit runtime intercepts the rerun exception; any other
                # unexpected errors are ignored to avoid crashing the app.
                pass

        # ------------------------------------------------------------------
        # 4. Key received – persist it and notify user
        # ------------------------------------------------------------------
        ExpectedParrotKeyHandler().store_ep_api_key(api_key)
        load_dotenv()

        st.success("API-key retrieved and stored. You are now logged-in! 🎉")

        return api_key

    def transfer_credits(
        self,
        credits_transferred: int,
        recipient_username: str,
        transfer_note: str = None,
    ) -> dict:
        """
        Transfer credits to another user.

        This method transfers a specified number of credits from the authenticated user's
        account to another user's account on the Expected Parrot platform.

        Parameters:
            credits_transferred (int): The number of credits to transfer to the recipient
            recipient_username (str): The username of the recipient
            transfer_note (str, optional): A personal note to include with the transfer

        Returns:
            dict: Information about the transfer transaction, including:
                - success: Whether the transaction was successful
                - transaction_id: A unique identifier for the transaction
                - remaining_credits: The number of credits remaining in the sender's account

        Raises:
            CoopServerResponseError: If there's an error communicating with the server
                or if the transfer criteria aren't met (e.g., insufficient credits)

        Example:
            >>> result = coop.transfer_credits(
            ...     credits_transferred=100,
            ...     recipient_username="friend_username",
            ...     transfer_note="Thanks for your help!"
            ... )
            >>> print(f"Transfer successful! You have {result['remaining_credits']} credits left.")
        """
        response = self._send_server_request(
            uri="api/users/gift",
            method="POST",
            payload={
                "credits_gifted": credits_transferred,
                "recipient_username": recipient_username,
                "gift_note": transfer_note,
            },
        )
        self._resolve_server_response(response)
        return response.json()

    def pay_for_service(
        self,
        credits_transferred: int,
        recipient_username: str,
        service_name: str,
    ) -> dict:
        """
        Pay for a service.

        This method transfers a specified number of credits from the authenticated user's
        account to another user's account on the Expected Parrot platform.

        Parameters:
            credits_transferred (int): The number of credits to transfer to the recipient
            recipient_username (str): The username of the recipient
            service_name (str): The name of the service to pay for

        Returns:
            dict: Information about the transfer transaction, including:
                - success: Whether the transaction was successful
                - transaction_id: A unique identifier for the transaction
                - remaining_credits: The number of credits remaining in the sender's account

        Raises:
            CoopServerResponseError: If there's an error communicating with the server
                or if the transfer criteria aren't met (e.g., insufficient credits)

        Example:
            >>> result = coop.pay_for_service(
            ...     credits_transferred=100,
            ...     service_name="service_name",
            ...     recipient_username="friend_username",
            ... )
            >>> print(f"Transfer successful! You have {result['remaining_credits']} credits left.")
        """
        response = self._send_server_request(
            uri="api/v0/users/pay-for-service",
            method="POST",
            payload={
                "cost_credits": credits_transferred,
                "service_name": service_name,
                "recipient_username": recipient_username,
            },
        )
        self._resolve_server_response(response)
        return response.json()

    def research_agent_get(
        self,
        endpoint: str,
        params: Optional[dict[str, Any]] = None,
        *,
        stream: bool = False,
    ) -> requests.Response:
        """GET a read-only Research Agent API resource using this Coop account.

        endpoint is relative to /api/macaw (for example,
        sessions or sessions/<uuid>/metadata).
        """
        if not self.has_api_key:
            raise ValueError("An Expected Parrot API key is required.")
        api_origin = self.api_url
        if "localhost:1234" in self.url:
            # Local Macaw routes are served through the nginx ingress, while
            # ordinary EDSL API calls go directly to the backend on :8000.
            api_origin = "http://localhost:1234"
        url = f"{api_origin}/api/macaw/{endpoint.lstrip('/')}"
        timeout = (10, 120) if stream else 60
        return requests.get(
            url, params=params, headers=self.headers, timeout=timeout, stream=stream
        )

    def get_balance(self) -> dict:
        """
        Get the current credit balance for the authenticated user.

        This method retrieves the user's current credit balance information from
        the Expected Parrot platform.

        Returns:
            dict: Information about the user's credit balance, including:
                - credits: The current number of credits in the user's account
                - usage_history: Recent credit usage if available

        Raises:
            CoopServerResponseError: If there's an error communicating with the server

        Example:
            >>> balance = coop.get_balance()
            >>> print(f"You have {balance['credits']} credits available.")
        """
        response = self._send_server_request(
            uri="api/v0/users/get-balance", method="GET"
        )
        self._resolve_server_response(response)
        return response.json()

    def get_low_balance_alert(self) -> dict:
        """
        Get the low-balance email setting for the authenticated user.

        Expected Parrot emails the account owner when their balance drops below
        the threshold.

        Returns:
            dict: The setting, including:
                - enabled: Whether the email is on
                - threshold_usd: The threshold in US dollars
                - threshold_credits: The threshold in credits
                - credits_per_usd: The current number of credits per US dollar

        Raises:
            CoopServerResponseError: If there's an error communicating with the server

        Example:
            >>> alert = coop.get_low_balance_alert()
            >>> print(f"Alert below ${alert['threshold_usd']}: {alert['enabled']}")
        """
        response = self._send_server_request(
            uri="api/v0/users/low-balance-alert", method="GET"
        )
        self._resolve_server_response(response)
        return response.json()

    def update_low_balance_alert(
        self,
        enabled: Optional[bool] = None,
        threshold_usd: Optional[float] = None,
    ) -> dict:
        """
        Turn the low-balance email on or off, or change its threshold.

        Args:
            enabled (bool, optional): True to turn the email on, False to turn it off
            threshold_usd (float, optional): The threshold in US dollars, from 1 to
                10,000 with at most two decimal places

        Returns:
            dict: The updated setting, in the same form as get_low_balance_alert()

        Raises:
            ValueError: If neither enabled nor threshold_usd is given
            CoopServerResponseError: If there's an error communicating with the server
                or the threshold is out of range

        Example:
            >>> coop.update_low_balance_alert(threshold_usd=25)
            >>> coop.update_low_balance_alert(enabled=False)
        """
        if enabled is None and threshold_usd is None:
            raise ValueError("Provide enabled, threshold_usd, or both.")
        payload = {}
        if enabled is not None:
            payload["enabled"] = enabled
        if threshold_usd is not None:
            payload["threshold_usd"] = threshold_usd
        response = self._send_server_request(
            uri="api/v0/users/low-balance-alert", method="PATCH", payload=payload
        )
        self._resolve_server_response(response)
        return response.json()

    def get_profile(self) -> dict:
        """
        Get the current user's profile information.

        This method retrieves the authenticated user's profile information from
        the Expected Parrot platform using their API key.

        Returns:
            dict: User profile information including:
                - username: The user's username
                - email: The user's email address

        Raises:
            CoopServerResponseError: If there's an error communicating with the server

        Example:
            >>> profile = coop.get_profile()
            >>> print(f"Welcome, {profile['username']}!")
        """
        response = self._send_server_request(uri="api/v0/users/profile", method="GET")
        self._resolve_server_response(response)
        return response.json()

    async def report_error(self, error: Exception) -> None:
        """
        Report an error for debugging purposes.

        This method provides a non-blocking way to report errors that occur during
        EDSL operations. It sends error reports to the server for monitoring and
        debugging purposes, while also printing to stderr for immediate feedback.
        If no API key is configured, returns immediately without contacting the server.

        Duplicate errors (same error type and message) are not reported if they
        occurred within the past minute to prevent spam.

        Parameters:
            error (Exception): The exception to report

        Example:
            >>> try:
            ...     # some operation that might fail
            ...     pass
            ... except Exception as e:
            ...     await coop.report_error(e)
        """
        if not self.has_api_key:
            return

        import sys
        import traceback
        import httpx
        import hashlib
        from datetime import datetime

        # Prepare error data for remote logging
        try:
            import time

            start_time = time.time()
            current_time = time.time()

            # Create a signature for this error to detect duplicates
            error_signature = hashlib.md5(
                f"{type(error).__name__}:{str(error)}".encode()
            ).hexdigest()
            # Check if we've reported this same error recently (within 1 minute)
            if error_signature in Coop._class_error_cache:
                last_reported = Coop._class_error_cache[error_signature]
                if current_time - last_reported < 60:  # 60 seconds = 1 minute
                    # Skip reporting this duplicate error
                    return

            # Clean up old entries from cache (older than 1 minute)
            Coop._class_error_cache = {
                sig: timestamp
                for sig, timestamp in Coop._class_error_cache.items()
                if current_time - timestamp < 60
            }

            # Mark this error as reported BEFORE attempting to send to prevent duplicates
            Coop._class_error_cache[error_signature] = current_time

            error_data = {
                "error_type": type(error).__name__,
                "error_message": str(error),
                "traceback": traceback.format_exc(),
                "timestamp": datetime.now().isoformat(),
            }

            # Send to remote logging endpoint asynchronously
            url = f"{self.api_url}/api/v0/user_service_error_logs"

            async with httpx.AsyncClient() as client:
                response = await client.post(
                    url, json=error_data, headers=self.headers, timeout=4.0
                )

                end_time = time.time()
                duration_ms = round((end_time - start_time) * 1000, 2)

                # if response.status_code == 200:
                #     print(f"Error report sent to server (took {duration_ms}ms)", file=sys.stderr)
                # else:
                #     print(f"Failed to send error report to server: {response.status_code} (took {duration_ms}ms)", file=sys.stderr)

        except Exception as send_error:
            # Don't let error reporting itself cause issues
            print(f"Failed to send error report: {str(send_error)}", file=sys.stderr)

    def login_gradio(self, timeout: int = 120, launch: bool = True, **launch_kwargs):
        """
        Start the EDSL auth token login flow inside a **Gradio** application.

        This helper mirrors the behaviour of :py:meth:`Coop.login_streamlit` but
        renders the login link and status updates inside a Gradio UI.  It will
        poll the Expected Parrot server for the API-key associated with a newly
        generated auth-token and, once received, store it via
        :pyclass:`~edsl.coop.ep_key_handling.ExpectedParrotKeyHandler` so
        subsequent sessions pick it up automatically.

        Parameters
        ----------
        timeout : int, default 120
            How many seconds to wait for the user to complete the login before
            giving up.
        launch : bool, default True
            If ``True`` the Gradio app is immediately launched with
            ``demo.launch(**launch_kwargs)``.  Set this to ``False`` if you want
            to embed the returned :class:`gradio.Blocks` object into an existing
            Gradio interface.
        **launch_kwargs
            Additional keyword-arguments forwarded to ``gr.Blocks.launch`` when
            *launch* is ``True``.

        Returns
        -------
        str | gradio.Blocks | None
            • If the API-key is retrieved within *timeout* seconds while the
              function is executing (e.g. when *launch* is ``False`` and the
              caller integrates the Blocks into another app) the key is
              returned.
            • If *launch* is ``True`` the method returns ``None`` after the
              Gradio app has been launched.
            • If *launch* is ``False`` the constructed ``gr.Blocks`` is
              returned so the caller can compose it further.
        """
        try:
            import gradio as gr
        except ModuleNotFoundError as exc:
            from ..utilities.optional_packages import missing_package

            raise missing_package("`login_gradio`", "gradio", exc) from exc

        import secrets
        from dotenv import load_dotenv
        from .ep_key_handling import ExpectedParrotKeyHandler

        # ------------------------------------------------------------------
        # 1. Prepare auth-token
        # ------------------------------------------------------------------
        edsl_auth_token = secrets.token_urlsafe(16)
        login_url = (
            f"{CONFIG.EXPECTED_PARROT_URL}/login?edsl_auth_token={edsl_auth_token}"
        )
        start_time = time.time()

        # ------------------------------------------------------------------
        # 2. Build Gradio interface
        # ------------------------------------------------------------------
        with gr.Blocks() as demo:
            gr.HTML(
                f'🔗 <b>Log in to Expected Parrot</b> → <a href="{login_url}" target="_blank">click here</a>'
            )
            status_md = gr.Markdown("Waiting for login…")
            refresh_btn = gr.Button(
                "I've logged in – click to continue", elem_id="refresh-btn"
            )
            key_state = gr.State(value=None)

            # --------------------------------------------------------------
            # Polling callback
            # --------------------------------------------------------------
            def _refresh(current_key):  # noqa: D401, pylint: disable=unused-argument
                """Poll server for API-key and update UI accordingly."""

                # Fallback helper to generate a `update` object for the refresh button
                def _button_update(**kwargs):
                    try:
                        return gr.Button.update(**kwargs)
                    except AttributeError:
                        return gr.update(**kwargs)

                api_key = self._get_api_key(edsl_auth_token)
                # Fall back to env var in case the key was obtained earlier in this session
                if not api_key:
                    api_key = os.environ.get("EXPECTED_PARROT_API_KEY")
                elapsed = time.time() - start_time
                remaining = max(0, int(timeout - elapsed))

                if api_key:
                    # Persist and expose the key
                    ExpectedParrotKeyHandler().store_ep_api_key(api_key)
                    load_dotenv()
                    success_msg = "API-key retrieved and stored 🎉"
                    return (
                        success_msg,
                        _button_update(interactive=False, visible=False),
                        api_key,
                    )

                if elapsed > timeout:
                    err_msg = (
                        "Timed-out waiting for login. Please refresh the page "
                        "or restart the app to try again."
                    )
                    return (
                        err_msg,
                        _button_update(),
                        None,
                    )

                info_msg = f"Waiting for login… ({remaining}s left)"
                return (
                    info_msg,
                    _button_update(),
                    None,
                )

            # Initial status check when the interface loads
            demo.load(
                fn=_refresh,
                inputs=key_state,
                outputs=[status_md, refresh_btn, key_state],
            )

        # ------------------------------------------------------------------
        # 3. Launch or return interface
        # ------------------------------------------------------------------
        if launch:
            demo.launch(**launch_kwargs)
            return None
        return demo


def main():
    """
    A simple example for the coop client
    """
    from uuid import uuid4
    from edsl import (
        Agent,
        AgentList,
        Cache,
        Notebook,
        QuestionFreeText,
        QuestionMultipleChoice,
        Results,
        Scenario,
        ScenarioList,
        Survey,
    )
    from ..coop import Coop
    from ..caching import CacheEntry
    from ..jobs import Jobs

    # init & basics
    API_KEY = "b"
    coop = Coop(api_key=API_KEY)
    coop
    coop.edsl_settings

    ##############
    # A. A simple example
    ##############
    # .. create and manipulate an object through the Coop client
    response = coop.create(QuestionMultipleChoice.example())
    coop.get(response.get("uuid"))
    coop.get(response.get("uuid"), expected_object_type="question")
    coop.get(response.get("url"))
    coop.create(QuestionMultipleChoice.example())
    coop.list("question")
    coop.patch(response.get("uuid"), visibility="private")
    coop.patch(response.get("uuid"), description="hey")
    coop.patch(response.get("uuid"), value=QuestionFreeText.example())
    # coop.patch(response.get("uuid"), value=Survey.example()) - should throw error
    coop.get(response.get("uuid"))
    coop.delete(response.get("uuid"))

    # .. create and manipulate an object through the class
    response = QuestionMultipleChoice.example().push()
    QuestionMultipleChoice.pull(response.get("uuid"))
    QuestionMultipleChoice.pull(response.get("url"))
    QuestionMultipleChoice.patch(response.get("uuid"), visibility="private")
    QuestionMultipleChoice.patch(response.get("uuid"), description="hey")
    QuestionMultipleChoice.patch(response.get("uuid"), value=QuestionFreeText.example())
    QuestionMultipleChoice.pull(response.get("uuid"))
    QuestionMultipleChoice.delete(response.get("uuid"))

    ##############
    # B. Examples with all objects
    ##############
    OBJECTS = [
        ("agent", Agent),
        ("agent_list", AgentList),
        ("cache", Cache),
        ("notebook", Notebook),
        ("question", QuestionMultipleChoice),
        ("results", Results),
        ("scenario", Scenario),
        ("scenario_list", ScenarioList),
        ("survey", Survey),
    ]
    for object_type, cls in OBJECTS:
        print(f"Testing {object_type} objects")
        # 1. Delete existing objects
        existing_objects = coop.list(object_type)
        for item in existing_objects:
            coop.delete(item.get("uuid"))
        # 2. Create new objects
        example = cls.example()
        response_1 = coop.create(example)
        response_2 = coop.create(cls.example(), visibility="private")
        response_3 = coop.create(cls.example(), visibility="public")
        response_4 = coop.create(
            cls.example(), visibility="unlisted", description="hey"
        )
        # 3. Retrieve all objects
        objects = coop.list(object_type)
        assert len(objects) == 4
        # 4. Try to retrieve an item that does not exist
        try:
            coop.get(uuid4())
        except Exception as e:
            print(e)
        # 5. Try to retrieve all test objects by their uuids
        for response in [response_1, response_2, response_3, response_4]:
            coop.get(response.get("uuid"))
        # 6. Change visibility of all objects
        for item in objects:
            coop.patch(item.get("uuid"), visibility="private")
        # 6. Change description of all objects
        for item in objects:
            coop.patch(item.get("uuid"), description="hey")
        # 7. Delete all objects
        for item in objects:
            coop.delete(item.get("uuid"))
        assert len(coop.list(object_type)) == 0

    ##############
    # C. Remote Cache
    ##############
    # clear
    coop.legacy_remote_cache_clear()
    assert coop.legacy_remote_cache_get() == []
    # create one remote cache entry
    cache_entry = CacheEntry.example()
    cache_entry.to_dict()
    # coop.remote_cache_create(cache_entry)
    # create many remote cache entries
    cache_entries = [CacheEntry.example(randomize=True) for _ in range(10)]
    # coop.remote_cache_create_many(cache_entries)
    # get all remote cache entries
    coop.legacy_remote_cache_get()
    coop.legacy_remote_cache_get(exclude_keys=[])
    coop.legacy_remote_cache_get(exclude_keys=["a"])
    exclude_keys = [cache_entry.key for cache_entry in cache_entries]
    coop.legacy_remote_cache_get(exclude_keys)
    # clear
    coop.legacy_remote_cache_clear()
    coop.legacy_remote_cache_get()

    ##############
    # D. Remote Inference
    ##############
    job = Jobs.example()
    coop.remote_inference_cost(job)
    job_coop_object = coop.remote_inference_create(job)
    job_coop_results = coop.new_remote_inference_get(job_coop_object.get("uuid"))
    coop.get(job_coop_results.get("results_uuid"))

    import streamlit as st
    from edsl.coop import Coop

    coop = Coop()  # no API-key required yet
    api_key = coop.login_streamlit()  # renders link + handles polling & storage

    if api_key:
        st.success("Ready to use EDSL with remote features!")
