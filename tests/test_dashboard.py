"""Headless browser checks with a local bridge double; no AstrBot server needed."""
import os
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def page():
    with sync_playwright() as playwright:
        edge = Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Microsoft/Edge/Application/msedge.exe"
        browser = playwright.chromium.launch(**({"executable_path": str(edge)} if edge.exists() else {}))
        page = browser.new_page(viewport={"width": 1200, "height": 950})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("http://token-controller.test/**", lambda route: route.fulfill(
            content_type="application/javascript" if "bridge-sdk" in route.request.url else "text/html",
            body="" if "bridge-sdk" in route.request.url else (ROOT / "pages/dashboard/index.html").read_text(encoding="utf-8"),
        ))
        page.add_init_script("""
          window.savedPosts = [];
          window.memberSettings = {
            group_id: '100', daily_token_limit: 10000,
            global_daily_token_limit_display: '10 K', global_user_daily_token_limit: 100,
            user_policy: {whitelist_enabled: false, blacklist: [], whitelist: [], limits: {}}
          };
          window.AstrBotPluginPage = {
            ready: async () => {},
            apiGet: async (endpoint, params) => {
              if (endpoint === 'config') return {config: {}, schema: {}};
              if (endpoint === 'providers') return {providers: []};
              if (endpoint === 'usage') return {enabled: true, groups: [{
                group_id: '100', primary_limit_tokens: 10000, global_limit_tokens: 10000,
                used_tokens: 100, used_display: '100', primary_limit_display: '10 K'
              }]};
              if (endpoint === 'group-settings') {
                if (window.failSettingsLoad) throw new Error('加载失败');
                return structuredClone(window.memberSettings);
              }
              throw new Error('Unexpected GET ' + endpoint);
            },
            apiPost: async (endpoint, payload) => {
              window.savedPosts.push({endpoint, payload: structuredClone(payload)});
              Object.assign(window.memberSettings, structuredClone(payload));
              return structuredClone(window.memberSettings);
            }
          };
        """)
        page.goto("http://token-controller.test/")
        expect(page.locator(".usage-row")).to_have_count(1)
        yield page
        assert not errors, errors
        browser.close()


def open_settings(page):
    page.get_by_role("button", name="配置 100 的每日用量上限").click()
    expect(page.locator("#memberBlacklist")).to_be_enabled()


def test_edit_save_reopen_remove_and_cancel(page):
    open_settings(page)
    page.locator("#memberBlacklist").fill("11，22\n11")
    page.locator("#memberWhitelistEnabled").check()
    expect(page.locator("#memberWhitelistWarning")).to_contain_text("所有成员")
    page.locator("#memberWhitelist").fill("33 44")
    expect(page.locator("#memberWhitelistWarning")).to_be_empty()
    page.locator("#addMemberLimitBtn").click()
    page.locator(".member-id").fill("33")
    page.locator(".member-quota").fill("2000")
    page.locator("#addMemberLimitBtn").click()
    page.locator(".member-id").nth(1).fill("44")
    page.locator(".member-quota").nth(1).fill("-1")
    page.locator("#saveGroupSettingsBtn").click()
    expect(page.locator("#groupSettingsOverlay")).not_to_have_class("overlay compact open")
    payload = page.evaluate("savedPosts[0].payload")
    assert payload == {"group_id": "100", "user_policy": {
        "whitelist_enabled": True, "blacklist": ["11", "22"], "whitelist": ["33", "44"],
        "limits": {"33": 2000, "44": -1}}}
    open_settings(page)
    expect(page.locator(".member-quota").nth(1)).to_have_value("-1")
    page.locator(".member-limit-row").first.get_by_role("button", name="删除").click()
    page.locator("#saveGroupSettingsBtn").click()
    assert page.evaluate("memberSettings.user_policy.limits") == {"44": -1}
    open_settings(page)
    page.locator("#memberBlacklist").fill("999")
    page.locator("#cancelGroupSettingsBtn").click()
    open_settings(page)
    expect(page.locator("#memberBlacklist")).to_have_value("11\n22")


def test_validation_and_loading_failure_do_not_save(page):
    open_settings(page)
    page.locator("#addMemberLimitBtn").click()
    page.locator(".member-id").fill("11")
    page.locator(".member-quota").fill("-2")
    page.locator("#saveGroupSettingsBtn").click()
    expect(page.locator("#groupSettingsToast")).to_contain_text("非负安全整数")
    assert page.evaluate("savedPosts.length") == 0
    page.locator(".member-quota").fill("10")
    page.locator("#addMemberLimitBtn").click()
    page.locator(".member-id").nth(1).fill("11")
    page.locator(".member-quota").nth(1).fill("20")
    page.locator("#saveGroupSettingsBtn").click()
    expect(page.locator("#groupSettingsToast")).to_contain_text("重复")
    page.locator("#cancelGroupSettingsBtn").click()
    page.evaluate("window.failSettingsLoad = true")
    page.get_by_role("button", name="配置 100 的每日用量上限").click()
    expect(page.locator("#groupSettingsToast")).to_contain_text("加载失败")
    expect(page.locator("#saveGroupSettingsBtn")).to_be_disabled()
    expect(page.locator("#memberBlacklist")).to_be_disabled()
    assert page.evaluate("savedPosts.length") == 0


def test_mobile_layout_and_screenshot(page):
    page.set_viewport_size({"width": 390, "height": 844})
    open_settings(page)
    page.locator("#addMemberLimitBtn").click()
    page.locator(".member-id").fill("123456789")
    page.locator(".member-quota").fill("50000")
    page.locator("#memberPolicyFields").scroll_into_view_if_needed()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert page.locator("#memberPolicyFields").evaluate("el => el.scrollWidth <= el.clientWidth")
    output = ROOT / "test-results"
    output.mkdir(exist_ok=True)
    page.screenshot(path=str(output / "member-policy-mobile.png"), full_page=True)
    page.set_viewport_size({"width": 1200, "height": 1100})
    page.screenshot(path=str(output / "member-policy-desktop.png"), full_page=True)
