"""Account and DPAPI Cookie dialog plus floating PiP and Pill windows for YouTube Online Studio.

Extracted cleanly from `ui.pages.youtube_online_page` with 100% backward-compatible re-exports.
"""
from __future__ import annotations

from pathlib import Path
import time

from PySide6.QtCore import QPoint, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizeGrip,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.youtube_online_client import (
    COOKIE_VAULT_SENTINEL,
    YouTubeOnlineClient,
    YouTubeOnlineProfileStore,
    delete_cookie_vault,
    find_latest_downloads_cookie_file,
    has_cookie_vault,
    import_cookies_into_vault,
    is_bo_ai_subtitle_available,
    launch_youtube_incognito_signin,
)
from ui.i18n import tr_pair
from ui.icons import ACCENT, INK, TEXT, button_icon, icon
from ui.pages.yt_widgets import _CleanCheckBox, _CleanComboBox, _TaskWorker
from ui.wheel_guard import install_wheel_guard

ACCOUNT_DIALOG_STYLE = """
QDialog#ytAccountDialog {
    background: #0B0C10;
    color: #F4F5F7;
    font-family: 'Segoe UI Variable', 'Segoe UI', 'Malgun Gothic', 'Meiryo UI', 'Microsoft YaHei UI', sans-serif;
}
QDialog#ytAccountDialog QScrollArea {
    background: transparent;
    border: none;
}
QDialog#ytAccountDialog QScrollBar:vertical {
    background: transparent;
    width: 7px;
    margin: 2px 0;
}
QDialog#ytAccountDialog QScrollBar::handle:vertical {
    background: rgba(255, 255, 255, 0.16);
    border-radius: 3px;
    min-height: 28px;
}
QDialog#ytAccountDialog QScrollBar::handle:vertical:hover {
    background: rgba(255, 255, 255, 0.30);
}
QDialog#ytAccountDialog QScrollBar::add-line:vertical,
QDialog#ytAccountDialog QScrollBar::sub-line:vertical {
    height: 0px;
}
QDialog#ytAccountDialog QWidget#ytAccScrollBody {
    background: transparent;
    border: none;
}
QDialog#ytAccountDialog QLabel {
    background: transparent;
    border: none;
    color: #F4F5F7;
}
QDialog#ytAccountDialog QFrame#ytGuideCard {
    background: #12161E;
    border: 1px solid rgba(119, 224, 190, 0.24);
    border-radius: 12px;
}
QDialog#ytAccountDialog QFrame#ytAccCard {
    background: #12141C;
    border: 1px solid rgba(255, 255, 255, 0.07);
    border-radius: 12px;
}
QDialog#ytAccountDialog QCheckBox {
    color: #DCE3EE;
    font-size: 12.5px;
    spacing: 9px;
    padding: 2px 0;
    background: transparent;
}
QDialog#ytAccountDialog QCheckBox:disabled {
    color: #5C6475;
}
QDialog#ytAccountDialog QCheckBox::indicator {
    width: 17px;
    height: 17px;
    border-radius: 5px;
    border: 1.5px solid rgba(255, 255, 255, 0.24);
    background: #0E1016;
}
QDialog#ytAccountDialog QCheckBox::indicator:hover {
    border-color: #77E0BE;
}
QDialog#ytAccountDialog QCheckBox::indicator:checked {
    background: #77E0BE;
    border: 1.5px solid #77E0BE;
}
QDialog#ytAccountDialog QCheckBox::indicator:disabled {
    background: #141720;
    border-color: rgba(255, 255, 255, 0.08);
}
QDialog#ytAccountDialog QLineEdit {
    background: #0F1117;
    color: #F4F5F7;
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 9px;
    padding: 6px 12px;
    min-height: 24px;
    font-size: 12.5px;
}
QDialog#ytAccountDialog QLineEdit:focus {
    border-color: #77E0BE;
}
QDialog#ytAccountDialog QLineEdit[vaultActive="true"] {
    background: rgba(16, 46, 38, 0.72);
    color: #93F2D3;
    border: 1px solid rgba(74, 186, 148, 0.52);
    font-weight: 600;
}
QDialog#ytAccountDialog QPushButton#ytVaultMigrateBtn {
    background: rgba(22, 58, 48, 0.78);
    color: #9AF3D6;
    border: 1px solid rgba(74, 186, 148, 0.48);
    border-radius: 9px;
    padding: 6px 14px;
    font-size: 12.5px;
    font-weight: 700;
}
QDialog#ytAccountDialog QPushButton#ytVaultMigrateBtn:hover {
    background: rgba(29, 76, 62, 0.92);
    border-color: #77E0BE;
}
QDialog#ytAccountDialog QComboBox {
    background: #0F1117;
    color: #F4F5F7;
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 9px;
    padding: 6px 28px 6px 12px;
    min-height: 24px;
    font-size: 12.5px;
}
QDialog#ytAccountDialog QComboBox::drop-down {
    border: none;
    width: 24px;
}
QDialog#ytAccountDialog QComboBox::down-arrow {
    image: none;
    width: 0px;
    height: 0px;
}
QDialog#ytAccountDialog QComboBox QAbstractItemView {
    background: #161821;
    color: #F4F5F7;
    border: 1px solid rgba(255, 255, 255, 0.14);
    selection-background-color: #214C40;
}
QDialog#ytAccountDialog QPushButton {
    background: #1C1F29;
    color: #EBEDF2;
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 9px;
    padding: 6px 14px;
    min-height: 24px;
    font-size: 12.5px;
    font-weight: 600;
}
QDialog#ytAccountDialog QPushButton:hover {
    background: #252936;
    border-color: rgba(255, 255, 255, 0.18);
    color: #FFFFFF;
}
QDialog#ytAccountDialog QPushButton#ytDlgPrimary {
    background: #77E0BE;
    color: #0A0B0E;
    border: none;
    border-radius: 9px;
    padding: 7px 16px;
    font-size: 12.5px;
    font-weight: 700;
}
QDialog#ytAccountDialog QPushButton#ytDlgPrimary:hover {
    background: #98EED3;
}
QDialog#ytAccountDialog QPushButton#ytDlgPrimary:disabled {
    background: #21242E;
    color: #676D7E;
}
"""

# =====================================================================
# STREAMLINED ACCOUNT & PLAYLIST SYNC DIALOG (1-CLICK VERIFICATION)
# =====================================================================

class _YouTubeAccountDialog(QDialog):
    """Clean, commercial YouTube Account Connection & Playlist Import dialog."""

    playlist_import_requested = Signal(str, str)  # (url_or_special, title_hint)

    def __init__(
        self,
        profile: YouTubeOnlineProfileStore,
        client: YouTubeOnlineClient | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("ytAccountDialog")
        self.profile = profile
        self.client = client or YouTubeOnlineClient(profile_store=profile)
        self._verify_worker: _TaskWorker | None = None
        self._vault_active: bool = False

        self.setWindowTitle(tr_pair("Tài khoản YouTube & Đồng bộ", "YouTube Account & Sync"))
        self.setStyleSheet(ACCOUNT_DIALOG_STYLE)
        self.setMinimumSize(700, 560)
        scr = QGuiApplication.primaryScreen()
        max_h = (scr.availableGeometry().height() - 60) if scr is not None else 760
        self.resize(740, min(760, max(580, max_h)))

        outer_root = QVBoxLayout(self)
        outer_root.setContentsMargins(20, 16, 20, 16)
        outer_root.setSpacing(12)

        hdr = QLabel(tr_pair("Kết nối Tài khoản YouTube & Cài đặt AI", "Connect YouTube Account & AI Settings"))
        hdr.setStyleSheet("font-size: 18px; font-weight: 700; color: #F4F8FD;")
        outer_root.addWidget(hdr)

        # Scrollable cards body so controls NEVER get vertically squished or clipped at any DPI!
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("ytAccScrollBody")
        root = QVBoxLayout(body)
        root.setContentsMargins(0, 0, 6, 4)
        root.setSpacing(12)

        # GUIDE CARD RIGHT AT THE TOP: Collapsible compact 1-line header + quick copy buttons (zero wall-of-text!)
        guide_card = QFrame()
        guide_card.setObjectName("ytGuideCard")
        gl = QVBoxLayout(guide_card)
        gl.setContentsMargins(14, 10, 14, 10)
        gl.setSpacing(8)
        g_hdr = QHBoxLayout()
        g_hdr.setSpacing(8)
        g_ico = QLabel()
        g_ico.setFixedSize(16, 16)
        g_ico.setPixmap(icon("shield-check", ACCENT).pixmap(QSize(16, 16)))
        lbl_g_title = QLabel(
            tr_pair(
                "Hướng dẫn Cookie an toàn (30 giây · Chỉ đọc · Mã hóa DPAPI)",
                "Safe Cookie Guide (30s · Read-only · Windows DPAPI Vault)",
            )
        )
        lbl_g_title.setStyleSheet("font-size: 13px; font-weight: 700; color: #8DE7CA;")
        self._guide_expanded = False
        self.btn_toggle_guide = QPushButton(tr_pair("Chi tiết ▾", "Details ▾"))
        self.btn_toggle_guide.setFixedHeight(28)
        self.btn_toggle_guide.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_toggle_guide.clicked.connect(self._toggle_guide_details)
        g_hdr.addWidget(g_ico)
        g_hdr.addWidget(lbl_g_title, 1)
        g_hdr.addWidget(self.btn_toggle_guide)
        gl.addLayout(g_hdr)

        ext_name = "Get cookies.txt LOCALLY"
        ext_url = "https://chromewebstore.google.com/detail/get-cookiestxt-locally/cclelndahbckbenkjhflpdbgdldlbecc"
        self.lbl_g_body = QLabel(
            tr_pair(
                "• <b>Cách 1 (Nhanh nhất):</b> Đăng nhập YouTube trên <b>Firefox</b> → chọn <i>Firefox</i> ở mục 1 bên dưới → bấm <b>Kiểm tra &amp; Kết nối</b>.<br>"
                "• <b>Cách 2 (Dùng Chrome / Edge / Cốc Cốc — không bị lỗi khóa):</b><br>"
                f"&nbsp;&nbsp;1. Cài đúng tiện ích mã nguồn mở <b>“{ext_name}”</b> tại "
                f'<a href="{ext_url}" style="color:#77E0BE;text-decoration:underline;">Chrome Web Store</a>.<br>'
                "&nbsp;&nbsp;2. Mở <b>youtube.com</b> (đã đăng nhập) → bấm biểu tượng tiện ích → bấm <b>Export</b> tải tệp <code>cookies.txt</code>.<br>"
                "&nbsp;&nbsp;3. Bấm <b>Chọn file</b> ở mục 1 bên dưới → BoTube tự <b>mã hóa kín (Windows DPAPI)</b> vào Két riêng &amp; <b>tự xóa tệp gốc trong Downloads</b> → bấm <b>Kiểm tra &amp; Kết nối</b>.<br>"
                "<span style='color:#93B8AE;'>Mẹo giữ phiên 6+ tháng: đăng nhập YouTube ở <b>Cửa sổ Ẩn danh</b> → Export → đóng cửa sổ Ẩn danh (không bấm Đăng xuất). Cookie chỉ mã hóa cục bộ theo tài khoản Windows của bạn.</span>",
                "• <b>Method 1 (Fastest):</b> Sign in to YouTube in <b>Firefox</b> → pick <i>Firefox</i> below → click <b>Test &amp; Connect</b>.<br>"
                "• <b>Method 2 (Chrome / Edge / Brave — never locked):</b><br>"
                f"&nbsp;&nbsp;1. Install the open-source extension <b>“{ext_name}”</b> from "
                f'<a href="{ext_url}" style="color:#77E0BE;text-decoration:underline;">Chrome Web Store</a>.<br>'
                "&nbsp;&nbsp;2. Open signed-in <b>youtube.com</b> → click the extension → <b>Export</b> to save <code>cookies.txt</code>.<br>"
                "&nbsp;&nbsp;3. Click <b>Browse</b> below → BoTube automatically <b>encrypts it with Windows DPAPI</b> into its private Vault &amp; <b>shreds the Downloads copy</b> → click <b>Test &amp; Connect</b>.<br>"
                "<span style='color:#93B8AE;'>6+ Month Tip: sign in to YouTube inside an <b>Incognito window</b> → Export → close window (without clicking Sign out). Vault is encrypted locally for your Windows user only.</span>",
            )
        )
        self.lbl_g_body.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_g_body.setWordWrap(True)
        self.lbl_g_body.setOpenExternalLinks(True)
        self.lbl_g_body.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.lbl_g_body.setStyleSheet("color: #CDD3DF; font-size: 12px; line-height: 1.48; padding: 2px 0;")
        self.lbl_g_body.hide()
        gl.addWidget(self.lbl_g_body)

        g_btns = QHBoxLayout()
        g_btns.setSpacing(8)
        copy_name_lbl = tr_pair("Copy tên tiện ích", "Copy Extension Name")
        self.btn_copy_ext_name = QPushButton(copy_name_lbl)
        self.btn_copy_ext_name.setFixedHeight(32)
        self.btn_copy_ext_name.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_copy_ext_name, "clipboard", copy_name_lbl, color=TEXT, size=14, icon_only=False)
        self.btn_copy_ext_name.clicked.connect(lambda: self._copy_guide_text(ext_name, self.btn_copy_ext_name, copy_name_lbl))

        copy_link_lbl = tr_pair("Copy link cài", "Copy Store Link")
        self.btn_copy_ext_link = QPushButton(copy_link_lbl)
        self.btn_copy_ext_link.setFixedHeight(32)
        self.btn_copy_ext_link.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_copy_ext_link, "link-2", copy_link_lbl, color=TEXT, size=14, icon_only=False)
        self.btn_copy_ext_link.clicked.connect(lambda: self._copy_guide_text(ext_url, self.btn_copy_ext_link, copy_link_lbl))

        open_store_lbl = tr_pair("Mở Chrome Web Store", "Open Chrome Web Store")
        self.btn_open_ext_store = QPushButton(open_store_lbl)
        self.btn_open_ext_store.setFixedHeight(32)
        self.btn_open_ext_store.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_open_ext_store, "external-link", open_store_lbl, color=ACCENT, size=14, icon_only=False)
        self.btn_open_ext_store.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(ext_url)))

        g_btns.addWidget(self.btn_copy_ext_name)
        g_btns.addWidget(self.btn_copy_ext_link)
        g_btns.addWidget(self.btn_open_ext_store)
        g_btns.addStretch(1)
        gl.addLayout(g_btns)
        root.addWidget(guide_card)

        # CARD 1: 1-Click Browser / Cookie Account Connect + Instant Liked / Watch Later
        card_acc = QFrame()
        card_acc.setObjectName("ytAccCard")
        al = QVBoxLayout(card_acc)
        al.setContentsMargins(16, 14, 16, 14)
        al.setSpacing(10)

        lbl_acc = QLabel(tr_pair("1. Kết nối phiên YouTube sẵn có (1-Click)", "1. Connect Existing YouTube Session (1-Click)"))
        lbl_acc.setStyleSheet("font-size: 13px; font-weight: 700; color: #8DE7CA;")
        al.addWidget(lbl_acc)

        br_row = QHBoxLayout()
        br_row.setSpacing(8)
        self.combo_browser = _CleanComboBox()
        self.combo_browser.setFixedHeight(36)
        self.combo_browser.setMinimumWidth(0)
        self.combo_browser.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.combo_browser.setProperty("_i18n_safe_combo", True)
        for val, vi_l, en_l in (
            ("", "Không dùng (Chỉ dùng Hồ sơ cục bộ BoTube)", "None (Local BoTube Profile only)"),
            ("firefox", "Firefox (Khuyên dùng — không bị khóa)", "Firefox (Recommended — never locked)"),
            ("edge", "Microsoft Edge", "Microsoft Edge"),
            ("chrome", "Google Chrome", "Google Chrome"),
            ("brave", "Brave", "Brave"),
        ):
            self.combo_browser.addItem(tr_pair(vi_l, en_l), val)
        cur_br = str(profile.get_pref("cookies_browser", "") or "")
        idx_br = self.combo_browser.findData(cur_br)
        if idx_br >= 0:
            self.combo_browser.setCurrentIndex(idx_br)

        self.btn_verify = QPushButton(tr_pair("Kiểm tra && Kết nối", "Test && Connect"))
        self.btn_verify.setObjectName("ytDlgPrimary")
        self.btn_verify.setFixedHeight(36)
        self.btn_verify.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_verify.clicked.connect(self._on_verify_connection)
        br_row.addWidget(self.combo_browser, 1)
        br_row.addWidget(self.btn_verify)
        al.addLayout(br_row)

        cf_row = QHBoxLayout()
        cf_row.setSpacing(8)
        raw_cf = str(profile.get_pref("cookies_file", "") or "").strip()
        self.txt_cookie_file = QLineEdit()
        self.txt_cookie_file.setFixedHeight(36)
        self.txt_cookie_file.setPlaceholderText(
            tr_pair("Chọn tệp cookies.txt để mã hóa vào Két BoTube (DPAPI)...", "Select cookies.txt to encrypt into BoTube Vault (DPAPI)...")
        )
        btn_cf = QPushButton(tr_pair("Chọn file", "Browse"))
        btn_cf.setFixedHeight(36)
        btn_cf.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_cf.clicked.connect(self._browse_cookie_file)
        btn_cf_clr = QPushButton(tr_pair("Xóa", "Clear"))
        btn_cf_clr.setFixedHeight(36)
        btn_cf_clr.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_cf_clr.clicked.connect(self._clear_cookie_file)
        cf_row.addWidget(self.txt_cookie_file, 1)
        cf_row.addWidget(btn_cf)
        cf_row.addWidget(btn_cf_clr)
        al.addLayout(cf_row)

        # 1-Click Long-Lived Incognito Sign-In + Auto-Import from Downloads (zero manual folder hunting!)
        easy_row = QHBoxLayout()
        easy_row.setSpacing(8)
        incog_lbl = tr_pair("Mở YouTube Ẩn danh (Giữ phiên lâu dài)", "Open Incognito Sign-In (Long-Lived)")
        self.btn_open_incognito = QPushButton(incog_lbl)
        self.btn_open_incognito.setFixedHeight(34)
        self.btn_open_incognito.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_open_incognito, "external-link", incog_lbl, color=ACCENT, size=14, icon_only=False)
        self.btn_open_incognito.clicked.connect(self._on_open_incognito_signin)

        auto_dl_lbl = tr_pair("Tự nạp cookies.txt từ Downloads", "Auto-Import from Downloads")
        self.btn_auto_import_dl = QPushButton(auto_dl_lbl)
        self.btn_auto_import_dl.setFixedHeight(34)
        self.btn_auto_import_dl.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_auto_import_dl, "shield-check", auto_dl_lbl, color=ACCENT, size=14, icon_only=False)
        self.btn_auto_import_dl.clicked.connect(self._on_auto_import_downloads_cookie)

        easy_row.addWidget(self.btn_open_incognito, 1)
        easy_row.addWidget(self.btn_auto_import_dl, 1)
        al.addLayout(easy_row)

        self.chk_auto_wipe_source = _CleanCheckBox(
            tr_pair(
                "Tự động xóa an toàn tệp cookies.txt gốc (Downloads) ngay sau khi mã hóa vào Két BoTube",
                "Automatically shred original cookies.txt (Downloads) right after encrypting into Vault",
            )
        )
        self.chk_auto_wipe_source.setChecked(bool(profile.get_pref("cookie_auto_wipe_source", True)))
        al.addWidget(self.chk_auto_wipe_source)

        self.btn_migrate_vault = QPushButton(
            tr_pair(
                "Mã hóa tệp cookies.txt này vào Két kín (Windows DPAPI) && xóa bản gốc",
                "Encrypt This cookies.txt into Private Vault (Windows DPAPI) && Wipe Original",
            )
        )
        self.btn_migrate_vault.setObjectName("ytVaultMigrateBtn")
        self.btn_migrate_vault.setFixedHeight(36)
        self.btn_migrate_vault.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_migrate_vault, "shield-check", "DPAPI Vault", color=ACCENT, size=15, icon_only=False)
        self.btn_migrate_vault.clicked.connect(self._on_migrate_existing_cookie_file)
        al.addWidget(self.btn_migrate_vault)

        if raw_cf == COOKIE_VAULT_SENTINEL and has_cookie_vault():
            self._apply_vault_ui_state(active=True)
        else:
            initial_txt = "" if raw_cf == COOKIE_VAULT_SENTINEL else raw_cf
            self._apply_vault_ui_state(active=False, plain_path=initial_txt)
        self.txt_cookie_file.textChanged.connect(self._refresh_migrate_button_visibility)

        self.lbl_verify_status = QLabel("")
        self.lbl_verify_status.setWordWrap(True)
        self.lbl_verify_status.setStyleSheet("color: #9DA3B2; font-size: 12px; padding: 4px 0;")
        self.lbl_verify_status.hide()
        al.addWidget(self.lbl_verify_status)

        quick_row = QHBoxLayout()
        quick_row.setSpacing(8)
        btn_liked = QPushButton(tr_pair("Mở Video đã thích trên YouTube", "Open YouTube Liked Videos"))
        btn_liked.setFixedHeight(36)
        btn_liked.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(btn_liked, "heart", "Liked Videos", color="#FF6B8B", size=15, icon_only=False)
        btn_liked.clicked.connect(lambda: self._open_special_playlist(":ytfav", tr_pair("Video đã thích (YouTube)", "Liked Videos (YouTube)")))
        btn_wl = QPushButton(tr_pair("Mở Xem sau (Watch Later)", "Open Watch Later"))
        btn_wl.setFixedHeight(36)
        btn_wl.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(btn_wl, "clock", "Watch Later", color=TEXT, size=15, icon_only=False)
        btn_wl.clicked.connect(lambda: self._open_special_playlist(":ytwatchlater", tr_pair("Xem sau (YouTube)", "Watch Later (YouTube)")))
        quick_row.addWidget(btn_liked, 1)
        quick_row.addWidget(btn_wl, 1)
        al.addLayout(quick_row)
        root.addWidget(card_acc)

        # CARD 2: Instant Playlist URL Import (Works even WITHOUT cookies for Public/Unlisted!)
        card_pl = QFrame()
        card_pl.setObjectName("ytAccCard")
        pl_lay = QVBoxLayout(card_pl)
        pl_lay.setContentsMargins(16, 14, 16, 14)
        pl_lay.setSpacing(8)
        lbl_pl = QLabel(tr_pair("2. Nghe ngay bất kỳ Playlist YouTube / YouTube Music nào", "2. Play Any YouTube / YouTube Music Playlist"))
        lbl_pl.setStyleSheet("font-size: 13px; font-weight: 700; color: #EDF3FA;")
        pl_lay.addWidget(lbl_pl)

        pl_row = QHBoxLayout()
        pl_row.setSpacing(8)
        self.txt_pl_url = QLineEdit()
        self.txt_pl_url.setFixedHeight(36)
        self.txt_pl_url.setPlaceholderText("https://www.youtube.com/playlist?list=...")
        btn_imp_pl = QPushButton(tr_pair("Mở Playlist", "Open Playlist"))
        btn_imp_pl.setObjectName("ytDlgPrimary")
        btn_imp_pl.setFixedHeight(36)
        btn_imp_pl.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_imp_pl.clicked.connect(self._on_import_playlist)
        pl_row.addWidget(self.txt_pl_url, 1)
        pl_row.addWidget(btn_imp_pl)
        pl_lay.addLayout(pl_row)
        root.addWidget(card_pl)

        # CARD 3: Local BoTube Profile, YouTube AI Whisper & Translation Toggles + Takeout CSV
        card_loc = QFrame()
        card_loc.setObjectName("ytAccCard")
        loc_outer = QVBoxLayout(card_loc)
        loc_outer.setContentsMargins(16, 14, 16, 14)
        loc_outer.setSpacing(10)

        lbl_ai_hdr = QLabel(tr_pair("3. Phụ đề AI Whisper & Hồ sơ YouTube BoTube", "3. YouTube Whisper AI Subtitles & Local Profile"))
        lbl_ai_hdr.setStyleSheet("font-size: 13px; font-weight: 700; color: #EDF3FA;")
        loc_outer.addWidget(lbl_ai_hdr)

        ai_ok_sys, _ai_reason = is_bo_ai_subtitle_available(None)
        self.chk_allow_ai_sub = _CleanCheckBox(
            tr_pair(
                "Bật AI Whisper tạo phụ đề trên tab YouTube (bỏ chọn để tắt AI Whisper)",
                "Enable Whisper AI subtitles on YouTube (uncheck to disable Whisper AI)",
            )
        )
        self.chk_allow_ai_translate = _CleanCheckBox(
            tr_pair(
                "Tự động dịch AI (Song ngữ / Việt) — bỏ chọn để chỉ chạy Whisper lời gốc",
                "Enable AI Translation (Bilingual) — uncheck for original Whisper lyrics only",
            )
        )
        if ai_ok_sys:
            allow_sub = bool(profile.get_pref("allow_ai_sub", True))
            self.chk_allow_ai_sub.setChecked(allow_sub)
            self.chk_allow_ai_translate.setChecked(bool(profile.get_pref("allow_ai_translate", True)))
            self.chk_allow_ai_translate.setEnabled(allow_sub)
            self.chk_allow_ai_sub.toggled.connect(self.chk_allow_ai_translate.setEnabled)
        else:
            self.chk_allow_ai_sub.setChecked(False)
            self.chk_allow_ai_sub.setEnabled(False)
            self.chk_allow_ai_translate.setChecked(False)
            self.chk_allow_ai_translate.setEnabled(False)
            tip = tr_pair(
                "Máy chưa cài gói tài nguyên AI (Whisper) hoặc đã tắt trong Cài đặt BoTube.",
                "Whisper AI resources are not installed or AI is disabled in BoTube Settings.",
            )
            self.chk_allow_ai_sub.setToolTip(tip)
            self.chk_allow_ai_translate.setToolTip(tip)
        loc_outer.addWidget(self.chk_allow_ai_sub)
        loc_outer.addWidget(self.chk_allow_ai_translate)

        self.chk_ultra_lite = _CleanCheckBox(
            tr_pair(
                "Chế độ Siêu nhẹ (Máy yếu / Đời cũ) — bỏ DSP, H.264 720p, tắt hiệu ứng, tối ưu RAM/CPU",
                "Ultra-Lite Mode (Older / Low-End PCs) — bypass DSP, H.264 720p, no animations, min RAM/CPU",
            )
        )
        self.chk_ultra_lite.setChecked(bool(profile.get_pref("ultra_lite_mode", False)))
        loc_outer.addWidget(self.chk_ultra_lite)

        self.chk_audio_passthrough = _CleanCheckBox(
            tr_pair(
                "Âm thanh YouTube truyền thẳng — không qua bộ lọc DSP/WASAPI (siêu nhẹ cho máy yếu)",
                "Direct YouTube Audio — bypass app DSP/WASAPI filter (ultra-light for weak PCs)",
            )
        )
        self.chk_audio_passthrough.setChecked(bool(profile.get_pref("audio_passthrough", False)))
        loc_outer.addWidget(self.chk_audio_passthrough)

        ll = QHBoxLayout()
        ll.setSpacing(10)
        subs_n = len(profile.list_subscriptions())
        likes_n = len(profile.list_liked())
        wl_n = len(profile.list_watch_later())
        pls_n = len(profile.list_playlists())
        lbl_loc = QLabel(
            tr_pair(
                f"Hồ sơ cục bộ: {subs_n} kênh · {pls_n} playlist · {wl_n} xem sau · {likes_n} đã thích",
                f"Local profile: {subs_n} channels · {pls_n} playlists · {wl_n} watch later · {likes_n} liked",
            )
        )
        lbl_loc.setStyleSheet("color: #BAC8D8; font-size: 12px; font-weight: 600;")
        btn_csv = QPushButton(tr_pair("Nhập kênh từ .CSV", "Import Channels .CSV"))
        btn_csv.setFixedHeight(34)
        btn_csv.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_csv.clicked.connect(self._on_import_csv)
        ll.addWidget(lbl_loc, 1)
        ll.addWidget(btn_csv)
        loc_outer.addLayout(ll)
        root.addWidget(card_loc)
        root.addStretch(1)

        scroll.setWidget(body)
        outer_root.addWidget(scroll, 1)

        # Pinned Footer Save / Close
        foot = QHBoxLayout()
        foot.addStretch(1)
        btn_close = QPushButton(tr_pair("Đóng", "Close"))
        btn_close.setFixedHeight(36)
        btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_close.clicked.connect(self.reject)
        btn_save = QPushButton(tr_pair("Lưu cấu hình", "Save Settings"))
        btn_save.setObjectName("ytDlgPrimary")
        btn_save.setFixedHeight(36)
        btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_save.clicked.connect(self._on_save)
        foot.addWidget(btn_close)
        foot.addWidget(btn_save)
        outer_root.addLayout(foot)
        install_wheel_guard(self)

    def _toggle_guide_details(self) -> None:
        self._guide_expanded = not bool(getattr(self, "_guide_expanded", False))
        self.lbl_g_body.setVisible(self._guide_expanded)
        self.btn_toggle_guide.setText(
            tr_pair("Thu gọn ▴", "Hide ▴") if self._guide_expanded else tr_pair("Chi tiết ▾", "Details ▾")
        )

    def _copy_guide_text(self, value: str, btn: QPushButton, orig_label: str) -> None:
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(str(value))
        btn.setText(tr_pair("✓ Đã copy!", "✓ Copied!"))

        def _restore_lbl(b: QPushButton = btn, lbl: str = orig_label) -> None:
            try:
                b.setText(lbl)
            except RuntimeError:
                pass

        QTimer.singleShot(1600, self, _restore_lbl)

    def _apply_vault_ui_state(self, *, active: bool, plain_path: str = "") -> None:
        self._vault_active = bool(active)
        if getattr(self, "_vault_icon_action", None) is not None:
            self.txt_cookie_file.removeAction(self._vault_icon_action)
            self._vault_icon_action = None
        self.txt_cookie_file.blockSignals(True)
        if self._vault_active:
            self.txt_cookie_file.setReadOnly(True)
            self.txt_cookie_file.setProperty("vaultActive", "true")
            self._vault_icon_action = self.txt_cookie_file.addAction(
                icon("shield-check", ACCENT), QLineEdit.ActionPosition.LeadingPosition
            )
            self.txt_cookie_file.setText(
                tr_pair(
                    "Két mã hóa BoTube (Windows DPAPI · An toàn)",
                    "BoTube Encrypted Vault (Windows DPAPI · Safe)",
                )
            )
            self.txt_cookie_file.setCursorPosition(0)
        else:
            self.txt_cookie_file.setReadOnly(False)
            self.txt_cookie_file.setProperty("vaultActive", "false")
            self.txt_cookie_file.setText(plain_path)
        self.txt_cookie_file.blockSignals(False)
        self.txt_cookie_file.style().unpolish(self.txt_cookie_file)
        self.txt_cookie_file.style().polish(self.txt_cookie_file)
        self._refresh_migrate_button_visibility()

    def _refresh_migrate_button_visibility(self) -> None:
        if self._vault_active:
            self.btn_migrate_vault.hide()
            return
        cur = self.txt_cookie_file.text().strip()
        show = bool(cur and cur != COOKIE_VAULT_SENTINEL and Path(cur).is_file())
        self.btn_migrate_vault.setVisible(show)

    def _import_cookie_file_into_vault(self, source_path: str | Path) -> bool:
        wipe_src = bool(self.chk_auto_wipe_source.isChecked())
        ok, msg = import_cookies_into_vault(source_path, wipe_source=wipe_src)
        if ok:
            self._apply_vault_ui_state(active=True)
            if hasattr(self, "combo_browser"):
                self.combo_browser.setCurrentIndex(0)
            self.profile.set_pref("cookies_browser", "")
            self.profile.set_pref("cookie_auto_wipe_source", wipe_src)
            self.profile.set_pref("cookies_file", COOKIE_VAULT_SENTINEL)
            self.lbl_verify_status.setStyleSheet("color: #77E0BE; font-size: 12px; font-weight: 600;")
            self.lbl_verify_status.setText(msg)
            self.lbl_verify_status.show()
            return True
        self.lbl_verify_status.setStyleSheet("color: #F29C9C; font-size: 12px;")
        self.lbl_verify_status.setText(f"⚠️ {msg}")
        self.lbl_verify_status.show()
        return False

    def _start_downloads_cookie_watcher(self) -> None:
        self._dl_watch_since = time.time()
        self._dl_watch_deadline = self._dl_watch_since + 300.0
        tmr = getattr(self, "_dl_watch_timer", None)
        if tmr is None:
            tmr = QTimer(self)
            tmr.setInterval(1500)
            tmr.timeout.connect(self._poll_downloads_for_fresh_cookie)
            self._dl_watch_timer = tmr
        tmr.start()

    def _poll_downloads_for_fresh_cookie(self, downloads_dir: Path | str | None = None) -> bool:
        tmr = getattr(self, "_dl_watch_timer", None)
        since = float(getattr(self, "_dl_watch_since", 0.0) or 0.0)
        deadline = float(getattr(self, "_dl_watch_deadline", 0.0) or 0.0)
        if deadline > 0.0 and time.time() > deadline:
            if tmr is not None:
                tmr.stop()
            return False
        found = find_latest_downloads_cookie_file(downloads_dir)
        if found is None:
            return False
        try:
            if found.stat().st_mtime < (since - 2.0):
                return False
        except OSError:
            return False
        if tmr is not None:
            tmr.stop()
        if self._import_cookie_file_into_vault(found):
            self._on_verify_connection()
            return True
        return False

    def _on_open_incognito_signin(self) -> None:
        self._start_downloads_cookie_watcher()
        ok, br_name = launch_youtube_incognito_signin()
        if ok:
            self.lbl_verify_status.setStyleSheet("color: #77E0BE; font-size: 12px;")
            self.lbl_verify_status.setText(
                tr_pair(
                    f"Đã mở cửa sổ Ẩn danh ({br_name}) và đang tự canh thư mục Downloads: bạn chỉ cần Đăng nhập → bấm Export cookies.txt → đóng cửa sổ Ẩn danh (BoTube sẽ tự nhận, mã hóa DPAPI & xóa file gốc!).",
                    f"Opened Incognito ({br_name}) and watching Downloads: just Sign in → click Export cookies.txt → close Incognito (BoTube will auto-import, encrypt via DPAPI & shred the file!).",
                )
            )
            self.lbl_verify_status.show()
        else:
            QDesktopServices.openUrl(QUrl("https://www.youtube.com/"))

    def _on_auto_import_downloads_cookie(self) -> None:
        found = find_latest_downloads_cookie_file()
        if found is None:
            self.lbl_verify_status.setStyleSheet("color: #F29C9C; font-size: 12px;")
            self.lbl_verify_status.setText(
                tr_pair(
                    "Chưa tìm thấy tệp cookies.txt hợp lệ trong thư mục Downloads. Hãy xuất từ tiện ích trước hoặc bấm “Chọn file”.",
                    "No valid cookies.txt found in your Downloads folder. Export it from the extension first or click “Browse”.",
                )
            )
            self.lbl_verify_status.show()
            return
        if self._import_cookie_file_into_vault(found):
            self._on_verify_connection()

    def _on_migrate_existing_cookie_file(self) -> None:
        cur = self.txt_cookie_file.text().strip()
        if cur and not self._vault_active:
            self._import_cookie_file_into_vault(cur)

    def _clear_cookie_file(self) -> None:
        had_vault = self._vault_active or has_cookie_vault()
        delete_cookie_vault()
        self._apply_vault_ui_state(active=False, plain_path="")
        self.profile.set_pref("cookies_file", "")
        if hasattr(self.profile, "clear_account_snapshots"):
            self.profile.clear_account_snapshots()
        if had_vault:
            self.lbl_verify_status.setStyleSheet("color: #9AAABC; font-size: 12px;")
            self.lbl_verify_status.setText(
                tr_pair(
                    "🗑️ Đã ghi đè xóa sạch Két Cookie mã hóa của BoTube.",
                    "🗑️ Securely wiped and deleted BoTube's encrypted Cookie Vault.",
                )
            )
            self.lbl_verify_status.show()

    def _save_cookie_prefs(self) -> tuple[str, str]:
        br = str(self.combo_browser.currentData() or "")
        if self._vault_active and has_cookie_vault():
            cf = COOKIE_VAULT_SENTINEL
        else:
            raw_txt = self.txt_cookie_file.text().strip()
            cf = "" if self._vault_active else raw_txt
        self.profile.set_pref("cookies_browser", br)
        self.profile.set_pref("cookies_file", cf)
        if hasattr(self, "chk_auto_wipe_source"):
            self.profile.set_pref("cookie_auto_wipe_source", bool(self.chk_auto_wipe_source.isChecked()))
        if hasattr(self, "chk_allow_ai_sub") and self.chk_allow_ai_sub.isEnabled():
            self.profile.set_pref("allow_ai_sub", bool(self.chk_allow_ai_sub.isChecked()))
            self.profile.set_pref("allow_ai_translate", bool(self.chk_allow_ai_translate.isChecked()))
        if hasattr(self, "chk_ultra_lite"):
            self.profile.set_pref("ultra_lite_mode", bool(self.chk_ultra_lite.isChecked()))
        if hasattr(self, "chk_audio_passthrough"):
            self.profile.set_pref("audio_passthrough", bool(self.chk_audio_passthrough.isChecked()))
        return br, cf

    def _on_verify_connection(self) -> None:
        br, cf = self._save_cookie_prefs()
        self.btn_verify.setEnabled(False)
        self.lbl_verify_status.setStyleSheet("color: #8DE7CA; font-size: 12px;")
        self.lbl_verify_status.setText(tr_pair("Đang kiểm tra kết nối phiên YouTube…", "Checking YouTube session…"))
        self.lbl_verify_status.show()

        if self._verify_worker is not None:
            self._retire_verify_worker(self._verify_worker)
            self._verify_worker = None
        gen = int(getattr(self, "_verify_gen", 0)) + 1
        self._verify_gen = gen
        w = _TaskWorker(
            gen,
            lambda procs: self.client.verify_cookie_connection(
                cookies_browser=br, cookies_file=cf, processes=procs
            ),
            pass_processes=True,
            parent=self,
        )
        w.finished_ok.connect(self._on_verify_done)
        w.failed.connect(lambda g, m: self._on_verify_done(g, (False, m, 0)))
        w.finished.connect(w.deleteLater)
        self._verify_worker = w
        w.start()

    @staticmethod
    def _retire_verify_worker(worker) -> None:
        if worker is None:
            return
        try:
            for sig_name in ("finished_ok", "failed"):
                sig = getattr(worker, sig_name, None)
                if sig is not None:
                    try:
                        sig.disconnect()
                    except (RuntimeError, TypeError):
                        pass
            worker.cancel()
            if worker.isRunning():
                worker.wait(500)
            if worker.isRunning():
                from PySide6.QtWidgets import QApplication
                app = QApplication.instance()
                worker.setParent(None)
                if app is not None:
                    bag = getattr(app, "_orphan_yt_verify_workers", None)
                    if bag is None:
                        bag = set()
                        app._orphan_yt_verify_workers = bag
                    bag.add(worker)
                    worker.finished.connect(lambda w=worker, b=bag: (b.discard(w), w.deleteLater()))
                    if not worker.isRunning():
                        bag.discard(worker)
                        worker.deleteLater()
                else:
                    worker.finished.connect(worker.deleteLater)
                    if not worker.isRunning():
                        worker.deleteLater()
        except RuntimeError:
            pass

    def _on_verify_done(self, gen: int, payload: tuple[bool, str, int]) -> None:
        if gen != getattr(self, "_verify_gen", gen):
            return
        self._verify_worker = None
        self.btn_verify.setEnabled(True)
        ok, msg, count = payload
        if ok:
            self.lbl_verify_status.setStyleSheet("color: #77E0BE; font-size: 12px; font-weight: 600;")
            self.lbl_verify_status.setText(
                tr_pair(
                    f"✅ Đã kết nối tài khoản YouTube thành công ({msg})! Bấm nút bên dưới để mở Video đã thích hoặc dán link Playlist Riêng tư.",
                    f"✅ Connected to YouTube account ({msg})! Open Liked Videos below or paste any private playlist URL.",
                )
            )
        else:
            self.lbl_verify_status.setStyleSheet("color: #F29C9C; font-size: 12px;")
            self.lbl_verify_status.setText(f"⚠️ {msg}")
        self.lbl_verify_status.show()

    def _open_special_playlist(self, target: str, title_hint: str) -> None:
        self._save_cookie_prefs()
        self.playlist_import_requested.emit(target, title_hint)
        self.accept()

    def _on_import_playlist(self) -> None:
        url = self.txt_pl_url.text().strip()
        if not url:
            return
        self._save_cookie_prefs()
        self.playlist_import_requested.emit(url, "")
        self.accept()

    def _on_import_csv(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            tr_pair("Chọn tệp subscriptions.csv", "Select subscriptions.csv"),
            "",
            "CSV Files (*.csv);;All Files (*)",
        )
        if not path:
            return
        added = self.profile.import_subscriptions_csv(path)
        QMessageBox.information(
            self,
            "YouTube Online",
            tr_pair(f"Đã nhập thành công {added} kênh đăng ký mới!", f"Successfully imported {added} new channel subscriptions!"),
        )

    def _browse_cookie_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            tr_pair("Chọn tệp cookies.txt để mã hóa vào Két BoTube", "Select cookies.txt to encrypt into BoTube Vault"),
            "",
            "Text Files (*.txt);;All Files (*)",
        )
        if path:
            self._import_cookie_file_into_vault(path)

    def _on_save(self) -> None:
        self._save_cookie_prefs()
        self.accept()

    def _cleanup_dialog_resources(self) -> None:
        tmr = getattr(self, "_dl_watch_timer", None)
        if tmr is not None and tmr.isActive():
            tmr.stop()
        if self._verify_worker is not None:
            self._retire_verify_worker(self._verify_worker)
            self._verify_worker = None

    def done(self, result: int) -> None:
        self._cleanup_dialog_resources()
        super().done(result)

    def closeEvent(self, event) -> None:
        self._cleanup_dialog_resources()
        super().closeEvent(event)


# =====================================================================
# ISOLATED FLOATING ALWAYS-ON-TOP YOUTUBE MINI-PLAYER (PIP WINDOW)
# =====================================================================

class _YouTubeMiniPlayerWindow(QWidget):
    """Floating Picture-in-Picture mini-player for YouTube Online (zero edits to offline MiniPlayer)."""

    prev_requested = Signal()
    play_pause_requested = Signal()
    next_requested = Signal()
    restore_requested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(
            parent,
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint,
        )
        self.setObjectName("ytPipMiniWindow")
        self.setMinimumSize(320, 214)
        self.resize(432, 286)
        self.setStyleSheet(
            "QWidget#ytPipMiniWindow { background: #0C1118; border: 1px solid #30455D; border-radius: 12px; "
            "font-family: 'Segoe UI', 'Malgun Gothic', sans-serif; }"
            "QLabel#ytPipTitle { color: #EDF3FA; font-size: 12px; font-weight: 700; background: transparent; border: none; }"
            "QPushButton#ytPipBtn { background: transparent; border: none; border-radius: 8px; padding: 4px; color: #DCE6F2; }"
            "QPushButton#ytPipBtn:hover { background: #1E2C3E; }"
            "QPushButton#ytPipPlay { background: #77E0BE; border: none; border-radius: 15px; padding: 0; }"
            "QPushButton#ytPipPlay:hover { background: #98EED3; }"
        )
        self._drag_offset: QPoint | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        # Draggable slim top bar
        hdr = QHBoxLayout()
        hdr.setContentsMargins(6, 0, 2, 0)
        hdr.setSpacing(6)
        self.lbl_title = QLabel("YouTube Hi-Fi")
        self.lbl_title.setObjectName("ytPipTitle")
        self.btn_restore = QPushButton()
        self.btn_restore.setObjectName("ytPipBtn")
        self.btn_restore.setFixedSize(26, 26)
        self.btn_restore.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_restore, "maximize", tr_pair("Quay lại cửa sổ lớn", "Restore full player"), color=ACCENT, size=14)
        self.btn_restore.clicked.connect(self.restore_requested.emit)
        self.btn_close = QPushButton()
        self.btn_close.setObjectName("ytPipBtn")
        self.btn_close.setFixedSize(26, 26)
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_close, "x", tr_pair("Đóng Mini-Player", "Close Mini-Player"), color=TEXT, size=14)
        self.btn_close.clicked.connect(self.restore_requested.emit)
        hdr.addWidget(self.lbl_title, 1)
        hdr.addWidget(self.btn_restore)
        hdr.addWidget(self.btn_close)
        root.addLayout(hdr)

        # Stage host (reparents live stage_frame with 1080p/4K video + floating subtitles!)
        self.stage_host = QWidget()
        self.stage_lay = QVBoxLayout(self.stage_host)
        self.stage_lay.setContentsMargins(0, 0, 0, 0)
        self.stage_lay.setSpacing(0)
        root.addWidget(self.stage_host, 1)

        # Compact bottom transport + resize grip
        foot = QHBoxLayout()
        foot.setContentsMargins(6, 0, 2, 0)
        foot.setSpacing(8)
        foot.addStretch(1)

        self.btn_prev = QPushButton()
        self.btn_prev.setObjectName("ytPipBtn")
        self.btn_prev.setFixedSize(28, 28)
        self.btn_prev.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_prev, "skip-back", "Previous", color=TEXT, size=15)
        self.btn_prev.clicked.connect(self.prev_requested.emit)

        self.btn_play = QPushButton()
        self.btn_play.setObjectName("ytPipPlay")
        self.btn_play.setFixedSize(30, 30)
        self.btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_play, "pause", "Play / Pause", color=INK, size=15)
        self.btn_play.clicked.connect(self.play_pause_requested.emit)

        self.btn_next = QPushButton()
        self.btn_next.setObjectName("ytPipBtn")
        self.btn_next.setFixedSize(28, 28)
        self.btn_next.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_next, "skip-forward", "Next", color=TEXT, size=15)
        self.btn_next.clicked.connect(self.next_requested.emit)

        foot.addWidget(self.btn_prev)
        foot.addWidget(self.btn_play)
        foot.addWidget(self.btn_next)
        foot.addStretch(1)
        foot.addWidget(QSizeGrip(self), 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)
        root.addLayout(foot)

    def set_playing(self, playing: bool) -> None:
        button_icon(self.btn_play, "pause" if playing else "play", "Play / Pause", color=INK, size=15)

    def set_title(self, title: str) -> None:
        clean = " ".join(str(title or "YouTube Hi-Fi").split())
        self.lbl_title.setText(clean[:44] + ("…" if len(clean) > 44 else ""))

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def closeEvent(self, event) -> None:
        event.ignore()
        self.restore_requested.emit()


class _YouTubePillWindow(QWidget):
    """BoTube's signature Dynamic Island Pill (Viên thuốc) adapted exclusively for YouTube Online."""

    prev_requested = Signal()
    play_pause_requested = Signal()
    next_requested = Signal()
    pip_switch_requested = Signal()
    restore_requested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(
            parent,
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool,
        )
        self.setObjectName("ytPillWindow")
        self.setFixedSize(472, 68)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        self.container = QWidget(self)
        self.container.setObjectName("ytPillContainer")
        self.container.setGeometry(10, 4, 452, 60)
        self.container.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        self.setStyleSheet(
            "QWidget#ytPillWindow { background: transparent; }"
            "QWidget#ytPillContainer { background: #101722; border: 1px solid #3D546D; border-radius: 30px; "
            "font-family: 'Segoe UI', 'Malgun Gothic', sans-serif; }"
            "QLabel#ytPillTitle { color: #F2F6FC; font-size: 12px; font-weight: 700; background: transparent; border: none; }"
            "QLabel#ytPillSub { color: #8DE7CA; font-size: 10px; font-weight: 600; background: transparent; border: none; }"
            "QPushButton#ytPillBtn { background: transparent; border: none; border-radius: 14px; color: #DCE6F2; }"
            "QPushButton#ytPillBtn:hover { background: #223044; }"
            "QPushButton#ytPillPlay { background: #77E0BE; border: none; border-radius: 15px; }"
            "QPushButton#ytPillPlay:hover { background: #98EED3; }"
        )

        lay = QHBoxLayout(self.container)
        lay.setContentsMargins(12, 6, 12, 6)
        lay.setSpacing(8)

        self.lbl_art = QLabel()
        self.lbl_art.setFixedSize(42, 42)
        self.lbl_art.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_art.setStyleSheet("background: #1B2738; border-radius: 21px; border: 1px solid #2D4058;")
        lay.addWidget(self.lbl_art)

        info = QVBoxLayout()
        info.setContentsMargins(0, 0, 0, 0)
        info.setSpacing(2)
        info.addStretch(1)
        self.lbl_title = QLabel("YouTube Hi-Fi")
        self.lbl_title.setObjectName("ytPillTitle")
        self.lbl_title.setFixedWidth(188)
        self.lbl_sub = QLabel("WASAPI · Ready")
        self.lbl_sub.setObjectName("ytPillSub")
        self.lbl_sub.setFixedWidth(188)
        info.addWidget(self.lbl_title)
        info.addWidget(self.lbl_sub)
        info.addStretch(1)
        lay.addLayout(info)
        lay.addStretch(1)

        self.btn_prev = QPushButton()
        self.btn_prev.setObjectName("ytPillBtn")
        self.btn_prev.setFixedSize(28, 28)
        self.btn_prev.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_prev, "skip-back", "Previous", color=TEXT, size=15)
        self.btn_prev.clicked.connect(self.prev_requested.emit)

        self.btn_play = QPushButton()
        self.btn_play.setObjectName("ytPillPlay")
        self.btn_play.setFixedSize(30, 30)
        self.btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_play, "pause", "Play / Pause", color=INK, size=15)
        self.btn_play.clicked.connect(self.play_pause_requested.emit)

        self.btn_next = QPushButton()
        self.btn_next.setObjectName("ytPillBtn")
        self.btn_next.setFixedSize(28, 28)
        self.btn_next.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_next, "skip-forward", "Next", color=TEXT, size=15)
        self.btn_next.clicked.connect(self.next_requested.emit)

        self.btn_to_pip = QPushButton()
        self.btn_to_pip.setObjectName("ytPillBtn")
        self.btn_to_pip.setFixedSize(28, 28)
        self.btn_to_pip.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_to_pip, "picture-in-picture-2", tr_pair("Mở khung Video PiP", "Open Video PiP"), color=ACCENT, size=14)
        self.btn_to_pip.clicked.connect(self.pip_switch_requested.emit)

        self.btn_restore = QPushButton()
        self.btn_restore.setObjectName("ytPillBtn")
        self.btn_restore.setFixedSize(28, 28)
        self.btn_restore.setCursor(Qt.CursorShape.PointingHandCursor)
        button_icon(self.btn_restore, "maximize", tr_pair("Mở lại cửa sổ YouTube", "Restore YouTube Window"), color=TEXT, size=14)
        self.btn_restore.clicked.connect(self.restore_requested.emit)

        for b in (self.btn_prev, self.btn_play, self.btn_next, self.btn_to_pip, self.btn_restore):
            lay.addWidget(b)

        self._drag_start: QPoint | None = None
        self._win_start: QPoint | None = None
        self._dragging = False

    def update_meta(self, title: str, subtitle: str, playing: bool) -> None:
        t = " ".join(str(title or "YouTube Hi-Fi").split())
        s = " ".join(str(subtitle or "YouTube Hi-Fi").split())
        self.lbl_title.setText(self.lbl_title.fontMetrics().elidedText(t, Qt.TextElideMode.ElideRight, 184))
        self.lbl_title.setToolTip(t)
        self.lbl_sub.setText(self.lbl_sub.fontMetrics().elidedText(s, Qt.TextElideMode.ElideRight, 184))
        self.lbl_sub.setToolTip(s)
        button_icon(self.btn_play, "pause" if playing else "play", "Play / Pause", color=INK, size=15)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start = event.globalPosition().toPoint()
            self._win_start = self.frameGeometry().topLeft()
            self._dragging = False
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_start is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            delta = event.globalPosition().toPoint() - self._drag_start
            if not self._dragging and (delta.x() ** 2 + delta.y() ** 2) >= 25:
                self._dragging = True
            if self._dragging and self._win_start is not None:
                self.move(self._win_start + delta)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_start = None
        self._dragging = False
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.restore_requested.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def closeEvent(self, event) -> None:
        event.ignore()
        self.restore_requested.emit()


