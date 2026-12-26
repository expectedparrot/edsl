"""Authentication commands for the EDSL CLI."""

from __future__ import annotations

import contextlib
import io
import sys
import webbrowser

import click

from edsl.cli_shared import EXIT_AUTH, EXIT_REMOTE, error, output


CREDITS_URL = "https://www.expectedparrot.com/home/credits"


def register(app: click.Group, auth: click.Group) -> None:
    # ---------------------------------------------------------------------------
    # ep auth
    # ---------------------------------------------------------------------------

    @auth.command("login")
    @click.option("--api_key", default=None, help="Provide API key directly.")
    @click.option("--project", is_flag=True, help="Save to .env in the current directory instead of your user account.")
    def auth_login(api_key, project):
        """Sign in to Expected Parrot and save the API key.

        The key is saved for your user account and works in every directory.
        If the project's .env already has a key, that key is replaced instead.
        """
        from edsl.coop.ep_key_handling import ExpectedParrotKeyHandler

        handler = ExpectedParrotKeyHandler()

        def store(key):
            shell_key = handler.get_key_source() == ("environment", None)
            try:
                saved_to = handler.store_ep_api_key(key, project=project)
            except OSError as exc:
                error("KEY_NOT_SAVED", f"Could not save the API key: {exc}",
                      suggestion="Use --project to save it in this directory's .env.",
                      exit_code=EXIT_AUTH)
            warnings = []
            if shell_key and handler.get_key_source()[0] == "stored":
                warnings.append(
                    "Your shell sets EXPECTED_PARROT_API_KEY, which overrides the saved key. "
                    "Remove it from your shell to use the key you just saved."
                )
            output({"message": "API key stored successfully", "path": saved_to}, warnings=warnings)

        if api_key:
            store(api_key)
        else:
            # Browser-based flow
            import secrets
            from edsl.config import CONFIG

            edsl_auth_token = secrets.token_urlsafe(16)
            login_url = f"{CONFIG.EXPECTED_PARROT_URL}/login?edsl_auth_token={edsl_auth_token}"
            output({
                "action": "awaiting_login",
                "login_url": login_url,
            })

            # Poll for key
            try:
                from edsl.coop import Coop
                import webbrowser
                webbrowser.open(login_url)
                coop_client = Coop()
                api_key_result = coop_client._poll_for_api_key(edsl_auth_token)
                if api_key_result:
                    store(api_key_result)
                else:
                    error("AUTH_TIMEOUT", "Timed out waiting for login.",
                           suggestion="Try again or use --api_key to provide a key directly.",
                           exit_code=EXIT_AUTH)
            except Exception as e:
                error("AUTH_ERROR", str(e),
                       suggestion="Try again or use --api_key to provide a key directly.",
                       exit_code=EXIT_AUTH)


    @auth.command("logout")
    def auth_logout():
        """Forget the API key saved for your user account.

        Keys in .env files and the environment are left alone.
        """
        from edsl.config import CONFIG, account_key
        from edsl.coop.ep_key_handling import ExpectedParrotKeyHandler

        removed = account_key.delete(CONFIG.EXPECTED_PARROT_URL)
        source, key_path = ExpectedParrotKeyHandler().get_key_source()
        warnings = []
        if source != "none":
            where = key_path or "your shell's EXPECTED_PARROT_API_KEY"
            warnings.append(f"A key is still configured in {where}.")
        output({"removed": removed}, warnings=warnings)


    @auth.command("status")
    def auth_status():
        """Check whether an Expected Parrot key is configured and accepted.

        key_status is valid, rejected, missing, or unchecked. Unchecked means
        a key is configured but the server could not confirm it.
        api_key_source is stored for a key saved by signing in, and
        api_key_path names the file the key came from, if any.
        """
        from edsl.coop.ep_key_handling import ExpectedParrotKeyHandler

        source, key_path = ExpectedParrotKeyHandler().get_key_source()
        has_key = source != "none"
        data = {
            "authenticated": has_key,
            "api_key_source": source,
            "api_key_path": key_path,
            "key_status": "unchecked" if has_key else "missing",
        }

        if has_key:
            from edsl.coop import Coop
            from edsl.coop.exceptions import CoopServerResponseError

            data["username"] = None
            try:
                # Interactive clients answer a rejected key by waiting for a
                # browser login, whose link this command would not show.
                with contextlib.redirect_stdout(io.StringIO()):
                    profile = Coop(interactive=False).get_profile()
                data["username"] = profile.get("username")
                data["key_status"] = "valid"
            except CoopServerResponseError as exc:
                if exc.status_code == 401:
                    data["authenticated"] = False
                    data["key_status"] = "rejected"
            except Exception:
                # Offline work continues with a key that could not be checked.
                pass

        output(data)


    @auth.command("setup-git")
    @click.option("--hostname", default=None, help="Git host URL (default: Expected Parrot's git host).")
    @click.option("--unset", is_flag=True, default=False, help="Remove the credential helper instead.")
    def auth_setup_git(hostname, unset):
        """Let plain git use your Expected Parrot key for the git host, like 'gh auth setup-git'.

        Sets credential.<host>.helper in your global git config to
        'ep auth git-credential', after an empty entry that drops any helper
        set before it for that host.
        """
        import shlex
        import subprocess

        from edsl.base import git_package as gitpkg

        try:
            host = gitpkg.git_url_host(hostname) if hostname else gitpkg.coop_git_host()
            if host is None:
                error(
                    "SETUP_GIT_ERROR",
                    "Coop reported no git host.",
                    suggestion="Check your API key with 'ep auth status', or pass --hostname.",
                    exit_code=EXIT_REMOTE,
                )
            key = f"credential.{host}.helper"
            if unset:
                subprocess.run(["git", "config", "--global", "--unset-all", key], check=False)
                output({"host": host, "helper": None})
                return
            helper = f"!{shlex.quote(_ep_executable())} auth git-credential --hostname {host}"
            subprocess.run(["git", "config", "--global", "--replace-all", key, ""], check=True)
            subprocess.run(["git", "config", "--global", "--add", key, helper], check=True)
            output({"host": host, "helper": helper})
        except SystemExit:
            raise
        except Exception as e:
            error("SETUP_GIT_ERROR", str(e), suggestion="Check that git is installed.", exit_code=EXIT_REMOTE)


    @auth.command("git-credential", hidden=True)
    @click.argument("operation")
    @click.option("--hostname", default=None)
    def auth_git_credential(operation, hostname):
        """git credential helper: answers 'get' for the git host only."""
        if operation != "get" or not hostname:
            return
        from edsl.base import git_package as gitpkg

        host = gitpkg.git_url_host(hostname)
        request = dict(
            line.split("=", 1) for line in sys.stdin.read().splitlines() if "=" in line
        )
        if f"{request.get('protocol')}://{request.get('host')}" != host:
            return
        from edsl.coop import Coop

        coop_client = Coop()
        if not coop_client.api_key:
            return
        # git reads this helper's stdout as the credential, so Coop's notices go
        # to stderr, and an invalid key fails here instead of starting a login.
        try:
            with contextlib.redirect_stdout(sys.stderr):
                response = coop_client._send_server_request(
                    uri="api/v0/users/profile", method="GET"
                )
                coop_client._resolve_server_response(response, check_api_key=False)
            username = response.json().get("username")
        except Exception:
            username = None
        # The git host requires a Basic username to be the key owner's; without
        # a username on the account, the key goes alone.
        if username:
            sys.stdout.write(f"username={username}\npassword={coop_client.api_key}\n")
        else:
            sys.stdout.write(f"username={coop_client.api_key}\npassword=\n")


    @auth.command("balance")
    def auth_balance():
        """Get the authenticated Expected Parrot credit balance."""
        output(_get_expected_parrot_balance())


    @app.group("balance", invoke_without_command=True)
    @click.pass_context
    def balance(ctx):
        """Get the authenticated Expected Parrot credit balance.

        \b
        Examples:
          ep balance
          ep balance alert
          ep balance alert --threshold 25
          ep balance alert --off
        """
        if ctx.invoked_subcommand is None:
            output(_get_expected_parrot_balance())

    @balance.command("alert")
    @click.option(
        "--on/--off",
        "enabled",
        default=None,
        help="Turn the low-balance email on or off.",
    )
    @click.option(
        "--threshold",
        "threshold_usd",
        type=float,
        default=None,
        help="Email when the balance drops below this many US dollars (1 to 10,000).",
    )
    def balance_alert(enabled, threshold_usd):
        """Show or change the low-balance email.

        With no options, shows the current setting.

        \b
        Examples:
          ep balance alert
          ep balance alert --threshold 25
          ep balance alert --on --threshold 50
          ep balance alert --off
        """
        if enabled is None and threshold_usd is None:
            output(
                _call_expected_parrot(
                    lambda coop: coop.get_low_balance_alert(), "BALANCE_ALERT_ERROR"
                )
            )
        else:
            output(
                _call_expected_parrot(
                    lambda coop: coop.update_low_balance_alert(
                        enabled=enabled, threshold_usd=threshold_usd
                    ),
                    "BALANCE_ALERT_ERROR",
                )
            )

    @app.command("credits")
    @click.option("--browser/--no-browser", default=True, help="Open the credits page in a browser.")
    def credits(browser):
        """Open the Expected Parrot credits page.

        \b
        Examples:
          ep credits
          ep credits --no-browser
        """
        opened = False
        if browser:
            try:
                opened = bool(webbrowser.open(CREDITS_URL))
            except Exception as e:
                error(
                    "BROWSER_ERROR",
                    f"Failed to open browser: {e}",
                    suggestion=f"Open this URL manually: {CREDITS_URL}",
                    exit_code=EXIT_REMOTE,
                )
        output({"credits_url": CREDITS_URL, "opened": opened})


    def _ep_executable() -> str:
        """This ep, by absolute path, so git finds it without the venv on PATH."""
        import shutil
        from pathlib import Path

        running = Path(sys.argv[0])
        if running.name in ("ep", "edsl") and running.exists():
            return str(running.resolve())
        return shutil.which("ep") or "ep"


    def _get_expected_parrot_balance() -> dict:
        """Return Expected Parrot balance data using the configured API key."""
        balance_info = _call_expected_parrot(
            lambda coop: coop.get_balance(), "BALANCE_ERROR"
        )
        if hasattr(balance_info, "items"):
            return dict(balance_info)
        return {"balance": balance_info}


    def _call_expected_parrot(call, error_code: str):
        """Return ``call(coop)`` for a Coop using the configured API key."""
        from edsl.coop.ep_key_handling import ExpectedParrotKeyHandler

        api_key = ExpectedParrotKeyHandler().get_ep_api_key()
        if not api_key:
            error(
                "AUTH_REQUIRED",
                "No Expected Parrot API key is configured.",
                suggestion="Run 'ep auth login --api_key <key>' or set EXPECTED_PARROT_API_KEY.",
                exit_code=EXIT_AUTH,
            )

        try:
            from edsl.coop import Coop

            import io

            old_stdout = sys.stdout
            sys.stdout = io.StringIO()
            try:
                return call(Coop(api_key=api_key))
            finally:
                sys.stdout = old_stdout
        except SystemExit:
            raise
        except Exception as e:
            error(
                error_code,
                str(e),
                suggestion="Check your Expected Parrot API key and network connection.",
                exit_code=EXIT_REMOTE,
            )
