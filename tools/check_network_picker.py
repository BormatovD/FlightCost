"""Run with python -m tools.check_network_picker against the local demo database."""
import json
import re
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from flightcostapp.probe import probe_url

BASE = "http://127.0.0.1:8777"


def check_layout(page, *, complete=False):
    """Check actual card bounds. Document width alone misses overlapping grid cells."""
    layout = page.locator(".np-grid").evaluate("""grid => {
        const bounds = node => {
            const {left, right, top, bottom, width} = node.getBoundingClientRect();
            return {left, right, top, bottom, width};
        };
        const items = Object.fromEntries(["settings", "lines", "result", "compare"].map(key =>
            [key, grid.querySelector(".np-" + key)]).filter(([, el]) => el)
            .map(([key, el]) => [key, bounds(el)]));
        return {items, grid: bounds(grid), narrow: innerWidth <= 900,
                type: grid.classList.contains("np-type")};
    }""")
    cards = layout["items"]
    assert {"settings", "result"} <= cards.keys(), layout
    if complete:
        assert "lines" in cards and "compare" in cards, layout
    for card in cards.values():
        assert card["width"] >= 250 and card["left"] >= layout["grid"]["left"] - 1, layout
        assert card["right"] <= layout["grid"]["right"] + 1, layout
    if layout["narrow"]:
        rest = ["compare", "lines"] if layout["type"] else ["lines", "compare"]
        ordered = [cards[k] for k in ["settings", "result", *rest] if k in cards]
        assert all(a["bottom"] < b["top"] for a, b in zip(ordered, ordered[1:])), layout
    else:
        assert cards["settings"]["right"] < cards["result"]["left"], layout
        for top, below in [("settings", "lines"), ("result", "compare")]:
            if below in cards:
                assert cards[top]["bottom"] < cards[below]["top"], layout
                assert abs(cards[top]["left"] - cards[below]["left"]) < 1, layout
                assert abs(cards[top]["width"] - cards[below]["width"]) < 1, layout


def check(browser, mobile):
    context = browser.new_context(
        viewport={"width": 390, "height": 844} if mobile else {"width": 1240, "height": 880},
        is_mobile=mobile, has_touch=mobile, device_scale_factor=2 if mobile else 1,
    )

    def route_local(route):
        url = route.request.url
        if urlsplit(url).netloc == urlsplit(BASE).netloc:
            route.continue_(url=probe_url(url))
        else:
            route.abort()

    context.route("**/*", route_local)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    find = page.locator

    def click(selector):
        item = find(selector)
        item.tap() if mobile else item.click()

    def airport(icao):
        find("#gwrap").scroll_into_view_if_needed()
        click(f'#globe [data-apt="{icao}"]')

    def check_arc(text):
        find("#gwrap").evaluate("el => el.scrollIntoView({block:'center'})")
        # A scroll dismisses the card, so wait for the viewport to settle first.
        page.evaluate("() => new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(()=>ok())))")
        x, y = find("#globe .arc.net").first.evaluate("""line => {
            const pt = line.getPointAtLength(line.getTotalLength()/2).matrixTransform(line.getScreenCTM());
            return [pt.x,pt.y];
        }""")
        page.touchscreen.tap(x, y) if mobile else page.mouse.click(x, y)
        expect(find("#net-line-card")).to_be_visible()
        expect(find("#net-line-card")).to_contain_text(text)
        click("#net-line-card button")

    try:
        page.goto(probe_url(BASE + "/ru/calc?mode=net&pick=base"))
        find("#np-base").wait_for()
        check_layout(page)
        expect(find("#np select,#np datalist")).to_have_count(0)
        # Inspect the actual request. A neutral search must drop the FRA example's
        # lease, layout, fare overrides and conversion even if the labels look right.
        def capture_inputs():
            captured = []
            def capture(route):
                captured.append(route.request.post_data_json)
                route.fulfill(json={"cancelled": True})
            pattern = "**/api/netpick*"
            page.route(pattern, capture)
            try:
                click("#np [data-np=start]")
                expect(find("#np .np-result")).to_contain_text("Расчёт отменён")
            finally:
                page.unroute(pattern, capture)
            assert len(captured) == 1
            body = captured[0]
            return body, json.loads(body["config"])

        expect(find('[data-conv="auto"]')).to_have_attribute("aria-pressed", "true")
        body, config = capture_inputs()
        assert config["conv"] is None and config["mult"] == 1
        assert body["airports"] == "FRA" and body["operator"] == "*"
        assert not {"lease", "seats", "maint_fh", "maint_fc", "fares", "market", "set"}.intersection(body)
        click('[data-conv="custom"]')
        find('[data-key="conv"]').fill("1.1")
        find('[data-key="conv"]').press("Tab")
        click("#np details[data-section=setup] summary")
        click('[data-key="editorInputs"]')
        expect(find('[data-conv="fixed"]')).to_have_attribute("aria-pressed", "true")
        body, config = capture_inputs()
        assert body["seats"] == "180" and body["lease"] == "250000" and "fares" in body
        assert config["conv"] == 1.25
        click('[data-key="editorInputs"]')
        expect(find('[data-key="conv"]')).to_have_value("1.1")
        click("#np details[data-section=setup] summary")
        click('[data-conv="auto"]')
        find("#np-base").fill("FRA")
        find("#np-base").press("Enter")
        expect(find("#np-map b")).to_contain_text("FRA")
        find("#np-base").fill("ist")
        expect(find("#np-base-hits [data-key=IST] mark").first).to_have_text("IST")
        expect(find("#np-base-hits [data-key=IST]")).to_contain_text("Istanbul")
        find("#np-base").press("ArrowDown")
        find("#np-base").press("Enter")
        expect(find("#np-map b")).to_contain_text("IST")
        click("[data-evidence=observed]")
        airport("EDDM")
        expect(find("#np-map b")).to_contain_text("MUC")
        click("[data-mode-pick=fleet]")
        find("#np-ac").fill("737")
        click("#np-ac-hits [data-ac=B738]")
        assert find("#np-ac").input_value().startswith("B738")
        click("[data-evidence=strict]")
        airport("EDDF")
        airport("LEBL")  # Near Reus on a narrow viewport.
        expect(find("[data-freq=MUC-FRA]")).to_have_value("3")
        expect(find("[data-freq=MUC-BCN]")).to_have_value("3")
        expect(find("#globe .arc.net.draft")).to_have_count(2)
        check_arc("3 об./нед.")
        click("[data-mode-pick=type]")
        expect(find("#np .np-draft-row")).to_have_count(2)
        click("[data-map=base]")
        airport("EDDF")
        expect(find("#np-map b")).to_contain_text("FRA")
        find("#np-dest").fill("LTFM")
        click("#np-dest-hits [data-key=IST]")
        click("[data-np=add-line]")
        expect(find("[data-freq=FRA-IST]")).to_have_value("3")
        click("[data-drop=FRA-IST]")
        click("[data-mode-pick=base]")
        expect(find("[data-evidence=observed]")).to_have_attribute("aria-pressed", "true")
        click("[data-mode-pick=fleet]")
        expect(find("[data-evidence=strict]")).to_have_attribute("aria-pressed", "true")
        click("[data-mode-pick=type]")
        click("#np details[data-section=setup] summary")
        click("[data-key=allCandidates]")
        click("#np [data-np=start]")
        find(".np-lines [data-pair]").first.wait_for(timeout=90000)
        check_layout(page, complete=True)
        expect(find(".np-fare-check")).to_contain_text("Повторный подбор")
        expect(find(".np-fare-summary")).to_contain_text("Средний чек")
        if not mobile:
            for width in (1412, 1180, 901, 900, 390, 1240):
                page.set_viewport_size({"width": width, "height": 880})
                check_layout(page, complete=True)
        find(".np-lines .nl-open").first.focus()
        find(".np-lines .nl-open").first.press("Enter")
        expect(find("#net-line-card")).to_contain_text("Пассажиры по плану")
        page.keyboard.press("Escape")
        check_arc("Загрузка")
        click(".np-ranking summary")
        click('[data-rank="downside"]')
        expect(find('[data-rank="downside"]')).to_have_attribute("aria-pressed", "true")
        click("#np-edit")
        expect(find("#np-map")).to_be_hidden()
        expect(find("#nplan-base")).to_have_value(re.compile("^FRA"))
        expect(find(".nplan-editor select")).to_have_count(0)
        click("[data-topology=base]")
        expect(find("#nplan-rows tr")).to_have_count(2)
        find("#ac").fill("a320")
        expect(find("#achits [data-ac=A320] mark").first).to_have_text("A320")
        find("#nadd").fill("ist")
        expect(find("#naddh [data-key=IST] mark").first).to_have_text("IST")
        find("#nadd").fill("")
        find("#nplan-base").fill("bcn")
        expect(find("#nplan-base-hits [data-key=BCN] mark").first).to_have_text("BCN")
        click("#nplan-base-hits [data-key=BCN]")
        expect(find("#nplan-base")).to_have_value(re.compile("^BCN"))
        expect(find("#nplan-rows tr[data-pair^='BCN-']")).to_have_count(2)
        click("[data-topology=all]")
        expect(find("#nplan-rows tr")).to_have_count(3)
        expect(find("#nchips [data-k=IST]")).to_have_count(0)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors, errors
    finally:
        context.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        for mobile in (False, True):
            check(browser, mobile)
            print("Passed", "touch" if mobile else "desktop")
        browser.close()
