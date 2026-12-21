"""Browser regressions for the hosted interview. All network requests are intercepted."""

import base64
import hashlib
import os
import re

import pytest

from edsl.surveys.voice_outbound import interview_headers, interview_page


@pytest.fixture
def landing():
    channel = os.getenv("EDSL_OFFLINE_BROWSER")
    if not channel:
        pytest.skip("Set EDSL_OFFLINE_BROWSER=chrome to run the installed browser.")
    playwright = pytest.importorskip("playwright.sync_api")
    actions = []
    url = "https://test.invalid/api/v0/humanize-voice/v1/interview"
    token = "a" * 32 + "." + "b" * 32 + "." + "c" * 64
    sdk = """
    window.ElevenLabsClient = {Conversation:{startSession:async args=>{
      await navigator.mediaDevices.getUserMedia({audio:true});
      window.invitation=args.dynamicVariables.edsl_invitation;
      args.onConnect();
      return {endSession:async()=>{}};
    }}};
    """
    integrity = base64.b64encode(hashlib.sha384(sdk.encode()).digest()).decode()
    html = re.sub(
        r'sdk.integrity="[^"]+"',
        f'sdk.integrity="sha384-{integrity}"',
        interview_page(),
    )

    def respond(route):
        request = route.request
        if request.url == url:
            route.fulfill(
                content_type="text/html", headers=interview_headers(html), body=html
            )
        elif request.url.startswith("https://cdn.jsdelivr.net/npm/@elevenlabs/client@"):
            route.fulfill(
                content_type="application/javascript",
                headers={"Access-Control-Allow-Origin": "*"},
                body=sdk,
            )
        elif request.url.startswith(url + "/") and request.method == "POST":
            actions.append((request.url.split("/")[-1], request.post_data_json))
            route.fulfill(
                json={
                    "session": "wss://api.elevenlabs.io/test",
                    "invite": "d" * 64,
                    "challenge": "test",
                    "accepted": True,
                }
            )
        else:
            route.abort()

    with playwright.sync_playwright() as p, p.chromium.launch(
        channel=channel
    ) as browser:
        page = browser.new_page()
        page.set_default_timeout(3500)
        page.route("**/*", respond)
        page.add_init_script(
            """
            navigator.mediaDevices.getUserMedia=async()=>{
              if(!window.allowMic)throw new DOMException("denied","NotAllowedError");
              return {getTracks:()=>[{stop:()=>window.released=true}]};
            };
        """
        )
        page.goto(url + "#collector=" + token + "&record_days=7&callback=1")
        page.wait_for_function("!document.querySelector('#start').disabled")
        assert not actions and "#" not in page.url
        yield page, actions


def test_mic_denial_does_not_redeem_invitation(landing):
    page, actions = landing
    page.locator("#start").click()
    page.get_by_text("Microphone unavailable").wait_for()
    assert not actions
    assert "7 days" in page.locator("#copy").inner_text()
    page.evaluate("window.allowMic=true")
    page.locator("#start").click()
    page.get_by_text("Connected", exact=True).wait_for()
    assert page.evaluate("window.released && window.invitation") == "d" * 64
    assert [name for name, _ in actions] == ["start"]
    assert actions[0][1]["consent"] is True


def test_sms_and_callback_are_separate_actions(landing):
    page, actions = landing
    page.locator("#alternate").click()
    page.locator("#number").fill("+12025550101")
    page.locator("#request").click()
    page.locator("#code").fill("123456")
    assert [name for name, _ in actions] == ["verify"]
    assert actions[0][1]["consent"] is False
    page.locator("#permission").check()
    page.locator("#changeNumber").click()
    page.locator("#number").fill("+12025550102")
    page.locator("#request").click()
    page.locator("#code").wait_for()
    assert not page.locator("#permission").is_checked()
    assert not page.locator("#code").input_value()
    page.locator("#code").fill("123456")
    page.locator("#request").click()
    assert [name for name, _ in actions] == ["verify", "verify"]
    page.locator("#permission").check()
    page.locator("#request").click()
    page.get_by_text("Calling you now").wait_for()
    assert [name for name, _ in actions] == ["verify", "verify", "callback"]
    assert actions[-1][1]["destination"] == "+12025550102"
    assert actions[-1][1]["permission"] and actions[-1][1]["consent"]
