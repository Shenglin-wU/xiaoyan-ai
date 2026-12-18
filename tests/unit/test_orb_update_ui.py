from app.orb.app import Orb


class _Panel:
    def __init__(self):
        self.messages = []

    def _add(self, role, text):
        self.messages.append((role, text))


class _FakeOrb:
    def __init__(self):
        self._update_checking = True
        self._update_prompted_version = "0.0.81"
        self._update_auto_install_requested = False
        self.panel = _Panel()
        self.prompts = []
        self.downloads = []
        self.requests = []

    def _prompt_update(self, latest, info):
        self.prompts.append((latest, info))

    def _start_update_download(self, info, latest):
        self.downloads.append((latest, info))

    def _request_product_update(self, *, auto_install):
        self.requests.append(auto_install)


def test_manual_update_check_reopens_same_version_prompt():
    orb = _FakeOrb()
    info = {"version": "0.0.81"}
    plan = {"can_install": True, "version": "0.0.81"}

    Orb._handle_update_check_result(orb, force=True, info=info, plan=plan)

    assert orb._update_checking is False
    assert orb.prompts == [("0.0.81", info)]
    # The offer names the new version and says what pressing the button will do.
    # It used to end 「你可以直接下載並更新」, which was true of a flow that then
    # handed over an installer wizard to click through; it installs itself now.
    said = " ".join(text for _, text in orb.panel.messages)
    assert "0.0.81" in said
    assert "自己裝" in said


def test_manual_update_check_reports_already_current():
    orb = _FakeOrb()

    Orb._handle_update_check_result(
        orb,
        force=True,
        info={"version": "0.0.80"},
        plan={"can_install": False, "stage": "already_current", "version": "0.0.80"},
    )

    # 「目前已是最新版本 0.1.30」 on its own reads as 「it told me the version」.
    # A check must read as a check: it happened, and here is what against.
    said = " ".join(text for _, text in orb.panel.messages)
    assert "確認" in said and "最新版" in said


def test_explicit_update_command_downloads_without_reopening_prompt():
    orb = _FakeOrb()
    orb._update_auto_install_requested = True
    info = {"version": "0.0.93", "download_url": "https://example.com/setup.exe"}

    Orb._handle_update_check_result(
        orb,
        force=True,
        info=info,
        plan={"can_install": True, "version": "0.0.93"},
    )

    assert orb.downloads == [("0.0.93", info)]
    assert orb.prompts == []
    assert orb._update_auto_install_requested is False


def test_router_approved_update_action_starts_desktop_updater():
    orb = _FakeOrb()
    Orb._apply_product_update_action(
        orb,
        {"status": "已完成", "meta": {"product_update_action": "install"}},
    )
    assert orb.requests == [True]


def test_pending_confirmation_never_starts_desktop_updater():
    orb = _FakeOrb()
    Orb._apply_product_update_action(
        orb,
        {"status": "等待確認", "meta": {"product_update_action": "install"}},
    )
    assert orb.requests == []
