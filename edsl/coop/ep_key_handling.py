import os
from pathlib import Path
from typing import Optional

from ..config import CONFIG, account_key


class ExpectedParrotKeyHandler:
    """
    Manages Expected Parrot API keys for user authentication.

    A key comes from the first of these that has one:

    1. the project's .env file
    2. the EXPECTED_PARROT_API_KEY environment variable
    3. the key saved for this user account by signing in

    Config loads all three into the environment at startup.
    """

    def get_ep_api_key(self, url: Optional[str] = None) -> Optional[str]:
        """
        Retrieve the Expected Parrot API key.

        Parameters:
            url (str): The site the key is for. A saved key is only returned
                for the site it was saved for.

        Returns:
            str: The Expected Parrot API key, or None if not found.
        """
        api_key = os.getenv(account_key.KEY_VAR)
        if url and (not api_key or account_key.in_use()):
            return account_key.load(url)
        return api_key

    def get_key_source(self) -> tuple[str, Optional[str]]:
        """Return "environment", "stored" or "none", and the file holding the key, if any."""
        api_key = os.getenv(account_key.KEY_VAR)
        if not api_key:
            return "none", None
        env_file = self._env_file_with_key()
        if env_file and self._key_in(env_file) == api_key:
            return "environment", str(env_file)
        if account_key.in_use():
            return "stored", str(account_key.path())
        return "environment", None

    def store_ep_api_key(self, api_key: str, project: bool = False) -> str:
        """
        Save the API key for this user account and use it in the current process.

        A .env file that already has a key would override the saved one, so in
        that case the key in the .env file is replaced instead.

        Parameters:
            api_key (str): The API key to store.
            project (bool): Save to .env in the current directory instead.

        Returns:
            str: The path of the file the key was saved to.
        """
        from ..utilities.utilities import write_api_key_to_env

        env_file = Path(".env") if project else self._env_file_with_key()
        if env_file:
            saved_to = write_api_key_to_env(api_key, str(env_file))
            os.environ[account_key.KEY_VAR] = api_key
            return saved_to
        return str(account_key.save(CONFIG.EXPECTED_PARROT_URL, api_key))

    def delete_ep_api_key(self) -> None:
        """Remove the API key from the current process environment."""
        os.environ.pop(account_key.KEY_VAR, None)

    @staticmethod
    def _key_in(env_file: Path) -> Optional[str]:
        from dotenv import dotenv_values

        return dotenv_values(env_file).get(account_key.KEY_VAR)

    def _env_file_with_key(self) -> Optional[Path]:
        from dotenv import find_dotenv

        found = find_dotenv(usecwd=True)
        return Path(found) if found and self._key_in(Path(found)) else None
