"""Exercise the wheel's UI with only the bundled example and a temporary working directory."""

import re
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from tempfile import TemporaryDirectory
from urllib.request import urlopen

import yaml
from playwright.sync_api import expect, sync_playwright


@contextmanager
def open_app(directory, playwright, *command):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    server = subprocess.Popen(["voicekit", *command, "--port", str(port)], cwd=directory)
    try:
        for _ in range(100):
            try:
                with urlopen(base, timeout=1):
                    break
            except OSError:
                time.sleep(0.1)
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.goto(base)
        try:
            yield page
        finally:
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)


with TemporaryDirectory() as directory, sync_playwright() as playwright:
    subprocess.run(["voicekit", "init"], cwd=directory, check=True)
    with open_app(directory, playwright, "serve") as page:
        page.locator("#run").click()
        expect(page.locator("#inspector")).to_contain_text("Regression compared with local")
        expect(page.locator("#inspector")).to_contain_text("Monday at 2 PM")
        page.locator("#failures").click()
        expect(page.locator("#cases tr")).to_have_count(1)
        page.locator("#edit").click()
        with page.expect_download() as download:
            page.locator("#draft .primary").click()
        assert download.value.suggested_filename == "change-of-mind.yaml"
        page.locator("#new").click()
        page.locator("#name").fill("Welcome")
        page.locator("#caller").fill("Ask about returns.")
        page.locator("#expect").fill("Explains the policy.")
        page.locator("#context summary").click()
        page.locator("#promptFile").fill("prompts/returns.txt")
        page.locator("#variables").fill('{"locale":"en"}')
        expect(page.locator("#greeting")).to_be_hidden()
        page.locator("#overrideGreeting").check()
        page.locator("#greeting").fill("Welcome!")
        with page.expect_download() as scenario:
            page.locator("#draft .primary").click()
        data = yaml.safe_load(scenario.value.path().read_text(encoding="utf-8"))
        assert data["prompt"] == "prompts/returns.txt"
        assert data["first_message"] == "Welcome!"
        assert data["dynamic_variables"] == {"locale": "en"}
        page.locator("#manage").click()
        page.locator("#profile").select_option("")
        page.locator("#envName").fill("preview")
        page.locator("#provider").select_option("elevenlabs")
        expect(page.locator("#environmentHint")).to_be_visible()
        page.locator("#options").fill('{"environment":"stage","first_message":"Hello"}')
        with page.expect_download() as profile:
            page.locator("#profiles .primary").click()
        config = yaml.safe_load(profile.value.path().read_text(encoding="utf-8"))
        assert config["environments"]["preview"]["environment"] == "stage"
        assert config["environments"]["preview"]["first_message"] == "Hello"
        page.reload()
        page.locator("#history").select_option("0")
        expect(page.locator("#inspector")).to_contain_text("Summary only")


with TemporaryDirectory() as directory, sync_playwright() as playwright:
    with open_app(directory, playwright, "projects", directory) as page:
        page.locator("#getStarted").click()
        page.locator("#createName").fill("Support")
        page.locator("#createSubmit").click()
        expect(page.locator("#welcomeTitle")).to_have_text("Support")
        page.locator("#getStarted").click()
        page.locator("#createName").fill("Inbound")
        page.locator("#createSubmit").click()
        expect(page.locator("#runnerTitle")).to_have_text("Inbound")
        expect(page.locator("#run")).to_be_disabled()
        page.locator("#new").click()
        page.locator("#name").fill("Opening greeting")
        page.locator("#caller").fill("Ask about opening hours.")
        page.locator("#expect").fill("Explains when support is available.")
        page.locator("#draft .primary").click()
        expect(page.locator("#cases")).to_contain_text("Opening greeting")
        page.locator("#manage").click()
        expect(page.locator("#options")).to_have_value(re.compile("VOICEKIT_SUPPORT_INBOUND_AGENT_ID"))
        page.locator("#envName").fill("preview")
        page.locator("#profiles .primary").click()
        expect(page.locator("#targets")).to_contain_text("preview")
        page.locator("#tree button").click()
        page.locator("#createName").fill("Offline demo")
        page.locator("#agentProvider").select_option("replay")
        page.locator("#createSubmit").click()
        expect(page.locator("#runnerTitle")).to_have_text("Offline demo")
        page.set_viewport_size({"width": 1440, "height": 1000})
        page.locator("#run").click()
        expect(page.locator("#inspector")).to_contain_text("Regression compared with local")
        expect(page.locator(".line.violation")).to_have_count(1)
        expect(page.locator(".line.violation code")).to_contain_text("book(")
        expect(page.locator("#totals .outcomes span")).to_have_count(12)
        expect(page.locator("#totals .outcomes .failed")).to_have_count(1)
        if "--screenshot" in sys.argv:
            page.screenshot(path="docs/voicekit.png", full_page=True, animations="disabled")
        page.set_viewport_size({"width": 390, "height": 844})
        expect(page.locator("#navigation")).to_be_hidden()
        page.locator("#switcher").click()
        expect(page.locator("#navigation")).to_be_visible()
        page.keyboard.press("Escape")
        expect(page.locator("#switcher")).to_be_focused()
        page.locator("#switcher").click()
        page.locator("#tree a").filter(has_text="Inbound").click()
        expect(page.locator("#cases tr")).to_have_count(1)
        expect(page.locator("#history")).to_be_hidden()
        expect(page.locator("#targets")).to_contain_text("preview")
        expect(page.locator("#navigation")).to_be_hidden()
        expect(page.locator("#notice")).to_contain_text("voicekit projects --live")
        expect(page.locator("#new")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")

        # Import reviewed files into the selected agent and export one local edit for a pull request.
        def upload(filename, name):
            content = yaml.safe_dump({"name": name, "behavior": "Say hello", "expectations": ["Offers help"]})
            return {"name": filename, "mimeType": "application/yaml", "buffer": content.encode()}

        page.get_by_role("button", name="Import scenarios").click()
        picker = page.locator("#scenarioFiles")
        picker.set_input_files(upload("bad name.yaml", "Invalid"))
        expect(page.locator("#importError")).to_contain_text("Invalid filename")
        expect(page.locator("#applyImport")).to_be_disabled()
        files = [upload("greeting.yaml", "Greet caller"), upload("hours.yaml", "Office hours")]
        picker.set_input_files(files)
        expect(page.locator("#applyImport")).to_have_text("Import 2 scenarios")
        page.locator("#applyImport").click()
        expect(page.locator("#cases tr")).to_have_count(3)
        page.locator("#import").click()
        picker.set_input_files(files)
        expect(page.locator("#importStatus")).to_have_text("All scenarios are up to date")
        expect(page.locator("#applyImport")).to_be_disabled()
        picker.set_input_files(upload("greeting.yaml", "Welcome the caller"))
        replace = page.get_by_role("checkbox", name="Replace greeting")
        expect(replace).not_to_be_checked()
        expect(page.locator("#applyImport")).to_be_disabled()
        replace.check()
        page.locator("#applyImport").click()
        expect(page.locator("#inspector")).to_contain_text("Welcome the caller")
        with page.expect_download() as exported:
            page.get_by_role("button", name="Download scenario YAML").click()
        assert exported.value.suggested_filename == "greeting.yaml"
        assert yaml.safe_load(exported.value.path().read_text())["name"] == "Welcome the caller"
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
