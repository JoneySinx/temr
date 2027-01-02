"""Optional UI tests with Playwright and Chromium installed."""
import os
from pathlib import Path
import runpy
import unittest

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


class PlayerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if sync_playwright is None:
            raise unittest.SkipTest("requires Playwright and Chromium")
        driver = sync_playwright().start()
        cls.addClassCleanup(driver.stop)
        cls.browser = driver.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        cls.addClassCleanup(cls.browser.close)
        assets = Path(__file__).resolve().parents[1] / "web" / "player_assets.py"
        cls.ui = runpy.run_path(str(assets))["PLAYER_UI"]

    def setUp(self):
        page = self.browser.new_page(reduced_motion="no-preference")
        self.addCleanup(page.close)
        page.clock.install()
        page.set_content("<!doctype html>" + self.ui)
        page.evaluate("""() => {
            document.getElementById('inlinePlayer').hidden = false;
            window.plays = 0;
            document.getElementById('inlinePlayerVideo').play = async () => { window.plays++; };
        }""")
        self.page = page

    def test_close_cancels_single_tap_during_exit(self):
        self.page.evaluate("""() => {
            document.querySelector('.ip-side').dispatchEvent(new MouseEvent('click', {detail: 1}));
            document.querySelector('.inline-player-close').click();
        }""")
        self.page.clock.run_for(700)  # Also exercise the fallback when CSS events are delayed.
        self.assertEqual(self.page.evaluate("window.plays"), 0)
        self.assertTrue(self.page.locator("#inlinePlayer").is_hidden())

    def test_single_tap_still_plays(self):
        self.page.locator(".ip-side").first.dispatch_event("click", {"detail": 1})
        self.page.clock.run_for(350)
        self.assertEqual(self.page.evaluate("window.plays"), 1)

    def test_current_episode_and_quality_selection(self):
        picked = self.page.evaluate("""() => {
            const items = [{file_id: 'a', label: '720p'}, {file_id: 'b', label: '1080p'}];
            inlinePlayerFileId = 'a';
            const ids = [];
            switchInlinePlayer = id => ids.push(id);
            inlinePlayerRenderSwitches({group: {type: 'quality'}, items});
            document.querySelectorAll('.inline-player-chip')[1].click();
            inlinePlayerRenderSwitches({group: {type: 'series'}, episodes: [
                {key: 'e1', label: 'One', items},
                {key: 'e2', label: 'Two', items: [{file_id: 'c', label: '720p'}]}
            ]});
            document.querySelector('.inline-player-next').click();
            return ids;
        }""")
        self.assertEqual(picked, ["b", "c"])
