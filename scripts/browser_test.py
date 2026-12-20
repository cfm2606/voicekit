"""Exercise the wheel's UI with only the bundled example and a temporary working directory."""

import socket
import subprocess
import time
from tempfile import TemporaryDirectory
from urllib.request import urlopen

import yaml
from playwright.sync_api import expect, sync_playwright

with TemporaryDirectory() as directory, sync_playwright() as playwright:
    subprocess.run(["voicekit", "init"], cwd=directory, check=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    server = subprocess.Popen(["voicekit", "serve", "--port", str(port)], cwd=directory)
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
        browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)
